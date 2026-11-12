"""Explicit dataset runner. Demo by default; live model calls require --live."""

import argparse
import asyncio
import hashlib
import json
import math
from importlib.metadata import version
from pathlib import Path

from loopkite_ai.config import configured
from loopkite_core import Agent
from loopkite_core.plugins import Plugin, compose
from loopkite_core.tasks import workers
from loopkite_eval import Rates, compare, run_suite
from loopkite_rag import KnowledgeBase
from loopkite_tools import arithmetic
from loopkite_tools.library import document_plugins


def parser():
    p = argparse.ArgumentParser(description="Run a local JSONL suite and check for regressions")
    p.add_argument("--version", action="version", version="%(prog)s " + version("loopkite-cli"))
    p.add_argument("dataset", type=Path)
    p.add_argument(
        "--live",
        action="store_true",
        help="send prompts to the configured model (may incur charges)",
    )
    p.add_argument("--workers", action="store_true")
    p.add_argument("--document", type=Path, action="append", default=[])
    p.add_argument("--plugin")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--concurrency", type=int, default=1)
    p.add_argument("--timeout", type=float, default=60)
    p.add_argument(
        "--rates",
        type=float,
        nargs=3,
        metavar=("INPUT", "CACHED", "OUTPUT"),
        help="per-million token prices in one currency",
    )
    p.add_argument("--out", type=Path, help="write a new JSON file; never overwrite")
    p.add_argument(
        "--baseline", type=Path, help="require a matching dataset and no new failed cases"
    )
    p.add_argument("--min-pass", type=float, default=0)
    return p


def _cases(path):
    cases = []
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    case = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"invalid JSON on line {number}") from exc
                if not isinstance(case, dict) or not isinstance(case.get("id"), str):
                    raise ValueError(f"expected case with a string id on line {number}")
                cases.append(case)
    return cases


async def run(args):
    if not 0 <= args.min_pass <= 1:
        raise ValueError("--min-pass must be in [0, 1]")
    if args.out and args.out.exists():
        raise FileExistsError("choose an unused output file")
    if args.rates and not all(math.isfinite(v) and v >= 0 for v in args.rates):
        raise ValueError("prices must be finite and nonnegative")
    cases = _cases(args.dataset)
    encoded = json.dumps(
        sorted(cases, key=lambda c: c["id"]), sort_keys=True, allow_nan=False
    ).encode()
    config = {
        "dataset": hashlib.sha256(encoded).hexdigest(),
        "repeat": args.repeat,
        "documents": {
            file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in args.document
        },
    }
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    if args.baseline and (not isinstance(baseline, dict) or baseline.get("fixture") != config):
        raise ValueError("baseline requires the same cases, document snapshots and repeat count")
    if baseline is not None:
        try:
            expected = {(c["id"], i + 1) for c in cases for i in range(args.repeat)}
            rows = baseline["cases"]
            if (
                not isinstance(rows, list)
                or len(rows) != len(expected)
                or any(
                    type(r["passed"]) is not bool
                    or type(r["attempt"]) is not int
                    or (r["id"], r["attempt"]) not in expected
                    for r in rows
                )
            ):
                raise ValueError("invalid baseline results")
            compare(baseline, baseline)
        except (KeyError, TypeError) as exc:
            raise ValueError("invalid baseline results") from exc
    model = configured(demo=not args.live)
    plugins = [
        Plugin("basic", (arithmetic(),)),
        *document_plugins(KnowledgeBase, documents=args.document, plugin=args.plugin),
    ]
    options = compose(plugins)
    if args.workers:
        safe = [t for t in options["tools"] if t.delegable and not t.approval]
        options = compose([*plugins, workers(model, tools=safe, instructions=options["system"])])

    def factory(observer):
        return Agent(model, observe=observer, **options)

    data = await run_suite(
        factory,
        cases,
        repeat=args.repeat,
        concurrency=args.concurrency,
        timeout=args.timeout,
        rates=Rates(*args.rates) if args.rates else None,
    )
    data["fixture"] = config
    data["configuration"] = {
        "model": getattr(model, "model", "offline"),
        "workers": args.workers,
        "plugin": args.plugin,
        "concurrency": args.concurrency,
        "timeout": args.timeout,
    }
    failed = data["pass_rate"] < args.min_pass
    if baseline is not None:
        data["comparison"] = compare(baseline, data)
        failed = failed or bool(data["comparison"]["regressions"])
    if args.out:
        with args.out.open("x", encoding="utf-8") as target:
            json.dump(data, target, indent=2, allow_nan=False)
    return data, int(failed)


def main():
    p = parser()
    try:
        data, exit_code = asyncio.run(run(p.parse_args()))
    except (OSError, ValueError, LookupError) as exc:
        p.error(str(exc))
    print(json.dumps(data, indent=2, allow_nan=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

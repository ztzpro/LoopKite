import argparse
import json
import math
from importlib.metadata import version
from pathlib import Path

from . import Rates, report


def read_trace(stream):
    for number, line in enumerate(stream, 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid event on line {number}") from exc
        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
            raise TypeError(f"missing event name on line {number}")
        yield event


def main():
    parser = argparse.ArgumentParser(description="Summarize LoopKite JSONL event records")
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + version("loopkite-eval")
    )
    parser.add_argument("trace", type=Path)
    parser.add_argument(
        "--rates",
        type=float,
        nargs=3,
        metavar=("INPUT", "CACHED", "OUTPUT"),
        help="prices per million tokens, all in the same currency",
    )
    args = parser.parse_args()
    if args.rates and not all(math.isfinite(n) and n >= 0 for n in args.rates):
        parser.error("prices must be nonnegative and finite")
    try:
        with args.trace.open(encoding="utf-8-sig") as stream:
            result = report(read_trace(stream), Rates(*args.rates) if args.rates else None)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(f"cannot read trace ({type(exc).__name__})")


if __name__ == "__main__":
    main()

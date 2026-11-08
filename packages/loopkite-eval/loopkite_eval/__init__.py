"""Evaluation on ordinary event dictionaries, independent of the runtime package."""

import math
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import fmean

from .suite import compare as compare
from .suite import run_suite as run_suite


def retrieval(expected, ranked, k=5):
    """Binary relevance. Duplicate results consume slots, never add credit."""
    relevant = set(expected)
    if not relevant or k < 1:
        raise ValueError("nonempty judgments and positive k required")
    positions = []
    seen = set()
    for position, key in enumerate(ranked[:k], 1):
        if key in relevant and key not in seen:
            positions.append(position)
        seen.add(key)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(k, len(relevant))))
    return {
        "recall": len(positions) / len(relevant),
        "rr": 1 / positions[0] if positions else 0.0,
        "ndcg": sum(1 / math.log2(i + 1) for i in positions) / ideal,
    }


def benchmark(search, cases, k=5):
    rows = [retrieval(case["expected"], search(case["query"], k), k) for case in cases]
    if not rows:
        raise ValueError("no cases")
    return {
        "samples": len(rows),
        "k": k,
        "mrr": fmean(r["rr"] for r in rows),
        "recall": fmean(r["recall"] for r in rows),
        "ndcg": fmean(r["ndcg"] for r in rows),
    }


def _percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p) - 1] if values else None


@dataclass(frozen=True)
class Rates:
    """Caller-supplied prices per million input, cached input and output tokens."""

    input: float
    cached: float
    output: float


def report(events, rates: Rates | None = None):
    """Top-level run latency only; token/tool totals include all descendants."""
    runs, calls, models, first = [], [], [], []
    views = []
    children = []
    retries = 0
    compactions = overflows = 0
    for e in events:
        match e["event"]:
            case "run.finished" if not e.get("parent_id"):
                runs.append(e)
            case "run.finished":
                children.append(e)
            case "model.retrying":
                retries += 1
            case "tool.finished":
                calls.append(e)
            case "model.finished":
                models.append(e)
            case "context.prepared":
                views.append(e)
            case "context.compacted":
                compactions += 1
            case "context.overflow":
                overflows += 1
            case "model.first_token":
                first.append(e["seconds"])
    usage = [e["usage"] for e in models if e.get("usage") is not None]
    totals = {
        key: sum(row.get(key, 0) for row in usage)
        for key in ("input_tokens", "cached_tokens", "output_tokens")
    }
    cost = None
    if rates and models and len(usage) == len(models):
        cached = totals["cached_tokens"]
        cost = (
            (totals["input_tokens"] - cached) * rates.input
            + cached * rates.cached
            + totals["output_tokens"] * rates.output
        ) / 1e6
    durations = [e["elapsed"] for e in runs]
    by_tool = defaultdict(list)
    for call in calls:
        by_tool[call.get("name", "<unknown>")].append(call)
    diagnostics = {}
    for name, records in sorted(by_tool.items()):
        times = [record["seconds"] for record in records]
        diagnostics[name] = {
            "count": len(records),
            "status": dict(
                Counter(
                    record.get("status", "ok" if record["ok"] else "error") for record in records
                )
            ),
            "p50_s": _percentile(times, 0.5),
            "p95_s": _percentile(times, 0.95),
        }
    return {
        "runs": len(runs),
        "completed": sum(e["status"] == "ok" for e in runs),
        "latency_s": {f"p{p}": _percentile(durations, p / 100) for p in (50, 95, 99)},
        "ttft_s": fmean(first) if first else None,
        "children": {
            "runs": len(children),
            "completed": sum(e["status"] == "ok" for e in children),
        },
        "model_retries": retries,
        "tools": diagnostics,
        "tool_calls": len(calls),
        "tool_failures": sum(not e["ok"] for e in calls),
        "tool_seconds": sum(e["seconds"] for e in calls),
        "tool_latency_s": {
            f"p{p}": _percentile([e["seconds"] for e in calls], p / 100) for p in (50, 95, 99)
        },
        "model_calls": len(models),
        "missing_usage": len(models) - len(usage),
        "context": {
            "requests": len(views),
            "estimated_peak": max((v["estimated_input"] for v in views), default=None),
            "peak_fraction": max(
                (v["estimated_input"] / v["budget"] for v in views if v["budget"]), default=None
            ),
            "compacted_requests": compactions,
            "overflows": overflows,
            "with_notes": sum(v["notes_used"] > 0 for v in views),
            "with_summary": sum(v["summary_chars"] > 0 for v in views),
            "paged_results": sum(bool(c.get("paged")) for c in calls),
        },
        "usage": totals if usage else None,
        "cost": cost,
    }


async def evaluate(run, cases, judge):
    """Grade outcomes separately from operational success; omit raw inputs and outputs."""
    rows = []
    for case in cases:
        start = time.perf_counter()
        error = None
        try:
            output = await run(case["prompt"])
        except Exception as exc:  # noqa: BLE001 - isolate failed subject, not broken judge
            error = type(exc).__name__
        passed = error is None and bool(judge(case, output))
        rows.append(
            {
                "id": case["id"],
                "passed": passed,
                "error": error,
                "seconds": time.perf_counter() - start,
            }
        )
    return {"cases": rows, "pass_rate": fmean(r["passed"] for r in rows) if rows else None}

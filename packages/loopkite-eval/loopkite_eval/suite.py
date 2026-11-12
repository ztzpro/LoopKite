"""Bounded evaluation for user-authored fixtures. Never retain prompts or answers in reports."""

import asyncio
import math
from collections import Counter
from statistics import fmean
from time import perf_counter


def _check(cases):
    seen = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) - {
            "id",
            "prompt",
            "answer",
            "contains",
            "tools",
            "citations",
        }:
            raise ValueError("invalid case fields")
        key = case.get("id")
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("expected unique non-empty string IDs")
        seen.add(key)
        if not isinstance(case.get("prompt"), str) or not case["prompt"].strip():
            raise ValueError("missing prompt")
        if not set(case).intersection({"answer", "contains", "tools", "citations"}):
            raise ValueError("each case needs at least one check")
        if "answer" in case and not isinstance(case["answer"], str):
            raise ValueError("answer must be text")
        for field in ("tools", "citations", "contains"):
            if field not in case:
                continue
            values = case[field]
            if (
                not isinstance(values, list)
                or (not values and field != "tools")
                or any(not isinstance(v, str) or not v.strip() for v in values)
            ):
                raise ValueError(f"bad {field} expectations")
    if not seen:
        raise ValueError("empty suite")


def _grade(case, answer, calls):
    checks = {}
    if "answer" in case:
        checks["answer"] = answer.strip() == case["answer"].strip()
    if "contains" in case:
        checks["contains"] = all(part in answer for part in case["contains"])
    if "tools" in case:
        checks["tools"] = Counter(case["tools"]) == Counter(calls)
    if "citations" in case:
        checks["citations"] = all(f"[{key}]" in answer for key in case["citations"])
    return checks


async def run_suite(factory, cases, *, repeat=1, concurrency=1, timeout=60, rates=None):
    """factory(observer) returns a fresh subject with async run(text) -> str per trial."""
    from . import report

    cases = tuple(cases)
    _check(cases)
    if not (
        type(repeat) is int
        and repeat > 0
        and type(concurrency) is int
        and 1 <= concurrency <= 64
        and 0 < timeout
        and math.isfinite(timeout)
    ):
        raise ValueError("invalid evaluation limits")
    events = []
    rows = [None] * (len(cases) * repeat)
    work = iter(enumerate((case, i) for i in range(repeat) for case in cases))

    async def worker():
        for index, (case, attempt) in work:
            calls = []

            def observe(event, calls=calls):
                if event["event"] == "tool.finished":
                    calls.append(event["name"])
                events.append(event)

            start = perf_counter()
            error = None
            checks = {
                name: False for name in ("answer", "contains", "citations", "tools") if name in case
            }
            try:
                async with asyncio.timeout(timeout):
                    subject = factory(observe)
                    answer = await subject.run(case["prompt"])
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                # A subject may report its own cancellation; never leave a missing row.
                error = "CancelledError"
            except Exception as exc:  # noqa: BLE001 - preserve independent trial outcomes
                error = type(exc).__name__
            else:
                checks = _grade(case, answer, calls)
            rows[index] = {
                "id": case["id"],
                "attempt": attempt + 1,
                "seconds": perf_counter() - start,
                "passed": error is None and all(checks.values()),
                "checks": checks,
                "error": error,
            }

    started = perf_counter()
    async with asyncio.TaskGroup() as group:
        for _ in range(min(len(rows), concurrency)):
            group.create_task(worker())
    elapsed = perf_counter() - started
    checked = Counter()
    passed = Counter()
    for row in rows:
        checked.update(row["checks"].keys())
        passed.update(name for name, ok in row["checks"].items() if ok)
    performance = report(events, rates)
    successes = sum(row["passed"] for row in rows)
    return {
        "cases": rows,
        "pass_rate": fmean(r["passed"] for r in rows),
        "seconds": elapsed,
        "trials_per_second": len(rows) / elapsed if elapsed else None,
        "checks": {
            name: {"passed": passed[name], "total": total, "rate": passed[name] / total}
            for name, total in checked.items()
        },
        "performance": performance,
        "cost_per_pass": performance["cost"] / successes
        if successes and performance["cost"] is not None
        else None,
    }


def compare(baseline, candidate):
    """Report matched outcome changes. Do not silently compare different or duplicate IDs."""

    def keyed(result):
        rows = result["cases"]
        mapping = {(r["id"], r["attempt"]): r["passed"] for r in rows}
        if (
            not mapping
            or len(mapping) != len(rows)
            or any(type(flag) is not bool for flag in mapping.values())
        ):
            raise ValueError("empty, malformed or duplicate trials")
        return mapping

    old, new = keyed(baseline), keyed(candidate)
    if old.keys() != new.keys():
        raise ValueError("unmatched trials")
    return {
        "pass_rate_delta": fmean(new.values()) - fmean(old.values()),
        "regressions": [key for key in old if old[key] and not new[key]],
        "improvements": [key for key in old if not old[key] and new[key]],
    }

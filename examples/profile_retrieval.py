"""Measure warm lexical lookup on a fixed synthetic corpus; excludes ingestion and first query."""

import json
from statistics import median
from time import perf_counter

from loopkite_rag import KnowledgeBase


def profile():
    kb = KnowledgeBase()
    size = 2000
    for i in range(size):
        kb.add_pages(f"doc-{i}", [f"reference record example group{i % 100} code{i}"])
    started = perf_counter()
    kb.search("code0")
    cold = (perf_counter() - started) * 1000
    warm = []
    for i in range(100):
        key = (37 * i) % size
        started = perf_counter()
        hits = kb.search(f"code{key}")
        warm.append((perf_counter() - started) * 1000)
        assert len(hits) == 1 and hits[0].chunk.source == f"doc-{key}"
    return {
        "documents": size,
        "queries": len(warm),
        "first_ms": cold,
        "median_ms": median(warm),
        "p95_ms": sorted(warm)[94],
    }


if __name__ == "__main__":
    print(json.dumps(profile(), indent=2))

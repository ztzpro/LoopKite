"""Small deterministic ranking fixture, not a learned embedding or production benchmark."""

import json

from loopkite_eval import benchmark
from loopkite_rag import KnowledgeBase, phrase_rerank

DOCUMENTS = {
    "branch": "Fork a conversation to preserve the original dialog.",
    "retention": "A note can expire after a fixed number of seconds.",
    "billing": "The input token budget reserves output space in the model window.",
    "distractor": "Budget token input. Input token count and budget.",
}
CASES = [
    {"query": "分支", "expected": ["branch"]},
    {"query": "有效期", "expected": ["retention"]},
    {"query": "input token budget", "expected": ["billing"]},
]


def fixture_vectors(texts):
    # A transparent bilingual concept dictionary, independent of the candidate IDs.
    concepts = [("fork", "分支"), ("expire", "有效期"), ("budget", "预算")]
    for text in texts:
        yield [int(any(w in text.casefold() for w in group)) for group in concepts] + [0.1]


def compare():
    result = {}
    for mode in ("bm25", "dense", "hybrid", "hybrid+phrase"):
        kb = KnowledgeBase(
            embed=fixture_vectors, rerank=phrase_rerank if mode.endswith("+phrase") else None
        )
        for name, text in DOCUMENTS.items():
            kb.add_pages(name, [text])
        method = mode.split("+")[0]

        def search(query, k, index=kb, method=method):
            hits = index.search(query, k, mode=method)
            return [h.chunk.source for h in hits]

        result[mode] = benchmark(search, CASES, k=2)
    return result


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))

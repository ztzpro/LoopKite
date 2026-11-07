"""Immutable search snapshot. Posting lists avoid scanning every row on each query."""

import math
from collections import defaultdict


class LexicalIndex:
    def __init__(self, rows):
        self.rows = tuple(rows)
        avg = sum(counts.total() for _, counts, _ in self.rows) / max(1, len(self.rows)) or 1
        postings = defaultdict(list)
        for i, (_, counts, _) in enumerate(self.rows):
            norm = 1.2 * (0.25 + 0.75 * counts.total() / avg)
            for term, freq in counts.items():
                postings[term].append((i, freq * 2.2 / (freq + norm)))
        self._postings = dict(postings)

    def rank(self, terms):
        scores = defaultdict(float)
        for term in sorted(set(terms)):
            entries = self._postings.get(term, ())
            df = len(entries)
            idf = math.log1p((len(self.rows) - df + 0.5) / (df + 0.5))
            for i, weight in entries:
                scores[i] += idf * weight
        # Stable source/page order for ties, independent of hash seed or query term order.
        return {self.rows[i][0]: scores[i] for i in sorted(scores)}

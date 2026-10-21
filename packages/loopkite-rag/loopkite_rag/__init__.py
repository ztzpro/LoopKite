"""Small-corpus retrieval. No model or network activity unless explicitly configured."""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .vectors import Embeddings, SemanticRanker, unit

__all__ = ["Chunk", "Embeddings", "Hit", "KnowledgeBase", "SemanticRanker"]


def _tokens(text):
    for token in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text.lower()):
        if token[0] >= "\u3400":
            yield from token
            yield from (token[i : i + 2] for i in range(len(token) - 1))
        else:
            yield token


@dataclass(frozen=True)
class Chunk:
    source: str
    page: int
    offset: int
    text: str

    @property
    def citation(self):
        return f"{self.source}#p{self.page}:{self.offset}"


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


class KnowledgeBase:
    def __init__(self, *, size=800, overlap=100, embed: Callable | None = None, rerank=None):
        if not 0 <= overlap < size:
            raise ValueError("expected 0 <= overlap < size")
        self.size = size
        self.stride = size - overlap
        self.embed = embed
        self.rerank = rerank
        self._sources = {}
        self._dimensions = None

    def add_document(self, path, *, source=None):
        path = Path(path)
        if path.suffix.lower() == ".pdf":
            from pypdf import PdfReader

            with path.open("rb") as stream:
                pages = [page.extract_text() or "" for page in PdfReader(stream).pages]
        elif path.suffix.lower() in {".txt", ".md"}:
            pages = [path.read_text(encoding="utf-8-sig")]
        else:
            raise ValueError("expected a text PDF, Markdown or text file")
        return self.add_pages(source or path.name, pages)

    def add_pages(self, source: str, pages: Sequence[str]):
        chunks = []
        for page, text in enumerate(pages, start=1):
            for i in range(0, len(text), self.stride):
                body = text[i : i + self.size]
                if body.strip():
                    chunks.append(Chunk(source, page, i, body))
                if i + self.size >= len(text):
                    break
        if not source or not chunks:
            raise ValueError("document requires a source and extractable text")
        vectors = [None] * len(chunks)
        if self.embed:
            vectors = [unit(v) for v in self.embed([c.text for c in chunks])]
            if len(vectors) != len(chunks) or any(len(v) != len(vectors[0]) for v in vectors):
                raise ValueError("embedding count or dimension mismatch")
            if self._dimensions and len(vectors[0]) != self._dimensions:
                raise ValueError("incompatible embedding dimensions")
            self._dimensions = len(vectors[0])
        # Replace one source only after the whole batch has been validated.
        self._sources[source] = [
            (c, Counter(_tokens(c.text)), vec) for c, vec in zip(chunks, vectors, strict=True)
        ]
        return len(chunks)

    @staticmethod
    def _bm25(rows, query):
        frequencies = Counter(t for _, counts, _ in rows for t in counts)
        avg = sum(counts.total() for _, counts, _ in rows) / len(rows) or 1
        terms = set(_tokens(query))
        scores = {}
        for c, counts, _ in rows:
            norm = 1.2 * (0.25 + 0.75 * counts.total() / avg)
            for t in terms.intersection(counts):
                idf = math.log1p((len(rows) - frequencies[t] + 0.5) / (frequencies[t] + 0.5))
                scores[c] = scores.get(c, 0.0) + idf * counts[t] * 2.2 / (counts[t] + norm)
        return scores

    def search(self, query: str, k=5, *, mode="auto", rewrite=None) -> list[Hit]:
        if mode == "auto":
            mode = "hybrid" if self.embed else "bm25"
        if k < 1 or mode not in {"bm25", "dense", "hybrid"}:
            raise ValueError("invalid k or search mode")
        if mode != "bm25" and not self.embed:
            raise ValueError("dense search requires an embedding provider")
        rows = [row for items in self._sources.values() for row in items]
        query = rewrite(query) if rewrite else query
        if not query.strip() or not rows:
            return []
        rankings = []
        if mode != "dense":
            rankings.append(self._bm25(rows, query))
        if mode != "bm25":
            [raw] = self.embed([query])
            vector = unit(raw)
            rankings.append(
                {c: math.fsum(x * y for x, y in zip(v, vector, strict=True)) for c, _, v in rows}
            )
        if mode == "hybrid":
            scores = defaultdict(float)
            for ranking in rankings:
                for rank, chunk in enumerate(
                    sorted(ranking, key=ranking.get, reverse=True)[: max(20, k * 4)], 1
                ):
                    scores[chunk] += 1 / (60 + rank)
        else:
            scores = rankings[0]
        candidates = sorted(scores, key=scores.get, reverse=True)[: max(k * 4, 20)]
        if candidates and self.rerank:
            weights = self.rerank(query, [c.text for c in candidates])
            scores = dict(zip(candidates, weights, strict=True))
            candidates.sort(key=scores.get, reverse=True)
        return [Hit(c, scores[c]) for c in candidates[:k]]

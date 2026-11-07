"""Small-corpus retrieval. No model or network activity unless explicitly configured."""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

from .documents import Chunk
from .documents import chunks as split_chunks
from .lexical import LexicalIndex
from .storage import IndexConflict, Snapshot
from .vectors import Embeddings, SemanticRanker, unit

__all__ = [
    "Chunk",
    "Embeddings",
    "Hit",
    "IndexConflict",
    "KnowledgeBase",
    "SemanticRanker",
    "phrase_rerank",
]


def phrase_rerank(query, documents):
    """Offline reranker: prioritize an exact phrase, then token coverage and proximity."""
    phrase = " ".join(query.casefold().split())
    words = set(_tokens(query))
    for document in documents:
        normalized = " ".join(document.casefold().split())
        matched = words.intersection(_tokens(document))
        starts = [normalized.find(t) for t in matched]
        density = len(matched) / (1 + max(starts) - min(starts)) if starts else 0
        yield (
            2 * int(phrase in normalized) + len(matched) / max(1, len(words)) + min(density, 1) / 10
        )


def _tokens(text):
    for token in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text.lower()):
        if token[0] >= "\u3400":
            yield from token
            yield from (token[i : i + 2] for i in range(len(token) - 1))
        else:
            yield token


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


class KnowledgeBase:
    def __init__(
        self,
        *,
        size=800,
        overlap=100,
        embed: Callable | None = None,
        rerank=None,
        path=None,
        namespace="general",
        embedding_id=None,
    ):
        if not 0 <= overlap < size:
            raise ValueError("expected 0 <= overlap < size")
        self.size = size
        self.stride = size - overlap
        self.embed = embed
        self.rerank = rerank
        self._sources = {}
        self._lock = RLock()
        self._snapshot = None
        self._dimensions = None
        self._storage = None
        if path is not None:
            if bool(embed) != bool(embedding_id):
                raise ValueError(
                    "a persistent vector index requires both embed and a stable embedding_id"
                )
            self._storage = Snapshot(
                path,
                namespace,
                {"layout": 1, "size": size, "overlap": overlap, "embedding": embedding_id},
            )
            for c, vector in self._storage.restore():
                if bool(vector) != bool(embed) or (
                    vector and self._dimensions not in (None, len(vector))
                ):
                    raise ValueError("inconsistent vectors in index")
                if vector:
                    self._dimensions = len(vector)
                self._sources.setdefault(c.source, []).append(self._row(c, vector))

    @staticmethod
    def _row(c, vector):
        return (c, Counter(_tokens(c.heading + " " + c.text)), vector)

    def remove_source(self, source: str) -> bool:
        with self._lock:
            return self._remove(source)

    def _remove(self, source):
        if source not in self._sources:
            return False
        if self._storage:
            self._storage.replace(source, ())
        del self._sources[source]
        self._snapshot = None
        if not self._sources:
            self._dimensions = None
        return True

    def ingest(self, documents):
        paths = [Path(p) for p in documents]
        if len({p.name.casefold() for p in paths}) != len(paths):
            raise ValueError("document names must be unique")
        return {p.name: self.add_document(p) for p in paths}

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
        return self.add_pages(source or path.name, pages, markdown=path.suffix.lower() == ".md")

    def resolve(self, citation: str) -> Chunk:
        """Resolve only known source coordinates. A citation never opens a filesystem path."""
        source, _, _ = citation.rpartition("#p")
        for chunk, _, _ in self._sources.get(source, ()):
            if chunk.citation == citation:
                return chunk
        raise KeyError("unknown citation")

    @property
    def sources(self):
        with self._lock:
            return {name: len(rows) for name, rows in self._sources.items()}

    def add_pages(self, source: str, pages: Sequence[str], *, markdown=False):
        chunks = list(split_chunks(source, pages, self.size, self.size - self.stride, markdown))
        if not source or not chunks:
            raise ValueError("document requires a source and extractable text")
        with self._lock:
            return self._replace(source, chunks)

    def _replace(self, source, chunks):
        previous = self._sources.get(source, ())
        if chunks == [chunk for chunk, _, _ in previous]:
            return len(chunks)
        cached = {c.text: v for c, _, v in previous}
        if self.embed:
            missing = list(dict.fromkeys(c.text for c in chunks if c.text not in cached))
            if missing:
                fresh = [unit(v) for v in self.embed(missing)]
                cached.update(zip(missing, fresh, strict=True))
            dimensions = {len(cached[c.text]) for c in chunks}
            if len(dimensions) != 1 or (self._dimensions and self._dimensions not in dimensions):
                raise ValueError("incompatible embedding dimensions")
        rows = [self._row(c, cached.get(c.text)) for c in chunks]
        if self._storage:
            self._storage.replace(source, rows)
        if self.embed:
            self._dimensions = len(rows[0][2])
        self._sources[source] = rows
        self._snapshot = None
        return len(rows)

    def _index(self, sources):
        with self._lock:
            selected = None if sources is None else frozenset(sources)
            if self._snapshot is not None and self._snapshot[0] == selected:
                return self._snapshot[1]
            names = self._sources if selected is None else selected
            rows = (row for name in sorted(names) for row in self._sources.get(name, ()))
            index = LexicalIndex(rows)
            self._snapshot = (selected, index)
            return index

    def search(
        self, query: str, k=5, *, mode="auto", rewrite=None, sources=None, per_source=None
    ) -> list[Hit]:
        if mode == "auto":
            mode = "hybrid" if self.embed else "bm25"
        if k < 1 or mode not in {"bm25", "dense", "hybrid"}:
            raise ValueError("invalid k or search mode")
        if mode != "bm25" and not self.embed:
            raise ValueError("dense search requires an embedding provider")
        if per_source is not None and per_source < 1:
            raise ValueError("per_source must be positive")
        index = self._index(sources)
        rows = index.rows
        query = rewrite(query) if rewrite else query
        if not query.strip() or not rows:
            return []
        rankings = []
        if mode != "dense":
            rankings.append(index.rank(_tokens(query)))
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
                    sorted(ranking, key=ranking.get, reverse=True)[
                        : None if per_source else max(20, k * 4)
                    ],
                    1,
                ):
                    scores[chunk] += 1 / (60 + rank)
        else:
            scores = rankings[0]
        candidates = sorted(scores, key=scores.get, reverse=True)
        if per_source:
            # Bound the number from any one source before truncating the reranker pool.
            seen = Counter()
            pool = []
            for item in candidates:
                if seen[item.source] < per_source:
                    pool.append(item)
                    seen[item.source] += 1
            candidates = pool
        candidates = candidates[: max(k * 4, 20)]
        if candidates and self.rerank:
            weights = self.rerank(query, [c.text for c in candidates])
            scores = dict(zip(candidates, weights, strict=True))
            if not all(math.isfinite(value) for value in scores.values()):
                raise ValueError("nonfinite reranker score")
            candidates.sort(key=scores.get, reverse=True)
        return [Hit(c, scores[c]) for c in candidates[:k]]

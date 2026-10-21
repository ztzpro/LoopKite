import asyncio
import math
from urllib.parse import urlsplit

import httpx


def unit(vector):
    norm = math.hypot(*vector)
    if not norm or not math.isfinite(norm):
        raise ValueError("expected a finite, nonzero embedding")
    return tuple(x / norm for x in vector)


class Embeddings:
    """Explicit opt-in: transmits complete chunks and queries to a compatible endpoint."""

    def __init__(self, model, base_url, api_key=""):
        url = urlsplit(base_url)
        if url.scheme != "https" and not (
            url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("expected HTTPS or a local embedding service")
        self.url = base_url.rstrip("/") + "/embeddings"
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.model = model

    def __call__(self, texts):
        with httpx.Client(timeout=60) as client:
            for i in range(0, len(texts), 32):
                batch = texts[i : i + 32]
                response = client.post(
                    self.url, headers=self.headers, json={"model": self.model, "input": batch}
                )
                response.raise_for_status()
                data = sorted(response.json()["data"], key=lambda row: row["index"])
                if [row["index"] for row in data] != list(range(len(batch))):
                    raise ValueError("missing or duplicate embedding index")
                yield from (row["embedding"] for row in data)


class SemanticRanker:
    """Optional small-set adapter. Supply an embedding function and a calibrated threshold."""

    def __init__(self, embed, *, min_similarity: float):
        if not -1 <= min_similarity <= 1:
            raise ValueError("min_similarity must be in [-1, 1]")
        self.embed = embed
        self.min_similarity = min_similarity

    async def __call__(self, query, candidates):
        return await asyncio.to_thread(self._rank, query, candidates)

    def _rank(self, query, candidates):
        query_vector, *vectors = [unit(v) for v in self.embed([query, *candidates])]
        if len(vectors) != len(candidates):
            raise ValueError("embedding count mismatch")
        scores = [math.fsum(x * y for x, y in zip(query_vector, v, strict=True)) for v in vectors]
        return [
            i
            for i in sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
            if scores[i] >= self.min_similarity
        ]

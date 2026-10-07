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

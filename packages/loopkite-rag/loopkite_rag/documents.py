"""Source-coordinate preserving Markdown sections and page-local text chunks."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Chunk:
    source: str
    page: int
    offset: int
    text: str
    heading: str = ""

    @property
    def citation(self):
        return f"{self.source}#p{self.page}:{self.offset}"

    def evidence(self):
        return {"citation": self.citation, "text": self.text, "heading": self.heading}


def _sections(text):
    start = position = 0
    path = []
    fence = None
    for line in text.splitlines(keepends=True):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token.startswith(fence) and not line[marker.end() :].strip():
                fence = None
        heading = re.match(r"^ {0,3}(#{1,6})[ \t]+(.+)", line) if not fence else None
        if heading:
            if position > start:
                yield start, position, " / ".join(title for _, title in path)
            level = len(heading[1])
            path = [(n, t) for n, t in path if n < level]
            path.append((level, heading[2].strip()))
            start = position
        position += len(line)
    yield start, len(text), " / ".join(title for _, title in path)


def chunks(source, pages, size, overlap, markdown):
    for page, text in enumerate(pages, 1):
        sections = _sections(text) if markdown else [(0, len(text), "")]
        for start, stop, heading in sections:
            while start < stop:
                end = min(start + size, stop)
                if end < stop:
                    # Prefer a late paragraph boundary but always advance past the overlap.
                    lower = start + max(size // 2, overlap + 1)
                    split = text.rfind("\n", lower, end)
                    if split >= lower:
                        end = split + 1
                body = text[start:end]
                if body.strip():
                    yield Chunk(source, page, start, body, heading)
                if end == stop:
                    break
                start = end - overlap

"""Explicit host-owned notes. Model text and tool output are never promoted automatically."""

import math
import re
import time
import unicodedata
from contextlib import closing
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Note:
    label: str
    body: str
    branch: str | None
    pinned: bool
    updated: float
    expires: float | None

    def render(self):
        return f"{self.label}: {self.body}"


def _normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


def _terms(text):
    result = set()
    for word in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text):
        if word[0] >= "\u3400" and len(word) > 1:
            result.update(word[i : i + 2] for i in range(len(word) - 1))
        else:
            result.add(word)
    return result


def lexical(query: str, notes: list[Note]) -> list[Note]:
    normalized = _normalize(query)
    tokens = _terms(normalized)
    scored = []
    for note in notes:
        label = _normalize(note.label)
        body = _normalize(note.body)
        score = 3 * len(tokens & _terms(label)) + len(tokens & _terms(body))
        if normalized and label == normalized:
            score += 100
        elif normalized and normalized in label:
            score += 5
        elif normalized and normalized in body:
            score += 2
        if note.pinned or score:
            scored.append((note, score))
    scored.sort(key=lambda pair: (not pair[0].pinned, -pair[1], -pair[0].updated, pair[0].label))
    return [note for note, _ in scored]


class Memory:
    """Shared notes stay within one Store scope; branch notes are private to that branch."""

    def __init__(self, connect, scope: str):
        self.connect = connect
        self.scope = scope
        # v0.2 shared notes remain the source of truth. New tables are additive; opening
        # a database neither copies nor removes any existing user data.
        with closing(connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS notes (
                    scope TEXT, label TEXT, body TEXT, PRIMARY KEY(scope, label));
                CREATE TABLE IF NOT EXISTS note_options (
                    scope TEXT NOT NULL, label TEXT NOT NULL, pinned INTEGER NOT NULL,
                    updated REAL NOT NULL, expires REAL, PRIMARY KEY(scope, label));
                CREATE TABLE IF NOT EXISTS branch_notes (
                    scope TEXT NOT NULL, branch TEXT NOT NULL, label TEXT NOT NULL, body TEXT NOT NULL,
                    pinned INTEGER NOT NULL, updated REAL NOT NULL, expires REAL,
                    PRIMARY KEY(scope, branch, label));
            """)

    @staticmethod
    def _branch(branch):
        if branch is not None and not branch.strip():
            raise ValueError("branch must not be blank")
        return branch or ""

    def remember(self, label, body, *, branch=None, pinned=False, ttl=None):
        label = label.strip()
        if not label or not body.strip():
            raise ValueError("label and body are required")
        if ttl is not None and (not math.isfinite(ttl) or ttl <= 0):
            raise ValueError("ttl must be finite and positive")
        now = time.time()
        expires = now + ttl if ttl is not None else None
        key = self._branch(branch)
        with closing(self.connect()) as db, db:
            if key:
                db.execute(
                    "INSERT OR REPLACE INTO branch_notes VALUES(?,?,?,?,?,?,?)",
                    (self.scope, key, label, body, int(pinned), now, expires),
                )
            else:
                db.execute("INSERT OR REPLACE INTO notes VALUES(?,?,?)", (self.scope, label, body))
                db.execute(
                    "INSERT OR REPLACE INTO note_options VALUES(?,?,?,?,?)",
                    (self.scope, label, int(pinned), now, expires),
                )

    def forget(self, label, *, branch=None) -> bool:
        key = self._branch(branch)
        with closing(self.connect()) as db, db:
            if key:
                deleted = db.execute(
                    "DELETE FROM branch_notes WHERE scope=? AND branch=? AND label=?",
                    (self.scope, key, label.strip()),
                )
            else:
                args = (self.scope, label.strip())
                db.execute("DELETE FROM note_options WHERE scope=? AND label=?", args)
                deleted = db.execute("DELETE FROM notes WHERE scope=? AND label=?", args)
            return deleted.rowcount == 1

    def list_notes(self, *, branch=None) -> list[Note]:
        """Apply trust scope and expiration before exposing candidates to a ranker."""
        key = self._branch(branch)
        visible = {}
        now = time.time()
        with closing(self.connect()) as db:
            rows = db.execute(
                """
                SELECT label, body, '' AS owner, COALESCE(pinned,0), COALESCE(updated,0), expires
                FROM notes LEFT JOIN note_options USING(scope,label)
                WHERE scope=? AND (expires IS NULL OR expires>?)
                UNION ALL
                SELECT label, body, branch, pinned, updated, expires FROM branch_notes
                WHERE scope=? AND branch=? AND (expires IS NULL OR expires>?)
                ORDER BY owner,label
            """,
                (self.scope, now, self.scope, key, now),
            )
            for label, body, owner, pinned, updated, expires in rows:
                # A live branch-local note shadows the shared value of the same label.
                visible[label] = Note(label, body, owner or None, bool(pinned), updated, expires)
        return sorted(visible.values(), key=lambda n: (not n.pinned, -n.updated, n.label))

    def recall(self, query, limit=3, *, branch=None) -> list[str]:
        if limit < 0:
            raise ValueError("negative recall limit")
        matches = lexical(query, self.list_notes(branch=branch))
        return [note.render() for note in matches[:limit]]

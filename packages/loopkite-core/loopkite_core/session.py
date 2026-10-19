"""Append complete exchanges, never half a tool call. Branches share immutable ancestors."""

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from loopkite_ai import Call, Message

from .compaction import Summary
from .registry import terms


def _decode(raw):
    return [
        Message(m["role"], m["text"], tuple(Call(**c) for c in m["calls"]), m["call_id"])
        for m in json.loads(raw)
    ]


class SessionConflict(RuntimeError):
    def __init__(self):
        super().__init__("session moved; reload before continuing")


class Store:
    """Local plaintext store. Use distinct namespaces for unrelated trust domains."""

    def __init__(self, path, scope="default"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.scope = scope
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS turns (
                    id TEXT PRIMARY KEY, scope TEXT NOT NULL, parent TEXT, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS heads (
                    scope TEXT, branch TEXT, head TEXT, PRIMARY KEY(scope, branch));
                CREATE TABLE IF NOT EXISTS summaries (
                    scope TEXT, branch TEXT, covered INTEGER NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY(scope, branch));
                CREATE TABLE IF NOT EXISTS notes (
                    scope TEXT, label TEXT, body TEXT, PRIMARY KEY(scope, label));
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def require_head(self, branch, expected):
        """Fail fast before external work; append still performs the atomic final check."""
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT head FROM heads WHERE scope=? AND branch=?", (self.scope, branch)
            ).fetchone()
        if (row[0] if row else None) != expected:
            raise SessionConflict()

    def checkout(self, branch):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT head FROM heads WHERE scope=? AND branch=?", (self.scope, branch)
            ).fetchone()
            head = row[0] if row else None
            path = db.execute(
                """
                WITH RECURSIVE chain(id,parent,payload,depth) AS (
                    SELECT id,parent,payload,0 FROM turns WHERE id=? AND scope=?
                    UNION ALL
                    SELECT t.id,t.parent,t.payload,c.depth+1 FROM turns t
                    JOIN chain c ON t.id=c.parent WHERE t.scope=?)
                SELECT payload FROM chain ORDER BY depth DESC
            """,
                (head, self.scope, self.scope),
            )
            return head, [_decode(data) for (data,) in path]

    def summary(self, branch):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT covered,body FROM summaries WHERE scope=? AND branch=?",
                (self.scope, branch),
            ).fetchone()
        return Summary(*row) if row else Summary()

    def save_summary(self, branch, head, previous: Summary, summary: Summary):
        # Branches can only append. Compare both head and covered prefix to avoid lost updates.
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = db.execute(
                """
                SELECT heads.head, COALESCE(summaries.covered, 0) FROM heads
                LEFT JOIN summaries USING(scope,branch) WHERE scope=? AND branch=?
            """,
                (self.scope, branch),
            ).fetchone()
            if state != (head, previous.covered):
                raise SessionConflict()
            db.execute(
                "INSERT OR REPLACE INTO summaries VALUES(?,?,?,?)",
                (self.scope, branch, summary.covered, summary.text),
            )

    def append(self, branch, parent, turn):
        key = uuid4().hex
        payload = json.dumps([asdict(m) for m in turn], ensure_ascii=False)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO heads VALUES(?,?,NULL)", (self.scope, branch))
            cursor = db.execute(
                "UPDATE heads SET head=? WHERE scope=? AND branch=? AND head IS ?",
                (key, self.scope, branch, parent),
            )
            if not cursor.rowcount:
                raise SessionConflict()
            db.execute("INSERT INTO turns VALUES(?,?,?,?)", (key, self.scope, parent, payload))
        return key

    def fork(self, source, target):
        with closing(self.connect()) as db, db:
            cursor = db.execute(
                "INSERT INTO heads SELECT scope,?,head FROM heads WHERE scope=? AND branch=?",
                (target, self.scope, source),
            )
            if not cursor.rowcount:
                raise KeyError(source)
            db.execute(
                """INSERT INTO summaries SELECT scope,?,covered,body FROM summaries
                          WHERE scope=? AND branch=?""",
                (target, self.scope, source),
            )

    def remember(self, label, body):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO notes VALUES(?,?,?)", (self.scope, label, body))

    def recall(self, query, limit=3):
        tokens = terms(query)
        with closing(self.connect()) as db:
            notes = db.execute("SELECT label,body FROM notes WHERE scope=?", (self.scope,))
            matches = [
                (len(tokens & terms(label + " " + body)), label, body) for label, body in notes
            ]
        return [
            f"{label}: {body}"
            for score, label, body in sorted(matches, reverse=True)[:limit]
            if score
        ]


def window(turns, budget):
    """History-only character budget. Never separate a tool response from its caller."""
    remaining = budget
    drop = len(turns)
    for turn in reversed(turns):
        size = sum(
            len(m.text) + sum(len(c.name) + len(json.dumps(c.arguments)) for c in m.calls)
            for m in turn
        )
        if size > remaining:
            break
        remaining -= size
        drop -= 1
    messages = []
    if drop and remaining >= 128:
        excerpts = [
            t[0].text[:80] + " → " + t[-1].text[:120] for t in turns[max(0, drop - 4) : drop]
        ]
        messages.append(
            Message("assistant", "[prior excerpts]\n" + "\n".join(excerpts)[-(remaining - 20) :])
        )
    return messages + [m for t in turns[drop:] for m in t], drop

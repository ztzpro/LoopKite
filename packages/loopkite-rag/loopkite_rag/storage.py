"""SQLite snapshots for small local indexes. One writer revision per namespace."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .documents import Chunk


class IndexConflict(RuntimeError):
    """Another writer published a newer snapshot; reopen the index before retrying."""


class Snapshot:
    def __init__(self, path, namespace, config):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.namespace = namespace
        if not namespace.strip():
            raise ValueError("index namespace required")
        raw = json.dumps(config, sort_keys=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS lk_catalog (
                    namespace TEXT PRIMARY KEY, config TEXT NOT NULL, revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS lk_chunks (
                    namespace TEXT NOT NULL, source TEXT NOT NULL, page INTEGER NOT NULL,
                    start INTEGER NOT NULL, body TEXT NOT NULL, heading TEXT NOT NULL, vector TEXT,
                    PRIMARY KEY(namespace,source,page,start));
            """)
            db.execute("INSERT OR IGNORE INTO lk_catalog VALUES(?,?,0)", (namespace, raw))
            stored, self.revision = db.execute(
                "SELECT config, revision FROM lk_catalog WHERE namespace=?", (namespace,)
            ).fetchone()
            if stored != raw:
                raise ValueError("incompatible index settings; use a new namespace or index file")
            self.rows = db.execute(
                """SELECT source,page,start,body,heading,vector FROM lk_chunks
                WHERE namespace=? ORDER BY source,page,start""",
                (namespace,),
            ).fetchall()

    def restore(self):
        rows, self.rows = self.rows, []
        for source, page, offset, body, heading, vector in rows:
            yield (
                Chunk(source, page, offset, body, heading),
                tuple(json.loads(vector)) if vector else None,
            )

    def replace(self, source, rows):
        with closing(sqlite3.connect(self.path)) as db, db:
            changed = db.execute(
                """UPDATE lk_catalog SET revision=revision+1
                WHERE namespace=? AND revision=?""",
                (self.namespace, self.revision),
            )
            if not changed.rowcount:
                raise IndexConflict("index changed; reopen before updating")
            db.execute(
                "DELETE FROM lk_chunks WHERE namespace=? AND source=?", (self.namespace, source)
            )
            db.executemany(
                "INSERT INTO lk_chunks VALUES(?,?,?,?,?,?,?)",
                (
                    (
                        self.namespace,
                        source,
                        c.page,
                        c.offset,
                        c.text,
                        c.heading,
                        json.dumps(v, allow_nan=False) if v else None,
                    )
                    for c, _, v in rows
                ),
            )
        self.revision += 1

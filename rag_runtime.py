"""Bounded local caches. Never persist prompts, credentials, or book text."""
from collections import OrderedDict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time

import numpy as np


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def cache_info(database_path, clear=False):
    path = Path(str(database_path) + ".rag.sqlite3")
    if not path.is_file():
        return dict(entries=0, bytes=0)
    with closing(sqlite3.connect(path, timeout=.3)) as conn:
        if clear:
            with conn:
                conn.execute("DELETE FROM entries")
        n, size = conn.execute("SELECT count(*),coalesce(sum(length(v)),0) FROM entries").fetchone()
        return dict(entries=n, bytes=size, disk=path.stat().st_size)


class RequestCache:
    """Optional sidecar: failure or contention must never block generation."""
    def __init__(self, database, config, client):
        self.path = None
        self.space = None
        path = getattr(database, "path", None)
        settings = config.get("retrieval", {})
        if not isinstance(path, Path) or str(path) == ":memory:" or not settings.get("request_cache", False):
            return
        dash = config.get("dashscope", {})
        self.space = digest("rag-v1", dash.get("base_url"), dash.get("model"), dash.get("dimension"),
                            getattr(client, "model", None), getattr(client, "dimension", None))
        target = path.with_name(path.name + ".rag.sqlite3")
        try:
            with closing(sqlite3.connect(target, timeout=.05)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS entries(k TEXT PRIMARY KEY,v BLOB,checksum TEXT,created INTEGER)")
                db.execute("CREATE INDEX IF NOT EXISTS age ON entries(created)")
                db.execute("DELETE FROM entries WHERE created<?", (int(time.time())-30*86400,))
            self.path = target
        except sqlite3.Error:
            pass

    def get(self, key, size):
        if not self.path:
            return None
        try:
            with closing(sqlite3.connect(self.path, timeout=.05)) as db:
                row = db.execute("SELECT v,checksum FROM entries WHERE k=? AND created>?",
                                 (key, int(time.time())-30*86400)).fetchone()
            if row and isinstance(row[0], bytes) and len(row[0]) == size*8 and hashlib.sha256(row[0]).hexdigest() == row[1]:
                values = np.frombuffer(row[0], dtype="<f8")
                if np.isfinite(values).all():
                    return values.tolist()
        except sqlite3.Error:
            pass
        return None

    def put(self, key, values):
        if not self.path:
            return
        try:
            arr = np.asarray(values, dtype="<f8")
            if arr.ndim != 1 or not arr.size or not np.isfinite(arr).all():
                return
            blob = arr.tobytes()
            with closing(sqlite3.connect(self.path, timeout=.05)) as db, db:
                pages = db.execute("PRAGMA page_count").fetchone()[0]
                if pages * db.execute("PRAGMA page_size").fetchone()[0] >= 192*1024**2 and db.execute("PRAGMA freelist_count").fetchone()[0] < 10:
                    db.execute("DELETE FROM entries WHERE rowid IN (SELECT rowid FROM entries ORDER BY created LIMIT 512)")
                db.execute("INSERT OR REPLACE INTO entries VALUES(?,?,?,?)",
                           (key, blob, hashlib.sha256(blob).hexdigest(), int(time.time())))
        except (sqlite3.Error, ValueError, TypeError):
            pass


class DenseBooks:
    """Exact cosine search within the task's compatible books, bounded LRU."""
    def __init__(self):
        self.books = OrderedDict()

    def top(self, conn, book, vector, limit):
        query = np.asarray(vector, dtype=np.float32)
        norm = np.linalg.norm(query)
        if not norm or not np.isfinite(norm):
            return []
        key = book, query.size
        if key not in self.books:
            rows = conn.execute("""SELECT c.id,c.embedding FROM chunks_v2 c
                JOIN textbook_files f ON f.id=c.file_id JOIN libraries l ON l.id=c.library_id
                WHERE c.library_id=? AND l.active=1 AND f.status IN ('ready','warning')
                AND c.embedding_dim=? AND length(c.embedding)=? ORDER BY c.id""",
                (book, query.size, query.size*4)).fetchall()
            if not rows:
                return []
            matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(-1,query.size).copy()
            matrix /= np.maximum(np.linalg.norm(matrix,axis=1,keepdims=True), 1e-12)
            while self.books and sum(v[1].nbytes for v in self.books.values()) + matrix.nbytes > 96*1024**2:
                self.books.popitem(last=False)
            self.books[key] = ([r[0] for r in rows], matrix)
        self.books.move_to_end(key)
        ids, matrix = self.books[key]
        scores = matrix @ (query/norm)
        return [ids[i] for i in np.argsort(-scores, kind="stable")[:limit] if np.isfinite(scores[i])]


def alternative_index(scores, threshold):
    """Only consider a close runner-up; never lower the acceptance threshold."""
    if not scores or scores[0]["embedding"] >= threshold:
        return None
    for i, row in enumerate(scores[1:3], 1):
        if (row["embedding"] >= threshold and row["rerank"] >= max(.75, scores[0]["rerank"]-.05)):
            return i
    return None

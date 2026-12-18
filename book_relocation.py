"""Recover renamed single-PDF textbooks without rebuilding or editing old answers."""
import hashlib
import logging
import sqlite3
from pathlib import Path


def locate(conn, library_ids=None):
    folders = set()
    missing = []
    for book, fid, old, size, sha in conn.execute("""
            SELECT l.id,f.id,l.root_path,f.file_size,f.sha256
            FROM libraries l JOIN textbook_files f ON l.id=f.library_id AND l.root_path=f.absolute_path
            WHERE l.active=1 AND f.status IN ('ready','warning')"""):
        path = Path(old)
        if not path.is_absolute() or path.suffix.lower() != ".pdf":
            continue
        if path.parent.is_dir():
            folders.add(path.parent)
        if (library_ids is None or book in library_ids) and not path.exists() and len(sha)==64:
            missing.append((book, fid, old, size, sha))
    if not missing:
        return []
    sizes = {r[3] for r in missing}
    candidates = {}
    for folder in folders:
        try:
            for path in folder.iterdir():
                if path.suffix.lower() != ".pdf" or path.is_symlink() or not path.is_file():
                    continue
                stat = path.stat()
                if stat.st_size in sizes:
                    candidates.setdefault(stat.st_size, []).append((path,stat.st_mtime_ns))
        except OSError:
            continue
    moved = []
    for book, fid, old, size, sha in missing:
        matches = []
        for path, mtime in candidates.get(size, []):
            try:
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream,"sha256").hexdigest() == sha:
                        matches.append((path,mtime))
            except OSError:
                continue
        if len(matches)!=1:
            continue
        path,mtime = matches[0]
        try:
            with conn:
                if Path(old).exists() or path.stat().st_mtime_ns != mtime or path.stat().st_size != size:
                    continue
                # A removed, byte-identical registration can still own both UNIQUE keys.
                # Swap only the two locators, never their IDs, content or active status.
                archived = conn.execute("""SELECT l.id,f.id FROM libraries l JOIN textbook_files f
                    ON l.id=f.library_id AND l.root_path=f.absolute_path
                    WHERE l.active=0 AND l.root_path=? AND f.sha256=?""",(str(path),sha)).fetchone()
                if archived:
                    reserved = old + ".relocating-" + str(fid)
                    conn.execute("UPDATE libraries SET root_path=? WHERE id=? AND active=0 AND root_path=?",
                                 (reserved,archived[0],str(path)))
                    conn.execute("UPDATE textbook_files SET absolute_path=? WHERE id=? AND absolute_path=? AND sha256=?",
                                 (reserved,archived[1],str(path),sha))
                if conn.execute("""UPDATE textbook_files SET absolute_path=?,relative_path=?,modified_ns=?
                        WHERE id=? AND library_id=? AND absolute_path=? AND sha256=?
                        AND EXISTS(SELECT 1 FROM libraries WHERE id=? AND active=1 AND root_path=?)""",
                        (str(path),path.name,mtime,fid,book,old,sha,book,old)).rowcount!=1:
                    raise sqlite3.IntegrityError("book changed during relocation")
                conn.execute("UPDATE libraries SET root_path=? WHERE id=?", (str(path),book))
                if archived:
                    conn.execute("UPDATE libraries SET root_path=? WHERE id=? AND root_path=?",(old,archived[0],reserved))
                    conn.execute("UPDATE textbook_files SET absolute_path=?,relative_path=? WHERE id=? AND absolute_path=?",
                                 (old,Path(old).name,archived[1],reserved))
                conn.execute("""CREATE TABLE IF NOT EXISTS relocated_pdf (
                    original TEXT PRIMARY KEY,file_id INTEGER NOT NULL,sha256 TEXT NOT NULL)""")
                conn.execute("INSERT OR REPLACE INTO relocated_pdf VALUES(?,?,?)",(old,fid,sha))
            moved.append(book)
        except (OSError,sqlite3.IntegrityError):
            continue
    return moved


def refresh(path, library_ids=None):
    try:
        with sqlite3.connect(Path(path).resolve().as_uri()+"?mode=rw",uri=True,timeout=2) as conn:
            return locate(conn,library_ids)
    except (sqlite3.Error,OSError):
        logging.getLogger(__name__).warning("教材路径复查暂不可用")
        return []


def resolve_evidence(conn, items):
    if not items or not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='relocated_pdf'").fetchone():
        return
    for item in items:
        row=conn.execute("""SELECT f.absolute_path FROM relocated_pdf r JOIN textbook_files f
            ON f.id=r.file_id AND f.sha256=r.sha256 WHERE r.original=? AND f.library_id=?""",
            (item.get("source_path"),item.get("library_id"))).fetchone()
        if row:
            item.update(source_path=row[0],source_file=Path(row[0]).name)

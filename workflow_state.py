"""Durable metadata for OCR, calibration and evidence vision (no credentials)."""
import json


def ensure_schema(database):
    for statement in (
        """CREATE TABLE IF NOT EXISTS index_builds (file_id INTEGER PRIMARY KEY,
           stage_path TEXT NOT NULL, status TEXT NOT NULL, failed_pages_json TEXT NOT NULL DEFAULT '[]',
           message TEXT NOT NULL DEFAULT '')""",
        """CREATE TABLE IF NOT EXISTS page_ocr_history (library_id INTEGER NOT NULL, file_sha256 TEXT NOT NULL,
           pdf_page INTEGER NOT NULL, report_json TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
           PRIMARY KEY(library_id,file_sha256,pdf_page))""",
        """CREATE TABLE IF NOT EXISTS calibration_pages (library_id INTEGER NOT NULL, file_sha256 TEXT NOT NULL,
           pdf_page INTEGER NOT NULL, report_json TEXT NOT NULL, PRIMARY KEY(library_id,file_sha256,pdf_page))""",
        """CREATE TABLE IF NOT EXISTS vision_pages (cache_key TEXT PRIMARY KEY, report_json TEXT NOT NULL,
           created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    ):
        database.conn.execute(statement)
    columns = {r[1] for r in database.conn.execute('PRAGMA table_info(index_builds)')}
    if 'force_ocr' not in columns:
        database.conn.execute('ALTER TABLE index_builds ADD COLUMN force_ocr INTEGER NOT NULL DEFAULT 0')


def save_page(database, library_id, digest, page):
    ensure_schema(database)
    report = {"pdf_page": page["page_number"], "ok": page["extraction_method"] != "failed",
              "text": page.get("text", ""), "trace": page.get("ocr_trace", {}),
              "error": page.get("error_message", ""), "automatic": True,
              "adopted": page["extraction_method"] != "failed"}
    with database.conn:
        previous = database.conn.execute('SELECT report_json FROM page_ocr_history WHERE library_id=? AND file_sha256=? AND pdf_page=?',
            (library_id,digest,page['page_number'])).fetchone()
        if previous:
            old = json.loads(previous[0])
            report['previousAttempts'] = [*old.get('previousAttempts', []),
                {k:old[k] for k in ('trace','ok','error') if k in old}]
        database.conn.execute("""INSERT INTO page_ocr_history(library_id,file_sha256,pdf_page,report_json) VALUES(?,?,?,?)
            ON CONFLICT(library_id,file_sha256,pdf_page) DO UPDATE SET report_json=excluded.report_json,updated_at=CURRENT_TIMESTAMP""",
            (library_id, digest, page["page_number"], json.dumps(report, ensure_ascii=False)))


def build_status(database, file_id, stage_path, status, failed, message="", force_ocr=None):
    ensure_schema(database)
    with database.conn:
        database.conn.execute("""INSERT INTO index_builds(file_id,stage_path,status,failed_pages_json,message,force_ocr)
            VALUES(?,?,?,?,?,?) ON CONFLICT(file_id) DO UPDATE SET stage_path=excluded.stage_path,
            status=excluded.status,failed_pages_json=excluded.failed_pages_json,message=excluded.message,
            force_ocr=COALESCE(?,index_builds.force_ocr)""",
            (file_id, str(stage_path), status, json.dumps(failed), message, int(bool(force_ocr)), force_ocr))

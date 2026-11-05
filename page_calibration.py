"""Resumable full-book printed-page calibration; never rebuild embeddings."""
from __future__ import annotations
import io
import json
import re
import tempfile
import unicodedata
import uuid
from pathlib import Path

import fitz
from PIL import Image

from ocr_client import make_ocr_client, OCRUnavailable
from textbook_probe import file_identity, margin_numbers, build_calibration, NUMBER
from workflow_state import ensure_schema


def rewrite_bound_citations(raw, changes):
    unique = {}
    for name, old, new in changes:
        if old and new:
            unique.setdefault((name, int(old)), set()).add(int(new))
    def rewrite(value):
        if isinstance(value, str):
            rules = [(re.compile(r"(《"+re.escape(name)+r"》[，,\s]*第\s*)"+str(old)+r"(\s*页)"), next(iter(new)))
                     for (name, old), new in unique.items() if len(new) == 1]
            # One pass avoids cascading old/new page numbers.
            for pattern, number in rules:
                value = pattern.sub(lambda m: m[1]+"\uFFF0"+str(number)+"\uFFF1"+m[2], value)
            return value.replace("\uFFF0", "").replace("\uFFF1", "")
        if isinstance(value,list):
            return [rewrite(v) for v in value]
        if isinstance(value,dict):
            return {k:rewrite(v) for k,v in value.items()}
        return value
    for field in ("explanationBlocks", "explanation", "briefExplanation"):
        if field in raw:
            raw[field] = rewrite(raw[field])
    return raw


def enqueue(database, library_id):
    for row in database.conn.execute("SELECT id,payload_json FROM jobs WHERE job_type='calibrate' AND status IN ('queued','running','paused')"):
        if library_id in json.loads(row["payload_json"]).get("library_ids", []):
            return row["id"]
    job_id = uuid.uuid4().hex
    # Do not commit the caller's import transaction early.
    database.conn.execute("INSERT INTO jobs(id,job_type,title,payload_json) VALUES(?,?,?,?)",
        (job_id, "calibrate", "自动校准教材页码", json.dumps({"library_ids": [library_id]})))
    return job_id


def render_margins(page):
    r = page.rect
    images = []
    for rect in (fitz.Rect(r.x0,r.y0,r.x1,r.y0+r.height*.12), fitz.Rect(r.x0,r.y1-r.height*.12,r.x1,r.y1)):
        scale = min(200/72, 2800/max(r.width, 1))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale,scale), clip=rect, alpha=False)
        images.append(Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB"))
    canvas = Image.new("RGB", (max(i.width for i in images), sum(i.height for i in images)+12), "white")
    top = 0
    for image in images:
        canvas.paste(image, (0,top)); top += image.height+12
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        path = Path(handle.name)
    canvas.save(path)
    return path


def tokens(trace):
    if "relay" in trace:
        return sum(tokens(row) for row in trace["relay"])
    if "requests" in trace:
        return sum(int((row.get("usage") or {}).get("total_tokens") or 0) for row in trace["requests"])
    return int((trace.get("usage") or {}).get("total_tokens") or 0)


def calibrate_one(database, library_id, config, control=None, ocr=None):
    ensure_schema(database)
    library = database.get_library(library_id)
    if not library or not library["active"]:
        raise ValueError("教材不存在或已移除")
    path = Path(library["root_path"])
    identity = file_identity(path)
    digest = identity["sha256"]
    old = json.loads(library.get("calibration_json") or "{}")
    old_map = {str(r[0]): r[1] for r in database.conn.execute("SELECT pdf_page,printed_page FROM library_page_map WHERE library_id=?", (library_id,))}
    indexed = database.get_file_by_path(str(path))
    if indexed and indexed['sha256'] != digest:
        database.mark_file_error(indexed['id'], '源文件已变化，旧索引保留供历史查看；请重建索引')
    same_source = old.get("file_sha256") == digest or (not old.get("file_sha256") and indexed and indexed["sha256"] == digest)
    cached = {r[0]: json.loads(r[1]) for r in database.conn.execute("SELECT pdf_page,report_json FROM calibration_pages WHERE library_id=? AND file_sha256=?", (library_id,digest))}
    own = ocr is None
    ocr = ocr or make_ocr_client(config)
    observations, failures, observed_pages = [], [], set()
    used, hits, cloud_unavailable = 0, 0, False
    try:
        with fitz.open(path) as document:
            if document.needs_pass:
                raise ValueError("PDF 已加密")
            count = len(document)
            if not 0 < count <= 20000:
                raise ValueError("PDF 页数为空或超出范围")
            if same_source and not old_map and library["page_offset"]:
                old_map = {str(p): p-library["page_offset"] for p in range(1,count+1) if p-library["page_offset"] > 0}
            for number in range(1,count+1):
                if control:
                    control.checkpoint()
                    control.progress(number-1, count, f"页码校准 {library['name']} · {number}/{count}")
                report = cached.get(number)
                if report and report.get("ok"):
                    hits += 1
                else:
                    report = {"ok": True, "numbers": [], "method": "pdf_text", "trace": {}}
                    requested = False
                    try:
                        page = document[number-1]
                        report["numbers"] = margin_numbers(page)
                        if len(report["numbers"]) != 1 and (page.get_images() or page.get_drawings()):
                            if cloud_unavailable:
                                raise OCRUnavailable("云端服务不可用，本页保留断点")
                            image = render_margins(page)
                            try:
                                requested = True
                                text = ocr.recognize_image(image, plain_text=True)
                                report["trace"] = dict(ocr.last_trace)
                                report["method"] = "cloud_margins"
                                report["numbers"] = sorted({int(match[1]) for line in text.splitlines()
                                    if (match := NUMBER.fullmatch(unicodedata.normalize("NFKC",line))) and 0 < int(match[1]) <= 20000})
                            finally:
                                image.unlink(missing_ok=True)
                    except Exception as exc:
                        from services import CancelledError
                        if isinstance(exc, (CancelledError, MemoryError)):
                            raise
                        cloud_unavailable = cloud_unavailable or isinstance(exc, OCRUnavailable)
                        report.update(ok=False, numbers=[], error=str(exc)[:500], trace=dict(getattr(ocr,"last_trace",{})) if requested else {})
                    used += tokens(report.get("trace",{}))
                    with database.conn:
                        database.conn.execute("INSERT OR REPLACE INTO calibration_pages VALUES(?,?,?,?)",
                            (library_id,digest,number,json.dumps(report,ensure_ascii=False)))
                if not report["ok"]:
                    failures.append({"pdf_page": number, "error": report.get("error", "页码识别失败")})
                if report['ok'] and report['numbers']:
                    observed_pages.add(str(number))
                observations.extend({"pdf_page":number,"printed_page":n,"method":report["method"]} for n in report["numbers"])
        if file_identity(path) != identity:
            raise ValueError("校准期间 PDF 已变化，保留原映射")
        calibration = build_calibration(observations, count)
        # Full traversal knows which pages are unnumbered; never interpolate
        # across a confirmed blank/unnumbered page or a failed margin read.
        calibration['mapping'] = {p:n for p,n in calibration['mapping'].items() if p in observed_pages}
        if same_source:
            calibration["mapping"] = {**old_map, **calibration["mapping"]}
        calibration.update(algorithm="printed-margins-v2", file_sha256=digest,
                           mapped_pages=len(calibration["mapping"]), unknown_pages=count-len(calibration["mapping"]),
                           status="recognized" if calibration["mapping"] else "unresolved",
                           failed_pages=len(failures), cache_hits=hits, tokens=used,
                           message="已自动校准；无可靠印刷编号的页面使用 PDF 页码")
        with database.conn:
            affected = database.apply_library_calibration(library_id, calibration, commit=False)
        return {"library_id":library_id,"name":library["name"],"pages":count,"mapped_pages":calibration["mapped_pages"],
                "unknown_pages":calibration["unknown_pages"],"failed_pages":failures,"tokens":used,"cache_hits":hits,"affected_questions":affected}
    finally:
        if own:
            ocr.close()


def calibrate_libraries(database, config, library_ids=None, control=None):
    ids = library_ids if library_ids is not None else [r["id"] for r in database.list_libraries()]
    reports = []
    for library_id in ids:
        if control:
            control.checkpoint()
        try:
            reports.append(calibrate_one(database, int(library_id), config, control))
        except Exception as exc:
            from services import CancelledError
            if isinstance(exc, (CancelledError, MemoryError)):
                raise
            reports.append({"library_id":library_id,"error":str(exc)[:600]})
        if control:
            control.event(f"已校准 {len(reports)}/{len(ids)} 本") if hasattr(control,"event") else None
    return {"libraries":reports,"total":len(ids),"failed":sum(bool(r.get("error") or r.get("failed_pages")) for r in reports),
            "tokens":sum(r.get("tokens",0) for r in reports)}

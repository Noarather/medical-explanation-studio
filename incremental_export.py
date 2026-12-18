"""Export changed learning fields against an immutable import-time baseline."""
import json
import re
from datetime import datetime
from pathlib import Path

from importers import normalize_question
from question_format_v2 import make_envelope, normalize_question_v2

FIELDS = ("briefExplanation", "explanationBlocks", "explanation", "optionExplanations",
          "reasoningSteps", "studyPoints", "memoryCards", "memoryCardMeta", "frequencyLevel",
          "knowledgePoints", "knowledgePoint", "tags", "suggestedTags", "mnemonic", "explanationMeta")
CORE = ("id", "bank", "type", "question", "caseInfo", "options", "answer", "subject", "system")


def schema(db):
    db.conn.execute("""CREATE TABLE IF NOT EXISTS question_baselines (
        question_pk INTEGER PRIMARY KEY REFERENCES imported_questions(id) ON DELETE CASCADE,
        raw_json TEXT NOT NULL)""")


def capture(db, set_id, after_pk=0):
    schema(db)
    db.conn.execute("""INSERT OR IGNORE INTO question_baselines(question_pk,raw_json)
        SELECT id,raw_json FROM imported_questions WHERE set_id=? AND id>?""", (set_id, after_pk))


def preflight(db, set_id, incremental=True, *, progress=None, sink=None, review=None):
    from auto_review import run
    auto = review if review is not None else run(db, set_id)
    schema(db)
    issues, updates, unchanged = [], [] if sink is None else sink, 0
    count = db.conn.execute("SELECT count(*) FROM imported_questions WHERE set_id=? AND review_status='approved'", (set_id,)).fetchone()[0]
    rows = db.conn.execute("""SELECT q.*, b.raw_json AS baseline FROM imported_questions q
        LEFT JOIN question_baselines b ON q.id=b.question_pk
        WHERE q.set_id=? AND q.review_status='approved' ORDER BY q.id""", (set_id,))
    for index,source in enumerate(rows,1):
        if progress and (index == 1 or index % 50 == 0 or index == count):
            progress('检查增量变化',index,count)
        row = dict(source)
        raw = json.loads(row["raw_json"])
        raw["explanation"] = row["explanation"]
        raw["explanationMeta"] = {**(raw.get("explanationMeta") or {}),
            "mode": row["generation_mode"], "score": row["match_score"],
            "evidence": json.loads(row["evidence_json"] or "[]"), "reviewedAt": row["reviewed_at"]}
        current, errors = normalize_question(raw)
        if current.get("bank") not in {"school", "kaoyan"}:
            errors.append("缺少有效题库")
        if errors:
            issues.append({"id": raw.get("id"), "reasons": errors})
            continue
        current = normalize_question_v2(current)
        if not incremental:
            updates.append(current)
            continue
        base_row = row["baseline"]
        if not base_row:
            issues.append({"id": current["id"], "reasons": ["没有导入时快照，请重新从网页导出并导入后生成；也可使用完整导出"]})
            continue
        baseline = normalize_question_v2(json.loads(base_row))
        changed_core = [key for key in CORE if current.get(key) != baseline.get(key)]
        if changed_core:
            issues.append({"id": current["id"], "reasons": ["核心字段发生变化：" + "、".join(changed_core)]})
            continue
        changed = [key for key in FIELDS if current.get(key) != baseline.get(key)]
        if not changed:
            unchanged += 1
            continue
        current["extensions"] = {**(current.get("extensions") or {}), "medqPatch": {
            "version": 1, "fields": changed, "baseValues": {key: baseline.get(key) for key in changed}}}
        updates.append(current)
    pending = db.conn.execute("SELECT COUNT(*) FROM imported_questions WHERE set_id=? AND review_status!='approved'", (set_id,)).fetchone()[0]
    return {"automatic_review": auto, "ready": len(updates), "unchanged": unchanged,
            "pending": pending, "issues": issues, "questions": updates}


def export(db, set_id, output_dir, *, progress=None):
    import sqlite3
    from contextlib import closing
    from stream_export import Rows, stage, safe
    from auto_review import run
    review = run(db, set_id)
    schema(db)
    with stage(db,set_id,output_dir,progress) as out, closing(sqlite3.connect("")) as spool:
        selected = db.conn.execute("SELECT name FROM question_sets WHERE id=?", (set_id,)).fetchone()
        if not selected:
            raise ValueError("题目集不存在")
        result = preflight(db,set_id,progress=progress,sink=Rows(spool),review=review)
        rows = result.pop("questions")
        name = safe(selected[0])
        files = []
        for bank in sorted(rows.groups):
            env = make_envelope([], name=name, bank=bank, source="med-explain-incremental")
            env.update(schema="medlearning.question-patch", schemaVersion=1)
            files.extend(rows.emit(bank,out,f"{name}-{bank}-{out.stamp}-增量",env,False))
        path, report = out.file(f"{name}-{out.stamp}-导出检查.json")
        path.write_text(json.dumps(result,ensure_ascii=False),encoding="utf8")
        return dict(result,files=files,report=report)

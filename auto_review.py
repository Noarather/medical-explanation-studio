"""Approve completed, matched results with versioned audit records."""
from __future__ import annotations
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone

POLICY_VERSION = 4


def ensure_schema(database):
    database.conn.execute("""CREATE TABLE IF NOT EXISTS automatic_review (
        question_pk INTEGER PRIMARY KEY REFERENCES imported_questions(id) ON DELETE CASCADE,
        fingerprint TEXT NOT NULL, decision TEXT NOT NULL, reason TEXT NOT NULL,
        policy_version INTEGER NOT NULL, checked_at TEXT NOT NULL)""")


def exception_reason(database, row):
    if row.get("retrieval_status") != "matched":
        return "教材匹配未成功"
    if row.get("pipeline_status") != "generated" or row.get("generation_status") != "generated":
        return "解析生成未成功"
    return ""


def approve_success(database, question_pk):
    """Caller owns the transaction, including the newly saved result."""
    if database.get_setting("review.auto_enabled", "1") == "0":
        return False
    ensure_schema(database)
    source = database.conn.execute("SELECT * FROM imported_questions WHERE id=?", (question_pk,)).fetchone()
    if not source:
        return False
    row = dict(source)
    if exception_reason(database, row):
        return False
    # A later decision to keep the key does not fix a conflicting explanation.
    if '"answerConflict"' in row["raw_json"]:
        ext = json.loads(row["raw_json"]).get("extensions") or {}
        policy = ext.get("generationPedagogy")
        if isinstance(policy, dict) and policy.get("answerConflict") is True:
            return False
    if database.conn.execute("""SELECT 1 FROM answer_checks WHERE question_pk=?
            AND status IN ('different','uncertain')""", (question_pk,)).fetchone():
        return False
    fingerprint = hashlib.sha256(json.dumps(
        [row.get(k) for k in ("raw_json", "evidence_json", "explanation", "retrieval_status", "generation_status")],
        ensure_ascii=False).encode()).hexdigest()
    old = database.conn.execute("SELECT * FROM automatic_review WHERE question_pk=?", (question_pk,)).fetchone()
    now = datetime.now(timezone.utc).isoformat()
    changed = row["review_status"] != "approved"
    if changed:
        database.conn.execute("UPDATE imported_questions SET review_status='approved',reviewed_at=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (now, question_pk))
        database.conn.execute("INSERT INTO review_actions(question_pk,action,note) VALUES(?, 'approved', ?)",
            (question_pk, f"自动通过 v{POLICY_VERSION}：教材匹配成功且解析生成成功（A/B 均通过）"))
    if not old or old["fingerprint"] != fingerprint or old["policy_version"] != POLICY_VERSION or old["decision"] != "approved":
        database.conn.execute("""INSERT INTO automatic_review VALUES(?,?,?,?,?,?)
            ON CONFLICT(question_pk) DO UPDATE SET fingerprint=excluded.fingerprint,
            decision=excluded.decision,reason=excluded.reason,policy_version=excluded.policy_version,checked_at=excluded.checked_at""",
            (question_pk, fingerprint, "approved", "匹配和生成均成功", POLICY_VERSION, now))
    return changed


def manual_approved(database, question_pk):
    last = database.conn.execute('SELECT action,note FROM review_actions WHERE question_pk=? ORDER BY id DESC LIMIT 1', (question_pk,)).fetchone()
    return bool(last and last['action'] == 'approved' and not str(last['note'] or '').startswith('自动'))


def restore_manual_approvals(database, set_id=''):
    """Recover only a v3 reversal immediately following a verified human approval."""
    restored = 0
    for row in database.conn.execute("""SELECT id,raw_json FROM imported_questions
            WHERE review_status='pending' AND pipeline_status='generated' AND generation_status='generated'
            AND explanation!='' AND (?='' OR set_id=?)""", (set_id,set_id)).fetchall():
        actions = database.conn.execute('SELECT action,note,created_at FROM review_actions WHERE question_pk=? ORDER BY id DESC LIMIT 2', (row['id'],)).fetchall()
        if len(actions) != 2 or actions[0]['action'] != 'pending' or not str(actions[0]['note']).startswith('自动审核 v3：'):
            continue
        previous = actions[1]
        if previous['action'] != 'approved' or str(previous['note'] or '').startswith('自动'):
            continue
        try:
            stamp = json.loads(row['raw_json']).get('explanationMeta',{}).get('reviewedAt','')
            reviewed = datetime.fromisoformat(stamp).astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        except (ValueError,TypeError,AttributeError):
            continue
        if reviewed != previous['created_at']:
            continue
        database.conn.execute("UPDATE imported_questions SET review_status='approved',reviewed_at=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (previous['created_at'],row['id']))
        database.conn.execute("INSERT INTO review_actions(question_pk,action,note) VALUES(?,'approved','人工审核恢复：修复 v3 自动审核错误撤销，保留原审核记录')", (row['id'],))
        restored += 1
    return restored


def run(database, set_id=""):
    ensure_schema(database)
    enabled = database.get_setting("review.auto_enabled", "1") != "0"
    result = dict(enabled=enabled, checked=0, approved=0, approved_total=0, revoked=0, pending=0, waiting=0, reasons={})
    with database.conn:
        database.conn.execute("BEGIN IMMEDIATE")
        result['restored_manual'] = restore_manual_approvals(database, set_id)
        if enabled:
            # Older versions could retain approval after unmatched general generation
            # or a failed retry. Keep the text and audit, but enforce the current rule.
            invalid = database.conn.execute("""SELECT id FROM imported_questions
                WHERE review_status='approved' AND (?='' OR set_id=?)
                AND NOT (pipeline_status='generated' AND retrieval_status='matched'
                         AND generation_status='generated')""", (set_id, set_id)).fetchall()
            for row in invalid:
                if manual_approved(database, row[0]):
                    continue
                database.conn.execute("""UPDATE imported_questions SET review_status='pending',
                    reviewed_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""", (row[0],))
                database.conn.execute("INSERT INTO review_actions(question_pk,action,note) VALUES(?, 'pending', ?)",
                    (row[0], f"自动审核 v{POLICY_VERSION}：匹配／生成尚未全部成功，保留旧解析并归入异常或待完成状态"))
                database.conn.execute("""UPDATE automatic_review SET decision='exception',
                    reason='匹配／生成尚未全部成功',policy_version=?,checked_at=? WHERE question_pk=?""",
                    (POLICY_VERSION, datetime.now(timezone.utc).isoformat(), row[0]))
                result['revoked'] += 1
        rows = database.conn.execute("""SELECT id FROM imported_questions
            WHERE pipeline_status='generated' AND retrieval_status='matched' AND generation_status='generated'
              AND (?='' OR set_id=?)""", (set_id, set_id)).fetchall()
        if enabled:
            result["checked"] = len(rows)
            result["approved"] = sum(approve_success(database, row[0]) for row in rows)
        return summary(database, set_id, result)


def summary(database, set_id="", result=None):
    if result is None:
        result = dict(enabled=database.get_setting("review.auto_enabled", "1") != "0",
                      checked=0, approved=0, revoked=0)
    with database.conn:
        reasons = Counter()
        for row in database.conn.execute("""SELECT pipeline_status,retrieval_status,generation_status FROM imported_questions
            WHERE (?='' OR set_id=?) AND review_status NOT IN ('approved','rejected') AND (pipeline_status IN ('error','unmatched','no_library')
            OR (pipeline_status='generated' AND (retrieval_status!='matched' OR generation_status!='generated')))""", (set_id, set_id)):
            reasons[exception_reason(database, dict(row))] += 1
        result["pending"] = sum(reasons.values())
        result["reasons"] = dict(reasons)
        result["waiting"] = database.conn.execute("SELECT COUNT(*) FROM imported_questions WHERE pipeline_status='queued' AND (?='' OR set_id=?)", (set_id, set_id)).fetchone()[0]
        result["approved_total"] = database.conn.execute("""SELECT COUNT(*) FROM automatic_review a
            JOIN imported_questions q ON q.id=a.question_pk WHERE a.decision='approved' AND q.review_status='approved'
            AND q.pipeline_status='generated' AND q.retrieval_status='matched' AND q.generation_status='generated'
            AND (?='' OR q.set_id=?)""", (set_id, set_id)).fetchone()[0]
    return result


def reasons_for(database, ids):
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    return {row["id"]: exception_reason(database, dict(row)) for row in database.conn.execute(
        f"SELECT id,pipeline_status,retrieval_status,generation_status FROM imported_questions WHERE id IN ({marks})", ids)}

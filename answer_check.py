"""Opt-in blind answer checks. Predictions and prior revisions stay local."""
import hashlib
import json
import re
import uuid
from collections import Counter

from importers import question_prompt

TYPES = ("A1", "A2", "A3", "multiple", "judge")


def key(raw, answer):
    value = re.sub(r"[\s,，、;；]+", "", str(answer or "")).upper()
    if raw["type"] == "judge":
        for labels in (("对", "正确", "√", "TRUE"), ("错", "错误", "×", "FALSE")):
            if value in labels:
                return labels[0]
        # Some imported true/false questions use letter keys with explicit options.
        if value in ("A", "B") and len(raw.get("options") or []) == 2:
            label = re.sub(r"^[AB][.．、:：)）\s]\s*", "", raw["options"][ord(value)-65], flags=re.I)
            return key({"type":"judge"}, label)
        return ""
    allowed = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[:len(raw.get("options") or [])]
    if (raw["type"] not in TYPES or not value or len(allowed) < 2
            or len(set(value)) != len(value) or not set(value) <= set(allowed)
            or (raw["type"] != "multiple" and len(value) != 1)):
        return ""
    return "".join(sorted(value))


def fingerprint(raw):
    data = [raw.get(k) for k in ("type", "caseInfo", "question", "options", "answer")]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def preview(db, set_id, question_ids=None, single=False):
    if not set_id:
        raise ValueError("请先选择题目集")
    ids = None if question_ids is None else sorted(set(map(int, question_ids)))
    if ids == [] or (single and (not ids or len(ids) != 1)):
        raise ValueError("请选择要校对的题目")
    rows = db.conn.execute("""SELECT q.id,q.question_type,a.status FROM imported_questions q
        LEFT JOIN answer_checks a ON a.question_pk=q.id WHERE q.set_id=?
        AND (? IS NULL OR q.id IN (SELECT value FROM json_each(?))) ORDER BY q.id""",
        (set_id, None if ids is None else 1, json.dumps(ids))).fetchall()
    if ids is not None and len(rows) != len(ids):
        raise ValueError("题目不在当前题目集，请刷新后重试")
    eligible = [r[0] for r in rows if r[1] in TYPES and (single or r[2] is None)]
    token = hashlib.sha256(json.dumps([set_id, eligible]).encode()).hexdigest()
    return dict(ids=eligible, count=len(eligible), skipped=len(rows)-len(eligible), token=token)


def inspect_answer(client, raw):
    original = key(raw, raw.get("answer"))
    result = dict(original=str(raw.get("answer") or ""), suggested="", status="uncertain",
                  token=uuid.uuid4().hex, fingerprint=fingerprint(raw))
    if not original:
        return dict(result, reason="标答格式或判断题选项不清，需核对原题。")
    try:
        guess, meta = client.predict_answer(raw)
    except ValueError:
        return dict(result, reason="模型未返回完整的校对结果，请单题重试。")
    candidate = key(raw, guess["answer"])
    reason = guess["reason"].strip()
    result.update(model=meta.get("model"), requestId=meta.get("requestId"),
                  tokens=int(meta.get("promptTokens") or 0)+int(meta.get("completionTokens") or 0))
    if guess["uncertain"]:
        return dict(result, reason=reason or "题目信息不足。")
    if not candidate or not reason:
        return dict(result, reason="模型选项或理由无效，请单题重试。")
    return dict(result, reason=reason, suggested=candidate,
                status="agree" if original == candidate else "different")


def check_generated(client, question, package):
    """No extra calls for agreement, missing context or unsupported types."""
    raw = question.get("raw") or {}
    verdict = package.pop("_verdict", None)
    if raw.get("type") not in TYPES or verdict is None:
        return
    original, predicted = key(raw, raw.get("answer")), key(raw, verdict)
    if original and predicted == original:
        return
    check = dict(original=str(raw.get("answer") or ""), suggested="", status="uncertain",
                 token=uuid.uuid4().hex, fingerprint=fingerprint(raw), source="generation",
                 reason="生成时无法确认标答，请核对题干、选项和教材。")
    package["_answerCheck"] = check
    package.setdefault("extensions", {}).setdefault("generationPedagogy", {})["answerConflict"] = True
    if not original or not predicted:
        return
    check["suggested"] = predicted
    check.update(status="different", reason=f"生成时判断为 {predicted}，与标答不同，尚未独立复核。")
    if not getattr(client, "verify_conflicts", True):
        check.update(status="uncertain", suggested="")
        return
    try:
        blind = inspect_answer(client, raw)
    except Exception as exc:
        from provider_errors import is_billing_error
        check.update(status="uncertain", suggested="", reason="独立复核未完成，请单题校对。")
        if is_billing_error(exc) or getattr(exc, "fatal_global", False):
            package["_verificationError"] = exc
        return
    check.update(model=blind.get("model"), requestId=blind.get("requestId"),
                 tokens=blind.get("tokens", 0), source="generation_verified")
    check["reason"] = f"生成时判断为 {predicted}；独立复核：{blind['suggested'] or '存疑'}。{blind['reason']}"
    if blind["status"] != "different" or predicted != blind["suggested"]:
        check.update(status="uncertain", suggested="")


def store_generated_check(db, pk, raw, result):
    if not result:
        return
    if result["fingerprint"] != fingerprint(raw):
        raise ValueError("校对期间题目已修改，请重新生成")
    db.conn.execute("""INSERT INTO answer_checks(question_pk,job_id,status,result_json)
        VALUES(?, 'generation', ?, ?) ON CONFLICT(question_pk) DO UPDATE SET
        job_id='generation',status=excluded.status,result_json=excluded.result_json,checked_at=CURRENT_TIMESTAMP""",
        (pk, result["status"], json.dumps(result, ensure_ascii=False)))
    db.conn.execute("UPDATE imported_questions SET review_status='pending',reviewed_at=NULL WHERE id=?", (pk,))


def run_checks(db, client, job, control):
    ids = job["payload"]["question_ids"]
    counts = Counter()
    for index, pk in enumerate(ids, 1):
        control.checkpoint()
        saved = db.conn.execute("SELECT result_json FROM answer_checks WHERE question_pk=? AND job_id=?",
                                (pk, job["id"])).fetchone()
        if saved:
            result = json.loads(saved[0])
        else:
            row = db.get_imported_question(pk)
            if not row or row["set_id"] != job["payload"]["set_id"] or row["question_type"] not in TYPES:
                counts["skipped"] += 1
                control.report(index, len(ids), "已跳过不可用题目")
                continue
            result = inspect_answer(client, row["raw"])
            with db.conn:
                db.conn.execute("BEGIN IMMEDIATE")
                current = db.get_imported_question(pk)
                if not current or fingerprint(current["raw"]) != result["fingerprint"]:
                    raise ValueError("校对期间题目发生变化，已停止，请刷新后重试")
                db.conn.execute("""INSERT INTO answer_checks(question_pk,job_id,status,result_json)
                    VALUES(?,?,?,?) ON CONFLICT(question_pk) DO UPDATE SET job_id=excluded.job_id,
                    status=excluded.status,result_json=excluded.result_json,checked_at=CURRENT_TIMESTAMP""",
                    (pk, job["id"], result["status"], json.dumps(result, ensure_ascii=False)))
        counts[result["status"]] += 1
        counts["tokens"] += result.get("tokens", 0)
        control.report(index, len(ids), f"答案校对 · 不同 {counts['different']} · 存疑 {counts['uncertain']}")
    return (f"一致 {counts['agree']} · 不同 {counts['different']} · 存疑 {counts['uncertain']} · "
            f"跳过 {counts['skipped']} · {counts['tokens']} Token。审核工作台筛选「答案待核对」")


def decide(db, pk, token, adopt):
    with db.conn:
        db.conn.execute("BEGIN IMMEDIATE")
        row = db.get_imported_question(pk)
        check = db.conn.execute("SELECT result_json FROM answer_checks WHERE question_pk=?", (pk,)).fetchone()
        if not row or not check:
            raise ValueError("没有可处理的校对结果")
        raw, result = row["raw"], json.loads(check[0])
        if (result["status"] not in ("different", "uncertain") or result["token"] != token
                or result["fingerprint"] != fingerprint(raw)):
            raise ValueError("题目或校对结果已变化，请刷新")
        if adopt:
            answer = key(raw, result["suggested"])
            if result["status"] != "different" or not answer or answer == key(raw, raw["answer"]):
                raise ValueError("没有可采用的答案")
            for active in db.conn.execute("""SELECT payload_json FROM jobs WHERE status IN
                ('running','paused','queued') AND job_type NOT IN ('scan','calibrate')"""):
                payload = json.loads(active[0])
                if payload.get("set_id") == row["set_id"] or payload.get("question_pk") == pk:
                    raise ValueError("本题集有未结束任务，请处理后再改答案")
            db.conn.execute("""INSERT INTO answer_revisions(question_pk,previous_json,new_answer,check_json)
                VALUES(?,?,?,?)""", (pk, json.dumps({k:v for k,v in row.items() if k not in ("raw","evidence")},
                ensure_ascii=False), answer, check[0]))
            raw["answer"] = answer
            for k in ("correctAnswer","analysis","解析","evidence","explanation","explanationBlocks",
                      "briefExplanation","shortExplanation","简短解析","explanationMeta","knowledgePoint","knowledgePoints","knowledge",
                      "studyPoints","memoryCards","memoryCardMeta","mnemonic","记忆口诀","口诀"):
                raw.pop(k, None)
            ext = raw.get("extensions") or {}
            for k in ("generationPedagogy","visualEvidence","retrievalTrace","sourceMnemonics",
                      "correctAnswer","generationAttempt","partialResponse"):
                ext.pop(k, None)
            from question_format_v2 import normalize_question_v2
            raw = normalize_question_v2(raw)
            db.conn.execute("""UPDATE imported_questions SET raw_json=?,prompt_text=?,pipeline_status='queued',
                retrieval_status='pending',generation_status='pending',match_confidence='pending',
                review_status='pending',generation_mode='',match_score=0,explanation='',evidence_json='[]',
                error_message='',viewed_at=NULL,reviewed_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (json.dumps(raw,ensure_ascii=False),question_prompt(raw),pk))
        result["status"] = "changed" if adopt else "kept"
        db.conn.execute("UPDATE answer_checks SET status=?,result_json=? WHERE question_pk=?",
                        (result["status"], json.dumps(result,ensure_ascii=False),pk))
        return result

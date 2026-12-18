"""Bounded, snapshot-based v2 exports. Only publish after every writer succeeds."""
import csv
import json
import re
import sqlite3
import tempfile
from contextlib import contextmanager, closing
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile
from question_format_v2 import make_envelope, normalize_question_v2, write_xlsx_v2


def safe(s):
    return re.sub(r'[<>:"/\\|?*]+', "_", s).strip().rstrip(".") or "未分类"


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Staging:
    def __init__(self, folder, target, progress):
        self.folder = Path(folder)
        self.target = target
        self.progress = progress
        self.records = []
        self.stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")

    def file(self, name, kind=None, count=0):
        path = self.folder / name
        final = self.target / name
        if final.exists() or path.exists():
            raise ValueError("导出文件重名：" + name)
        self.records.append((path, final, kind, count))
        return path, str(final)


@contextmanager
def stage(db, sid, directory, progress):
    target = Path(directory)
    target.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target, prefix=".med-export-") as folder:
        out = Staging(folder, target, progress or (lambda *_: None))
        own = not db.conn.in_transaction
        if own:
            db.conn.execute("BEGIN")
        try:
            yield out
        finally:
            if own:
                db.conn.rollback()
        for path, _, _, _ in out.records:
            if not path.stat().st_size:
                raise ValueError("导出文件为空")
            if path.suffix == ".xlsx":
                with ZipFile(path) as archive:
                    if archive.testzip():
                        raise ValueError("Excel 校验失败")
        out.progress("发布文件", 0, len(out.records))
        published = []
        try:
            with db.conn:
                for path, final, kind, count in out.records:
                    if final.exists():
                        raise FileExistsError(str(final))
                    path.rename(final)
                    published.append(final)
                    if kind:
                        db.conn.execute("INSERT INTO export_records(set_id,export_type,output_path,item_count) VALUES(?,?,?,?)",
                                        (sid, kind, str(final), count))
        except Exception:
            for final in published:
                final.unlink(missing_ok=True)
            raise


class Rows:
    def __init__(self, spool):
        self.sql = spool
        spool.execute("CREATE TABLE entries(grp TEXT, data TEXT)")
        spool.execute("CREATE INDEX by_group ON entries(grp)")
        self.groups = {}
        self.total = 0

    def append(self, row, group=None):
        group = row["bank"] if group is None else group
        self.sql.execute("INSERT INTO entries VALUES (?,?)", (group, encode(row)))
        self.groups[group] = self.groups.get(group, 0) + 1
        self.total += 1

    def __len__(self):
        return self.total

    def emit(self, group, out, name, envelope, xlsx=True):
        count = self.groups[group]
        envelope["meta"]["questionCount"] = count
        path, final = out.file(name+".json", "json_v2" if xlsx else "incremental_v2", count)
        class Feed:
            def __len__(self):
                return count

            def __iter__(inner):
                cursor = self.sql.execute("SELECT data FROM entries WHERE grp=? ORDER BY rowid", (group,))
                for i, (raw,) in enumerate(cursor):
                    if not i % 100:
                        out.progress("写入文件 "+group, i, count)
                    if i:
                        handle.write(",")
                    handle.write(raw)
                    if xlsx:
                        yield json.loads(raw)

        with path.open("w", encoding="utf8") as handle:
            envelope.pop("questions")
            handle.write(encode(envelope)[:-1]+',"questions":[')
            if xlsx:
                excel, dest = out.file(name+".xlsx", "xlsx_v2", count)
                write_xlsx_v2(excel, dict(envelope, questions=Feed()), normalized=True,
                              progress=lambda _, i, n: out.progress("写入 JSON / Excel "+group, i, n))
            else:
                for _ in Feed():
                    pass
            handle.write("]}")
        return [final, dest] if xlsx else [final]


def full(db, sid, directory, split, progress):
    with stage(db, sid, directory, progress) as out, closing(sqlite3.connect("")) as spool:
        item = db.conn.execute("SELECT name FROM question_sets WHERE id=?", (sid,)).fetchone()
        if not item:
            raise ValueError("题目集不存在")
        name = item[0]
        stem = safe(name)+"-"+out.stamp
        where = " FROM imported_questions WHERE set_id=? AND review_status='approved'"
        n = db.conn.execute("SELECT count(*)"+where, (sid,)).fetchone()[0]
        if not n:
            raise ValueError("该题目集还没有已批准题目")
        banks = {str(r[0] or "").strip() for r in db.conn.execute(
            "SELECT DISTINCT json_extract(raw_json,'$.bank')"+where, (sid,))} - {""}
        if len(banks)>1:
            raise ValueError("一个 v2 文件只能包含一个题库；当前题目集混有多个 bank")
        bank = next(iter(banks), "school")
        rows = Rows(spool)
        mapping, result = out.file(stem+"-解析映射.json", "mapping", n)
        with mapping.open("w", encoding="utf8") as m:
            m.write("{")
            for i, r in enumerate(db.conn.execute("SELECT *"+where+" ORDER BY id", (sid,))):
                if i % 50 == 0:
                    out.progress("整理题目和引用", i, n)
                raw = json.loads(r["raw_json"])
                raw["bank"] = raw.get("bank") or bank
                raw["explanation"] = r["explanation"]
                raw["explanationMeta"] = {**(raw.get("explanationMeta") or {}), "mode":r["generation_mode"],
                    "score":r["match_score"], "evidence":json.loads(r["evidence_json"] or "[]"), "reviewedAt":r["reviewed_at"]}
                current = normalize_question_v2(raw)
                rows.append(normalize_question_v2(current), (current.get("subject") or "未分类") if split else "")
                m.write(("," if i else "") + encode(str(r["external_id"])) + ":" + encode(dict(
                    explanation=current["explanation"], mode=r["generation_mode"], score=r["match_score"],
                    evidence=current["explanationMeta"]["evidence"])))
            m.write("}")
        files = []
        for group in sorted(rows.groups):
            catalog = db.read_question_tags(sid, group) if split else db.read_question_tags(sid)
            env = make_envelope([], name=name+("-"+group if split else ""), bank=bank, source="med-explain",
                tag_catalog=[dict(x, usageCount=x["usage_count"], mergedInto=x.get("merged_into","")) for x in catalog])
            files.extend(rows.emit(group, out, stem+("-"+safe(group) if split else "")+"-v2", env))
        return dict(files=files,mapping=result) if split else dict(full=files[0],json=files[0],xlsx=files[1],mapping=result)


def issues(db, sid, directory, progress):
    with stage(db,sid,directory,progress) as out:
        path, final = out.file("问题报告-"+out.stamp+".csv")
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(["题目ID", "学科", "处理状态", "匹配分数"])
            for i,row in enumerate(db.conn.execute("""SELECT external_id,subject,pipeline_status,match_score
                    FROM imported_questions WHERE set_id=? AND pipeline_status IN ('unmatched','no_library','error')
                    ORDER BY id""", (sid,))):
                if not i % 100:
                    out.progress("写入问题报告", i, 0)
                writer.writerow(tuple(row))
        return final

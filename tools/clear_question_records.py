"""Permanently clear question-owned records from the local application database."""

from __future__ import annotations

import argparse

from app_paths import database_path
from db_manager import DatabaseManager


def main() -> int:
    parser = argparse.ArgumentParser(description="永久清空题目记录，保留教材和索引")
    parser.add_argument("--yes", action="store_true", help="确认执行不可恢复的清空操作")
    args = parser.parse_args()
    if not args.yes:
        parser.error("这是不可恢复操作；确认后请添加 --yes")

    with DatabaseManager(str(database_path())) as database:
        active = database.conn.execute(
            "SELECT id FROM jobs WHERE status IN ('queued','running','paused')"
        ).fetchall()
        for row in active:
            database.update_job(
                row["id"], status="cancelled", message="清空题目记录前已停止"
            )
        cleared = database.clear_all_question_data()
        remaining = {
            "question_sets": database.conn.execute("SELECT COUNT(*) FROM question_sets").fetchone()[0],
            "questions": database.conn.execute("SELECT COUNT(*) FROM imported_questions").fetchone()[0],
            "review_actions": database.conn.execute("SELECT COUNT(*) FROM review_actions").fetchone()[0],
            "trash": database.conn.execute("SELECT COUNT(*) FROM question_trash").fetchone()[0],
            "tags": database.conn.execute("SELECT COUNT(*) FROM question_tag_catalog").fetchone()[0],
            "libraries": database.conn.execute("SELECT COUNT(*) FROM libraries").fetchone()[0],
            "textbook_files": database.conn.execute("SELECT COUNT(*) FROM textbook_files").fetchone()[0],
            "chunks": database.conn.execute("SELECT COUNT(*) FROM chunks_v2").fetchone()[0],
            "jobs": database.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
        }
    print(f"cleared={cleared}")
    print(f"remaining={remaining}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

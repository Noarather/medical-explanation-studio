"""kaoyan_approve_export.py — 对题目集执行：重排队生化 no_library → 快速审核批量批准 → 导出 v2。

用法（studio 根目录）：
  python tools/kaoyan_approve_export.py --set-id <id> [--score 0.75] [--out kaoyan-import/export]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(STUDIO_ROOT))
PY = sys.executable


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set-id", required=True)
    ap.add_argument("--score", type=float, default=0.75)
    ap.add_argument("--out", default=str(STUDIO_ROOT / "kaoyan-import" / "export"))
    ap.add_argument("--requeue-biochem", action="store_true", help="先把 no_library 的生物化学题重排队并补生成")
    args = ap.parse_args()

    import app_paths
    from db_manager import DatabaseManager

    db = DatabaseManager(app_paths.database_path())

    if args.requeue_biochem:
        with db.conn:
            cur = db.conn.execute(
                "UPDATE imported_questions SET pipeline_status='queued', error_message='' "
                "WHERE set_id=? AND pipeline_status='no_library' AND subject='生物化学'",
                (args.set_id,),
            )
        n = cur.rowcount
        print(f"重排队生物化学题 {n} 道，补生成中…", flush=True)
        if n:
            r = subprocess.run([PY, "main.py", "generate", "--set-id", args.set_id],
                               cwd=STUDIO_ROOT, capture_output=True, text=True, encoding="utf-8")
            print((r.stdout or "")[-200:], flush=True)

    result = db.bulk_approve_quick_review(args.set_id, args.score)
    print(f"快速审核批准: {result}", flush=True)

    counts = db.conn.execute(
        "SELECT pipeline_status, review_status, COUNT(*) FROM imported_questions WHERE set_id=? GROUP BY 1,2",
        (args.set_id,),
    ).fetchall()
    print("当前状态分布:", counts, flush=True)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([PY, "main.py", "export", "--set-id", args.set_id, "--output-dir", str(out_dir)],
                       cwd=STUDIO_ROOT, capture_output=True, text=True, encoding="utf-8")
    print(r.stdout or r.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

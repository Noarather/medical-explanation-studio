"""kaoyan_batch_generate.py — 按年份批量导入考研真题题目集并生成解析。

顺序执行：每年 import → generate，避免并发压垮 API。任一年失败不阻塞后续年份。
用法（studio 根目录，.venv-build python）：
  python tools/kaoyan_batch_generate.py --years 2005-2022,2024,2025
输出 kaoyan-import/batch-sets.json：{year: set_id}，供后续批量批准/导出使用。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def parse_years(spec: str) -> list[int]:
    years: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            years.extend(range(int(a), int(b) + 1))
        elif part:
            years.append(int(part))
    return years


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=STUDIO_ROOT, capture_output=True, text=True, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="2005-2022,2024,2025")
    args = ap.parse_args()

    out_path = STUDIO_ROOT / "kaoyan-import" / "batch-sets.json"
    batch: dict[str, str] = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}

    for year in parse_years(args.years):
        key = str(year)
        if key in batch:
            print(f"[{year}] 已有 set_id {batch[key]}，跳过导入", flush=True)
            set_id = batch[key]
        else:
            v2 = STUDIO_ROOT / "kaoyan-import" / f"kaoyan-{year}.json"
            if not v2.exists():
                print(f"[{year}] 缺少 {v2.name}，跳过", flush=True)
                continue
            r = run([PY, "main.py", "import", "--questions", str(v2), "--name", f"{year}年考研西综真题"])
            try:
                set_id = json.loads(r.stdout.strip().splitlines()[-1])["set_id"]
            except Exception:
                print(f"[{year}] 导入失败: {r.stdout[-300:]} {r.stderr[-300:]}", flush=True)
                continue
            batch[key] = set_id
            out_path.write_text(json.dumps(batch, indent=1), encoding="utf-8")
            print(f"[{year}] 导入 set_id={set_id}", flush=True)

        t0 = time.time()
        r = run([PY, "main.py", "generate", "--set-id", set_id])
        tail = (r.stdout or "")[-200:]
        print(f"[{year}] 生成结束 用时{time.time() - t0:.0f}s {tail.strip()[-120:]}", flush=True)

    print("全部完成:", json.dumps(batch), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

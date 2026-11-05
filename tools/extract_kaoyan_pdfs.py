"""extract_kaoyan_pdfs.py — 306 西综真题 PDF → v2 题目骨架 JSON。

数据流：
  题卷 PDF（文本层或 qwen-vl-ocr）→ 行序列 → 题目解析（题号/题干/选项/共用题干/B型共用选项）
  解析 PDF（2005-2022，文本层）→ 【标准答案】→ 答案表
  kaoyan-index.json（Excel 元数据）→ subject/system/tags/priority/questionSource

用法（在 medical-explanation-studio 目录下，用 .venv-build 的 python）：
  python tools/extract_kaoyan_pdfs.py ocr --years 2023        # 仅抓取/缓存 OCR 页面文本
  python tools/extract_kaoyan_pdfs.py parse --years 2023      # 从缓存解析并生成 v2 JSON
  python tools/extract_kaoyan_pdfs.py all --years 2005-2012   # 顺序执行 ocr+parse
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import fitz  # PyMuPDF

STUDIO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(STUDIO_ROOT))

from question_format_v2 import make_envelope, write_json_v2  # noqa: E402

EXAM_DIR = Path(r"E:/考研/01.306西综历年真题（2005-2022）")
ANALYSIS_DIR = Path(r"E:/考研/02.306西综历年真题解析（2005-2022）")
RECENT_DIR = Path(r"E:/考研/03.306西综历年真题及答案（2023-2024）")
DEFAULT_OUT = STUDIO_ROOT / "kaoyan-import"

# 文本层质量可靠的年份（2005-2012 原生数字文本；2024 文都数字版含 inline 答案）
TEXT_LAYER_YEARS = set(range(2005, 2013)) | {2024}


def exam_pdf_path(year: int) -> Path | None:
    candidates = [
        EXAM_DIR / f"{year}年考研西医综合真题.pdf",
        EXAM_DIR / f"{year}年考研306西综真题.pdf",
        RECENT_DIR / f"{year}年考研西医综合真题.pdf",
        RECENT_DIR / f"{year}考研（西医）真题+答案.pdf",
        Path(r"E:/考研") / f"{year}年西综综合真题.pdf",
    ]
    return next((p for p in candidates if p.exists()), None)


def analysis_pdf_path(year: int) -> Path | None:
    candidates = [
        ANALYSIS_DIR / f"{year}年考研西医综合真题解析.pdf",
        ANALYSIS_DIR / f"{year}年考研306西综真题解析.pdf",
    ]
    return next((p for p in candidates if p.exists()), None)


# ---------------------------------------------------------------- 文本层提取

def text_layer_lines(pdf_path: Path) -> list[str]:
    """整页通栏 + 选项 2x2 网格版式：按 (y, x) 全局排序的阅读顺序行。"""
    doc = fitz.open(pdf_path)
    lines: list[str] = []
    for page in doc:
        items: list[tuple[float, float, str]] = []
        for b in page.get_text("blocks"):
            if b[6] != 0:
                continue
            for ln in b[4].splitlines():
                ln = ln.strip()
                if ln:
                    items.append((b[1], b[0], ln))
        items.sort(key=lambda t: (t[0], t[1]))
        lines.extend(ln for _, _, ln in items)
    doc.close()
    return lines


# ---------------------------------------------------------------- OCR 提取

def ocr_year_pages(year: int, out_dir: Path, limit_pages: int = 0) -> None:
    pdf = exam_pdf_path(year)
    if not pdf:
        print(f"[{year}] 题卷 PDF 未找到，跳过")
        return
    cache_dir = out_dir / "ocr-cache" / str(year)
    cache_dir.mkdir(parents=True, exist_ok=True)

    if year in TEXT_LAYER_YEARS:
        lines = text_layer_lines(pdf)
        pages = [lines]  # 文本层不分页缓存，整体存一页
        (cache_dir / "all.txt").write_text("\n".join(lines), encoding="utf-8")
        print(f"[{year}] 文本层 {len(lines)} 行 -> {cache_dir/'all.txt'}")
        return

    from credentials import CredentialStore
    from ocr_client import QwenOCRClient

    key = CredentialStore().get("dashscope")
    client = QwenOCRClient(key)
    doc = fitz.open(pdf)
    n = doc.page_count
    if limit_pages:
        n = min(n, limit_pages)
    for pno in range(n):
        cache_file = cache_dir / f"p{pno + 1:02d}.txt"
        if cache_file.exists() and cache_file.stat().st_size > 0:
            print(f"[{year}] p{pno + 1}/{n} 已缓存")
            continue
        pix = doc[pno].get_pixmap(matrix=fitz.Matrix(2, 2))
        img = cache_dir / f"p{pno + 1:02d}.png"
        pix.save(img)
        try:
            text = client.recognize_image(img)
        except RuntimeError as exc:
            print(f"[{year}] p{pno + 1} OCR 失败: {exc}")
            continue
        cache_file.write_text(text, encoding="utf-8")
        print(f"[{year}] p{pno + 1}/{n} OCR {len(text)} 字")
        time.sleep(0.5)
    doc.close()


def load_year_lines(year: int, out_dir: Path) -> list[str]:
    cache_dir = out_dir / "ocr-cache" / str(year)
    whole = cache_dir / "all.txt"
    if whole.exists():
        return whole.read_text(encoding="utf-8").splitlines()
    lines: list[str] = []
    for f in sorted(cache_dir.glob("p*.txt")):
        lines.extend(f.read_text(encoding="utf-8").splitlines())
    return lines


# ---------------------------------------------------------------- 行清洗

LATEX_SPAN = re.compile(r"\\\((.+?)\\\)")


def clean_line(raw: str) -> str:
    ln = raw.strip()
    if not ln:
        return ""
    # qwen OCR 的 LaTeX 数学片段转纯文本
    def _latex_sub(m: re.Match) -> str:
        body = m.group(1)
        body = body.replace(r"\times", "×").replace(r"\mathrm", "").replace(r"\text", "")
        body = body.replace(r"^{\circ}", "°").replace(r"^", "").replace("{", "").replace("}", "")
        body = body.replace(r"\mu", "μ").replace(r"\alpha", "α").replace(r"\beta", "β")
        body = re.sub(r"\s+", "", body)
        return body
    ln = LATEX_SPAN.sub(_latex_sub, ln)
    ln = ln.replace("\\", "")
    # 页眉页脚
    if re.search(r"第\s*\d+\s*页（共\s*\d+\s*页）", ln):
        return ""
    if re.match(r"^第\s*\d+\s*页\s*$", ln):
        return ""
    if re.match(r"^\d{4}\s*年.*(试题|入学考试|招生考试).{0,20}$", ln) and len(ln) < 40:
        return ""
    if re.match(r"^[•■▪◆«»…·\-\s*参春\.]+$", ln):
        return ""
    return ln.strip()


# ---------------------------------------------------------------- 题目解析

QNO_PUNCT_RE = re.compile(r"^(\d{1,3})\s*[.．、]\s*(.*)$")
QNO_SPACE_RE = re.compile(r"^(\d{1,3})(?:\s+|$)(.*)$")
QNO_RE = QNO_PUNCT_RE  # 兼容旧引用
OPTION_RE = re.compile(r"^([A-E])\s*(?:[.．、:：,，·。\-]\s*|\s+|$)(.*)$")
SECTION_RE = re.compile(r"^[一二三四五六]\s*[、.．]\s*([ABXabx])\s*型题")
CASE_RE = re.compile(r"[（(]\s*(\d{1,3})\s*[~〜～\-—–]+\s*(\d{1,3})\s*题?共用题干\s*[)）]")
# 2024 文都版：每题后 "正确答案：C"；B 型题组后 "正确答案：C,D"（按位置对应组内题目）
ANSWER_LINE_RE = re.compile(r"^(?:正确)?答案[:：]\s*([A-E]+(?:\s*[,，、]\s*[A-E]+)*)\s*$")
SPACED_QNO_RE = re.compile(r"^(\d{1,2})\s+(\d{1,2})(?=\s*[.．、])")

# OCR 行首题号纠偏（2023 文本层的乱码题号，OCR 模式一般不需要）
GARBLED_QNO = {"】〇": "10", "I1": "11", "l1": "11", "!2": "12", "I2": "12"}


FULLWIDTH_LETTERS = str.maketrans("ＡＢＣＤＥ０１２３４５６７８９", "ABCDE0123456789")
GLUED_DIGIT_OPT_RE = re.compile(r"^([A-E])(?=\d\s*[.．、]?\s*\D)")
GLUED_LETTER_OPT_RE = re.compile(r"^(A)(?=[A-Z0-9])")  # "ACD4+T 细胞"：选项A与大写词粘连


def fix_garbled_qno(line: str) -> str:
    for bad, good in GARBLED_QNO.items():
        if line.startswith(bad + ".") or line.startswith(bad + "．") or line.startswith(bad + " "):
            return good + "." + line[len(bad) + 1:]
    # 行首全角字母/数字转半角（"Ｄ．张力性气胸" → "D．张力性气胸"）
    head = line[:4]
    converted = head.translate(FULLWIDTH_LETTERS)
    if converted != head and re.match(r"^([A-E]|\d{1,3})\s*[.．、:：,，·。\- ]", converted):
        line = converted + line[4:]
    # "1 29．下列…" → "129．下列…"（题号数字间有空格）
    return SPACED_QNO_RE.sub(r"\1\2", line)


# 选项标记：字母 + 全角/半角点、顿号、逗号或间隔号（如 "A．" "B. " "C、" "D，" "E·"）
OPT_MARK_RE = re.compile(r"([A-E])\s*[．.、:：,，·]\s*")
OPT_SPACE_MARK_RE = re.compile(r"([A-E])\s+(?=\S)")
EXPECTED_LETTERS = ["A", "B", "C", "D", "E"]


def split_ascending_options(line: str) -> list[tuple[str, str]]:
    """把可能粘连多个选项的行拆成 [(letter, text), ...]。

    标记可以是标点式（"A．"）或空格式（"胰高血糖素D 抑胃肽" 中的 "D "）。
    空格式标记仅在字母符合升序期望时采信，防止正文误切。
    """
    candidates: list[tuple[int, int, str, bool]] = []  # (start, end, letter, is_punct)
    for m in OPT_MARK_RE.finditer(line):
        candidates.append((m.start(), m.end(), m.group(1), True))
    for m in OPT_SPACE_MARK_RE.finditer(line):
        candidates.append((m.start(), m.end(), m.group(1), False))
    candidates.sort()
    chain: list[tuple[int, int, str]] = []
    for start, end, letter, is_punct in candidates:
        if not chain:
            if start <= 2:
                chain.append((start, end, letter))
            continue
        used = {c[2] for c in chain}
        if letter in used:
            continue
        # OCR 常把 2x2 选项网格读成 A,C,B,D 交错序：标点标记接受任意新字母；
        # 空格标记误切风险高，仍要求字母递增
        if is_punct or letter > chain[-1][2]:
            chain.append((start, end, letter))
    if not chain:
        return []
    parts: list[tuple[str, str]] = []
    for i, (start, end, letter) in enumerate(chain):
        stop = chain[i + 1][0] if i + 1 < len(chain) else len(line)
        parts.append((letter, line[end:stop].strip()))
    return parts


def parse_excel_text(text: str) -> tuple[str, dict[str, str]]:
    """把 Excel「完整题目」单元格解析为 (题干, {字母: 选项})。

    兼容两种版式：单行内联选项（"题干 A．x B．y"）与多行（"N. 题干\\nA. x\\nB. y"）。
    解析失败时返回 (原文, {})。
    """
    if not text:
        return "", {}
    flat = re.sub(r"\s*\n\s*", "\n", text.strip())
    flat = re.sub(r"(?:正确)?答案[:：]\s*[A-E]+\s*$", "", flat).strip()  # 去尾部答案
    flat = re.sub(r"^\d{1,3}\s*[.．、]\s*", "", flat)  # 去题号前缀
    # 多行版式：逐行匹配选项
    if "\n" in flat:
        lines = [ln.strip() for ln in flat.splitlines() if ln.strip()]
        options: dict[str, str] = {}
        stem_lines: list[str] = []
        cur_letter: str | None = None
        for ln in lines:
            om = OPTION_RE.match(ln)
            if om and (not options and om.group(1) == "A" or options):
                cur_letter = om.group(1)
                options[cur_letter] = om.group(2).strip()
            elif cur_letter and options:
                options[cur_letter] += " " + ln
            else:
                stem_lines.append(ln)
        if len(options) >= 2:
            return " ".join(stem_lines).strip(), options
        # 多行但选项粘连在某一行 → 退回单行逻辑
        flat = " ".join(lines)
    # 单行版式：找升序选项链
    matches = list(OPT_MARK_RE.finditer(flat))
    a_pos = next((i for i, m in enumerate(matches) if m.group(1) == "A"), None)
    if a_pos is None:
        return flat, {}
    stem = flat[: matches[a_pos].start()].strip()
    parts = split_ascending_options(flat[matches[a_pos].start():])
    if len(parts) < 2:
        return flat, {}
    return stem, dict(parts)


class ParsedQuestion:
    def __init__(self, qno: int):
        self.qno = qno
        self.stem_lines: list[str] = []
        self.options: dict[str, str] = {}
        self.answer = ""
        self.case_range: tuple[int, int] | None = None
        self.section = ""

    @property
    def stem(self) -> str:
        return " ".join(s for s in self.stem_lines if s).strip()

    def to_dict(self) -> dict:
        return {
            "qno": self.qno,
            "stem": self.stem,
            "options": self.options,
            "answer": self.answer,
            "caseRange": list(self.case_range) if self.case_range else None,
        }


BLOB_QNO_RE = re.compile(r"(?:^|\s)(\d{1,3})[.．、]\s*")
BLOB_OPT_SPLIT_RE = re.compile(r"\s+(A\s*[.．、]\s*)")


def explode_blob_lines(lines: list[str]) -> list[str]:
    """把 OCR 偶发的整页单行文本按题号切回多行，并拆出题干/选项边界。

    只处理超长行（≥160 字且含 ≥2 个升序题号）；切分点要求题号严格 +1 递增，
    避免误切文中数字。
    """
    out: list[str] = []
    for ln in lines:
        if len(ln) < 160:
            out.append(ln)
            continue
        pts: list[tuple[int, int]] = []
        for m in BLOB_QNO_RE.finditer(ln):
            n = int(m.group(1))
            pos = m.start(1) - (1 if m.group(0).startswith(" ") else 0)
            if not pts:
                pts.append((m.start() if m.start() == 0 else pos, n))
            elif n == pts[-1][1] + 1:
                pts.append((pos, n))
        if len(pts) < 2:
            out.append(ln)
            continue
        for i, (pos, _n) in enumerate(pts):
            end = pts[i + 1][0] if i + 1 < len(pts) else len(ln)
            seg = ln[pos:end].strip()
            # "125. 题干 A. x B. y" → 题号行 + 选项行
            om = BLOB_OPT_SPLIT_RE.search(seg)
            if om and om.start() > 3:
                out.append(seg[: om.start()].strip())
                out.append(seg[om.start():].strip())
            else:
                out.append(seg)
    return out


def parse_questions(raw_lines: list[str], year: int) -> tuple[list[ParsedQuestion], dict[tuple[int, int], str], list[str]]:
    """返回 (题目列表, {共用题干范围: 病例文本}, 警告列表)。"""
    questions: list[ParsedQuestion] = []
    cases: dict[tuple[int, int], str] = {}
    warnings: list[str] = []

    current: ParsedQuestion | None = None
    current_option: str | None = None
    started = False
    section = ""
    pending_case_lines: list[str] = []
    pending_case_range: tuple[int, int] | None = None
    shared_options: dict[str, str] = {}  # B 型题共用选项组（出现在其所属题目前后均可）
    shared_option_letter: str | None = None
    b_group: list[ParsedQuestion] = []  # B 型题当前题组（等待"正确答案：X,Y"按位置分配）
    b_options_open = False  # 当前是否处于某个 B 型选项组内部

    def flush():
        nonlocal current, current_option
        if current is not None:
            if not current.options and shared_options:
                current.options = dict(shared_options)
            questions.append(current)
        current = None
        current_option = None

    for raw in explode_blob_lines(raw_lines):
        line = clean_line(raw)
        if not line:
            continue
        line = fix_garbled_qno(line)

        # 大题节标题
        sec = SECTION_RE.match(line)
        if sec:
            flush()
            started = True
            section = sec.group(1).upper()
            shared_options = {}
            shared_option_letter = None
            b_group = []
            b_options_open = False
            pending_case_lines = []
            pending_case_range = None
            continue

        # 共用题干标记
        case_m = CASE_RE.search(line)
        if case_m:
            flush()
            pending_case_range = (int(case_m.group(1)), int(case_m.group(2)))
            before = line[: case_m.start()].strip()
            after = line[case_m.end():].strip()  # OCR 常把标记与病例正文放在同一行
            pending_case_lines = [t for t in (before, after) if t]
            continue

        # 题号：标点分隔（"57．"）允许 +2 容差；空格/裸数字分隔（"27 下列" "62"）必须精确命中，
        # 防止题干续行里的数字（如 "60 次／分"）被误认为新题
        qm = QNO_PUNCT_RE.match(line)
        tolerant = True
        if not qm:
            qm = QNO_SPACE_RE.match(line)
            tolerant = False
        if qm and not OPTION_RE.match(line):
            qno = int(qm.group(1))
            rest = qm.group(2).strip()
            expected = (questions[-1].qno + 1) if questions else 1
            if current is not None:
                expected = current.qno + 1
            # 容忍个别题号被 OCR 吞掉：标点题号允许 expected..expected+2，跳过的题回退 Excel 题面
            # 大题节标题出现前只领受"真正的第 1 题"（排除"考生注意事项"的编号劫持）
            hi = expected + (2 if tolerant else 0)
            pre_section_ok = (
                not started and not questions and current is None and qno == 1
                and not re.match(r"^(答题前|考生|填|选择题的答案)", rest)
            )
            if (started and expected <= qno <= hi) or pre_section_ok:
                if qno != expected:
                    warnings.append(f"题号跳变: 期望{expected} 实际{qno}")
                if not started:
                    started = True
                flush()
                current = ParsedQuestion(qno)
                current.section = section
                if section == "B":
                    b_group.append(current)
                    if shared_options:
                        current.options = dict(shared_options)
                    b_options_open = False
                if pending_case_range and pending_case_range[0] <= qno <= pending_case_range[1]:
                    current.case_range = pending_case_range
                    cases[pending_case_range] = " ".join(pending_case_lines).strip()
                if rest:
                    # 单行 blob（"152. 题干 A. x B. y"）：题干内联选项即时拆分
                    m_opt = OPT_MARK_RE.search(rest)
                    chain = []
                    if m_opt and m_opt.group(1) == "A":
                        chain = split_ascending_options(rest[m_opt.start():])
                    if len(chain) >= 2 or (len(chain) == 1 and section != "B"):
                        current.stem_lines.append(rest[: m_opt.start()].strip())
                        if section == "B":
                            # B 节 blob：内联选项是题组共用选项，回填整个题组
                            shared_options = {l: t for l, t in chain}
                            shared_option_letter = chain[-1][0]
                            b_options_open = True
                            for q in b_group:
                                if not q.options:
                                    q.options = dict(shared_options)
                        else:
                            for letter, text in chain:
                                current.options[letter] = text
                            current_option = chain[-1][0]
                    else:
                        current.stem_lines.append(rest)
                if pending_case_range and qno > pending_case_range[1]:
                    pending_case_range = None
                    pending_case_lines = []
                continue

        # 2024 inline 答案（A/X 节单题；B 节按位置分配给题组）
        am = ANSWER_LINE_RE.match(line)
        if am:
            parts = [p.strip() for p in re.split(r"[,，、]", am.group(1)) if p.strip()]
            if section == "B" and b_group:
                if len(parts) != len(b_group):
                    warnings.append(f"B节答案数({len(parts)})与题组({len(b_group)})不符: {line[:40]}")
                for q, a in zip(b_group, parts):
                    q.answer = a
            elif current is not None:
                current.answer = "".join(parts)
            continue

        # 选项（可能一行粘连多个：先按升序链拆分）
        om = OPTION_RE.match(line)
        glued = GLUED_DIGIT_OPT_RE.match(line)  # "B0.9" 字母与数字粘连
        glued_a = None
        if not om and not glued and current is not None and not current.options:
            glued_a = GLUED_LETTER_OPT_RE.match(line)  # "ACD4+T 细胞"：仅限选项起始的A
        if om or glued or glued_a:
            opt_parts = split_ascending_options(line)

            def guard_single(got: str, punct: bool) -> bool:
                # B 节选项行永远属于共用组：组开启后接受任意新字母（标点）或递增字母（空格）；
                # 组未开启（上一题组已被题目关闭）时必须是 A，防题干孤立字母行误收
                if section == "B":
                    if b_options_open and shared_options:
                        return got not in shared_options and (punct or got > max(shared_options))
                    return got == "A"
                if current is not None:
                    if not current.options:
                        return got == "A"
                    return got not in current.options and (punct or got > max(current.options))
                return got == "A"

            if not opt_parts:
                # 单选项行
                if glued:
                    got, got_text, punct = glued.group(1), line[1:].strip(), False
                elif glued_a:
                    got, got_text, punct = "A", line[1:].strip(), False
                else:
                    got, got_text = om.group(1), om.group(2).strip()
                    punct = bool(re.match(r"^[A-E]\s*[.．、:：,，·。\-]", line))
                if guard_single(got, punct):
                    opt_parts = [(got, got_text)]
            elif len(opt_parts) == 1:
                # 单段拆分结果同样过守卫（防题干中的孤立字母行被误收）
                got = opt_parts[0][0]
                punct = bool(re.match(r"^[A-E]\s*[.．、:：,，·。\-]", line))
                if not guard_single(got, punct):
                    opt_parts = []
            if not opt_parts:
                # 不是选项：按普通文本行继续往下走
                pass
            else:
                for letter, text in opt_parts:
                    if section == "B":
                        # B 型题：选项永远是共用组；新选项组的开始 = 上一题组结束
                        if current is not None:
                            flush()
                        if not b_options_open:
                            shared_options = {}
                            shared_option_letter = None
                            b_group = []
                            b_options_open = True
                        shared_options[letter] = text
                        shared_option_letter = letter
                        current_option = None
                    elif current is not None:
                        current.options[letter] = text
                        current_option = letter
                    else:
                        warnings.append(f"无归属选项行: {line[:50]}")
                continue
            # fallthrough：该行实为普通文本
            if current is not None:
                if current_option and current_option in current.options:
                    current.options[current_option] += " " + line
                else:
                    current.stem_lines.append(line)
            elif pending_case_range is not None:
                pending_case_lines.append(line)
            else:
                if not started:
                    continue
                warnings.append(f"孤儿行: {line[:50]}")
            continue

        # 普通文本行：归属判断
        if current is not None:
            if current_option and current_option in current.options:
                current.options[current_option] += " " + line
            else:
                current.stem_lines.append(line)
        elif pending_case_range is not None:
            pending_case_lines.append(line)
        elif shared_option_letter is not None and shared_option_letter in shared_options:
            shared_options[shared_option_letter] += " " + line
        else:
            if not started:
                continue
            warnings.append(f"孤儿行: {line[:50]}")

    flush()

    # 共用题干组内其余题目补 case_range
    for q in questions:
        if q.case_range is None:
            for rng in cases:
                if rng[0] <= q.qno <= rng[1]:
                    q.case_range = rng
                    break
    return questions, cases, warnings


# ---------------------------------------------------------------- 答案提取（解析 PDF）

ANALYSIS_ANSWER_RE = re.compile(r"(\d{1,3})\s*[.．、,，]?\s*【+\s*标准答案\s*】+\s*([A-E]+)")


def answers_from_analysis_text(year: int) -> dict[int, str]:
    """2013-2022 解析 PDF：文本层【标准答案】X 模式。"""
    pdf = analysis_pdf_path(year)
    if not pdf:
        return {}
    lines = text_layer_lines(pdf)
    answers: dict[int, str] = {}
    for ln in lines:
        m = ANALYSIS_ANSWER_RE.search(ln)
        if m:
            qno = int(m.group(1))
            if qno not in answers:
                # 解析书可能含重复题号（原卷/回忆版），以首次出现为准
                answers[qno] = m.group(2)
    return answers


def _is_green(r: int, g: int, b: int) -> bool:
    return g > 120 and r < 110 and b < 110 and g > r + 40 and g > b + 40


def _green_ratio(page: fitz.Page, rect: fitz.Rect) -> float:
    pix = page.get_pixmap(matrix=fitz.Matrix(4, 4), clip=rect)
    total = pix.width * pix.height
    if total == 0:
        return 0.0
    green = 0
    for y in range(pix.height):
        for x in range(pix.width):
            r, g, b = pix.pixel(x, y)[:3]
            if _is_green(r, g, b):
                green += 1
    return green / total


def answers_from_analysis_pixels(year: int) -> dict[int, str]:
    """2005-2012 贺银成解析：答案字母以绿色印刷，逐字母像素采样判定。"""
    pdf = analysis_pdf_path(year)
    if not pdf:
        return {}
    doc = fitz.open(pdf)
    answers: dict[int, str] = {}
    for page in doc:
        words = page.get_text("words")
        words.sort(key=lambda w: (round((w[1] + w[3]) / 2 / 6), w[0]))
        i = 0
        while i < len(words):
            w = words[i]
            m = re.fullmatch(r"(\d{1,3})[.．、]?", w[4].strip())
            if not m:
                i += 1
                continue
            qno = int(m.group(1))
            # 收集同一行内紧随其后的 A-E 字母词
            y_center = (w[1] + w[3]) / 2
            letter_spans: list[tuple[str, fitz.Rect]] = []
            j = i + 1
            while j < len(words):
                v = words[j]
                if abs((v[1] + v[3]) / 2 - y_center) > 6:
                    break
                t = v[4].strip()
                if not re.fullmatch(r"[A-E]{1,5}", t):
                    break
                if len(t) == 1:
                    letter_spans.append((t, fitz.Rect(v[:4])))
                else:
                    # "ABCDE" 同 bbox 多字母：等宽切分近似
                    cw = (v[2] - v[0]) / len(t)
                    for k, ch in enumerate(t):
                        letter_spans.append((ch, fitz.Rect(v[0] + k * cw, v[1], v[0] + (k + 1) * cw, v[3])))
                j += 1
            if 4 <= len(letter_spans) <= 5:
                greens: list[str] = []
                for ch, rect in letter_spans:
                    inset = (rect.x1 - rect.x0) * 0.2
                    sample = fitz.Rect(rect.x0 + inset, rect.y0, rect.x1 - inset, rect.y1)
                    if _green_ratio(page, sample) > 0.05:
                        greens.append(ch)
                if greens:
                    answers[qno] = "".join(greens)
            i = max(j, i + 1)
    doc.close()
    return answers


def answers_from_analysis(year: int) -> dict[int, str]:
    if year <= 2012:
        return answers_from_analysis_pixels(year)
    return answers_from_analysis_text(year)


def text_layer_lines_merged(pdf_path: Path) -> list[str]:
    """同视觉行（|Δy|<3pt）的块先合并再按 (y,x) 排序。

    用于解析书版式："5. A" "B C D" "E" 同 y 三块的合并。
    """
    doc = fitz.open(pdf_path)
    lines: list[str] = []
    for page in doc:
        items: list[tuple[float, float, str]] = []
        for b in page.get_text("blocks"):
            if b[6] != 0:
                continue
            for ln in b[4].splitlines():
                ln = ln.strip()
                if ln:
                    items.append((b[1], b[0], ln))
        items.sort(key=lambda t: (t[0], t[1]))
        merged: list[str] = []
        cur_y: float | None = None
        for y, x, ln in items:
            if cur_y is not None and abs(y - cur_y) < 3 and merged:
                merged[-1] += " " + ln
            else:
                merged.append(ln)
                cur_y = y
        lines.extend(merged)
    doc.close()
    return lines


# ---------------------------------------------------------------- 原始解析提取（真题解析 PDF → explanation）

HYC_MARKER_RE = re.compile(r"(?<!\d)(\d{1,3})\s*[.．、]?\s*((?:[A-EGL]\s*){3,5})\s*")  # G/L 为 C 的 OCR 误读
WD_MARKER_RE = re.compile(r"(?<!\d)(\d{1,3})\s*[.．、,，]?\s*【+\s*标准答案\s*】+\s*\S{0,4}\s*")  # 答案字母可能 OCR 乱码，仅需标记位置
EXPLAIN_NOISE_RES = [
    re.compile(r"^第\s*\d+\s*页（共\s*\d+\s*页）"),
    re.compile(r"^\d{4}\s*年.*(试题|精析|详细解答|答案及)"),
    re.compile(r"^贺银成"),
    re.compile(r"^第\s*\d+\s*章\s*$"),
    re.compile(r"^\d{1,3}\s*$"),
    re.compile(r"^[•■▪◆·\-\s*^]+$"),
]


def _clean_explain_lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if any(p.search(ln) for p in EXPLAIN_NOISE_RES):
            continue
        out.append(ln)
    return out


def explanations_from_analysis(year: int) -> dict[int, str]:
    """从解析 PDF 提取每题原始解析文本。首个出现的题号优先（原卷/回忆重复时保留原卷）。"""
    if year == 2025:
        cache_dir = DEFAULT_OUT / "ocr-cache" / "2025-jx"
        lines: list[str] = []
        for f in sorted(cache_dir.glob("p*.txt")):
            lines.extend(f.read_text(encoding="utf-8").splitlines())
        marker = HYC_MARKER_RE
    elif year <= 2012:
        pdf = analysis_pdf_path(year)
        if not pdf:
            return {}
        lines = text_layer_lines_merged(pdf)
        marker = HYC_MARKER_RE
    else:
        pdf = analysis_pdf_path(year)
        if not pdf:
            return {}
        lines = text_layer_lines_merged(pdf)
        marker = WD_MARKER_RE
    lines = _clean_explain_lines(lines)

    explanations: dict[int, str] = {}
    current_qno: int | None = None
    buf: list[str] = []
    pending_shared: list[int] = []  # B 型对题：前一题无独立解析时与后一题共享

    def flush():
        nonlocal buf, pending_shared
        if current_qno is not None:
            text = "\n".join(buf).strip()
            if len(text) >= 20:
                if current_qno not in explanations:
                    explanations[current_qno] = text
                    for n in pending_shared:
                        explanations.setdefault(n, text)
                    pending_shared = []
            else:
                pending_shared.append(current_qno)
        buf = []

    for ln in lines:
        ms = list(marker.finditer(ln))
        if ms:
            # 首个标记之前的文本属于上一题（如 "参照教材… 2.【标准答案】B" 的双栏混排）
            prefix = ln[: ms[0].start()].strip()
            if prefix and current_qno is not None:
                buf.append(prefix)
            for i, m in enumerate(ms):
                flush()
                current_qno = int(m.group(1))
                start = m.end()
                end = ms[i + 1].start() if i + 1 < len(ms) else len(ln)
                trailing = ln[start:end].strip()
                buf = [trailing] if trailing else []
            continue
        if current_qno is not None:
            buf.append(ln)
    flush()
    return explanations


def ocr_2025_analysis(out_dir: Path) -> None:
    """2025 解析 PDF（扫描件，贺银成格式）走 qwen-vl-ocr。"""
    pdf = Path(r"E:/考研/2025年西综综合真题-解析.pdf")
    cache_dir = out_dir / "ocr-cache" / "2025-jx"
    cache_dir.mkdir(parents=True, exist_ok=True)
    from credentials import CredentialStore
    from ocr_client import QwenOCRClient
    client = QwenOCRClient(CredentialStore().get("dashscope"))
    doc = fitz.open(pdf)
    for pno in range(doc.page_count):
        cache_file = cache_dir / f"p{pno + 1:02d}.txt"
        if cache_file.exists() and cache_file.stat().st_size > 0:
            print(f"  p{pno + 1}/{doc.page_count} 已缓存")
            continue
        pix = doc[pno].get_pixmap(matrix=fitz.Matrix(2, 2))
        img = cache_dir / f"p{pno + 1:02d}.png"
        pix.save(img)
        text = client.recognize_image(img)
        cache_file.write_text(text, encoding="utf-8")
        print(f"  p{pno + 1}/{doc.page_count} OCR {len(text)} 字")
        time.sleep(0.5)
    doc.close()


def merge_ai_explanations_2023(out_dir: Path) -> None:
    """把 studio 已批准导出的 2023 AI 解析合并回 kaoyan-2023.json。"""
    export_dir = out_dir / "export"
    exports = sorted(export_dir.glob("2023年考研西综真题-*-v2.json"))
    if not exports:
        print("  未找到 2023 studio 导出文件，跳过")
        return
    export_env = json.loads(exports[-1].read_text(encoding="utf-8"))
    remap_path = out_dir / "id-remap.json"
    remap = json.loads(remap_path.read_text(encoding="utf-8")) if remap_path.exists() else {}
    inverse = {v: k for k, v in remap.items()}
    by_id: dict[str, dict] = {}
    for q in export_env["questions"]:
        by_id[q["id"]] = q
        if q["id"] in inverse:  # 导出时改写过 ID，原始 ID 也建立映射
            by_id[inverse[q["id"]]] = q

    skeleton_path = out_dir / "kaoyan-2023.json"
    env = json.loads(skeleton_path.read_text(encoding="utf-8"))
    covered = 0
    for q in env["questions"]:
        src = by_id.get(q["id"])
        if not src:
            continue
        for field in ("explanation", "explanationBlocks", "explanationMeta", "briefExplanation", "mnemonic", "knowledgePoints"):
            if src.get(field):
                q[field] = src[field]
        covered += 1
    skeleton_path.write_text(json.dumps(env, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  2023 AI 解析合并 {covered}/{len(env['questions'])}")


def explain_year(year: int, out_dir: Path) -> None:
    f = out_dir / f"kaoyan-{year}.json"
    if not f.exists():
        print(f"[{year}] 缺少 {f.name}，跳过")
        return
    if year == 2023:
        merge_ai_explanations_2023(out_dir)
        return
    explanations = explanations_from_analysis(year)
    env = json.loads(f.read_text(encoding="utf-8"))
    covered = 0
    for q in env["questions"]:
        qno = q.get("extensions", {}).get("examQno")
        text = explanations.get(qno, "")
        if text:
            q["explanation"] = text
            covered += 1
    f.write_text(json.dumps(env, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[{year}] 原始解析覆盖 {covered}/{len(env['questions'])}")


# ---------------------------------------------------------------- v2 生成

TYPE_MAP = {"A型": "A1", "B型": "A1", "X型": "multiple", "X型/多选": "multiple"}
PRIORITY_TAGS = {"A 必背": "A 必背", "B 高频": "B 高频"}


def build_v2_questions(year: int, index: dict, parsed: list[ParsedQuestion],
                       cases: dict[tuple[int, int], str], answers: dict[int, str]) -> tuple[list[dict], dict]:
    idx_q = {v["qno"]: v for k, v in index["questions"].items() if v["year"] == year}
    parsed_map = {q.qno: q for q in parsed}
    report = {
        "year": year,
        "indexCount": len(idx_q),
        "parsedCount": len(parsed),
        "missingInIndex": sorted(set(parsed_map) - set(idx_q)),
        "fromPdf": [],
        "fromExcel": [],
        "extraFromPdf": [],
        "unresolved": [],
        "droppedNoAnswer": [],
        "missingAnswer": [],
        "needsManualFix": [],
        "shortStem": [],
        "caseCount": 0,
    }
    out: list[dict] = []
    for qno in sorted(idx_q):
        meta = idx_q[qno]
        pq = parsed_map.get(qno)
        stem, opt_map, case_info, source = "", {}, "", "pdf"
        if pq is not None and len(pq.options) >= 2 and len(pq.stem) >= 4:
            stem = pq.stem
            opt_map = pq.options
            case_info = cases.get(pq.case_range, "") if pq.case_range else ""
        else:
            # PDF 解析缺失/不完整 → 退回 Excel 题面
            estem, eopts = parse_excel_text(meta.get("excelText", ""))
            if len(eopts) >= 2 and len(estem) >= 4:
                stem, opt_map, source = estem, eopts, "excel"
            else:
                # B 型题 OCR 丢题（如 2013-140）：题干取 Excel（截去其损坏的选项），选项借同组相邻题
                estem_only = re.split(r"\s*[A-E][．.、:：,，·]", meta.get("excelText", ""), maxsplit=1)[0].strip()
                neighbor = parsed_map.get(qno - 1) or parsed_map.get(qno + 1)
                if meta["type"] == "B型" and len(estem_only) >= 4 and neighbor is not None and len(neighbor.options) >= 2:
                    stem, opt_map, source = estem_only, neighbor.options, "excel-b-inherit"
                else:
                    report["unresolved"].append(qno)
                    continue
        answer = meta.get("answer", "") or (pq.answer if pq else "") or answers.get(qno, "")
        if not answer:
            report["missingAnswer"].append(qno)
        # 答案字母缺失修复：选项碎片掉进题干末尾时回收（如 "…作用的是 D．DnaG"）
        if answer and any(a not in opt_map for a in answer):
            m = re.match(r"^(.*?)\s+([A-E][．.、:：,，·]\s*\S.*)$", stem)
            if m:
                frag = split_ascending_options(m.group(2))
                for letter, text in frag:
                    if letter not in opt_map:
                        opt_map[letter] = text
                if all(a in opt_map for a in answer):
                    stem = m.group(1).strip()
        # 答案覆盖兜底：PDF 选项缺字母时，若 Excel 题面覆盖更好则改用 Excel
        if answer and any(a not in opt_map for a in answer):
            estem2, eopts2 = parse_excel_text(meta.get("excelText", ""))
            if len(eopts2) >= 2 and len(estem2) >= 4:
                cur_cov = sum(1 for a in answer if a in opt_map)
                exc_cov = sum(1 for a in answer if a in eopts2)
                if exc_cov > cur_cov:
                    stem, opt_map, source = estem2, eopts2, "excel-cover"
        if answer and any(a not in opt_map for a in answer):
            report["needsManualFix"].append(qno)
        if len(stem) < 6:
            report["shortStem"].append(qno)
        options = [f"{letter}. {opt_map[letter]}" for letter in sorted(opt_map)]
        if case_info:
            report["caseCount"] += 1
        report["fromPdf" if source == "pdf" else "fromExcel"].append(qno)
        q_type = TYPE_MAP.get(meta["type"], "A1")
        original_type = meta["type"]
        if pq is not None and pq.section in ("A", "B", "X"):
            # PDF 大题节比 Excel 题型分类更可靠（Excel 曾把 2005 B 型题标成 X型/多选）
            q_type = {"A": "A1", "B": "A1", "X": "multiple"}[pq.section]
            original_type = {"A": "A型", "B": "B型", "X": "X型"}[pq.section]
        if case_info and q_type == "A1":
            q_type = "A3"
        tags: list[str] = []
        if meta.get("priority") in PRIORITY_TAGS:
            tags.append(PRIORITY_TAGS[meta["priority"]])
        for t in meta.get("topicTags", []):
            if len(tags) >= 3:
                break
            if t not in tags:
                tags.append(t)
        out.append({
            "id": f"kaoyan_{year}_{qno:03d}",
            "bank": "kaoyan",
            "year": year,
            "type": q_type,
            "subject": meta["subject"],
            "system": meta["system"] or "未分章节",
            "questionSource": f"{year}年考研真题",
            "caseInfo": case_info,
            "question": stem,
            "options": options,
            "answer": answer,
            "tags": tags,
            "difficulty": "medium",
            "extensions": {"originalQuestionType": original_type, "examQno": qno, "textSource": source},
        })

    # Excel 索引缺号的题（原表制作时漏录）：从 PDF 解析补入，元数据取相邻题
    for qno in sorted(set(parsed_map) - set(idx_q)):
        pq = parsed_map[qno]
        if len(pq.options) < 2 or len(pq.stem) < 4:
            continue
        neighbor = idx_q.get(qno - 1) or idx_q.get(qno + 1)
        answer = answers.get(qno, "")
        if not answer:
            # 答案无处可查（如 2019-111/141 解析 PDF 跳题）：丢弃并留给人工补录
            report["droppedNoAnswer"].append(qno)
            continue
        case_info = cases.get(pq.case_range, "") if pq.case_range else ""
        q_type = "A3" if case_info else ("multiple" if len(answer) > 1 else "A1")
        out.append({
            "id": f"kaoyan_{year}_{qno:03d}",
            "bank": "kaoyan",
            "year": year,
            "type": q_type,
            "subject": neighbor["subject"] if neighbor else "待分类",
            "system": neighbor["system"] if neighbor else "未分章节",
            "questionSource": f"{year}年考研真题",
            "caseInfo": case_info,
            "question": pq.stem,
            "options": [f"{letter}. {pq.options[letter]}" for letter in sorted(pq.options)],
            "answer": answer,
            "tags": [],
            "difficulty": "medium",
            "extensions": {"originalQuestionType": "", "examQno": qno, "textSource": "pdf-extra"},
        })
        report["extraFromPdf"].append(qno)
    return out, report


def parse_year(year: int, out_dir: Path) -> None:
    index_path = out_dir / "kaoyan-index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))

    raw_lines = load_year_lines(year, out_dir)
    if raw_lines:
        parsed, cases, warnings = parse_questions(raw_lines, year)
    else:
        # 无 PDF 文本（如 2025 未缓存）→ 全部走 Excel 题面兜底
        print(f"[{year}] 无缓存文本，全部使用 Excel 题面")
        parsed, cases, warnings = [], {}, []
    # Excel 答案权威；解析 PDF 答案用于索引缺号题（extraFromPdf）的兜底
    needs_analysis_answers = year <= 2022 and any(
        True for q in parsed if q.qno not in {v["qno"] for v in index["questions"].values() if v["year"] == year}
    )
    answers = answers_from_analysis(year) if needs_analysis_answers else {}
    v2_questions, report = build_v2_questions(year, index, parsed, cases, answers)

    # 人工修补表（patches.json）：覆盖指定题的 options/answer/question 等字段
    patches_path = out_dir / "patches.json"
    if patches_path.exists():
        patches = json.loads(patches_path.read_text(encoding="utf-8"))
        applied = 0
        for q in v2_questions:
            patch = patches.get(q["id"])
            if not patch:
                continue
            for field in ("question", "options", "answer", "caseInfo", "subject", "system"):
                if field in patch:
                    q[field] = patch[field]
            q.setdefault("extensions", {})["patched"] = patch.get("note", "manual patch")
            applied += 1
        if applied:
            report["patchedApplied"] = applied

    envelope = make_envelope(
        v2_questions,
        name=f"{year}年考研西医综合真题",
        bank="kaoyan",
        source="kaoyan-pdf-etl",
    )
    out_file = out_dir / f"kaoyan-{year}.json"
    write_json_v2(out_file, envelope)

    (out_dir / f"kaoyan-{year}-report.json").write_text(
        json.dumps({"report": report, "warnings": warnings[:100],
                    "cases": {f"{a}-{b}": t[:80] for (a, b), t in cases.items()}},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[{year}] 索引 {report['indexCount']} / PDF解析 {report['parsedCount']} / 入库 {len(v2_questions)}")
    print(f"  PDF题面 {len(report['fromPdf'])} Excel题面 {len(report['fromExcel'])} "
          f"索引缺号补入 {len(report['extraFromPdf'])} 未解决 {len(report['unresolved'])} "
          f"缺答案 {len(report['missingAnswer'])} 无答案丢弃 {len(report['droppedNoAnswer'])} 共用题干组 {report['caseCount']}")
    if report["unresolved"][:10]:
        print(f"  未解决样例: {report['unresolved'][:10]}")
    if report["droppedNoAnswer"][:10]:
        print(f"  无答案丢弃: {report['droppedNoAnswer'][:10]}")
    print(f"  -> {out_file}")


def parse_years_arg(spec: str) -> list[int]:
    years: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            years.extend(range(int(a), int(b) + 1))
        elif part:
            years.append(int(part))
    return years


def qa_all(out_dir: Path) -> None:
    """全量校验所有 kaoyan-YYYY.json，输出 manual-fix.json 待人工修正清单。"""
    index = json.loads((out_dir / "kaoyan-index.json").read_text(encoding="utf-8"))
    problems: list[dict] = []
    total = 0
    for f in sorted(out_dir.glob("kaoyan-2*.json")):
        if f.name.endswith("-report.json"):
            continue
        env = json.loads(f.read_text(encoding="utf-8"))
        for q in env["questions"]:
            total += 1
            letters = [o[0] for o in q["options"]]
            missing = [a for a in q.get("answer", "") if a not in letters]
            reasons = []
            if missing:
                reasons.append(f"答案字母 {''.join(missing)} 不在选项中")
            if q["type"] == "multiple" and len(q.get("answer", "")) < 2:
                reasons.append("多选题单字母答案")
            if len(q["options"]) < 2:
                reasons.append("选项不足2个")
            if not reasons:
                continue
            key = f"{q['year']}-{q['extensions'].get('examQno', 0):03d}"
            meta = index["questions"].get(key, {})
            problems.append({
                "id": q["id"], "year": q["year"], "qno": q["extensions"].get("examQno"),
                "reasons": reasons, "answer": q.get("answer", ""),
                "question": q["question"], "options": q["options"],
                "excelText": meta.get("excelText", ""),
            })
    (out_dir / "manual-fix.json").write_text(
        json.dumps({"total": total, "problemCount": len(problems), "problems": problems},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"QA: {total} 题，待人工修正 {len(problems)} 题 -> {out_dir / 'manual-fix.json'}")
    for p in problems[:15]:
        print(f"  {p['id']}: {'; '.join(p['reasons'])}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["ocr", "parse", "all", "qa", "explain", "ocr-jx"])
    ap.add_argument("--years", default="2005-2025")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--limit-pages", type=int, default=0)
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.mode == "qa":
        qa_all(out_dir)
        return 0
    if args.mode == "ocr-jx":
        ocr_2025_analysis(out_dir)
        return 0
    years = parse_years_arg(args.years)
    if args.mode == "explain":
        for year in years:
            explain_year(year, out_dir)
        return 0
    for year in years:
        if args.mode in ("ocr", "all"):
            ocr_year_pages(year, out_dir, args.limit_pages)
        if args.mode in ("parse", "all"):
            parse_year(year, out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Query-time child windows over existing chunks. No new embeddings."""
import re
import unicodedata


def heading_start(question, before):
    """Only accept the exact requested category, never an adjacent category."""
    normalize = lambda s: re.sub(r"\s+", "", unicodedata.normalize("NFKC", s)).casefold()
    found = list(re.finditer(r"(?<![a-zA-Z])(?:[Ⅰ-ⅫIVXivx]+[a-dA-D]?|[甲乙丙丁]|第?[一二三四五六七八九十\d]+)\s*[类型]",before))
    if not found:
        return None
    hit = found[-1]
    if normalize(hit.group()) not in normalize(question) or re.search(r"[。！？]",before[hit.end():]):
        return None
    return hit.start()


def with_heading(stem, text, blocks):
    if not text or not re.search(r"类|型",stem):
        return text
    matches = [b for b in blocks if text in b]
    if len(matches)!=1 or matches[0].count(text)!=1:
        return text
    block = matches[0]
    pos = block.index(text)
    before = block[max(0,pos-95):pos]
    start = heading_start(stem,before)
    if start is None or len(before)-start+len(text)>2000:
        return text
    return before[start:]+text


def _terms(text):
    return {word[i:i+2] for word in re.findall(r"[\w]+", text.lower())
            for i in range(len(word)-1)}


def child_window(text, terms, metadata=None):
    """Keep one contiguous verbatim window. Ambiguous or structured text stays intact."""
    if (len(text) <= 260 or not terms or (metadata or {}).get("blockType", "paragraph") != "paragraph"
            or re.search(r"\||\$\$|\\(?:frac|begin)|\t", text)):
        return text
    boundaries = [0] + [m.end() for m in re.finditer(r"[。！？；]\s*|\n\n+", text)]
    if boundaries[-1] != len(text):
        boundaries.append(len(text))
    spans = []
    hits = set()
    for start, end in zip(boundaries, boundaries[1:]):
        found = terms & _terms(text[start:end])
        if found:
            hits.update(found)
            spans.append((start, end, len(found)))
    if not spans:
        return text
    # A lone generic bigram should not pull in every paragraph of a long page.
    peak = max(s[2] for s in spans)
    spans = [s for s in spans if s[2] * 2 >= peak]
    left, right = spans[0][0], spans[-1][1]
    i, j = boundaries.index(left), boundaries.index(right)
    while right-left < 180:
        before = i > 0 and right-boundaries[i-1] <= 260
        after = j+1 < len(boundaries) and boundaries[j+1]-left <= 260
        if not (before or after):
            break
        if before and (not after or left-boundaries[i-1] <= boundaries[j+1]-right):
            i -= 1
            left = boundaries[i]
        else:
            j += 1
            right = boundaries[j]
    if right-left < 90 or right-left >= len(text)*.9:
        return text
    # Preserve all lexical anchors and qualifications, not just the strongest hit.
    # The beginning often carries the governing definition or category.
    left = 0
    if not hits.issubset(_terms(text[left:right])):
        return text
    if right < len(text) and re.match(r"\s*(?:但|除外|例外|注意|禁忌|仅|尚需|不宜|不能)", text[right:]):
        right = boundaries[j+1]
    return text[left:right]


def rank_documents(query, candidates):
    if re.search(r"患者|主诉|病史|入院|查体|下列.{0,6}(?:不|错误)|除外|多选",query):
        return [str(c.get("text") or "") for c in candidates]
    terms = _terms(query)
    protected = {id(c) for c in sorted(candidates, key=lambda c: c.get("embedding_score",c.get("score",0)), reverse=True)[:4]}
    return [str(c.get("text") or "") if id(c) in protected else
            child_window(str(c.get("text") or ""), terms, c.get("metadata")) for c in candidates]


def page_context(conn, item, overlap=50):
    """Resolve an existing citation against its own indexed physical page only."""
    original = item.get("text") or item.get("quote") or ""
    if not original or not item.get("chunk_id") or not item.get("pdf_page"):
        return None
    row = conn.execute("""SELECT c.file_id,c.chunk_index,c.chunk_text,c.library_id,f.absolute_path
        FROM chunks_v2 c JOIN textbook_files f ON f.id=c.file_id
        WHERE c.id=? AND c.page_number=?""", (item["chunk_id"],item["pdf_page"])).fetchone()
    if not row or not row[2] or row[2] not in original:
        return None
    if item.get("library_id") and row[3] != item["library_id"]:
        return None
    if not item.get("source_path") or item["source_path"] != row[4]:
        return None
    parts = conn.execute("""SELECT chunk_index,chunk_text FROM chunks_v2
        WHERE file_id=? AND page_number=? ORDER BY chunk_index""", (row[0], item["pdf_page"]))
    blocks = []
    previous = -2
    anchor = 0
    offset = 0
    for idx, text in parts:
        common = 0
        if idx == previous+1 and blocks:
            common = next((n for n in range(min(overlap,len(text),len(blocks[-1])),7,-1)
                           if blocks[-1].endswith(text[:n])),0)
        if not common:
            blocks.append("")
        if idx == row[1]:
            anchor = len(blocks)-1
            offset = len(blocks[-1])-common
        blocks[-1] += text[common:]
        previous = idx
    if not blocks:
        return None
    block = blocks[anchor]
    end = offset + len(row[2])
    left = max((m.end() for m in re.finditer(r"[。！？；]\s*|\n\n+",block[:offset])),default=0)
    tail = re.search(r"[。！？；]|\n\n+",block[end:])
    right = end if block[:end].rstrip().endswith(tuple("。！？；")) else end+tail.end() if tail else len(block)
    parent = block[left:right]
    if original not in parent or len(parent)>1600:
        parent = original
    return parent, blocks


def attach_context(conn, row):
    for item in (row or {}).get("evidence") or []:
        if isinstance(item, dict):
            resolved = page_context(conn, item)
            if resolved:
                item["pageBlocks"] = resolved[1]
    return row

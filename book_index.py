"""Offline textbook indexes. Derived text is never a quotation or vector input."""
import hashlib
import json
import math
import re
from pathlib import Path

from db_manager import decode_embedding
from index_profile import index_fingerprint, retrieval_compatible
from rag_runtime import digest


class PageReuse:
    """Use existing page history; never write a second copy of a textbook."""
    def __init__(self, conn, library, source, config):
        self.conn, self.library, self.source = conn, library, source
        self.space = digest("page-v1", config["dashscope"].get("base_url"),
                            config["deepseek"].get("base_url"),config["dashscope"].get("ocr_model"))

    def recognize(self, client, path, number, force):
        from ocr_client import OCR_PROMPT_VERSION
        image = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        route = [(c.provider,c.base_url,c.model) for c in client.clients]
        key = digest(self.space,image,route,OCR_PROMPT_VERSION)
        if not force:
            row = self.conn.execute("""SELECT report_json FROM page_ocr_history
                WHERE library_id=? AND file_sha256=? AND pdf_page=?""",
                (self.library,self.source,number)).fetchone()
            if row:
                try:
                    report = json.loads(row[0])
                    trace = report["trace"]
                    text = report["text"]
                    if (report["ok"] and report["adopted"] and text and trace.get("reuseKey")==key
                            and trace.get("imageSha256")==image and trace.get("finishReason")=="stop"
                            and trace.get("textHash")==digest(text)):
                        return text, {"cacheHit":True, "imageSha256":image, "model":trace.get("model")}
                except (KeyError,TypeError,ValueError,AttributeError):
                    pass
        from pdf_parser import normalize_text
        value = normalize_text(client.recognize_image(path))
        return value, dict(client.last_trace,reuseKey=key,textHash=digest(value))


def column_trial(page):
    """Offline probe only: reject ambiguous layouts instead of replacing OCR."""
    if page.get_images() or page.get_drawings():
        return None
    mid = page.rect.width/2
    left,right = [],[]
    for x,y,x1,y1,text,*_ in page.get_text("blocks"):
        if not text.strip():
            continue
        if x < mid < x1 or "\ufffd" in text:
            return None
        (left if x1<=mid else right).append((y,y1,text))
    if not left or not right:
        return None
    for group in (left,right):
        group.sort()
        if any(a[1]>b[0] for a,b in zip(group,group[1:])):
            return None
    return "\n".join(r[2].strip() for r in left+right)


def vector_key(profile, text):
    return digest("book-input-v1", *(profile.get(k) for k in
                  ("provider", "base_url", "model", "dimension", "algorithm")), text)


def valid_vector(blob, size, expected):
    if not blob or not size or size != expected or len(blob) != size*4:
        return False
    values = decode_embedding(blob, size)
    return any(values) and all(map(math.isfinite, values))


def embed_batch(conn, profile, batch, client):
    """Reuse only matching published inputs. Never copy provenance between books."""
    dim = profile.get("dimension")
    if not dim or not conn.execute("SELECT 1 FROM sqlite_master WHERE name='book_vectors'").fetchone():
        return client.get_embeddings([x["chunk_text"] for x in batch]), 0
    known, missing = {}, []
    for text in dict.fromkeys(x["chunk_text"] for x in batch):
        row = conn.execute("""SELECT c.embedding,c.embedding_dim,v.checksum,f.index_profile_json,
                     f.index_fingerprint FROM book_vectors v JOIN chunks_v2 c ON c.id=v.chunk_id
                     JOIN textbook_files f ON f.id=c.file_id WHERE v.input_hash=? AND c.chunk_text=?
                     AND f.status='ready' LIMIT 1""", (vector_key(profile,text), text)).fetchone()
        if (row and valid_vector(row[0],row[1],dim) and hashlib.sha256(row[0]).hexdigest()==row[2]
                and retrieval_compatible(dict(index_profile_json=row[3],index_fingerprint=row[4]),profile)):
            known[text] = decode_embedding(row[0],dim)
        else:
            missing.append(text)
    if missing:
        vectors = client.get_embeddings(missing)
        if len(vectors) != len(missing):
            raise ValueError("向量服务返回数量不一致，保留断点等待重试")
        known.update(zip(missing, vectors))
    return [known[x["chunk_text"]] for x in batch], len(batch)-len(missing)


def schema(conn):
    # Single statements only: executescript would commit the caller's transaction.
    conn.execute("""CREATE TABLE IF NOT EXISTS book_vectors(
        chunk_id INTEGER PRIMARY KEY REFERENCES chunks_v2(id) ON DELETE CASCADE,
        input_hash TEXT NOT NULL, checksum TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS book_hash ON book_vectors(input_hash)")
    conn.execute("""CREATE TABLE IF NOT EXISTS book_parents(
        id INTEGER PRIMARY KEY,file_id INTEGER REFERENCES textbook_files(id) ON DELETE CASCADE,
        page INTEGER, chapter TEXT, body TEXT, chunk_ids TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS book_page ON book_parents(file_id,page)")
    conn.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS book_children USING fts5(
        parent_id UNINDEXED, start UNINDEXED, stop UNINDEXED, terms, heading)""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS book_file_delete BEFORE DELETE ON textbook_files
        BEGIN DELETE FROM book_children WHERE parent_id IN
        (SELECT id FROM book_parents WHERE file_id=old.id); END""")


def spans(body, limit=280, table=False):
    """Offsets preserve every character. A long table row stays intact."""
    start = 0
    while len(body)-start > limit:
        end = start+limit
        if table:
            cut = body.rfind("\n", start, end)+1 or body.find("\n", end)+1
            if not cut:
                break
        else:
            cut = max(body.rfind(mark, start+limit//2, end) for mark in "。！？；\n")+1 or end
        yield start,cut
        start = cut
    if start < len(body):
        yield start,len(body)


def chapter_map(path, count):
    import fitz
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        with fitz.open(path) as pdf:
            toc = pdf.get_toc()
    except (RuntimeError, ValueError, OSError):
        return {}
    titles, changes, result = [], {}, {}
    for level,title,page in toc:
        if level < 1 or not 1 <= page <= count or not title.strip():
            continue
        titles = titles[:level-1]+[title.strip()[:120]]
        changes[page] = " / ".join(titles[-4:])
    current = ""
    for page in range(1,count+1):
        current = changes.get(page,current)
        if current:
            result[page] = current
    return result


def groups(rows, overlap):
    # Merge only exact overlapping neighbours on one physical page.
    body, ids, last = "", [], None
    for row in rows:
        text, meta = row["chunk_text"], json.loads(row["metadata_json"] or "{}")
        signature = (row["page_number"],meta.get("blockType"),meta.get("titlePath"))
        common = 0
        if ids and last == signature and row["chunk_index"] == previous+1:
            common = next((n for n in range(min(overlap,len(body),len(text)),7,-1)
                           if body.endswith(text[:n])),0)
        if ids and not common:
            yield last,body,ids
            body,ids = "",[]
        body += text[common:]
        ids.append(row["id"])
        previous,last = row["chunk_index"],signature
    if ids:
        yield last,body,ids


ALIASES = (("慢性阻塞性肺疾病","COPD","慢阻肺"),("急性呼吸窘迫综合征","ARDS"),
           ("系统性红斑狼疮","SLE"),("甲状腺功能亢进症","甲亢"))


def expand(text):
    terms = [text]
    for aliases in ALIASES:
        if any(re.search(r"(?<![A-Za-z])"+a+r"(?![A-Za-z])",text,re.I) for a in aliases):
            terms.extend(a for a in aliases if a not in text)
    return " ".join(terms)


def prepare(rows, profile, path, pages):
    """Do expensive segmentation before acquiring the live database write lock."""
    from services import tokenize_for_fts
    toc = chapter_map(path,pages)
    for (page,kind,titles),body,ids in groups(rows,int(profile.get("chunk_overlap",50))):
        heading = " / ".join(titles or []) or toc.get(page,"")
        heading_terms = " ".join(tokenize_for_fts(heading)) if heading else ""
        entries = []
        for start,stop in spans(body,table=kind=="table"):
            child = body[start:stop]
            if kind=="table" and start:
                child = body.split("\n",1)[0]+"\n"+child
            terms = " ".join(tokenize_for_fts(expand(child)))
            entries.append((start,stop,terms,heading_terms))
        yield page,heading,body,ids,entries


def rebuild(conn, file_id, profile, path, pages, *, refresh=False, prepared=None):
    """Caller owns atomic publication. Keep original IDs and embeddings."""
    schema(conn)
    conn.execute("DELETE FROM book_children WHERE parent_id IN (SELECT id FROM book_parents WHERE file_id=?)",(file_id,))
    conn.execute("DELETE FROM book_parents WHERE file_id=?",(file_id,))
    rows = list(conn.execute("SELECT id,page_number,chunk_index,chunk_text,metadata_json FROM chunks_v2 WHERE file_id=? ORDER BY page_number,chunk_index",(file_id,)))
    if not rows:
        raise ValueError("没有正文片段")
    dim = profile.get("dimension")
    for row in rows:
        blob,size = conn.execute("SELECT embedding,embedding_dim FROM chunks_v2 WHERE id=?",(row["id"],)).fetchone()
        if not valid_vector(blob,size,dim or size):
            raise ValueError("无效向量，保留旧索引")
        if dim:
            conn.execute("INSERT OR REPLACE INTO book_vectors VALUES(?,?,?)",
                         (row["id"],vector_key(profile,row["chunk_text"]),hashlib.sha256(blob).hexdigest()))
    if refresh:
        # Fire the existing external-content FTS5 triggers, without changing ranking inputs.
        conn.execute("UPDATE chunks_v2 SET search_text=search_text WHERE file_id=?",(file_id,))
    parents = children = 0
    covered = set()
    if prepared is None:
        prepared = prepare(rows,profile,path,pages)
        ids_by_index = None
    else:
        ids_by_index = {(r["page_number"],r["chunk_index"]):r["id"] for r in rows}
    for page,heading,body,ids,entries in prepared:
        if ids_by_index is not None:
            ids = [ids_by_index[page,i] for i in ids]
        if heading:
            covered.add(page)
        parent = conn.execute("INSERT INTO book_parents(file_id,page,chapter,body,chunk_ids) VALUES(?,?,?,?,?)",
                              (file_id,page,heading,body,json.dumps(ids))).lastrowid
        parents += 1
        for start,stop,terms,heading_terms in entries:
            conn.execute("INSERT INTO book_children VALUES(?,?,?,?,?)",(parent,start,stop,terms,heading_terms))
            children += 1
    return dict(vectors=len(rows),parents=parents,children=children,chapterPages=len(covered))


def shadow_search(conn, file_id, question, limit=10):
    """Experimental page retrieval; no effect on production ranking."""
    from services import fts_query
    query = fts_query(expand(question))
    if not query:
        return []
    hits = conn.execute("""SELECT p.page,p.chapter,p.body,c.start,c.stop FROM book_children c
        JOIN book_parents p ON p.id=c.parent_id WHERE book_children MATCH ? AND p.file_id=?
        ORDER BY bm25(book_children,0,0,0,1,0.25),c.rowid LIMIT ?""",(query,file_id,limit*5))
    seen, result = set(),[]
    for page,chapter,body,start,stop in hits:
        if page not in seen:
            seen.add(page)
            result.append(dict(page=page,chapter=chapter,excerpt=body[start:stop],context=body))
            if len(result)==limit:
                break
    return result


def audit(conn, file_id):
    row = conn.execute("""SELECT count(*),count(distinct page_number),
        coalesce(sum(embedding is null or embedding_dim is null or embedding_dim<=0 or length(embedding)!=4*embedding_dim),0),
        coalesce(sum(length(chunk_text)<80),0),
        coalesce(sum(length(chunk_text)=500 AND substr(chunk_text,-1) NOT IN ('。','！','？','；','：','.')),0),
        count(*)-count(distinct chunk_text) FROM chunks_v2 WHERE file_id=?""",(file_id,))
    result = dict(zip(("chunks","pages","invalid","short","cutRisk","duplicates"),row.fetchone()))
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='book_parents'").fetchone():
        n,h = conn.execute("""SELECT count(*),count(distinct case when chapter!='' then page end)
                            FROM book_parents WHERE file_id=?""",(file_id,)).fetchone()
        result.update(parents=n,chapterPages=h)
    return result

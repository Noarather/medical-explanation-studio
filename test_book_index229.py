import hashlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from book_index import (audit, column_trial, embed_batch, expand, groups, PageReuse,
                        rebuild, shadow_search, spans)
from db_manager import DatabaseManager
from index_profile import build_index_profile, index_fingerprint
from test_index_staging import existing_index, staged_index, source
from workflow_state import ensure_schema, save_page


def test_staged_derivatives_match_published_ids(tmp_path):
    with DatabaseManager(tmp_path/"db") as db:
        lib,f,path = existing_index(db,tmp_path)
        p = build_index_profile(dict(dashscope=dict(dimension=2,model="example"),
                                     retrieval=dict(chunk_size=500,chunk_overlap=50)))
        with staged_index(db) as stage:
            db.publish_index_stage(stage,f,lib,source=source(path),profile=p,fingerprint=index_fingerprint(p))
        assert db.conn.execute("""SELECT count(*) FROM book_parents p JOIN chunks_v2 c
             ON json_extract(p.chunk_ids,'$[0]')=c.id AND p.page=c.page_number AND p.body=c.chunk_text""").fetchone()[0]==2


def test_exact_boundaries_and_scope():
    body = ("保留完整条件。" * 110) + "尾句"
    parts = [body[a:b] for a,b in spans(body)]
    assert "".join(parts)==body and all(x.endswith("。") for x in parts[:-1])
    table = "表头\n"+"单元格"*180+"\n下一行"
    assert [table[a:b] for a,b in spans(table,table=True)][1].strip()=="单元格"*180
    rows = [dict(page_number=n,metadata_json="{}",chunk_index=i,chunk_text=text,id=i)
            for n,i,text in [(1,0,"abc12345678"),(1,1,"12345678def"),(2,0,"12345678ghi")]]
    assert [r[1] for r in groups(rows,8)]==["abc12345678def","12345678ghi"]
    assert "慢阻肺" in expand("COPD") and expand("xCOPDy")=="xCOPDy"


def test_rebuild_preserves_ids_and_validates_cache(tmp_path):
    with DatabaseManager(tmp_path/"db") as db:
        lib,f,path = existing_index(db,tmp_path)
        p = build_index_profile(dict(dashscope=dict(dimension=2,model="example"),
                                     retrieval=dict(chunk_size=500,chunk_overlap=50)))
        db.set_file_index_profile(f,p,index_fingerprint(p))
        c = db.conn
        old = tuple(c.execute("SELECT * FROM chunks_v2").fetchone())
        for _ in range(2):
            with c:
                rebuild(c,f,p,path,1,refresh=True)
            assert tuple(c.execute("SELECT * FROM chunks_v2").fetchone())==old
            assert audit(c,f)["parents"]==1 and c.execute("select count(*) from book_children").fetchone()[0]==1
            assert shadow_search(c,f,"content")[0]["page"]==1
        client=Mock()
        client.get_embeddings.return_value=[[1.,0.]]
        batch=[{"chunk_text":"old content"},{"chunk_text":"new"},{"chunk_text":"new"}]
        vectors,hits=embed_batch(c,p,batch,client)
        assert hits==2 and vectors==[[.5,.5],[1.,0.],[1.,0.]]
        client.get_embeddings.assert_called_once_with(["new"])
        assert embed_batch(c,dict(p,model="changed"),batch[:1],client)[1]==0
        c.execute("UPDATE book_vectors SET checksum='bad'")
        assert embed_batch(c,p,batch[:1],client)[1]==0
        c.commit()
        with pytest.raises(ValueError),c:
            c.execute("UPDATE chunks_v2 SET embedding=NULL")
            rebuild(c,f,p,path,1)
        assert audit(c,f)["invalid"]==0 and audit(c,f)["parents"]==1


def test_reuse_image_identity_and_force(tmp_path):
    image=tmp_path/"img"
    image.write_bytes(b"test")
    with DatabaseManager(tmp_path/"db") as db:
        ensure_schema(db)
        cache=PageReuse(db.conn,1,"source",dict(dashscope={},deepseek={}))
        client=Mock(clients=[],last_trace=dict(imageSha256=hashlib.sha256(b"test").hexdigest(),finishReason="stop"))
        client.recognize_image.return_value="合成测试文字"
        text,trace=cache.recognize(client,image,1,False)
        save_page(db,1,"source",dict(page_number=1,text=text,ocr_trace=trace,extraction_method="qwen_ocr"))
        assert cache.recognize(client,image,1,False)[1]["cacheHit"]
        cache.recognize(client,image,1,True)
        cache.recognize(client,image,2,False)
        image.write_bytes(b"other")
        cache.recognize(client,image,1,False)
        assert client.recognize_image.call_count==4


def test_column_trial_rejects_ambiguous_layouts():
    page=Mock(rect=SimpleNamespace(width=100))
    page.get_images.return_value=page.get_drawings.return_value=[]
    page.get_text.return_value=[(60,2,96,10,"右"),(5,5,40,11,"左")]
    assert column_trial(page)=="左\n右"
    page.get_text.return_value.append((5,1,80,6,"跨栏"))
    assert column_trial(page) is None

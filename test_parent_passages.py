from unittest.mock import Mock

from db_manager import DatabaseManager
from parent_passages import page_context, rank_documents
from reranker_client import RerankResult
from services import GenerationService
from test_generation_acceleration import FakeDatabase, config
from test_index_staging import existing_index


TEXT = "前面无关内容。" * 30 + "目标术语对应两种情况。" + "后面无关内容。" * 30


def test_child_is_only_used_on_wire():
    items = [dict(text=TEXT, score=.9-i*.01, chunk_id=i+1, pdf_page=i+1) for i in range(6)]
    cfg = config()
    rank = Mock()
    rank.rerank.return_value = RerankResult({i:i/6 for i in range(6)},"test","id",42,1)
    svc = GenerationService(FakeDatabase([]),cfg,None,None,rank)
    def run(doubt=False):
        return svc._finalize_retrieval(dict(prompt_text="目标术语",answer_doubt=doubt),dict(candidate_chunks=items))
    run()
    assert rank.rerank.call_args.args[1] == [TEXT]*6
    cfg["retrieval"]["parent_child"]=True
    result=run()
    docs=rank.rerank.call_args.args[1]
    assert docs[:4]==[TEXT]*4 and len(docs)==6
    assert "目标术语" in docs[4] and docs[4] in TEXT and len(docs[4])<len(TEXT)
    assert result["matched_chunks"][0]["text"]==TEXT
    assert result["retrieval_trace"]["childChars"]<len(TEXT)*6
    run(True)
    assert rank.rerank.call_args.args[1]==[TEXT]*6
    cfg["retrieval"]["rerank"]=dict(calibrated_alpha=.5, calibrated_threshold=.6)
    run()
    assert rank.rerank.call_args.args[1]==[TEXT]*6


def test_structured_or_unrelated_no_cut():
    items=[dict(text=TEXT,metadata=dict(blockType="table")) for _ in range(6)]
    assert rank_documents("目标术语",items)==[TEXT]*6
    assert rank_documents("完全不同",[dict(text=TEXT) for _ in range(6)])==[TEXT]*6


def test_context_only_exact_page_and_file(tmp_path):
    with DatabaseManager(tmp_path/"t.db") as db:
        lib,f,path=existing_index(db,tmp_path)
        pieces=["前句。起始abcdefgh","abcdefgh核心文字ijklmnop","ijklmnop收尾。下一句。","其他段落"]
        db.replace_file_content(f,lib,[dict(page_number=p,text="测试",extraction_method="text",error_message="") for p in [1,2]],
           [dict(page_number=1 if i<4 else 2,chunk_index=i,chunk_text=t,search_text="text",embedding=[.5,.5])
            for i,t in enumerate(pieces+["其他段落第二页"])])
        cid=db.conn.execute("select id from chunks_v2 where chunk_index=1").fetchone()[0]
        item=dict(chunk_id=cid,source_path=str(path),library_id=lib,pdf_page=1,text=pieces[1])
        parent,blocks=page_context(db.conn,item,8)
        assert parent=="起始abcdefgh核心文字ijklmnop收尾。"
        assert blocks==["前句。"+parent+"下一句。","其他段落"]
        for bad in [dict(pdf_page=2),dict(text="过期"),dict(source_path="other"),dict(library_id=lib+1)]:
            assert page_context(db.conn,{**item,**bad},8) is None

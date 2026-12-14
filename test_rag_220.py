from unittest.mock import Mock
import sqlite3
from db_manager import DatabaseManager
from reranker_client import RerankResult
from services import GenerationService, RetrievalService
from test_generation_acceleration import (FakeDatabase, FakeEmbedding, FakeRetrieval,
                                          DelayedLLM, questions, config)
from test_index_staging import existing_index


def test_same_requests_reuse_after_restart(tmp_path):
    cfg = config(1)
    cfg["retrieval"]["request_cache"] = True
    db = FakeDatabase(questions(1))
    db.path = tmp_path/"private.db"
    emb = FakeEmbedding()
    emb.dimension = 2
    rank = Mock(instruction="test")
    rank.rerank.return_value = RerankResult({0:.91}, "test", "r1", 78, 2)
    def run():
        service = GenerationService(db,cfg,emb,DelayedLLM(),rank)
        service.retrieval = FakeRetrieval()
        return service.generate_set("set")
    assert run()["rerankTokens"] == 78
    assert run()["rerankTokens"] == 0
    assert len(emb.calls) == rank.rerank.call_count == 1
    assert db.writes[0]["evidence"] == db.writes[1]["evidence"]
    cfg["retrieval"]["rerank"] = {"model":"other"}
    assert run()["rerankTokens"] == 78
    assert len(emb.calls) == 1
    db.rows[0]["prompt_text"] = "题目 2"
    run()
    assert len(emb.calls) == 2
    with sqlite3.connect(str(db.path)+".rag.sqlite3") as conn:
        conn.execute("UPDATE entries SET v=x'00'")
    run()
    assert len(emb.calls) == 3
    cfg["retrieval"]["request_cache"] = False
    run()
    assert len(emb.calls) == 4


def test_dense_no_keyword_hit_and_book_scope(tmp_path):
    with DatabaseManager(tmp_path/"test.db") as db:
        book, _, _ = existing_index(db,tmp_path)
        cfg = config()
        service = RetrievalService(db,cfg)
        def find(ids):
            return service.retrieve("medicine","unrelated",[1,1],ids)["matched_chunks"]
        assert not find([book])
        cfg["retrieval"]["dense_books"] = True
        assert find([book])[0]["pdf_page"] == 1
        assert not find([book+1])
        db.deactivate_library(book)
        assert not find([book])


def test_gate_near_miss_is_opt_in():
    rank = Mock()
    cfg = config()
    rank.rerank.return_value = RerankResult({0:.93,1:.96},"test","r",10,1)
    svc = GenerationService(FakeDatabase([]),cfg,None,None,rank)
    def run(doubt=False):
        return svc._finalize_retrieval(dict(prompt_text="query",answer_doubt=doubt),
            dict(required_threshold=.6,candidate_chunks=[
                dict(chunk_id=i,pdf_page=i,text=str(i),score=s) for i,s in enumerate([.72,.58],1)]))
    baseline = run()
    assert not baseline["is_matched"] and baseline["retrieval_trace"]["gateConflict"]
    cfg["retrieval"]["resolve_conflicts"] = True
    assert run()["is_matched"] and run()["matched_chunks"][0]["chunk_id"] == 1
    assert not run(True)["is_matched"]
    rank.rerank.return_value = RerankResult({0:.70,1:.96},"test","r",10,1)
    assert not run()["is_matched"]

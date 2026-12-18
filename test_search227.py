import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from book_relocation import locate, resolve_evidence
from db_manager import DatabaseManager
from second_search import recover
from services import _performance
from test_index_staging import existing_index


@pytest.mark.parametrize("case",["unique","wrong","duplicate"])
def test_pdf_identity(tmp_path,case):
    with DatabaseManager(tmp_path/"books.db") as db:
        book,_,_=existing_index(db,tmp_path)
        p=tmp_path/"old.pdf"
        data=p.read_bytes()
        db.conn.execute("UPDATE textbook_files SET file_size=?,sha256=?",(len(data),hashlib.sha256(data).hexdigest()))
        db.conn.commit()
        new=tmp_path/"改名.pdf"
        p.rename(new)
        if case=="duplicate": (tmp_path/"copy.pdf").write_bytes(data)
        if case=="wrong": new.write_bytes(b"x"*len(data))
        assert locate(db.conn)==([book] if case=="unique" else [])
        item={"source_path":str(p),"library_id":book}
        resolve_evidence(db.conn,[item])
        assert item["source_path"]==db.get_library(book)["root_path"]==str(new if case=="unique" else p)
        assert locate(db.conn)==[]


@pytest.mark.parametrize("case",["ok","bad","skip","rewrite","doubt","scope","low","calibrated"])
def test_recovery(case,monkeypatch):
    text="甲类测试项目应选择第一个候选项作为结果。"
    item=dict(chunk_id=23,library_id=1 if case!="scope" else 2,text=text,score=.55 if case=="low" else .67)
    llm=Mock(provider="deepseek",model="deepseek-flash")
    def reply(i,q,t=""):
        return json.dumps(dict(index=i,quote=q,query=t)),dict(promptTokens=3,completionTokens=4,finishReason="stop")
    llm._structured_completion.side_effect=([reply(0,"","第二次查询")] if case=="rewrite" else [])+[reply(1,text if case!="bad" else "错误的引文"+text)]
    db=Mock()
    db.complete_chunk_sentences.side_effect=lambda i,t,o:t
    svc=SimpleNamespace(database=db,llm_client=llm,config={"retrieval":{"similarity_threshold":.60,"second_search":True}},
                        retrieval=Mock(),requests_cache=Mock(space="test"),embedding_client=Mock())
    monkeypatch.setattr("services.RetrievalService.retrieve",lambda self,s,q,v,ids:{"candidate_chunks":[] if case=="rewrite" and q=="first" else [item]})
    question={"raw":{"answer":"A","question":"题干","explanation":"保密旧解析"},"subject":"测试","answer_doubt":case=="doubt"}
    perf=_performance()
    out=recover(svc,question,dict(top_score=.5,is_matched=case=="skip",searched_library_ids=[1],
                retrieval_trace={"calibrated":case=="calibrated"}),[1],"first",perf,lambda:None)
    assert out["is_matched"]==(case in ("ok","skip","rewrite"))
    assert llm._structured_completion.call_count==(0 if case in ("skip","doubt","calibrated") else 2 if case=="rewrite" else 1)
    assert perf.get("second_input",0)==3*llm._structured_completion.call_count
    assert "保密旧解析" not in str(llm._structured_completion.call_args_list)

@pytest.mark.parametrize("active,same",[(False,True),(False,False),(True,True)])
def test_conflicting_old_registration(tmp_path,active,same):
    with DatabaseManager(tmp_path/"books.db") as db:
        book,_,_=existing_index(db,tmp_path)
        old=tmp_path/"old.pdf"
        new=tmp_path/"current.pdf"
        data=old.read_bytes()
        sha=hashlib.sha256(data).hexdigest()
        db.conn.execute("UPDATE textbook_files SET file_size=?,sha256=?",(len(data),sha))
        old.rename(new)
        other=db.add_library("old registration","medicine",str(new))
        db.upsert_file_metadata(other,str(new),new.name,len(data),10,sha if same else "other","ready")
        if not active:db.deactivate_library(other)
        moved=same and not active
        assert locate(db.conn,[book])==([book] if moved else [])
        assert db.get_library(book)["root_path"]==str(new if moved else old)
        assert db.conn.execute("select root_path,active from libraries where id=?",(other,)).fetchone()[0]==str(old if moved else new)
        assert locate(db.conn,[book])==[]

def test_reject_distractor_and_incomplete_regimen():
    from second_search import option_covered, exact_excerpt
    question = dict(question="下列哪项不是甲类项目",answer="B",options=["A. 红苹果","B. 蓝莓"])
    assert not option_covered(question,"红苹果属于甲类项目")
    assert option_covered(question,"蓝莓并不属于甲类项目")
    question.update(question="正确操作",options=["B. 下载文件，核对SHA256，再导入"])
    assert not option_covered(question,"下载文件，完成导入")
    assert option_covered(question,"下载文件，核对SHA256，再导入")
    text="开始。下载文件后，核对SHA256，\n再导入数据。结束。"
    assert exact_excerpt(text,"下载文件后，核对SHA256，再导入数据。")=="下载文件后，核对SHA256，\n再导入数据。"


def test_second_search_meter():
    from generation_executor import usage_meter
    from worker import usage_summary
    perf=dict(second_attempts=2,second_hits=1,second_input=80,second_output=20,prompt_tokens=0,completion_tokens=0)
    assert usage_meter({"token_budget":100},perf,0)[2]
    assert "100 Token" in usage_summary({"performance":perf})



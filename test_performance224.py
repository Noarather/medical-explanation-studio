import json
from pathlib import Path

import pytest
from auto_review import summary
from batch_tasks import BatchCancelled
from db_manager import DatabaseManager
from generation_executor import usage_meter
from parent_passages import rank_documents
from services import ExportService, JobControl
from test_efficiency_workflow import generate
from ui_bridge.review import ReviewBridge
from ui_bridge.dashboard import DashboardBridge
from ui_bridge.settings import SettingsBridge


def test_prefetch_readonly(tmp_path):
    path = str(tmp_path/"app.db")
    with DatabaseManager(path) as db:
        sid, ids = generate(db)
        pk = db.list_imported_questions(sid)[0]["id"]
        db.conn.execute("UPDATE imported_questions SET viewed_at=NULL")
        db.conn.commit()
        bridge = ReviewBridge(path)
        assert bridge.api_prefetch([pk,pk])["rows"][0]["id"]==pk
        assert bridge.api_open(pk,readonly=True)["id"]==pk
        assert not db.conn.execute("SELECT viewed_at FROM imported_questions").fetchone()[0]
        assert summary(db,sid)["enabled"]
        bridge.api_mark_viewed(pk)
        assert db.conn.execute("SELECT viewed_at FROM imported_questions").fetchone()[0]


def test_dashboard_external_update(tmp_path):
    path=str(tmp_path/"app.db")
    bridge=DashboardBridge(path)
    try:
        assert bridge.api_snapshot()["counts"]["questions"]==0
        with DatabaseManager(path) as db:
            generate(db)
        assert bridge.api_snapshot()["counts"]["questions"]==1
    finally:
        bridge._observer.close()


def test_budget_price_and_unknown():
    p=dict(prompt_tokens=500,completion_tokens=100)
    assert usage_meter({"token_budget":800},p,200)==(800,None,True)
    assert usage_meter(dict(input_price=1,output_price=5,rank_price=2,cost_budget=.001),p,200)==(800,.0014,True)
    with pytest.raises(ValueError):
        SettingsBridge._validate_keys({"generation_input_price":"nan"})


def test_interrupted_paid_request_does_not_restart(tmp_path):
    with DatabaseManager(tmp_path/"test.db") as db:
        jid=db.create_job("generate","test",{})
        c=JobControl(db,jid)
        c.meter(1,{"tokens":4})
        c.report(1,3,"测试")
        db.recover_incomplete_jobs()
        assert db.get_job(jid)["status"]=="paused"
        assert "待确认" in db.get_job(jid)["message"]


def test_cancel_before_publish(tmp_path):
    with DatabaseManager(tmp_path/"test.db") as db:
        sid,_=generate(db)
        target=tmp_path/"export"
        def progress(stage,*args):
            if stage=="发布文件":
                raise BatchCancelled()
        with pytest.raises(BatchCancelled):
            ExportService(db).export(sid,target,progress=progress)
        assert not list(target.iterdir())
        assert not db.list_export_records(sid)


def test_child_keeps_governing_definition():
    text="分类标题。" + "甲乙丙丁。"*40 + "目标术语。"+"其他内容。"*45
    candidates=[dict(text=text,score=1-i*.01) for i in range(6)]
    docs=rank_documents("目标术语",candidates)
    assert docs[-1].startswith("分类标题。") and "目标术语" in docs[-1]
    assert rank_documents("患者目标术语",candidates)==[text]*6

def test_quote_restores_linebreak_and_end():
    from llm_client import build_evidence_excerpt
    text = "前言。定义甲\n 具有条件乙和丙。"
    excerpt,_ = build_evidence_excerpt("甲",{"quote":text},"定义甲 具有条件乙")
    assert excerpt in text and excerpt.endswith("丙。")

def test_cancel_inside_excel(tmp_path):
    with DatabaseManager(tmp_path/"test.db") as db:
        sid,_=generate(db)
        def progress(stage,*args):
            if "Excel" in stage:
                raise BatchCancelled()
        with pytest.raises(BatchCancelled):
            ExportService(db).export(sid,tmp_path/"out",progress=progress)
        assert not list((tmp_path/"out").iterdir())



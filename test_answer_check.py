from unittest.mock import Mock
import pytest

from answer_check import key, run_checks, inspect_answer
from db_manager import DatabaseManager
from llm_client import LLMClient
from services import JobControl
from ui_bridge.review import ReviewBridge


def sample():
    return dict(id="1", question="合成题干", type="A1", caseInfo="测试病例", subject="合成",
                options=["A. 甲", "B. 乙"], answer="A", explanation="旧解析", mnemonic="旧口诀",
                knowledgePoints=["旧知识点"], extensions={"private":"不能发送"})


def test_blind_prompt_excludes_answer_and_analysis():
    client = object.__new__(LLMClient)
    client.model = "mock"
    client._structured_completion = Mock(return_value=(
        '{"answer":"B","reason":"测试理由","uncertain":false}', {"finishReason":"stop"}))
    a = sample()
    assert inspect_answer(client,a)["status"] == "different"
    b = dict(a, answer="B")
    assert inspect_answer(client,b)["status"] == "agree"
    first, second = (call.args[0] for call in client._structured_completion.call_args_list)
    assert first == second and "测试病例" in first and "B. 乙" in first
    assert all(s not in first for s in ("旧解析","不能发送","旧口诀","旧知识点","正确答案："))
    client._structured_completion.return_value = ('{"answer":"B","reason":"疑点","uncertain":false}',{"finishReason":"length"})
    assert inspect_answer(client,a)["status"] == "uncertain"


def test_compare_and_abstain():
    assert key(dict(sample(),type="multiple"),"B、A") == "AB"
    assert key(dict(type="judge"),"正确") == key(dict(type="judge"),"√")
    assert key(dict(type="judge",options=["A. 错","B. 对"]),"A") == "错"
    for prediction, unsure in [("C",False),("AB",False),("AA",False),("B",True),("",False)]:
        client = Mock()
        client.predict_answer.return_value = (dict(answer=prediction,reason="疑点",uncertain=unsure),{})
        result = inspect_answer(client,sample())
        assert result["status"] == "uncertain" and not result["suggested"]


def test_batch_resume_decide_and_recheck(tmp_path):
    path = str(tmp_path/"checks.db")
    bridge = ReviewBridge(path)
    with DatabaseManager(path) as db:
        sid = db.create_question_set("合成","","json",[sample(),dict(sample(),id="2"),
            dict(sample(),id="3",type="fill",answer=[["甲"]],options=[])])
        db.conn.execute("UPDATE imported_questions SET pipeline_status='generated',review_status='approved',explanation='旧解析'")
        db.conn.commit()
        plan = bridge.api_check_answers(sid)
        assert plan["count"] == 2 and plan["skipped"] == 1 and not db.active_job_count()
        with pytest.raises(ValueError):
            bridge.api_check_answers(sid,question_ids=[1],consent=True,token=plan["token"])
        jid = bridge.api_check_answers(sid,consent=True,token=plan["token"])["job_id"]
        job = db.get_job(jid)
        client = Mock()
        prediction = dict(answer="B",reason="模拟",uncertain=False),{"promptTokens":12}
        client.predict_answer.side_effect = [prediction,RuntimeError("中断"),prediction]
        with pytest.raises(RuntimeError):
            run_checks(db,client,job,JobControl(db,jid))
        assert "不同 2" in run_checks(db,client,job,JobControl(db,jid))
        assert client.predict_answer.call_count == 3
        assert bridge.api_list(sid, pipeline_status="answer_doubt")["total"] == 2
        assert bridge.api_check_answers(sid)["count"] == 0
        assert bridge.api_check_answers(sid,[1],single=True)["count"] == 1
        record = bridge.api_open(1)
        assert record["raw"]["answer"] == "A" and record["review_status"] == "approved"
        token = record["answerCheck"]["token"]
        with pytest.raises(ValueError):
            bridge.api_decide_answer(1,token,True)
        db.update_job(jid,status="completed")
        with pytest.raises(ValueError):
            bridge.api_decide_answer(1,"stale",True)
        bridge.api_decide_answer(1,token,True)
        updated = db.get_imported_question(1)
        assert updated["raw"]["answer"] == "B" and "正确答案：B" in updated["prompt_text"]
        assert not updated["raw"]["explanation"] and not updated["raw"]["mnemonic"]
        assert updated["pipeline_status"] == "queued" and updated["review_status"] == "pending"
        assert 1 not in [r["id"] for r in db.approved_questions(sid)]
        assert not db.active_job_count()
        assert "旧解析" in db.conn.execute("SELECT previous_json FROM answer_revisions").fetchone()[0]
        bridge.api_decide_answer(2,bridge.api_open(2)["answerCheck"]["token"],False)
        assert db.get_imported_question(2)["raw"]["answer"] == "A"
        assert bridge.api_list(sid, pipeline_status="answer_doubt")["total"] == 0
        assert bridge.api_list(sid, pipeline_status="answer_changed")["total"] == 1

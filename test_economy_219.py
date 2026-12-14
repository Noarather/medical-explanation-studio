import json
from unittest.mock import Mock
import pytest

from answer_check import check_generated, decide
from auto_review import run
from db_manager import DatabaseManager
from generation_executor import rerank_budget, route_generation
from llm_client import LLMRequestError
from structured_models import BookLesson, unpack_lesson
from test_answer_check import sample
from test_teaching_prompts import EVIDENCE, ScriptedLLM


def lesson(verdict="A"):
    return dict(verdict=verdict, core="选甲。", basis="甲对应乙，丙对应丁。",
                contrast=["甲与丙","范围不同"], briefExplanation="甲对应乙。",
                tags=["结构甲"], knowledgePoints=["先区分适用范围。"],
                evidenceExcerpts=[dict(evidenceId="E1",excerpt="结构甲具有功能乙。",supportsOptions=["A"])])


def test_compact_book_and_general():
    raw = lesson()
    general = dict(raw)
    del general["evidenceExcerpts"]
    llm = ScriptedLLM([json.dumps(raw),json.dumps(general)])
    question = "合成题\nA.甲\nB.乙\n正确答案：A"
    book = llm.generate_explanation_package(question, EVIDENCE)
    assert book["explanationMeta"]["evidence"][0]["supportedClues"] == ["选项 A"]
    assert [b["section"] for b in book["explanationBlocks"]] == ["analysis","answerBasis","pitfalls"]
    assert book["explanationBlocks"][2]["rows"] == [["甲与丙","范围不同"]]
    other = llm.generate_fallback_package(question)
    assert len(other["explanationBlocks"]) == 2 and "甲对应乙" in other["explanation"]
    assert all("mnemonicSelections" not in p and "参考答案：A" in p for p in llm.prompts)
    assert "evidenceExcerpts" not in llm.prompts[1]
    assert len(llm.prompts) == 2


def test_compact_repair_and_strict_contract():
    with pytest.raises(ValueError):
        unpack_lesson(dict(lesson(),unapproved="unknown"),BookLesson)
    llm = ScriptedLLM([json.dumps(dict(lesson(),contrast=["一列"])),json.dumps(lesson())])
    result = llm.generate_explanation_package("题干", EVIDENCE)
    assert len(llm.prompts)==2 and result["explanationMeta"]["requestCount"]==2


def test_single_request_agreement_and_abstention():
    client = Mock()
    pkg = {"_verdict":"A"}
    check_generated(client, {"raw":sample()}, pkg)
    assert not pkg
    for verdict in ["?","C","AB"]:
        pkg = {"_verdict":verdict}
        check_generated(client, {"raw":sample()}, pkg)
        assert pkg["_answerCheck"]["status"] == "uncertain"
    client.predict_answer.assert_not_called()


@pytest.mark.parametrize("second,status", [("A","uncertain"),("B","different")])
def test_conflict_atomic_save_no_auto_approval(tmp_path, second, status):
    with DatabaseManager(str(tmp_path/"lesson.db")) as db:
        sid = db.create_question_set("样本","","json",[sample()])
        row = db.queued_questions(sid)[0]
        llm = ScriptedLLM([json.dumps(lesson("B")),json.dumps(dict(answer=second,reason="模拟",uncertain=False))])
        pkg = llm.generate_explanation_package(row["prompt_text"],EVIDENCE)
        check_generated(llm,row,pkg)
        assert len(llm.prompts)==2 and "参考答案：A" not in llm.prompts[1] and "旧解析" not in llm.prompts[1]
        assert pkg["_answerCheck"]["status"] == status
        db.save_generated_result(row["id"],"generated","textbook",.9,pkg["explanation"],EVIDENCE,package=pkg)
        assert run(db,sid)["approved"] == 0
        assert db.count_questions_global(sid,pipeline_status="answer_doubt")==1
        current = db.get_imported_question(row["id"])
        assert current["review_status"] == "pending" and current["raw"]["answer"] == "A"
        decide(db,row["id"],pkg["_answerCheck"]["token"],False)
        assert run(db,sid)["approved"] == 0
        good = ScriptedLLM([json.dumps(lesson())]).generate_explanation_package(row["prompt_text"], EVIDENCE)
        check_generated(llm,row,good)
        db.save_generated_result(row["id"],"generated","textbook",.9,good["explanation"],EVIDENCE,package=good)
        assert db.get_imported_question(row["id"])["review_status"] == "approved"


def test_billing_and_opt_out():
    client = Mock(verify_conflicts=False)
    pkg = {"_verdict":"B"}
    check_generated(client, {"raw":sample()}, pkg)
    client.predict_answer.assert_not_called()
    assert not pkg["_answerCheck"]["suggested"]
    client.verify_conflicts=True
    client.predict_answer.side_effect=LLMRequestError("欠费",status_code=402)
    pkg = {"_verdict":"B"}
    check_generated(client, {"raw":sample()}, pkg)
    assert pkg["_verificationError"].billing_error and pkg["_answerCheck"]["status"]=="uncertain"


def test_experiments_guard_complexity_and_scope():
    q=dict(raw=dict(sample(),caseInfo="",options=["A.结构甲","B.结构乙"]))
    candidates=[dict(score=.9-i*.012,pdf_page=i+1,library_id=1,text="结构甲") for i in range(20)]
    assert rerank_budget(q,candidates,20)==12
    assert rerank_budget(dict(q,answer_doubt=True),candidates,20)==20
    assert rerank_budget(dict(raw=sample()),candidates,20)==20
    candidates[-1]["library_id"]=2
    assert rerank_budget(q,candidates,20)==20
    ret=dict(evidence_grade="B",matched_chunks=candidates[:1])
    assert route_generation(q,ret,{}).thinking
    assert not route_generation(q,ret,{"economy_routing":True}).thinking
    assert route_generation(dict(q,answer_doubt=True),ret,{"economy_routing":True}).thinking

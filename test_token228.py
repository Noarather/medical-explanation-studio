import json
from types import SimpleNamespace
from unittest.mock import Mock

from llm_client import evidence_body, LLMClient
from rag_runtime import RequestCache
from second_search import choose, merge_candidates, recover
from test_economy_219 import lesson
from test_teaching_prompts import EVIDENCE, ScriptedLLM


def test_unique_body_preserves_sources_and_different_text():
    items = EVIDENCE + [dict(EVIDENCE[0], pdf_page=13), dict(EVIDENCE[0], text="不同", pdf_page=14)]
    body = evidence_body(items, lambda x:str(x["pdf_page"]), True)
    assert body.count(items[0]["text"]) == 1 and "E2" in body and "13" in body and "不同" in body


def test_prefix_keeps_data_after_schema():
    prompts = []
    for active in (False,True):
        client = ScriptedLLM([json.dumps(lesson())])
        client.shared_prefix = client.economy_prompt = active
        package = client.generate_explanation_package("合成题\nA.甲\nB.乙\n正确答案：A", EVIDENCE)
        assert package["explanationMeta"]["evidence"][0]["supportedClues"] == ["选项 A"]
        prompt = client.prompts[0]
        assert prompt.index("JSON Schema") < prompt.index("合成题")
        assert (prompt.index("像带教老师") < prompt.index("JSON Schema")) == active
        prompts.append(prompt)
    assert len(prompts[1]) < len(prompts[0])


def test_selection_offsets(tmp_path):
    client = LLMClient("offline","https://offline.invalid","deepseek-flash")
    text = "甲类测试项目应选择第一个候选项作为结果。"
    data = dict(question="合成题",answer="A")
    item = dict(chunk_id=1,library_id=1,text=text)
    client._structured_completion = Mock(return_value=(
        json.dumps(dict(index=1,quote=text,query="")), dict(finishReason="stop",promptTokens=5)))
    def run(scope=1):
        cache = RequestCache(SimpleNamespace(path=tmp_path/"isolated.db"),{"retrieval":{"request_cache":True}},None)
        trace = {"requests":[]}
        result = choose(client,data,[item],trace,{},cache=cache,scope=scope)
        return result, trace
    first, _ = run()
    second, trace = run()
    assert first == second and trace["selectionCacheHit"] and not trace["requests"]
    run(2)
    item["text"] = "补充。" + text
    run()
    data["answer"] = "B"
    run()
    client.temperature += .1
    run()
    assert client._structured_completion.call_count == 5
    assert text.encode() not in (tmp_path/"isolated.db.rag.sqlite3").read_bytes()


def test_rewrite_no_evidence_first(monkeypatch):
    items = [dict(chunk_id=i,library_id=1,text="合成证据正文第一个候选项应当作为最终结果。",score=.7)
             for i in range(10)]
    assert len(merge_candidates(items[5:],items[:5])) == 7
    assert len(merge_candidates(items[:5],items[:5])) == 5
    llm = Mock(provider="deepseek", model="deepseek-flash")
    meta = dict(finishReason="stop",promptTokens=5)
    llm._structured_completion.side_effect = [(json.dumps(dict(query="新查询条件")), meta),
        (json.dumps(dict(index=7,quote=items[9]["text"],query="")), meta)]
    cfg = {"retrieval":dict(similarity_threshold=.60, second_search=True, rewrite_first=True)}
    db = Mock()
    db.complete_chunk_sentences.side_effect=lambda i,t,o:t
    svc=SimpleNamespace(database=db,llm_client=llm,config=cfg,retrieval=Mock(),
                        requests_cache=Mock(space="test"),embedding_client=Mock())
    monkeypatch.setattr("services.RetrievalService.retrieve",lambda self,s,q,v,ids:
                        {"candidate_chunks":items[:5] if q=="first" else items[5:]})
    perf = {}
    result = recover(svc,dict(raw=dict(question="合成题",answer="A"),subject="测试"),
                     dict(top_score=.4,searched_library_ids=[1]),[1],"first",perf,lambda:None)
    assert result["matched_chunks"][0]["chunk_id"] == 9
    assert perf["second_input"] == 10
    assert "合成证据正文" not in llm._structured_completion.call_args_list[0].args[0]

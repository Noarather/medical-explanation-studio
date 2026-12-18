from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from llm_client import LLMClient, LLMRequestError, ExplanationPackageError
from test_teaching_prompts import payload, EVIDENCE
from test_generation_acceleration import FakeDatabase, config
from services import GenerationService
from reranker_client import RerankResult


def response(body, reason="stop", refusal=None):
    return NS(id="test", model="deepseek-flash", usage=NS(completion_tokens=100),
              choices=[NS(message=NS(content=body, refusal=refusal), finish_reason=reason)])


def client(*responses):
    llm = LLMClient("fake", "https://api.deepseek.com", "deepseek-flash")
    llm.compact_output = False
    llm.client = Mock()
    llm.client.chat.completions.create.side_effect = responses
    return llm


def run(llm):
    return llm.generate_explanation_package("合成题", EVIDENCE, route=NS(thinking=True))


def test_empty_recovers_once():
    llm = client(response(None, "length"), response(payload()))
    trace = run(llm)["explanationMeta"]["generationTrace"]
    assert [r["thinking"] for r in trace] == [True, False]
    assert trace[0]["finishReason"] == "length" and trace[0]["completionTokens"] == 100
    assert llm.client.chat.completions.create.call_count == 2


def test_no_third_request():
    llm = client(response(""), response(None))
    with pytest.raises(ExplanationPackageError, match="未返回可用文本") as err:
        run(llm)
    assert len(err.value.request_meta["requests"]) == 2
    assert llm.client.chat.completions.create.call_count == 2


@pytest.mark.parametrize("reason,refusal", [("content_filter", None), ("stop", "refused")])
def test_no_filter_retry(reason, refusal):
    llm = client(response(None, reason, refusal))
    with pytest.raises(LLMRequestError):
        run(llm)
    assert llm.client.chat.completions.create.call_count == 1


@pytest.mark.parametrize("path,page,doubt,recovered", [
    ("a.pdf", 1, False, True), ("b.pdf", 1, False, False),
    ("a.pdf", 2, False, False), ("a.pdf", 1, True, False),
])
def test_page_gate(path, page, doubt, recovered):
    rank = Mock()
    rank.rerank.return_value = RerankResult({0:.72,1:.83},"test","r",10,1)
    svc = GenerationService(FakeDatabase([]),config(),None,None,rank)
    result = svc._finalize_retrieval(dict(prompt_text="query",answer_doubt=doubt),
        dict(required_threshold=.6,candidate_chunks=[
            dict(chunk_id=1, source_path=path, pdf_page=page, text="甲", score=.62),
            dict(chunk_id=2, source_path="a.pdf", pdf_page=1, text="乙", score=.56)]))
    assert result["is_matched"] == recovered
    if recovered:
        assert result["retrieval_trace"]["samePageRecovery"]
        assert len(result["matched_chunks"]) == 1 and result["top_score"] == .62

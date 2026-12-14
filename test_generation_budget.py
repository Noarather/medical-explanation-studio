import json
from unittest.mock import Mock

from db_manager import DatabaseManager
from generation_executor import ExplanationResult
from llm_client import LLMClient, relevant_tags
from services import GenerationService, _BatchTags, _performance, _record_usage
from structured_models import ExplanationPackageResponse, generation_schema, prompt_schema
from test_generation_acceleration import FakeDatabase, FakeEmbedding, FakeRetrieval, DelayedLLM, questions, config
from worker import usage_summary


def test_hints_match_late_labels_without_dropping_short_catalog():
    labels = [f"不相关标签{i}" for i in range(300)] + ["慢性炎症", "影像鉴别"]
    assert relevant_tags(labels, "慢性炎症", ["影像鉴别"]) == ["慢性炎症", "影像鉴别"]
    assert relevant_tags(labels[:20], "", []) == labels[:20]
    assert len(relevant_tags(labels, "不相关标签", [])) == 24
    package = LLMClient._normalize_package({
        "tags":["影像鉴别"], "briefExplanation":"简析",
        "explanationBlocks":[{"section":"answerBasis","type":"paragraph","text":"正文"},
            {"section":"pitfalls","type":"table","columns":["选项","理由"],"rows":[["甲","区别"]]}]
    }, [], labels, mode="general_knowledge")
    assert package["tags"] == ["影像鉴别"]
    assert "影像鉴别" not in relevant_tags(labels, "完全不同题干", ["其他内容"])


def test_interleaved_files_keep_library_and_profile_scope(tmp_path):
    with DatabaseManager(str(tmp_path / "scope.db")) as db:
        for name in ["a.pdf","b.pdf"]:
            (tmp_path / name).write_bytes(b"pdf")
        a, b = [db.add_library(x, "科目", str(tmp_path / x)) for x in ["a.pdf","b.pdf"]]
        for i, lib in enumerate([a,b,a]):
            file = db.upsert_file_metadata(lib, str(tmp_path / str(i)), str(i), 1, i+1, str(i))
            db.replace_file_content(file, lib,
                [{"page_number":1,"text":"关键词","extraction_method":"text"}],
                [{"page_number":1,"chunk_index":0,"chunk_text":str(i),"search_text":"关键词",
                  "embedding":[1.,0.],"extraction_method":"text"}])
            db.set_file_index_profile(file, {}, str(i))
        def search(ids, fingerprint=""):
            return {x["chunk_text"] for x in db.search_chunks("科目", "关键词",
                    index_fingerprint=fingerprint,library_ids=ids)}
        assert search([a]) == {"0","2"}
        assert search([a],"2") == {"2"}
        assert search([a,b]) == {"0","1","2"}
        assert search([]) == set()
        db.deactivate_library(b)
        assert search(None) == {"0","2"}


def test_prompt_schema_preserves_validation_and_title_field():
    def stripped(pairs):
        return {k:v for k,v in pairs if k != "title" or not isinstance(v,str)}
    old = prompt_schema(ExplanationPackageResponse)
    new = generation_schema(ExplanationPackageResponse)
    assert len(new) < len(old)
    assert json.loads(old, object_pairs_hook=stripped) == json.loads(new)
    assert '"title":{' in new


def test_tag_writes_immediate_catalog_batched():
    db = Mock(spec=DatabaseManager)
    batch = _BatchTags(db,"set")
    for i in range(101):
        batch.save({"id":i,"subject":"科目"}, write_tags=True)
    assert db.save_generated_result.call_count == 101
    assert db.save_generated_result.call_args.kwargs["defer_tag_sync"]
    db.sync_question_tags.assert_called_once_with("set","科目")
    batch.flush()
    batch.flush()
    assert db.sync_question_tags.call_count == 2


def test_reuse_identical_query_not_final_answer():
    rows = questions(11)
    for row in rows:
        row["raw"] = {"question":"同一主检索", "type":"A1"}
    db, emb = FakeDatabase(rows), FakeEmbedding()
    service = GenerationService(db, config(), emb, DelayedLLM(0))
    service.retrieval = FakeRetrieval()
    result = service.generate_set("set")
    assert result["generated"] == 11
    assert result["performance"]["vector_reuses"] == 1
    assert len(emb.calls) == 1 and len(db.writes) == 11


def test_usage_counts_failed_repairs_once():
    perf = _performance()
    _record_usage(perf, ExplanationResult({}, {}, error="invalid",generation_trace=[
        dict(promptTokens=90, cachedPromptTokens=50, completionTokens=8),
        dict(promptTokens=10, completionTokens=2, compactRegeneration=True)]))
    summary = usage_summary({"performance":perf})
    assert "输入 100 / 输出 10" in summary and "50.0%" in summary and "重生成 12" in summary

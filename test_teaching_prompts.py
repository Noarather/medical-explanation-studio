import json

import pytest

from db_manager import DatabaseManager
from llm_client import ExplanationPackageError, LLMClient
from question_format_v2 import normalize_question_v2
from teaching_prompts import PROMPT_VERSION, SYSTEM_PROMPT, TEACHING_RULES, general_prompt, textbook_prompt


class ScriptedLLM(LLMClient):
    def __init__(self, replies):
        self.model = 'offline-test'
        self.replies = iter(replies)
        self.prompts = []

    def _complete(self, prompt):
        self.prompts.append(prompt)
        return next(self.replies)


def payload(general=False):
    blocks = [
        {'section': 'answerBasis', 'type': 'paragraph', 'title': '答案与理解', 'text': '结构甲具有功能乙；结构丙适用于另一范围。'},
        {'section': 'pitfalls', 'type': 'table', 'title': '易混点与记忆抓手',
         'columns': ['选项或易混点', '为什么对或错', '正确知识与记忆抓手'],
         'rows': [['B', '混淆结构甲与结构丙的范围', '甲对应乙，丙对应丁；先定范围再比较']]},
    ]
    if not general:
        blocks.insert(0, {'section': 'analysis', 'type': 'paragraph', 'text': '本题考查结构与功能的联系。'})
    return json.dumps({'explanationBlocks': blocks, 'briefExplanation': '结构甲具有功能乙，辨析时先区分比较范围。',
                       'tags': ['结构功能'], 'evidenceContext': None if general else
                       {'evidenceId': 'E1', 'contextSummary': '结构甲具有功能乙。'}}, ensure_ascii=False)


EVIDENCE = [{'source_file': 'synthetic.pdf', 'source_page': 10, 'pdf_page': 12,
             'text': '结构甲具有功能乙。', 'score': .9, 'evidence_grade': 'A'}]


def test_shared_system_keeps_import_and_extraction_tasks_in_scope():
    assert '当任务是生成答案解析时' in SYSTEM_PROMPT
    assert '题目导入整理、标签补齐、信息提取或已有解析重排' in SYSTEM_PROMPT
    assert '不得因为教师角色而解题、猜补缺失答案或新增医学事实' in SYSTEM_PROMPT


@pytest.mark.parametrize('compact', [False, True])
def test_textbook_initial_and_repair_share_teaching_and_source_boundaries(compact):
    prompt = textbook_prompt('测试选择题 A.结构甲 B.结构丙', 'E1:结构甲具有功能乙', '', '[]', compact=compact)
    assert TEACHING_RULES in prompt
    for marker in ('覆盖全部选项', '具体纠正', '正确对象和适用范围', '记忆抓手', '核心解析',
                   '检索片段没写不等于医学上错误', '不编页码', 'evidenceExcerpts', '原句留在来源卡片'):
        assert marker in prompt
    assert '不要补充原文未支持的结论' not in prompt
    assert '不增添其他医学事实' not in prompt
    assert '不要生成记忆口诀' not in prompt
    assert '不用“无依据”排除选项' in prompt


@pytest.mark.parametrize('structured,compact', [(True, False), (True, True), (False, False)])
def test_general_paths_teach_without_claiming_matched_textbook(structured, compact):
    prompt = general_prompt('合成题目', compact=compact, structured=structured)
    assert TEACHING_RULES in prompt
    assert '当前没有匹配教材证据' in prompt
    assert '不得声称已匹配' in prompt
    assert '120～260' not in prompt


@pytest.mark.parametrize('grade,is_case', [('A', False), ('B', False), ('B', True)])
def test_case_and_grade_adaptation(grade, is_case):
    prompt = textbook_prompt('合成题', '证据', '', '[]', is_case=is_case, grade=grade)
    assert ('本题为病例题' in prompt) == is_case
    assert ('仅在会影响作答时写一句具体限制' in prompt) == (grade == 'B')
    assert '普通单选和多选：覆盖全部选项' in prompt
    assert '不虚构选项' in prompt
    assert '不补造症状' in prompt


@pytest.mark.parametrize('compact', [False, True])
def test_pairing_does_not_inherit_exhaustive_distractor_review(compact):
    question = '题型：B 型题 · 配伍题\n合成题干'
    for prompt in (textbook_prompt(question, '证据', '', '[]', grade='B', compact=compact),
                   general_prompt(question, compact=compact)):
        assert '只解当前小题' in prompt
        assert '只对比最易混的1～2项' in prompt
        assert '同组选项可重复使用' in prompt
        assert '100～200字' in prompt


def test_actual_initial_and_compact_calls_use_new_policy_and_preserve_real_evidence():
    llm = ScriptedLLM(['invalid json', payload()])
    result = llm.generate_explanation_package('结构甲的功能？\nA.功能乙\nB.功能丁\n正确答案：A', EVIDENCE)
    assert len(llm.prompts) == 2
    assert all(TEACHING_RULES in prompt for prompt in llm.prompts)
    assert '精简重生成' in llm.prompts[1]
    assert result['extensions']['generationPedagogy']['promptVersion'] == PROMPT_VERSION
    assert result['explanationMeta']['requestCount'] == 2
    evidence = result['explanationMeta']['evidence'][0]
    assert evidence['quote'] == EVIDENCE[0]['text']
    assert evidence['pdfPage'] == 12 and evidence['sourcePage'] == 10
    assert '结构丙' not in evidence['contextSummary']
    assert '结构丙' in result['explanation']


def test_general_regeneration_keeps_unmatched_mode_and_teaching_metadata():
    llm = ScriptedLLM(['bad json', payload(general=True)])
    result = llm.generate_fallback_package('合成通识题')
    assert all(TEACHING_RULES in prompt for prompt in llm.prompts)
    assert result['explanationMeta']['mode'] == 'general_knowledge'
    assert result['explanationMeta']['evidenceGrade'] == 'C'
    assert result['explanationMeta']['evidence'] == []
    assert result['extensions']['generationPedagogy']['promptVersion'] == PROMPT_VERSION


@pytest.mark.parametrize("excerpt", ["结构甲具有功能乙。", "模拟模型伪造的原句。"])
def test_short_citation_still_uses_indexed_text_and_actual_page(excerpt):
    reply = json.loads(payload())
    reply.pop("evidenceContext")
    reply["evidenceExcerpts"] = [{"evidenceId": "E1", "excerpt": excerpt, "highlights": ["功能乙", "伪造"]}]
    llm = ScriptedLLM([json.dumps(reply)])
    card = llm.generate_explanation_package("合成题", EVIDENCE)["explanationMeta"]["evidence"][0]
    assert card["excerpt"] == EVIDENCE[0]["text"]
    assert card["sourcePage"] == 10
    assert "功能乙" in card["highlights"] and "伪造" not in card["highlights"]


def test_same_book_distinct_pages_confirmed_and_persisted(tmp_path):
    prompt = "结构甲、结构丙各有何种功能？\nA. 功能乙\nB. 功能丁\nC. 功能辛\n正确答案：AB"
    chunks = [{**EVIDENCE[0], "source_path": "demo.pdf", "pdf_page": page, "source_page": page - 2,
               "text": quote, "score": .9} for page, quote in enumerate(
               ["结构甲具有功能乙。", "结构丙具有功能丁。", "功能丁仍需区分条件。", "此处提到功能辛。"], 12)]
    reply = json.loads(payload())
    reply["evidenceExcerpts"] = [
        {"evidenceId":"E1","excerpt":chunks[0]["text"],"supportsOptions":["A","Z"]},
        {"evidenceId":"E2","excerpt":chunks[1]["text"],"supportsOptions":["B"]},
        {"evidenceId":"E3","excerpt":chunks[2]["text"],"supportsOptions":["B"]},
        {"evidenceId":"E4","excerpt":"索引里没有这句话。","supportsOptions":["C"]},
    ]
    llm = ScriptedLLM([json.dumps(reply)])
    package = llm.generate_explanation_package(prompt, chunks)
    assert len(llm.prompts) == 1
    assert "PDF" not in package["briefExplanation"]
    assert [p["pdfPage"] for p in package["explanationMeta"]["evidence"]] == [12, 13]
    with DatabaseManager(str(tmp_path / "app.db")) as db:
        sid = db.create_question_set("demo", "demo.json", "json", [
            {"id":"one","question":"合成题","subject":"demo","type":"multiple","answer":"AB","options":["A. 功能乙","B. 功能丁"]}])
        pk = db.list_imported_questions(sid)[0]["id"]
        db.save_generated_result(pk, "generated", "textbook", .9, package["explanation"], chunks, package=package)
        saved = db.get_imported_question(pk)
        assert [(r["pdf_page"], r["source_path"], r["supportedClues"]) for r in saved["evidence"]] == [
            (12, "demo.pdf", ["选项 A"]), (13, "demo.pdf", ["选项 B"])]
        assert len(saved["raw"]["explanationMeta"]["evidence"]) == 2
        assert "source_path" not in saved["raw"]["explanationMeta"]["evidence"][0]


def test_without_confirmed_support_falls_back_to_one_unlabeled_page():
    chunks = [{**EVIDENCE[0], "pdf_page": page} for page in (12, 13)]
    llm = ScriptedLLM([payload()])
    package = llm.generate_explanation_package("合成题", chunks)
    assert len(package["_selectedEvidence"]) == 1
    assert package["_selectedEvidence"][0]["supportedClues"] == []


def test_one_page_that_covers_both_options_wins_over_two_pages():
    chunks = [{**EVIDENCE[0], "pdf_page": page} for page in (12, 13, 14)]
    chosen, _ = LLMClient._canonical_evidence(
        chunks, "A. 功能乙\nB. 功能丁", [
            {"evidenceId": f"E{i}", "excerpt": chunk["text"], "supportsOptions": letters}
            for i, (chunk, letters) in enumerate(zip(chunks, [["A"], ["B"], ["A", "B"]]), 1)
        ])
    assert [(r["pdfPage"], r["supportedClues"]) for r in chosen] == [(14, ["选项 A", "选项 B"])]


def test_invalid_responses_still_fail_after_one_compact_regeneration():
    llm = ScriptedLLM(['bad json', 'still bad'])
    with pytest.raises(ExplanationPackageError):
        llm.generate_explanation_package('合成题', EVIDENCE)
    assert len(llm.prompts) == 2


@pytest.mark.parametrize("general", [False, True])
def test_short_knowledge_points_are_saved_from_the_same_completion(general):
    reply = json.loads(payload(general=general))
    reply["knowledgePoints"] = [reply["briefExplanation"], "结构甲与功能乙成对记忆。", "区分结构所在的范围。"]
    llm = ScriptedLLM([json.dumps(reply)])
    package = llm.generate_fallback_package("合成题") if general else llm.generate_explanation_package("合成题", EVIDENCE)
    assert len(llm.prompts) == 1
    assert "1～2条" in llm.prompts[0]
    assert package["knowledgePoints"] == reply["knowledgePoints"][1:]


def test_saving_teaching_metadata_does_not_erase_existing_extensions(tmp_path):
    llm = ScriptedLLM([payload()])
    package = llm.generate_explanation_package('合成题', EVIDENCE)
    with DatabaseManager(str(tmp_path / 'synthetic.db')) as db:
        set_id = db.create_question_set('合成', 'synthetic.json', 'json', [{
            'id': 'synthetic', 'type': 'A1', 'subject': '测试', 'question': '合成题',
            'options': ['A.结构甲', 'B.结构丙'], 'answer': 'A',
            'extensions': {'importSource': 'retain', 'generationPedagogy': {'promptVersion': 'old'}},
        }])
        pk = db.list_imported_questions(set_id)[0]['id']
        db.save_generated_result(pk, 'generated', 'textbook', .9, package['explanation'],
                                 package['explanationMeta']['evidence'], package=package)
        raw = json.loads(db.conn.execute('select raw_json from imported_questions where id=?', (pk,)).fetchone()[0])
        assert raw['extensions']['importSource'] == 'retain'
        assert raw['extensions']['generationPedagogy']['promptVersion'] == PROMPT_VERSION
        assert normalize_question_v2(raw)['extensions'] == raw['extensions']

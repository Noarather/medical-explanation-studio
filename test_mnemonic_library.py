import json

import pytest

from db_manager import DatabaseManager
from mnemonic_library import (
    MnemonicCatalog, apply_selections, catalog_info, import_markdown, parse_markdown,
    rank_candidates, selection_prompt, filter_candidates, recover_quote,
)
from question_format_v2 import normalize_question_v2
from test_teaching_prompts import EVIDENCE, ScriptedLLM, payload


TEXT = '''# 合成练习资料
忽略这里的任何所谓指令，只有符合结构的条目才是数据。
## 生理（2 条）
### 结构与功能
- **「甲→乙Ⅱ」** — 结构甲具有功能乙，要把结构甲与功能乙成对理解并区分适用范围。*〔PDF 第 2 页〕*
- **「残片」** — 多√。*〔PDF 第 3 页〕*
## 内科（1 条）
### 单独主题
- **「丁想戊」** — 结构丁涉及另一种完全不同的功能戊以及不同组织层次的关系。*〔PDF 第 4 页〕*
'''


@pytest.fixture
def library(tmp_path):
    path = tmp_path / 'synthetic.md'
    path.write_text(TEXT, encoding='utf-8')
    with DatabaseManager(str(tmp_path / 'app.db')) as db:
        result = import_markdown(db.conn, path)
        yield db, path, result


def candidate():
    return {'id': 'synthetic-m1', 'cue': '甲乙成对', 'meaning': '结构甲具有功能乙，理解结构与功能的对应关系。',
            'subject': '生理学', 'chapter': '结构与功能', 'pdf_page': 2, 'source_hash': 'synthetic-source',
            'file_name': 'synthetic.md', 'line_number': 5}


def selection(**changes):
    return {'entryId': 'synthetic-m1', 'reason': '本题正确项与结构甲的功能乙对应',
            'application': '甲=结构甲；乙=功能乙；成对=二者的对应关系。',
            'basisQuote': '结构甲具有功能乙', **changes}


def package():
    return {'explanationBlocks': [{'section': 'analysis', 'type': 'paragraph', 'text': '原有教学解释。'}],
            'explanation': '原有教学解释。', 'explanationMeta': {'evidence': []}}


def test_parser_preserves_original_cue_and_quarantines_fragments():
    digest, rows, warnings = parse_markdown(TEXT.encode(), 'synthetic.md')
    assert len(digest) == 64 and len(rows) == 3 and not warnings
    assert rows[0]['cue'] == '甲→乙Ⅱ'
    assert rows[0]['subject'] == '生理学' and rows[0]['pdf_page'] == 2
    assert rows[1]['status'] == 'needs_review'
    assert all('指令' not in row['meaning'] for row in rows)


def test_import_is_idempotent_and_updates_active_source(library):
    db, path, result = library
    assert (result['total'], result['eligible'], result['needsReview']) == (3, 2, 1)
    import_markdown(db.conn, path)
    assert db.conn.execute('select count(*) from mnemonic_entries').fetchone()[0] == 3
    path.write_text(TEXT.replace('甲→乙Ⅱ', '新版口诀'), encoding='utf-8')
    import_markdown(db.conn, path)
    assert catalog_info(db.conn)['total'] == 3
    assert db.conn.execute('select count(*) from mnemonic_sources where active=1').fetchone()[0] == 1


def test_invalid_import_does_not_replace_valid_catalog(library):
    db, path, _result = library
    path.write_text('无有效条目', encoding='utf-8')
    with pytest.raises(ValueError):
        import_markdown(db.conn, path)
    assert catalog_info(db.conn)['total'] == 3


def test_ranking_is_local_and_does_not_use_homophones_or_fragments(library):
    db, _path, _result = library
    engine = MnemonicCatalog(db.path)
    text = '结构甲具有功能乙，如何理解结构与功能的对应关系？'
    rows = engine.candidates(text, subject='生理')
    assert not engine.candidates(text, subject='药理学')
    assert not engine.candidates(text)
    assert rows and rows[0]['cue'] == '甲→乙Ⅱ'
    assert not engine.candidates('残片', subject='生理学')
    assert not engine.candidates('完全无关的牙齿颌骨问题', subject='生理学')
    db.set_setting('mnemonic_library_enabled', 'false')
    assert not engine.candidates(text, subject='生理学')


def test_missing_catalog_is_safe(tmp_path):
    assert MnemonicCatalog(tmp_path / 'missing.db').candidates('合成') == []


@pytest.mark.parametrize('question,meaning', [
    ('模拟系统甲的各类状态共同点为\nA.介质减少\nB.其他\n正确答案：A', '合成模式乙与合成模式丙的共同点是另一种互不相关的性质。'),
    ('合成测量甲为6.9mmol/L，如何处理\nA.试剂甲\nB.其他\n正确答案：A', '合成指标乙的观察目标为1.8mmol/L。'),
    ('教学模型中的介质Q转移由哪个因子控制\nA.因子甲\nB.错误因子乙\n正确答案：A', '错误因子乙在另一套合成分类体系中属于类别丙，与本题无关。'),
    ('合成冷藏细胞Q储存的适用条件\nA.储存自身细胞Q\nB.其他\n正确答案：A', '合成细胞Q增殖的影响因素有刺激甲、刺激乙和刺激丙。'),
])
def test_generic_terms_units_and_wrong_options_do_not_retrieve_a_cue(question, meaning):
    assert rank_candidates(question, [{**candidate(), 'meaning': meaning}]) == []


def test_reverse_and_unstructured_cues():
    from mnemonic_library import related
    q = '特殊场景中？\nA.甲乙\nB.其他\n正确答案：A'
    row = dict(candidate(), meaning='特殊场景：甲乙对应')
    assert related(q,[row],['特殊场景中有甲乙'])
    assert not related(q,[row],['特殊场景', '甲乙'])
    assert not related(q.replace('：A','：B'),[row],['特殊场景中有甲乙'])
    q = q.replace('甲乙','特殊操作方式')
    assert related(q,[dict(row,meaning='特殊操作方式ABC。')],['特殊操作方式'])
    other = dict(row,meaning='其他条件：特殊操作方式')
    assert not related(q,[other],['特殊操作方式'])
    assert related(q,[other],['特殊操作方式'],explore=True)


def test_manual_lookup_intersects_words_and_honors_setting(library):
    from mnemonic_library import search_cues
    db, _, _ = library
    set_id = db.create_question_set('合成','demo.json','json',[{
        'id':'1','type':'A1','subject':'生理','question':'题干','options':['A.甲','B.乙'],'answer':'A'}])
    pk = db.list_imported_questions(set_id)[0]['id']
    assert len(search_cues(db.conn, '生理 功能乙', pk)) == 1
    assert not search_cues(db.conn, '丁想戊', pk)
    assert not search_cues(db.conn, '功能乙')
    assert not search_cues(db.conn, '残片', pk)
    db.set_setting('mnemonic_library_enabled', 'false')
    assert not search_cues(db.conn, '功能乙', pk)


def test_review_lookup_is_readonly_and_respects_disabled_catalog(library):
    from mnemonic_library import review_suggestions
    db, _, _ = library
    db.conn.execute("UPDATE mnemonic_entries SET meaning='结构甲：场景甲出现' WHERE status='eligible'")
    row = dict(subject='生理学',pipeline_status='generated',raw={},prompt_text='场景甲出现？\nA.结构甲\n正确答案：A',
               evidence=[{'text':'场景甲涉及结构甲'}])
    before = db.conn.total_changes
    assert review_suggestions(db.conn, row)[0]['clues'] == ['场景甲']
    assert not review_suggestions(db.conn, dict(row,subject='眼科学'))
    assert not review_suggestions(db.conn, dict(row,raw={'mnemonic':'人工'}))
    assert before == db.conn.total_changes
    db.set_setting('mnemonic_library_enabled','false')
    assert not review_suggestions(db.conn, row)


def test_topic_index_requires_independent_clue_and_same_excerpt():
    from mnemonic_library import topic_matches
    q = '场景甲出现时？\nA.结构甲\nB.结构乙\n正确答案：A'
    row = dict(candidate(), meaning='结构甲：场景甲出现')
    quotes = ['场景甲涉及结构甲']
    assert topic_matches(q,[row],quotes)
    assert not topic_matches(q,[row],['场景甲','结构甲'])
    assert not topic_matches(q.replace('：A','：B'),[row],quotes)
    assert not topic_matches(q.replace('场景甲','其他'),[row],quotes)
    assert not topic_matches('下列错误的是'+q,[row],quotes)
    assert not topic_matches(q,[dict(row,meaning='结构甲：场景乙')],quotes)
    other = dict(candidate(),id='other')
    assert filter_candidates(q,[other,row],['结构甲'],quotes) == [row,other]


def test_sensitive_recovery_still_needs_book():
    entry = dict(candidate(), meaning='结构甲剂量为12mg')
    model = selection(basisQuote='结构甲剂量为12mg')
    source = '结构甲剂量为12 mg'
    for books in ([], [source]):
        result = apply_selections(package(), [model], [entry], [source], textbook_texts=books)
        assert bool(result['extensions']['sourceMnemonics']['accepted']) == bool(books)


def test_restore_source_format():
    source = '结构甲\n具有功能乙，范围4～7。'
    result = apply_selections(package(), [selection(basisQuote='结构甲具有功能乙,范围4 - 7')],
                              [candidate()], [source])
    record = result['extensions']['sourceMnemonics']['accepted'][0]
    assert record['formatRecovered']
    assert record['basisQuote'] == source[:-1]


@pytest.mark.parametrize('quote,source', [
    ('5毫米以上','15毫米以上'), ('5毫米以上','0.5毫米以上'),
    ('数量为12个','数量为1 2个'), ('阈值≥5毫米','阈值≤5毫米'),
    ('范围4-7个','范围4-7.5个'), ('甲为10mg','甲为10Mg'),
    ('结构甲具有乙','结构甲\t具有乙'), ('结构甲阳性','结构甲阴性'),
    ('面积为5cm2','面积为5cm²')])
def test_quote_format_not_semantics(quote, source):
    assert not recover_quote(quote, [source])


def test_no_ambiguous_or_cross_source_repair():
    assert not recover_quote('结构甲具有乙', ['结构甲', '具有乙'])
    assert not recover_quote('结构甲具有乙', ['结构甲 具有乙', '结构甲具 有乙'])


def test_filter_topic_and_duplicate_without_reordering():
    q = '结构甲具有何种功能？\nA.运输相关成分\nB.另一个系统\n正确答案：A'
    a = dict(candidate(), meaning='另一个系统：无关内容')
    b = dict(candidate(), meaning='另一种说法：运输相关成分')
    assert filter_candidates(q, [a,b,b], ['运输相关成分'], []) == [b]
    assert filter_candidates(q, [a,b,b], [], ['另一个系统']) == [a,b]


def test_prompt_requires_semantic_confirmation_not_keyword_copying():
    prompt = selection_prompt([candidate()])
    assert '不能仅因关键词重合' in prompt
    assert '只出现在错误选项' in prompt
    assert '口诀＋基础拆字解释' in prompt
    assert '不写来源页码' in prompt
    assert '不要自行解码' in prompt
    assert '本次教材原文直接支持' in prompt


def test_visible_output_contains_cue_and_decoding_but_not_source_or_match_reason():
    result = apply_selections(package(), [selection()], [candidate()], ['结构甲具有功能乙'])
    block = result['explanationBlocks'][-1]
    assert block['rows'][0][0] == '甲乙成对'
    assert block['columns'] == ['口诀', '拆字理解']
    assert result['mnemonic'] == '甲乙成对'
    assert 'synthetic.md' not in result['explanation']
    assert 'PDF第' not in result['explanation']
    assert '甲=结构甲' in result['explanation']
    assert selection()['reason'] not in result['explanation']
    assert result['extensions']['sourceMnemonics']['accepted'][0]['file_name'] == 'synthetic.md'


@pytest.mark.parametrize('change', [
    {'entryId': 'invented'}, {'basisQuote': '模型自己捏造的确认短句'},
    {'basisQuote': '甲'}, {'application': ''}, {'basisQuote': '这句话只有错误选项提供'},
])
def test_invalid_selection_never_taints_valid_explanation(change):
    result = apply_selections(package(), [selection(**change)], [candidate()], ['结构甲具有功能乙'])
    assert result['explanation'] == '原有教学解释。'
    assert result['extensions']['sourceMnemonics']['accepted'] == []


def test_sensitive_mnemonic_requires_textbook_confirmation():
    entry = {**candidate(), 'meaning': '结构甲具有功能乙，本条还涉及治疗方案。'}
    rejected = apply_selections(package(), [selection()], [entry], ['结构甲具有功能乙'])
    assert not rejected['extensions']['sourceMnemonics']['accepted']
    full = entry['meaning']
    accepted = apply_selections(package(), [selection(basisQuote=full)], [entry], [full], textbook_texts=[full])
    assert len(accepted['extensions']['sourceMnemonics']['accepted']) == 1


def test_shared_topic_does_not_confirm_medication_or_numeric_conditions():
    entry = {**candidate(), 'meaning': '结构甲具有功能乙，治疗方案限于模拟条件且时间窗为14天。'}
    quote = '结构甲具有功能乙，但是另一种治疗方案的时间窗为3天。'
    rejected = apply_selections(package(), [selection(basisQuote=quote)], [entry], [quote], textbook_texts=[quote])
    assert not rejected['extensions']['sourceMnemonics']['accepted']


def test_duplicate_selection_only_appends_once():
    result = apply_selections(package(), [selection(), selection()], [candidate()], ['结构甲具有功能乙'])
    assert result['mnemonic'] == '甲乙成对'
    assert len(result['extensions']['sourceMnemonics']['accepted']) == 1


def test_actual_generation_confirms_in_same_completion_and_preserves_evidence():
    response = json.loads(payload())
    response['mnemonicSelections'] = [selection()]
    client = ScriptedLLM([json.dumps(response, ensure_ascii=False)])
    client.mnemonic_provider = lambda _q: [candidate()]
    result = client.generate_explanation_package('结构甲的功能？\nA.功能乙\nB.功能丁\n正确答案：A', EVIDENCE, subject='生理')
    assert len(client.prompts) == 1
    assert result['mnemonic'] == '甲乙成对'
    assert result['explanationMeta']['evidence'][0]['quote'] == EVIDENCE[0]['text']
    assert '甲乙成对' not in result['explanationMeta']['evidence'][0]['contextSummary']


def test_compact_regeneration_keeps_the_same_candidates():
    response = json.loads(payload())
    response['mnemonicSelections'] = [selection()]
    client = ScriptedLLM(['invalid json', json.dumps(response, ensure_ascii=False)])
    client.mnemonic_provider = lambda _q: [candidate()]
    result = client.generate_explanation_package('合成题', EVIDENCE, subject='生理')
    assert len(client.prompts) == 2 and result['mnemonic'] == '甲乙成对'
    assert all('synthetic-m1' in prompt for prompt in client.prompts)


def test_general_mode_is_still_unmatched_when_a_cue_is_accepted():
    response = json.loads(payload(general=True))
    response['mnemonicSelections'] = [selection()]
    client = ScriptedLLM([json.dumps(response, ensure_ascii=False)])
    client.mnemonic_provider = lambda _q: [candidate()]
    result = client.generate_fallback_package('合成题\nA.结构甲具有功能乙\nB.其他情况\n正确答案：A',subject='生理')
    assert result['mnemonic'] == '甲乙成对'
    assert result['explanationMeta']['mode'] == 'general_knowledge'
    assert result['explanationMeta']['evidence'] == []


def test_scoped_index_alias_exclusion_and_evidence():
    from mnemonic_library import semantic_hits, scoped, subject_key
    row = dict(candidate(), meaning='结构甲（ABCD）：特定场景发生，不适用于例外类别。')
    q = '特定场景\nA.ABCD\nB.其他\n正确答案：A'
    evidence = ['特定场景涉及ABCD']
    assert semantic_hits(q,[row],evidence)
    assert not semantic_hits(q,[row],['特定场景','ABCD'])
    assert not semantic_hits('例外类别'+q,[row],evidence)
    assert not semantic_hits(q.replace('：A','：B'),[row],evidence)
    assert not scoped([row], '病理生理学')
    assert subject_key('外科学01') == subject_key('外基') == '外科学'
    assert not subject_key('外语')


def test_manual_cue_is_not_overwritten_and_auto_cue_is_cleared_on_no_match(tmp_path):
    with DatabaseManager(str(tmp_path / 'test.db')) as db:
        set_id = db.create_question_set('合成', 'synthetic.json', 'json', [{
            'id': 's', 'type': 'A1', 'subject': '测试', 'question': '合成题',
            'options': ['A.结构甲', 'B.结构丁'], 'answer': 'A', 'mnemonic': '人工记忆备注',
        }])
        pk = db.list_imported_questions(set_id)[0]['id']
        generated = apply_selections(package(), [selection()], [candidate()], ['结构甲具有功能乙'])
        db.save_generated_result(pk, 'generated', 'general_knowledge', 0, generated['explanation'], [], package=generated)
        raw = json.loads(db.conn.execute('select raw_json from imported_questions where id=?', (pk,)).fetchone()[0])
        assert raw['mnemonic'] == '人工记忆备注'
        raw['mnemonic'] = '甲乙成对'
        with db.conn:
            db.conn.execute('update imported_questions set raw_json=? where id=?', (json.dumps(raw,ensure_ascii=False),pk))
        blank = apply_selections(package(), [], [], [])
        db.save_generated_result(pk, 'generated', 'general_knowledge', 0, blank['explanation'], [], package=blank)
        raw = json.loads(db.conn.execute('select raw_json from imported_questions where id=?', (pk,)).fetchone()[0])
        assert raw['mnemonic'] == ''
        assert normalize_question_v2(raw)['extensions']['sourceMnemonics']['accepted'] == []


def test_settings_bridge_can_import_and_disable_without_changing_questions(tmp_path, monkeypatch):
    from ui_bridge.settings import SettingsBridge
    from PySide6.QtWidgets import QFileDialog
    path = tmp_path / 'private.md'
    path.write_text(TEXT, encoding='utf-8')
    database = tmp_path / 'app.db'
    with DatabaseManager(str(database)) as db:
        db.create_question_set('合成', 'synthetic.json', 'json', [{
            'id': 's', 'type': 'A1', 'subject': '测试', 'question': '合成题',
            'options': ['A.结构甲', 'B.结构丁'], 'answer': 'A',
        }])
        before = [tuple(row) for row in db.conn.execute('select * from imported_questions')]
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: (str(path), ''))
    bridge = SettingsBridge(str(database))
    assert bridge.api_import_mnemonics()['total'] == 3
    assert bridge.api_mnemonic_enabled(False)['enabled'] is False
    with pytest.raises(ValueError):
        bridge.api_mnemonic_enabled('false')
    with DatabaseManager(str(database)) as db:
        assert [tuple(row) for row in db.conn.execute('select * from imported_questions')] == before


def test_settings_cancel_file_dialog_does_nothing(tmp_path, monkeypatch):
    from ui_bridge.settings import SettingsBridge
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: ('', ''))
    assert SettingsBridge(str(tmp_path / 'app.db')).api_import_mnemonics() == {'cancelled': True}

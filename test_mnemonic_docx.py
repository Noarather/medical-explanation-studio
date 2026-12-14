import sqlite3

import pytest
from docx import Document

from db_manager import DatabaseManager
from mnemonic_library import catalog_info, import_catalog, parse_catalog, parse_markdown, review_warning


def make_document(path, *, missing=False, duplicate=False):
    doc = Document()
    doc.add_heading('生理｜3条', level=1)
    doc.add_heading('合成章节', level=2)
    doc.add_paragraph('001  短句口诀  [PDF 2页]')
    doc.add_paragraph('对应考点\u3000短而完整。')
    doc.add_paragraph('原页线索\u3000这一段需要原图核对，但不是该条的对应考点字段。')
    doc.add_paragraph(('001' if duplicate else '002') + '  图表口诀  [PDF 3页]  [原图核对]')
    if not missing:
        doc.add_paragraph('对应考点\u3000原图内的行列关系需要再确认。')
    doc.add_paragraph('003  数值口诀  [PDF 4页]')
    doc.add_paragraph('对应考点：模拟指标为7单位。')
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = '999 示例，不是正文条目'
    table.cell(0, 1).text = '不能追加到上一个考点'
    doc.save(path)


@pytest.mark.parametrize('meaning', ['短而完整。', '7单位。', '一、分类。', '模拟指标：≤0.5L。'])
def test_short_meaning_is_not_quarantined(meaning):
    data = f'## 生理\n### 合成\n- **「短句」** — {meaning}*〔PDF 第 1 页〕*\n'
    _digest, rows, warnings = parse_markdown(data.encode(), 'synthetic.md')
    assert rows[0]['status'] == 'eligible' and not warnings


@pytest.mark.parametrize('meaning,marker', [
    ('完整但需要原图核对。', ''), ('较长完整的内容仍待核对。', ''),
    ('这里的说明很完整。', '原图核对'), ('图表行列关系需核对。', ''),
])
def test_explicit_review_remains_paused(meaning, marker):
    assert review_warning('合成口诀', meaning, marker)


def test_already_checked_is_not_misread_as_pending():
    assert not review_warning('合成', '无需核对，含义已明确。', '原图已核对')


def test_docx_marker_does_not_misalign_the_following_meaning(tmp_path):
    path = tmp_path / 'synthetic.docx'
    make_document(path)
    _digest, rows, warnings = parse_catalog(path)
    assert len(rows) == 3 and not warnings
    assert [row['status'] for row in rows] == ['eligible', 'needs_review', 'eligible']
    assert rows[0]['meaning'] == '短而完整。'
    assert rows[1]['cue'] == '图表口诀'
    assert rows[2]['meaning'] == '模拟指标为7单位。'
    assert all('这一段' not in row['meaning'] and '999' not in row['meaning'] for row in rows)


@pytest.mark.parametrize('missing,duplicate', [(True, False), (False, True)])
def test_invalid_docx_does_not_deactivate_current_catalog(tmp_path, missing, duplicate):
    old = tmp_path / 'old.md'
    old.write_text('## 生理\n### 合成\n- **「旧口诀」** — 完整短句。*〔PDF 第 1 页〕*\n', encoding='utf-8')
    new = tmp_path / 'new.docx'
    make_document(new, missing=missing, duplicate=duplicate)
    with DatabaseManager(str(tmp_path / 'app.db')) as db:
        original = import_catalog(db.conn, old)
        with pytest.raises(ValueError):
            import_catalog(db.conn, new, replace_active=True)
        assert catalog_info(db.conn)['sources'][0]['sourceHash'] == original['sourceHash']


def test_replacement_is_atomic_and_keeps_inactive_history(tmp_path):
    old = tmp_path / 'old.md'
    old.write_text('## 生理\n### 合成\n- **「旧口诀」** — 完整短句。*〔PDF 第 1 页〕*\n', encoding='utf-8')
    new = tmp_path / 'new.docx'
    make_document(new)
    with DatabaseManager(str(tmp_path / 'app.db')) as db:
        original = import_catalog(db.conn, old)
        result = import_catalog(db.conn, new, replace_active=True)
        assert (result['total'], result['eligible'], result['needsReview']) == (3, 2, 1)
        assert result['sources'][0]['fileName'] == 'new.docx'
        assert db.conn.execute('select active from mnemonic_sources where source_hash=?', (original['sourceHash'],)).fetchone()[0] == 0
        assert db.conn.execute('select count(*) from mnemonic_entries').fetchone()[0] == 4
        import_catalog(db.conn, new, replace_active=True)
        assert db.conn.execute('select count(*) from mnemonic_entries').fetchone()[0] == 4


def test_insert_failure_rolls_back_the_old_source_switch(tmp_path):
    old = tmp_path / 'old.md'
    old.write_text('## 生理\n### 合成\n- **「旧口诀」** — 完整短句。*〔PDF 第 1 页〕*\n', encoding='utf-8')
    new = tmp_path / 'new.docx'
    make_document(new)
    with DatabaseManager(str(tmp_path / 'app.db')) as db:
        original = import_catalog(db.conn, old)
        db.conn.execute("CREATE TRIGGER reject_mnemonic_test BEFORE INSERT ON mnemonic_entries WHEN NEW.cue='图表口诀' BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
        db.conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            import_catalog(db.conn, new, replace_active=True)
        assert catalog_info(db.conn)['sources'][0]['sourceHash'] == original['sourceHash']
        assert db.conn.execute('select count(*) from mnemonic_sources').fetchone()[0] == 1


def test_same_source_reimport_applies_updated_review_policy(tmp_path):
    path = tmp_path / 'short.md'
    path.write_text('## 生理\n### 合成\n- **「短句」** — 完整。*〔PDF 第 1 页〕*\n', encoding='utf-8')
    with DatabaseManager(str(tmp_path / 'app.db')) as db:
        import_catalog(db.conn, path)
        with db.conn:
            db.conn.execute("UPDATE mnemonic_entries SET status='needs_review',warning='旧字数限制'")
        assert import_catalog(db.conn, path)['eligible'] == 1

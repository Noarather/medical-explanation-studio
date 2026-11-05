import json
from db_manager import DatabaseManager
from auto_review import run
from test_efficiency_workflow import generate


def approve_general(db):
    sid, ids = generate(db)
    pk = ids[0]
    db.conn.execute("UPDATE imported_questions SET retrieval_status='unmatched' WHERE id=?", (pk,))
    db.conn.commit()
    db.mark_question_viewed(pk)
    db.review_question(pk, 'approved', db.get_imported_question(pk)['explanation'])
    return sid,pk


def test_human_approval_survives_navigation_and_export_checks(tmp_path):
    path = tmp_path/'app.db'
    with DatabaseManager(path) as db:
        sid,pk = approve_general(db)
    for _ in range(3):
        with DatabaseManager(path) as db:
            assert run(db,sid)['revoked'] == 0
            assert db.get_imported_question(pk)['review_status'] == 'approved'
            assert db.approved_questions(sid)
            assert not db.list_questions_global(set_id=sid,pipeline_status='exceptions')
            assert db.dashboard_counts()['pending'] == 0


def test_restore_verified_v3_reversal_once(tmp_path):
    with DatabaseManager(tmp_path/'app.db') as db:
        sid,pk = approve_general(db)
        db.conn.execute("UPDATE imported_questions SET review_status='pending',reviewed_at=NULL WHERE id=?", (pk,))
        db.conn.execute("INSERT INTO review_actions(question_pk,action,note) VALUES(?,'pending','自动审核 v3：匹配／生成尚未全部成功，保留旧解析并归入异常或待完成状态')", (pk,))
        db.conn.commit()
        assert run(db,sid)['restored_manual'] == 1
        count = db.conn.execute('SELECT COUNT(*) FROM review_actions').fetchone()[0]
        assert run(db,sid)['restored_manual'] == 0
        assert db.conn.execute('SELECT COUNT(*) FROM review_actions').fetchone()[0] == count
        db.save_generation_failure(pk,'error','request failed')
        assert run(db,sid)['restored_manual'] == 0
        assert db.get_imported_question(pk)['review_status'] == 'pending'
        assert db.dashboard_counts()['generation_failed'] == 1
        assert db.dashboard_counts()['pending'] == 0


def test_do_not_restore_unverified_or_superseded_history(tmp_path):
    with DatabaseManager(tmp_path/'app.db') as db:
        sid,pk = approve_general(db)
        row = db.get_imported_question(pk)
        raw = row['raw'];raw['explanationMeta'].pop('reviewedAt',None)
        db.conn.execute("UPDATE imported_questions SET review_status='pending',raw_json=? WHERE id=?", (json.dumps(raw),pk))
        db.conn.execute("INSERT INTO review_actions(question_pk,action,note) VALUES(?,'pending','自动审核 v3：匹配／生成尚未全部成功')", (pk,))
        db.conn.commit()
        assert run(db,sid)['restored_manual'] == 0
        assert db.get_imported_question(pk)['review_status'] == 'pending'

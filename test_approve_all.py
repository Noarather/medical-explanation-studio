import pytest
from db_manager import DatabaseManager
from auto_review import run
from test_efficiency_workflow import generate, QUESTION


def test_approve_all_crosses_pages_preserves_scope_and_manual_decision(tmp_path):
    with DatabaseManager(tmp_path/'app.db') as db:
        sid,ids = generate(db,[{**QUESTION,'id':str(i)} for i in range(235)])
        other,others = generate(db)
        with db.conn:
            db.conn.execute("UPDATE imported_questions SET review_status='pending',retrieval_status='unmatched',match_score=.1")
            db.conn.execute("UPDATE imported_questions SET pipeline_status='error',generation_status='provider_error' WHERE id=?", (ids[-1],))
            db.conn.execute("UPDATE imported_questions SET explanation='' WHERE id=?", (ids[-2],))
        before = db.get_imported_question(ids[0])
        count = db.conn.execute('SELECT COUNT(*) FROM review_actions').fetchone()[0]
        assert db.approve_all_pending(sid) == {'approved':233,'skipped':2}
        assert db.get_imported_question(others[0])['review_status']=='pending'
        after = db.get_imported_question(ids[0])
        assert after['explanation']==before['explanation']
        assert after['viewed_at']==before['viewed_at']
        assert after['retrieval_status']=='unmatched'
        assert run(db,sid)['revoked']==0
        assert db.approve_all_pending(sid)=={'approved':0,'skipped':2}
        assert db.conn.execute('SELECT COUNT(*) FROM review_actions').fetchone()[0]==count+233


def test_approve_all_requires_selected_existing_set_and_is_atomic(tmp_path):
    with DatabaseManager(tmp_path/'app.db') as db:
        sid,ids = generate(db,[{**QUESTION,'id':str(i)} for i in range(3)])
        with pytest.raises(ValueError):db.approve_all_pending('')
        with pytest.raises(ValueError):db.approve_all_pending('missing')
        with db.conn:
            db.conn.execute("UPDATE imported_questions SET review_status='pending'")
            db.conn.execute(f"CREATE TRIGGER abort_batch BEFORE INSERT ON review_actions WHEN NEW.question_pk={ids[1]} BEGIN SELECT RAISE(ABORT,'test failure'); END")
        with pytest.raises(Exception,match='test failure'):db.approve_all_pending(sid)
        assert all(r['review_status']=='pending' for r in db.list_imported_questions(sid))

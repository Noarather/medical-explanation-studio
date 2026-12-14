import json
import sqlite3

from db_manager import DatabaseManager
from structured_models import prompt_schema, instructor_schema, ExplanationPackageResponse
from ui_bridge.jobs import JobRunner


def test_complete_only_proven_same_page_overlap():
    db = object.__new__(DatabaseManager)
    db.conn = sqlite3.connect(':memory:')
    db.conn.execute('create table chunks_v2(id, file_id, page_number,chunk_index,chunk_text)')
    text = 'abcdefgh断句。正文。断句ijklmnop'
    db.conn.executemany('insert into chunks_v2 values(?,?,?,?,?)', [
        (1,1,1,0,'前句。开头abcdefgh'),(2,1,1,1,text),(3,1,1,2,'ijklmnop结尾。别的话。')])
    assert db.complete_chunk_sentences(2,text,8) == '开头'+text+'结尾。'
    db.conn.execute('update chunks_v2 set page_number=2 where id=3')
    assert db.complete_chunk_sentences(2,text,8) == '开头'+text
    assert db.complete_chunk_sentences(2,'不同正文',8) == '不同正文'
    db.conn.close()


def test_schema_semantics_unchanged():
    assert json.loads(prompt_schema(ExplanationPackageResponse)) == instructor_schema(ExplanationPackageResponse)


def test_idle_job_ticks_do_not_reopen_or_rebroadcast(tmp_path):
    runner = JobRunner(str(tmp_path / 'jobs.db'))
    events = []
    runner.jobs_changed.connect(events.append)
    runner.start()
    try:
        runner.tick()
        assert len(events) == 1
        with DatabaseManager(runner._database_path) as db:
            jid = db.create_job('scan', 'test', {'library_id': 1})
            db.update_job(jid, status='paused')
        runner.tick()
        runner.tick()
        assert len(events) == 2 and json.loads(events[-1])['jobs'][0]['status'] == 'paused'
    finally:
        runner.shutdown()

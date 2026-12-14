from types import SimpleNamespace

import pytest

from db_manager import DatabaseManager
from generation_executor import FatalGenerationError
from llm_client import LLMRequestError
from provider_errors import is_billing_error
import worker


@pytest.mark.parametrize('status,text,expected', [
    (402, 'payment required', True),
    (400, 'Arrearage', True),
    (403, 'Insufficient Balance', True),
    (429, 'insufficient_quota', True),
    (429, 'rate limit exceeded', False),
    (401, 'invalid api key', False),
    (403, 'permission denied', False),
    (404, 'model missing', False),
    (503, 'service unavailable', False),
])
def test_classification(status, text, expected):
    error = LLMRequestError(text, status_code=status, retryable=True)
    assert is_billing_error(error) == expected
    if expected:
        assert error.fatal_global and not error.retryable


def test_billing_worker_pause_survives_restart_and_preserves_progress(tmp_path, monkeypatch):
    path = str(tmp_path / 'app.db')
    with DatabaseManager(path) as db:
        job = db.create_job('generate', 'Synthetic', {'set_id': 's'})
        db.update_job(job, current=5, total=10)
    monkeypatch.setattr(worker, 'runtime_config', lambda: {'database': {'path': path}})
    monkeypatch.setattr(worker, '_embedding', lambda *a: None)
    monkeypatch.setattr(worker, '_llm', lambda *a: None)

    def fail(*args, **kwargs):
        try:
            raise LLMRequestError('Insufficient Balance', status_code=402)
        except LLMRequestError as error:
            raise FatalGenerationError(str(error)) from error

    monkeypatch.setattr(worker, 'GenerationService', lambda *a: SimpleNamespace(generate_set=fail))
    assert worker.run_job(job) == 0
    with DatabaseManager(path) as db:
        db.recover_incomplete_jobs()
        row = db.get_job(job)
        assert row['status'] == 'paused' and row['control'] == 'pause'
        assert row['progress_current'] == 5
        assert 'API 欠费' in row['message']
        assert 'Insufficient Balance' in row['error_message']
        assert db.next_queued_job() is None
        db.set_job_control(job, 'run')
        db.update_job(job, status='queued', error='')
        assert db.next_queued_job()['id'] == job


def test_manual_pause_survives_restart(tmp_path):
    with DatabaseManager(str(tmp_path / 'app.db')) as db:
        paused = db.create_job('generate', 'Paused', {})
        running = db.create_job('generate', 'Interrupted', {})
        db.update_job(paused, status='running')
        db.set_job_control(paused, 'pause')
        db.update_job(running, status='running')
        db.recover_incomplete_jobs()
        assert db.get_job(paused)['status'] == 'paused'
        assert db.get_job(running)['status'] == 'queued'

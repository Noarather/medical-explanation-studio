import json
import threading
import time

from PySide6.QtCore import QTimer
from db_manager import DatabaseManager
from ui_bridge.exports import ExportsBridge
from services import ExportService
from test_efficiency_workflow import generate


def test_export_returns_immediately_gui_ticks_and_duplicate_is_rejected(tmp_path,qtbot,monkeypatch):
    path=tmp_path/'app.db'
    with DatabaseManager(path) as db:sid,_=generate(db)
    gate=threading.Event(); entered=threading.Event()
    original=ExportService.export
    def slow(self,*args,**kwargs):
        entered.set()
        assert gate.wait(10)
        return original(self,*args,**kwargs)
    monkeypatch.setattr(ExportService,'export',slow)
    bridge=ExportsBridge(str(path));ticks=[]
    timer=QTimer();timer.setInterval(10);timer.timeout.connect(lambda:ticks.append(1));timer.start()
    try:
        started=time.monotonic()
        response=json.loads(bridge.invoke('start',json.dumps(dict(mode='full',set_id=sid,output_dir=str(tmp_path/'out')))))
        assert response['ok'] and time.monotonic()-started<1
        token=response['data']['token']
        qtbot.waitUntil(entered.is_set)
        duplicate=json.loads(bridge.invoke('start',json.dumps(dict(mode='full',set_id=sid))))
        assert not duplicate['ok']
        qtbot.waitUntil(lambda:len(ticks)>=4)
        assert bridge.api_status(token)['status']=='running'
        gate.set()
        qtbot.waitUntil(lambda:bridge.api_status(token)['status']!='running',timeout=15000)
        result=bridge.api_status(token)
        assert result['status']=='completed'
        assert all(__import__('pathlib').Path(result['result'][key]).is_file() for key in ('json','xlsx','mapping'))
    finally:
        gate.set();timer.stop()


def test_background_error_is_reported_without_fabricated_success(tmp_path,qtbot):
    bridge=ExportsBridge(str(tmp_path/'app.db'))
    token=bridge.api_start('full','missing',str(tmp_path/'out'))['token']
    qtbot.waitUntil(lambda:bridge.api_status(token)['status']!='running')
    assert bridge.api_status(token)['status']=='failed'

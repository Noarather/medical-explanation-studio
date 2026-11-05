"""Offline acceptance of success policy, bounded relay, page recovery and vision."""
import copy
import io
import json
from types import SimpleNamespace

import fitz
import pytest
from PIL import Image

from auto_review import run
from db_manager import DatabaseManager
from evidence_vision import EvidenceVision, needs_vision
from ocr_client import RelayOCRClient, OCRUnavailable, image_parts
from page_calibration import calibrate_one, calibrate_libraries, rewrite_bound_citations
from test_efficiency_workflow import QUESTION, PACKAGE, EVIDENCE, generate
from test_scan_resume import setup_service, pages


def test_success_save_is_immediate_and_identical_save_is_idempotent(tmp_path):
    with DatabaseManager(tmp_path/'app.db') as db:
        sid, ids = generate(db)
        assert db.get_imported_question(ids[0])['review_status'] == 'approved'
        db.save_generated_result(ids[0], 'generated', 'textbook', .88, '', EVIDENCE, package=copy.deepcopy(PACKAGE))
        assert db.conn.execute('SELECT COUNT(*) FROM review_actions').fetchone()[0] == 1
        db.save_generation_failure(ids[0], 'error', 'request failed', evidence=EVIDENCE)
        assert run(db)['approved'] == 0
        assert run(db)['pending'] == 1
        assert db.get_imported_question(ids[0])['review_status'] == 'pending'
        assert db.approved_questions(sid) == []
        assert db.get_imported_question(ids[0])['explanation']


@pytest.mark.parametrize('status,mode,evidence', [
    ('generated','general_knowledge',[]), ('unmatched','',EVIDENCE),
    ('no_library','',[]), ('error','',EVIDENCE), ('generated','textbook',[])])
def test_nonmatched_and_failed_are_not_approved(tmp_path,status,mode,evidence):
    with DatabaseManager(tmp_path/'app.db') as db:
        sid = db.create_question_set('test','fixture','json',[QUESTION])
        pk = db.list_imported_questions(sid)[0]['id']
        db.conn.execute("UPDATE imported_questions SET review_status='approved' WHERE id=?", (pk,))
        db.save_generated_result(pk,status,mode,.8,'text',evidence)
        assert db.get_imported_question(pk)['review_status'] != 'approved'
        assert run(db)['approved'] == 0


@pytest.mark.parametrize('pipeline,retrieval,generation', [
    ('generated','unmatched','generated'), ('error','matched','provider_error'),
    ('generated','matched','provider_error'),
    ('no_library','no_library','pending'), ('queued','pending','pending')])
def test_old_approved_but_unsuccessful_results_are_reconciled_once(tmp_path,pipeline,retrieval,generation):
    with DatabaseManager(tmp_path/'app.db') as db:
        sid, ids = generate(db)
        original = db.get_imported_question(ids[0])['explanation']
        db.conn.execute('UPDATE imported_questions SET pipeline_status=?,retrieval_status=?,generation_status=? WHERE id=?',
                        (pipeline,retrieval,generation,ids[0]))
        db.conn.commit()
        assert run(db)['revoked'] == 1
        assert run(db)['revoked'] == 0
        assert db.get_imported_question(ids[0])['review_status'] == 'pending'
        assert db.get_imported_question(ids[0])['explanation'] == original
        assert db.conn.execute('SELECT COUNT(*) FROM review_actions').fetchone()[0] == 2
        assert db.approved_questions(sid) == []
        if pipeline != 'queued':
            assert run(db)['pending'] == 1
            assert len(db.list_imported_questions(sid, pipeline_status='exceptions')) == 1


def test_relay_invalid_switches_immediately_and_global_unavailability():
    calls=[]
    class Client:
        def __init__(self,model,ok=False,unavailable=False):
            self.model=model; self.ok=ok; self.last_trace={'model':model,'unavailable':unavailable}; self.last_raw_text='partial'
        def recognize_image(self,*a,**kw):
            calls.append(self.model)
            if not self.ok: raise RuntimeError('invalid')
            return '正常转写'
    relay=RelayOCRClient([Client('ocr'),Client('max',True),Client('flash',True)])
    assert relay.recognize_image('unused') == '正常转写'
    assert calls == ['ocr','max'] and relay.last_trace['degraded']
    assert relay.last_trace['relay'][0]['raw_text'] == 'partial'
    with pytest.raises(OCRUnavailable):
        RelayOCRClient([Client('ocr',unavailable=True)]).recognize_image('unused')


def test_dense_page_crops_have_localization_image_and_overlap():
    buffer=io.BytesIO(); Image.new('RGB',(1800,2400),'white').save(buffer,format='PNG')
    parts, boxes=image_parts(buffer.getvalue(),True)
    assert len(parts)==5 and boxes[0] is None
    assert boxes[1][2] > boxes[2][0] and boxes[1][3] > boxes[3][1]


def test_bad_middle_page_continues_and_retry_reuses_later_page_and_vectors(tmp_path,monkeypatch):
    charged=[]
    db,lid,service,pdf=setup_service(tmp_path,monkeypatch,lambda texts: charged.extend(texts) or [[1.] for _ in texts])
    calls=[]
    failed=True
    def parse(*args,start_page,skip_pages,**kw):
        calls.append((start_page,set(skip_pages),args[2]))
        for batch in pages(start_page):
            p=batch[0]
            if p['page_number'] in skip_pages: continue
            if p['page_number']==2 and failed:
                p.update(text='',extraction_method='failed',error_message='bad page')
            yield batch
    monkeypatch.setattr(service.parser,'iter_page_batches',parse)
    try:
        with pytest.raises(RuntimeError,match='待补齐'):
            service.scan_library(lid,force_ocr=True)
        assert len(charged)==2 and db.file_chunk_count(db.get_file_by_path(str(pdf))['id'])==0
        failed=False
        service.scan_library(lid)
        assert calls==[(1,set(),True),(2,{1,3},True)]
        assert len(charged)==3 and len(set(charged))==3
        assert db.get_file_by_path(str(pdf))['page_count']==3
    finally: db.close()


def test_complete_old_index_stays_available_on_same_file_failure(tmp_path,monkeypatch):
    db,lid,service,pdf=setup_service(tmp_path,monkeypatch,lambda texts:[[1.] for _ in texts])
    monkeypatch.setattr(service.parser,'iter_page_batches',lambda *a,**kw:pages())
    try:
        service.scan_library(lid)
        service.embedding_client.get_embeddings=lambda texts:[]
        with pytest.raises(ValueError): service.scan_library(lid,True)
        assert db.get_file_by_path(str(pdf))['status']=='ready'
    finally: db.close()


def test_file_replaced_during_rebuild_invalidates_old_index(tmp_path,monkeypatch):
    db,lid,service,pdf=setup_service(tmp_path,monkeypatch,lambda texts:[[1.] for _ in texts])
    monkeypatch.setattr(service.parser,'iter_page_batches',lambda *a,**kw:pages())
    try:
        service.scan_library(lid)
        def changed(texts):
            pdf.write_bytes(b'synthetic replacement')
            raise RuntimeError('source changed during request')
        service.embedding_client.get_embeddings=changed
        with pytest.raises(RuntimeError): service.scan_library(lid,True)
        assert db.get_file_by_path(str(pdf))['status']=='error'
        assert db.conn.execute('SELECT COUNT(*) FROM chunks_v2').fetchone()[0]==3
    finally: db.close()


def test_unlocated_historical_citation_gets_notice_not_guess(tmp_path,monkeypatch):
    db,lid,service,pdf=setup_service(tmp_path,monkeypatch,lambda texts:[[1.] for _ in texts])
    monkeypatch.setattr(service.parser,'iter_page_batches',lambda *a,**kw:pages())
    try:
        service.scan_library(lid)
        sid, ids=generate(db)
        evidence=[dict(EVIDENCE[0],source_path=str(pdf),textbook='Synthetic')]
        evidence[0].pop('pdf_page')
        db.conn.execute('UPDATE imported_questions SET evidence_json=? WHERE id=?',(json.dumps(evidence),ids[0]))
        db.conn.commit()
        db.apply_library_calibration(lid,dict(page_count=3,mapping={'1':7,'2':8,'3':9}))
        row=db.get_imported_question(ids[0])
        assert row['evidence'][0]['source_page']==88
        assert row['raw']['extensions']['pageCalibration']['unresolvedReferences']
        assert row['review_status']=='approved'
    finally: db.close()


def text_pdf(path,numbers):
    with fitz.open() as doc:
        for n in numbers:
            p=doc.new_page()
            p.insert_text((50,100),'Synthetic body')
            if n is not None: p.insert_text((50,820),str(n))
        doc.save(path)


def test_full_book_calibration_cache_resets_and_unlabelled_pages(tmp_path):
    pdf=tmp_path/'book.pdf'; text_pdf(pdf,[None,*range(1,65),1,2,3,None])
    with DatabaseManager(tmp_path/'app.db') as db:
        lid=db.add_library('Synthetic','test',str(pdf))
        report=calibrate_one(db,lid,{})
        assert report['pages']==69 and report['mapped_pages']==67 and report['tokens']==0
        mapping=dict(db.conn.execute('SELECT pdf_page,printed_page FROM library_page_map'))
        assert 1 not in mapping and 69 not in mapping and mapping[66]==1
        again=calibrate_one(db,lid,{})
        assert again['cache_hits']==69 and again['tokens']==0


def test_changed_file_does_not_reuse_old_mapping_and_bad_book_does_not_block(tmp_path):
    pdf=tmp_path/'book.pdf'; text_pdf(pdf,[None,None])
    with DatabaseManager(tmp_path/'app.db') as db:
        lid=db.add_library('Synthetic','test',str(pdf))
        db.apply_library_calibration(lid,dict(page_count=2,mapping={'1':9,'2':10},file_sha256='different'))
        missing=tmp_path/'missing.pdf'; text_pdf(missing,[1,2])
        db.add_library('Missing','test',str(missing))
        missing.unlink()
        result=calibrate_libraries(db,{})
        assert result['total']==2 and result['failed']==1
        assert db.conn.execute('SELECT COUNT(*) FROM library_page_map').fetchone()[0]==0


def test_named_citations_only_and_no_cascading_rewrite():
    raw={'explanation':'《内科学》第12页、《内科学》第13页；剂量12mg；课本第12页'}
    result=rewrite_bound_citations(raw,[('内科学',12,13),('内科学',13,14)])
    assert result['explanation']=='《内科学》第13页、《内科学》第14页；剂量12mg；课本第12页'


def test_vision_cache_original_quotes_and_cap(tmp_path,monkeypatch):
    db,lid,service,pdf=setup_service(tmp_path,monkeypatch,lambda texts:[[1.] for _ in texts])
    monkeypatch.setattr(service.parser,'iter_page_batches',lambda *a,**kw:pages())
    service.scan_library(lid)
    count=[]
    class Client:
        last_trace={'usage':{'total_tokens':8}}
        def __init__(self,*a,**kw): assert a[1]=='deepseek-flash'
        def recognize_image(self,*a,**kw):
            count.append(1)
            return json.dumps(dict(visible_text='Synthetic',observations=['table'],transcription_differences=[],limitations=[]))
        def close(self): pass
    monkeypatch.setattr('evidence_vision.QwenOCRClient',Client)
    vision=EvidenceVision(db.path,{'deepseek':{'api_key':'synthetic'}})
    evidence=[dict(source_path=str(pdf),pdf_page=i,source_page=i,text='表1 visible') for i in range(1,5)]
    original=copy.deepcopy(evidence)
    report=vision.enrich(evidence)
    assert len(report)==3 and all(r['ok'] and r['notVerbatimEvidence'] for r in report)
    assert all(r['cache']=='hit' for r in vision.enrich(evidence))
    assert len(count)==3 and evidence==original
    assert not needs_vision({'text':'plain text'})
    assert needs_vision({'text':'plain text','metadata':{'ocrTrace':{'degraded':True}}})
    db.close()


def test_visual_failure_does_not_fail_valid_generation():
    from test_question_format_v2 import FakeStructuredLLM
    payload={k:copy.deepcopy(PACKAGE[k]) for k in ('explanationBlocks','briefExplanation','tags')}
    llm=FakeStructuredLLM([json.dumps(payload)])
    llm.visual_enricher=lambda _: [{'ok':False,'warning':'offline'}]
    result=llm.generate_explanation_package('question',EVIDENCE)
    assert result['extensions']['visualEvidence'][0]['ok'] is False
    assert result['explanation']

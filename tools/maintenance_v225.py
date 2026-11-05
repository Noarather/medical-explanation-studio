"""Explicit v2.2.5 maintenance only. Never launch the normal job scheduler."""
import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--live-check', action='store_true')
    parser.add_argument('--report', default=str(ROOT/'work/v225-maintenance.json'))
    args = parser.parse_args()
    import psutil
    if any(p.info['name'] and p.info['name'].lower() == 'medexplainstudio.exe'
           for p in psutil.process_iter(['name'])):
        raise RuntimeError('请正常退出软件；维护不会强制关闭程序')
    path = Path(args.database).resolve()
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as source:
        source.row_factory=sqlite3.Row
        libraries=[dict(r) for r in source.execute('SELECT id,name,root_path FROM libraries WHERE active=1')]
        jobs=[dict(r) for r in source.execute('SELECT job_type,status,COUNT(*) AS n FROM jobs GROUP BY job_type,status')]
        successes=source.execute("SELECT COUNT(*) FROM imported_questions WHERE pipeline_status='generated' AND retrieval_status='matched' AND generation_status='generated'").fetchone()[0]
        print(json.dumps(dict(libraries=libraries,jobs=jobs,successes=successes),ensure_ascii=False),flush=True)
        if not args.apply:
            return
        backup=path.parent/'backups'/('before-v225-maintenance-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.db')
        backup.parent.mkdir(exist_ok=True)
        with sqlite3.connect(backup) as target:
            source.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('数据库备份完整性检查未通过')
    from db_manager import DatabaseManager
    from main import resolved_config
    from auto_review import run
    from page_calibration import calibrate_one
    from services import JobControl
    config=resolved_config(str(ROOT/'config.yaml'),str(path))
    report={'backup':str(backup),'integrity':'ok','startedAt':datetime.now().isoformat(),'libraries':[]}
    output=Path(args.report); output.parent.mkdir(parents=True,exist_ok=True)
    def save():
        output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    with DatabaseManager(path) as db:
        db.set_setting('review.auto_enabled','1')
        report['autoReview']=run(db)
        print(json.dumps({'autoReview':report['autoReview']},ensure_ascii=False),flush=True)
        save()
        if args.live_check:
            import fitz
            from pdf_parser import PDFParser
            from ocr_client import make_ocr_client
            from page_calibration import tokens
            report['liveChecks']=[]
            for name,number in [('传染病学',46),('内科学',135),('儿科学',483)]:
                book=next((r for r in libraries if name in r['name']),None)
                if not book: continue
                client=make_ocr_client(config); image=None
                result={'libraryId':book['id'],'pdfPage':number}
                try:
                    with fitz.open(book['root_path']) as doc:
                        image=Path(PDFParser._render_page(doc[number-1]))
                    value=client.recognize_image(image)
                    result.update(ok=True,characters=len(value))
                except Exception as exc:
                    result.update(ok=False,errorType=type(exc).__name__,error=str(exc)[:300])
                finally:
                    trace=client.last_trace
                    result.update(tokens=tokens(trace),attempts=[{k:v for k,v in row.items() if k not in {'text','raw_text'}}
                                  for row in trace.get('relay',[])])
                    client.close()
                    if image: image.unlink(missing_ok=True)
                report['liveChecks'].append(result); save()
                print(json.dumps({'liveCheck':result},ensure_ascii=False),flush=True)
        # Dedicated job ID: no inspection, recovery, or execution of unrelated jobs.
        job=db.create_job('calibrate','v2.2.5 全教材页码校准',{'library_ids':[r['id'] for r in libraries]})
        report['jobId']=job; save()
        db.update_job(job,status='running',message='仅执行本次指定的页码校准')
        class Progress(JobControl):
            def progress(self,current,total,message):
                super().progress(current,total,message)
                if current % 25 == 0: print(message,flush=True)
        control=Progress(db,job)
        try:
            for book in libraries:
                control.checkpoint()
                try:
                    item=calibrate_one(db,book['id'],config,control)
                except Exception as exc:
                    from services import CancelledError
                    if isinstance(exc,(CancelledError,MemoryError)): raise
                    item={'library_id':book['id'],'name':book['name'],'error':str(exc)[:600]}
                report['libraries'].append(item); save()
                print(json.dumps({'calibration':item},ensure_ascii=False),flush=True)
            report['tokens']=sum(r.get('tokens',0) for r in report['libraries'])
            report['completedAt']=datetime.now().isoformat()
            report['status']='completed'
            db.update_job(job,status='completed',message=f"校准 {len(libraries)} 本；报告已保存；{report['tokens']} tokens")
            db.add_job_event(job,json.dumps(report,ensure_ascii=False))
            db.set_setting('migration.v225.calibration','completed')
        except BaseException:
            db.update_job(job,status='paused',message='维护已中断，按页缓存可恢复')
            report['status']='interrupted'
            raise
        finally: save()


if __name__ == '__main__':
    main()

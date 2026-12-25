"""Local private-catalog import and read-only candidate preview. Never calls an API."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mnemonic_library import import_catalog, parse_catalog, semantic_candidates, scoped


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True)
    sub = parser.add_subparsers(dest='action', required=True)
    imp = sub.add_parser('import')
    imp.add_argument('--file', required=True)
    imp.add_argument('--replace-active', action='store_true', help='Atomically replace the active catalog; retain source history')
    preview = sub.add_parser('preview')
    preview.add_argument('--output', required=True)
    preview.add_argument('--file', help='Optional read-only preview before importing the private catalog')
    args = parser.parse_args()
    path = Path(args.database).resolve(strict=True)
    if args.action == 'import':
        # Back up before constructing a manager or changing schema/data.
        destination = path.parent / 'backups' / ('before-mnemonic-import-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.db')
        destination.parent.mkdir(exist_ok=True)
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as source:
            with sqlite3.connect(destination) as target:
                source.backup(target)
                if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise RuntimeError('口诀导入前备份完整性检查未通过')
        from db_manager import DatabaseManager
        with DatabaseManager(str(path)) as database:
            result = import_catalog(database.conn, args.file, replace_active=args.replace_active)
        result.update({'backup': str(destination), 'backupIntegrity': 'ok', 'liveApiCalls': 0})
    else:
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as database:
            database.row_factory = sqlite3.Row
            if args.file:
                catalog_path = Path(args.file).resolve(strict=True)
                _digest, parsed, _warnings = parse_catalog(catalog_path)
                entries = [row for row in parsed if row['status'] == 'eligible']
            else:
                entries = [dict(row) for row in database.execute('''SELECT e.*,s.file_name FROM mnemonic_entries e
                    JOIN mnemonic_sources s ON s.source_hash=e.source_hash WHERE s.active=1 AND e.status='eligible' ''')]
            scopes = {}
            samples = []
            sample_counts = Counter()
            totals = Counter()
            for row in database.execute('''SELECT q.id,q.set_id,q.prompt_text,q.pipeline_status,s.name,q.subject,q.evidence_json
                FROM imported_questions q JOIN question_sets s ON q.set_id=s.id ORDER BY q.id'''):
                scope = scopes.setdefault(row['set_id'], {'name': row['name'], 'questions': 0, 'withCandidates': 0, 'generatedWithCandidates': 0})
                scope['questions'] += 1
                totals['questions'] += 1
                quotes = [v.get('text','') for v in json.loads(row['evidence_json'] or '[]')]
                candidates = semantic_candidates(row['prompt_text'], scoped(entries,row['subject']), quotes)
                if candidates:
                    scope['withCandidates'] += 1
                    totals['withCandidates'] += 1
                    if row['pipeline_status'] == 'generated':
                        scope['generatedWithCandidates'] += 1
                        totals['generatedWithCandidates'] += 1
                    subject = candidates[0]['subject']
                    if sample_counts[subject] < 6:
                        sample_counts[subject] += 1
                        samples.append({'questionId': row['id'], 'setName': row['name'],
                            'questionExcerpt': row['prompt_text'][:400], 'status': row['pipeline_status'],
                            'candidates': [{key: item[key] for key in ('id','subject','chapter','cue','meaning','candidateScore')} for item in candidates[:3]]})
            result = {'kind': 'local-candidate-preview-not-semantic-approval', 'liveApiCalls': 0,
                      'questionsChanged': 0, 'eligibleEntries': len(entries), 'totals': dict(totals), 'sets': scopes, 'samples': samples,
                      'note': '仅为关键词/考点候选召回，不能视为已确认适用或可直接加入；后续正常生成时由模型语义确认。'}
        output = Path(args.output).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        # Generated report, not source or published user content.
        with output.open('x', encoding='utf-8') as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
    if args.action == 'preview':
        print(json.dumps({'output': str(output), 'liveApiCalls': 0, 'questionsChanged': 0,
                          'totals': result['totals'], 'previewSamples': len(result['samples'])}, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    run()

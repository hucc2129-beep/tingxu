"""Persisted summaries whose chapter anchors come from actual ASR segments."""
import hashlib
import json
import re
import time
from . import db, providers
from .config import settings


def snapshot(task, segments):
    source = [{'id': s['id'], 'position': s['position'], 'start_ms': s['start_ms'],
               'text': s['edited'] if s['edited'] is not None else s['original']} for s in segments]
    payload = json.dumps({'duration': task['duration'], 'segments': source}, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    text = ' '.join(s['text'] for s in source)
    # Count Chinese characters and English words rather than punctuation/spacing.
    units = len(re.findall(r'[\u4e00-\u9fff]', text)) + 2 * len(re.findall(r'[A-Za-z]+', text))
    short = task['duration'] < settings().insights_min_seconds or units < settings().insights_min_text_units
    return source, digest, short


def view(task_id):
    row = db.one('SELECT * FROM task_insights WHERE task_id=?', (task_id,))
    if not row:
        return {'status': 'not_generated', 'keywords': [], 'summary': '', 'chapters': [], 'error': None}
    return {'status': row['status'], 'keywords': json.loads(row['keywords']), 'summary': row['summary'],
            'chapters': json.loads(row['chapters']), 'error': row['error']}


def queue(task_id, force=False):
    with db.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        task = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not task or task['kind'] not in ('file', 'realtime') or task['status'] != 'succeeded':
            return
        segments = conn.execute('SELECT * FROM segments WHERE task_id=? ORDER BY position', (task_id,)).fetchall()
        _, digest, short = snapshot(task, segments)
        row = conn.execute('SELECT * FROM task_insights WHERE task_id=?', (task_id,)).fetchone()
        status = 'empty' if short else 'pending' if settings().insights_ready else 'unavailable'
        if row and row['source_hash'] == digest:
            if row['status'] in ('pending', 'processing') and status != 'empty':
                return
            if row['status'] == 'empty' and status == 'empty':
                return
            # Recover records rejected by the previous all-or-nothing chapter
            # validation when they are next opened. Other failures need a retry.
            legacy_anchor_failure = row['status'] == 'failed' and row['error'] == '章节定位未能对应转写段落，请重新生成。'
            if not force and row['status'] in ('succeeded', 'failed') and not legacy_anchor_failure:
                return
            if row['status'] == 'unavailable' and status == 'unavailable':
                return
        conn.execute("""INSERT INTO task_insights(task_id,status,source_hash,updated_at) VALUES(?,?,?,?)
            ON CONFLICT(task_id) DO UPDATE SET status=excluded.status,source_hash=excluded.source_hash,
            keywords='[]',summary='',chapters='[]',error=NULL,updated_at=excluded.updated_at""",
                     (task_id, status, digest, time.time()))


async def generate(task_id):
    if not db.execute("UPDATE task_insights SET status='processing' WHERE task_id=? AND status='pending'", (task_id,)):
        return
    digest = None
    try:
        task = db.one('SELECT * FROM tasks WHERE id=?', (task_id,))
        if not task or task['status'] != 'succeeded':
            db.execute("UPDATE task_insights SET status='failed',error='任务状态已变化，请稍后重试。',updated_at=? WHERE task_id=? AND status='processing'", (time.time(), task_id))
            return
        segments = db.all_rows('SELECT * FROM segments WHERE task_id=? ORDER BY position', (task_id,))
        source, digest, short = snapshot(task, segments)
        if short:
            db.execute("UPDATE task_insights SET status='empty',keywords='[]',summary='',chapters='[]',error=NULL WHERE task_id=? AND source_hash=?", (task_id, digest))
            return
        result = await providers.summarize(source)
        by_id = {s['id']: s for s in segments}
        chapters, seen, skipped = [], set(), 0
        for chapter in result['chapters']:
            anchor = by_id.get(chapter['segment_id'])
            if not anchor or anchor['id'] in seen:
                skipped += 1
                continue
            seen.add(anchor['id'])
            # The model supplies segment IDs, never audio times. Missing ASR
            # timings remain null; no estimated jump points are produced.
            start = anchor['start_ms']
            if start is not None and not 0 <= start < task['duration'] * 1000:
                start = None
            chapters.append({**chapter, 'start_ms': start, 'position': anchor['position']})
        chapters.sort(key=lambda c: c['position'])
        # Even if every chapter anchor is unusable, the independently valid
        # keywords and whole-transcript overview are still useful. Never invent
        # timestamps or map an unknown model ID to an arbitrary source segment.
        warning = None
        if skipped:
            warning = '部分章节未能匹配转写段落，已保留关键词、全文概要和可定位章节。可更新速览重试。' if chapters else '章节未能匹配转写段落，关键词和全文概要已保留。可更新速览重试。'
        db.execute("""UPDATE task_insights SET status='succeeded',keywords=?,summary=?,chapters=?,error=?,updated_at=?
            WHERE task_id=? AND source_hash=? AND status='processing'""",
                   (json.dumps(result['keywords'], ensure_ascii=False), result['summary'],
                    json.dumps(chapters, ensure_ascii=False), warning, time.time(), task_id, digest))
    except Exception as exc:
        if digest is not None:
            db.execute("UPDATE task_insights SET status='failed',error=?,updated_at=? WHERE task_id=? AND source_hash=? AND status='processing'",
                       (providers.public_error(exc), time.time(), task_id, digest))
        else:
            db.execute("UPDATE task_insights SET status='failed',error=?,updated_at=? WHERE task_id=? AND status='processing'",
                       (providers.public_error(exc), time.time(), task_id))

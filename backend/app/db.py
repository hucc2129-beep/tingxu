import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from .config import settings


@contextmanager
def connect():
    connection = sqlite3.connect(settings().database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute('PRAGMA busy_timeout=10000')
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize():
    Path(settings().database_path).parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS users (
          id TEXT PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE UNIQUE,
          password_hash TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (
          token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS auth_attempts (key TEXT PRIMARY KEY, count INTEGER NOT NULL, reset_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS usage_events (id INTEGER PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), task_id TEXT NOT NULL, seconds REAL NOT NULL, created_at REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS usage_user_date ON usage_events(user_id, created_at);
        CREATE TABLE IF NOT EXISTS uploads (
          id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), object_key TEXT UNIQUE NOT NULL,
          filename TEXT NOT NULL, expected_size INTEGER NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0,
          created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS tasks (
          id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), upload_id TEXT REFERENCES uploads(id),
          title TEXT NOT NULL, kind TEXT NOT NULL, language TEXT NOT NULL, display_mode TEXT NOT NULL,
          speakers TEXT NOT NULL DEFAULT 'none', status TEXT NOT NULL, provider_id TEXT,
          provider_settings TEXT NOT NULL DEFAULT '{}', duration REAL NOT NULL DEFAULT 0,
          error TEXT, poll_failures INTEGER NOT NULL DEFAULT 0, next_poll REAL NOT NULL DEFAULT 0,
          created_at REAL NOT NULL, started_at REAL, finished_at REAL, revision INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS segments (
          id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
          position INTEGER NOT NULL, start_ms INTEGER, end_ms INTEGER, speaker TEXT,
          original TEXT NOT NULL, edited TEXT, language TEXT NOT NULL DEFAULT 'zh',
          translation_zh TEXT, translation_en TEXT, translation_status TEXT NOT NULL DEFAULT 'none',
          translation_error TEXT, UNIQUE(task_id, position));
        CREATE INDEX IF NOT EXISTS tasks_user_date ON tasks(user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS tasks_queue ON tasks(status, next_poll);
        CREATE INDEX IF NOT EXISTS segments_task ON segments(task_id, position);
        CREATE TABLE IF NOT EXISTS task_insights (
          task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
          status TEXT NOT NULL, source_hash TEXT NOT NULL,
          keywords TEXT NOT NULL DEFAULT '[]', summary TEXT NOT NULL DEFAULT '',
          chapters TEXT NOT NULL DEFAULT '[]', error TEXT, updated_at REAL NOT NULL);
        ''')
        # Additive migration keeps existing transcripts and speaker labels.
        columns = {row['name'] for row in db.execute('PRAGMA table_info(segments)')}
        for name, declaration in (
            ('speaker_status', "TEXT NOT NULL DEFAULT 'none'"),
            ('speaker_confidence', 'REAL'),
            ('speaker_note', 'TEXT'),
        ):
            if name not in columns:
                db.execute(f'ALTER TABLE segments ADD COLUMN {name} {declaration}')
        task_columns = {row['name'] for row in db.execute('PRAGMA table_info(tasks)')}
        for name, declaration in (
            ('restore_audio', 'INTEGER NOT NULL DEFAULT 0'),
            ('restored_object_key', 'TEXT'),
        ):
            if name not in task_columns:
                db.execute(f'ALTER TABLE tasks ADD COLUMN {name} {declaration}')


def one(sql, params=()):
    with connect() as db:
        row = db.execute(sql, params).fetchone()
        return dict(row) if row else None


def all_rows(sql, params=()):
    with connect() as db:
        return [dict(row) for row in db.execute(sql, params).fetchall()]


def execute(sql, params=()):
    with connect() as db:
        return db.execute(sql, params).rowcount


def fail(task_id, message):
    execute("UPDATE tasks SET status='failed', error=?, finished_at=? WHERE id=? AND status NOT IN ('deleting','succeeded')", (message, time.time(), task_id))

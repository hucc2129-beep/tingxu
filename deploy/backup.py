"""Use SQLite's online backup API; include active WAL transactions safely."""
import argparse
import pathlib
import sqlite3
from datetime import datetime, timezone

parser = argparse.ArgumentParser()
parser.add_argument('--source', default='/app/data/tingxu.db')
parser.add_argument('--directory', default='/app/data/backups')
args = parser.parse_args()
directory = pathlib.Path(args.directory)
directory.mkdir(parents=True, exist_ok=True)
target = directory / f"tingxu-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.db"
with sqlite3.connect(f'file:{args.source}?mode=ro', uri=True) as source, sqlite3.connect(target) as backup:
    source.backup(backup)
    assert backup.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
print(target)

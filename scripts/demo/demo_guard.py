"""Fail closed before seeding demo records or creating demo gateway keys."""
import os
from pathlib import Path


def _is_demo_path(value, leaf):
    folder = os.environ.get('DEMO_DIR')
    if not folder or not value:
        return False
    try:
        expected = Path(folder).resolve(strict=True) / leaf
        return not expected.is_symlink() and Path(value).resolve() == expected
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def require_demo_database(db):
    if db.get('ENGINE') != 'django.db.backends.sqlite3' or not _is_demo_path(db.get('NAME'), 'demo.sqlite3'):
        raise SystemExit('Refusing to seed outside the demo SQLite database under $DEMO_DIR.')


def require_demo_key_dir(directory):
    if not _is_demo_path(directory, 'ai-gateway'):
        raise SystemExit('Refusing to create gateway keys outside the demo key directory.')

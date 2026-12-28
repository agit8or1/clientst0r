"""Picture files of diagrams: remove the ones a new picture replaced
(roadmap 51.164). Django keeps the old file when a FileField gets a new one,
so every regenerated preview used to stay on disk and in every backup."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from django.db import transaction

from .models import Diagram

logger = logging.getLogger('docs')

FIELDS = ('png_export', 'svg_export', 'thumbnail')


def names(diagram) -> dict:
    return {f: getattr(diagram, f).name or '' for f in FIELDS}


def _used(name) -> bool:
    return any(Diagram.objects.filter(**{f: name}).exists() for f in FIELDS)


def remove_replaced(diagram, before: dict):
    """After the diagram is saved: delete the files named in `before` that no
    diagram uses any more. A file that can't be deleted never fails the save."""
    now = names(diagram)
    old = [(f, n) for f, n in before.items() if n and n != now[f]]

    def drop():
        for field, name in old:
            try:
                if not _used(name):
                    getattr(diagram, field).storage.delete(name)
            except OSError as e:
                logger.warning('Replaced diagram picture %s was not deleted: %s', name, e)
    if old:
        transaction.on_commit(drop)


def unused(min_age_hours=24):
    """(path, size) of picture files no diagram refers to. Recent files are
    left out: their diagram may not be saved yet."""
    used = {n for row in Diagram.objects.values_list(*FIELDS) for n in row if n}
    newest = time.time() - min_age_hours * 3600
    for field in FIELDS:
        f = Diagram._meta.get_field(field)
        folder = Path(f.storage.path(f.upload_to))
        if not folder.is_dir():
            continue
        for p in sorted(folder.iterdir()):
            if p.is_symlink() or not p.is_file() or f'{f.upload_to.rstrip("/")}/{p.name}' in used:
                continue
            st = p.stat()
            if st.st_mtime < newest:
                yield p, st.st_size

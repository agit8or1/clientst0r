"""Nested-folder search for documents (113.27).

Documents sit in folders (`docs.DocumentCategory`, nested through `parent`).
Search finds a document by its own name, by its folder's name, and by a
folder path typed with slashes — "Network/Firewalls/site A", or the end of a
path ("Firewalls/site A"), with each part matching the start of a word in the
folder's name. When the last part names no folder, it is read as the
document's title inside the folders the earlier parts name
("Firewalls/runbook"). Results show the folder path ("Network / Firewalls /
Site A").

Folder names are read for the whole install in one query, but they only ever
narrow the caller's already-scoped document queryset; a path is shown only
next to a document the user may open, so a folder name of another customer
is never returned.
"""
from __future__ import annotations

from django.db.models import Q

SEPARATOR = ' / '
MAX_DEPTH = 12


class FolderTree:
    def __init__(self):
        from docs.models import DocumentCategory
        rows = list(DocumentCategory.objects.values_list('id', 'name', 'parent_id'))
        self.name = {pk: name for pk, name, _ in rows}
        self.parent = {pk: parent for pk, _, parent in rows}
        self.children: dict[int, list[int]] = {}
        for pk, _, parent in rows:
            if parent:
                self.children.setdefault(parent, []).append(pk)
        self._paths: dict[int, list[str]] = {}

    def chain(self, pk):
        """Folder names from the top down to `pk`."""
        if pk in self._paths:
            return self._paths[pk]
        out, seen, cur = [], set(), pk
        while cur and cur in self.name and cur not in seen and len(out) < MAX_DEPTH:
            seen.add(cur)
            out.append(self.name[cur])
            cur = self.parent.get(cur)
        out.reverse()
        self._paths[pk] = out
        return out

    def path(self, pk):
        return SEPARATOR.join(self.chain(pk)) if pk else ''

    def with_descendants(self, ids):
        out, todo = set(), list(ids)
        while todo:
            pk = todo.pop()
            if pk in out:
                continue
            out.add(pk)
            todo.extend(self.children.get(pk, ()))
        return out

    # -- matching ----------------------------------------------------------

    @staticmethod
    def _part_matches(part, name):
        name = (name or '').casefold()
        if name.startswith(part):
            return True
        return any(f'{sep}{part}' in name for sep in (' ', '-', '_', '.', '('))

    def ending_with(self, parts):
        """Folders whose path ends with folders matching `parts` in order."""
        if not parts:
            return set()
        hits = set()
        for pk in self.name:
            chain = self.chain(pk)
            if len(chain) < len(parts):
                continue
            tail = chain[-len(parts):]
            if all(self._part_matches(p, n) for p, n in zip(parts, tail)):
                hits.add(pk)
        return hits


def split_path(query):
    """The parts of a slash path, lower case; [] when `query` is not one."""
    if '/' not in (query or ''):
        return []
    parts = [p.strip().casefold() for p in query.split('/')]
    parts = [p for p in parts if p]
    return parts if len(parts) >= 1 else []


def folder_q(tree, query):
    """(Q over documents, title_query) for a folder search, or (None, None).

    `title_query` is what the result order should rank titles against: the
    last part of a slash path, else the query itself."""
    parts = split_path(query)
    if parts:
        whole = tree.ending_with(parts)
        cond = Q(pk__in=[])
        if whole:
            cond |= Q(category_id__in=tree.with_descendants(whole))
        if len(parts) > 1:
            parents = tree.ending_with(parts[:-1])
            if parents:
                cond |= (Q(category_id__in=tree.with_descendants(parents))
                         & Q(title__icontains=parts[-1]))
        if not whole and len(parts) == 1:
            cond |= Q(title__icontains=parts[0])
        return cond, parts[-1]
    q = (query or '').strip().casefold()
    if not q:
        return None, None
    named = tree.ending_with([q])
    if not named:
        return None, query
    return Q(category_id__in=tree.with_descendants(named)), query

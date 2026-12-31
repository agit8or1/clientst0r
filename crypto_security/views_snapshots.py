"""History of a customer's figures and comparison of two snapshots (158)."""
from __future__ import annotations

from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render

from . import access, snapshots
from .models import Snapshot

VIEW = 'crypto_view_findings'
SHOWN = 200


@access.require_org_perm(VIEW)
def history(request, org_id):
    rows = Snapshot.objects.filter(organization=request.crypto_org)
    return render(request, 'crypto_security/history.html', {
        'org': request.crypto_org, 'page': Paginator(rows, 30).get_page(request.GET.get('page'))})


def _picked(request, name):
    """A snapshot of this customer named in the address, or 404."""
    value = request.GET.get(name, '')
    row = (Snapshot.objects.filter(organization=request.crypto_org, pk=int(value)).select_related('content').first()
           if value.isascii() and value.isdigit() and len(value) < 19 else None)
    if row is None:
        raise Http404('No such snapshot.')
    return row


@access.require_org_perm(VIEW)
def compare(request, org_id):
    old, new = sorted((_picked(request, 'from'), _picked(request, 'to')), key=lambda row: (row.taken_at, row.pk))
    found = snapshots.compare(old, new)
    groups = [(title, found[key][:SHOWN], len(found[key])) for title, key in
              (('Changed', 'changed'), ('New', 'added'), ('No longer there', 'removed'))]
    return render(request, 'crypto_security/compare.html', {
        'org': request.crypto_org, 'old': old, 'new': new, 'groups': groups, 'shown': SHOWN,
        'policy_changed': found['policy_changed']})

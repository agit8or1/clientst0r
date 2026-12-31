"""Connected applications of one customer (158.12): what they report, pausing them, asking for a change."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import access, audit, peers
from .models import Finding, PeerState

AUTHORIZE, APPROVE = 'crypto_manage_authorization', 'crypto_approve_remediation'


@access.require_org_perm(AUTHORIZE)
def peer_list(request, org_id):
    org = request.crypto_org
    if request.method == 'POST':
        chosen, on = request.POST.get('peer', ''), request.POST.get('paused') == '1'
        row = get_object_or_404(PeerState.objects.select_related('connection'), organization=org, pk=chosen if chosen.isdigit() else 0)
        with transaction.atomic():
            peers.pause(row, on, request.user)
            audit.record(request, 'update', row, f'Connected application {"paused" if on else "allowed again"}',
                         event='crypto_peer_paused' if on else 'crypto_peer_resumed', organization=org)
        messages.success(request, 'Paused. Nothing more is taken from it.' if on else 'Allowed again.')
        return redirect('crypto_security:peer_list', org_id=org_id)
    return render(request, 'crypto_security/peers.html', {'org': org, 'rows': peers.rows(org)})


@access.require_org_perm(APPROVE)
@require_POST
def peer_request(request, org_id, number):
    """Ask the application that manages the devices to plan the change."""
    org, chosen = request.crypto_org, request.POST.get('peer', '')
    finding = get_object_or_404(Finding, organization=org, number=number)
    peer = get_object_or_404(PeerState.objects.select_related('connection', 'organization'), organization=org,
                             pk=chosen if chosen.isdigit() else 0)
    try:
        with transaction.atomic():
            peers.ask_for_change(peer, finding, request.user)
            audit.record(request, 'update', finding, 'Change requested from a connected application', event='crypto_peer_request')
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, 'Request on its way. The finding stays open until evidence shows the change.')
    return redirect('crypto_security:finding_detail', org_id=org_id, number=number)

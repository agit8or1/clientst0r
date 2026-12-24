"""Review queue: preview, approve and reject staged topology proposals.

Approval is the only step that changes the topology. Weak matches (IP or name
only, or several candidate assets) are never approved in bulk: they need the
explicit `confirm_weak` flag. Rows whose reporting device is unknown cannot be
approved at all. A device whose switch or port differs between approved
snapshots is recorded as a move (TopologyMove) and the superseded port entry
is removed from the live port map (the move keeps it).
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from .models import (
    SwitchPortEntry,
    TopologyMove,
    TopologyProposal,
)
from .topology import apply_link, apply_port

# A port carrying this many distinct MACs is treated as an uplink: devices
# seen behind it are not "on" it, so it never starts or ends a move.
UPLINK_MAC_THRESHOLD = 8


def _is_uplink(switch, port):
    return SwitchPortEntry.objects.filter(
        switch_asset=switch, port_name=port).values('mac_address').distinct().count() >= UPLINK_MAC_THRESHOLD


def detect_move(entry, as_of, *, feed=None, user=None):
    """Record a move when the MAC of the new `entry` was last seen elsewhere.

    The earlier position must come from an older snapshot and not be an
    uplink. Returns the TopologyMove or None.
    """
    previous = (SwitchPortEntry.objects
                .filter(organization=entry.organization, mac_address=entry.mac_address,
                        last_seen_at__lt=as_of)
                .exclude(pk=entry.pk)
                .exclude(switch_asset=entry.switch_asset, port_name=entry.port_name)
                .order_by('-last_seen_at').first())
    if previous is None:
        return None
    if _is_uplink(previous.switch_asset, previous.port_name) or _is_uplink(entry.switch_asset, entry.port_name):
        return None
    move = TopologyMove.objects.create(
        organization=entry.organization, location=entry.location,
        device_asset=entry.device_asset or previous.device_asset, mac_address=entry.mac_address,
        from_switch=previous.switch_asset, from_port=previous.port_name,
        to_switch=entry.switch_asset, to_port=entry.port_name,
        moved_at=as_of, source_label=entry.source_label, feed=feed, approved_by=user)
    # The device is no longer on the old port; the move keeps that fact.
    SwitchPortEntry.objects.filter(
        organization=entry.organization, mac_address=entry.mac_address,
        switch_asset=previous.switch_asset, port_name=previous.port_name,
        last_seen_at__lt=as_of).delete()
    return move


def _apply_one(proposal, user):
    feed, row = proposal.feed, proposal.data
    label = f'{feed.get_source_kind_display()}: {feed.source_label}'.strip(': ')
    kwargs = {'as_of': feed.as_of, 'source_label': label, 'feed': feed}
    if proposal.kind == 'link':
        remote = proposal.peer_asset
        apply_link(proposal.organization, proposal.location, proposal.primary_asset, remote,
                   {**row, 'source': row.get('protocol')}, **kwargs)
        return 'link', None
    entry, created = apply_port(
        proposal.organization, proposal.location, proposal.primary_asset, proposal.peer_asset,
        row, **kwargs)
    move = detect_move(entry, feed.as_of, feed=feed, user=user) if created else None
    return 'port', move


def _eligible(proposal, confirm_weak):
    """(ok, reason) for approving this proposal now."""
    if proposal.status != 'pending':
        return False, 'already decided'
    if not proposal.is_applicable:
        return False, 'reporting device not found'
    if proposal.is_weak and not confirm_weak:
        return False, 'weak match needs confirmation'
    return True, ''


def preview(proposals, *, confirm_weak=False):
    """What approving `proposals` would do, without changing anything."""
    rows = []
    for p in proposals:
        ok, reason = _eligible(p, confirm_weak)
        action = ''
        if ok and p.kind == 'port':
            action = _port_action(p)
        elif ok:
            action = 'add or refresh link'
        rows.append({'proposal': p, 'ok': ok, 'reason': reason, 'action': action})
    return rows


def _port_action(p):
    row = p.data
    existing = SwitchPortEntry.objects.filter(
        switch_asset=p.primary_asset, port_name=row['port'], vlan_id=row.get('vlan'),
        mac_address=row['mac']).exists()
    if existing:
        return 'refresh port entry'
    elsewhere = (SwitchPortEntry.objects.filter(organization=p.organization, mac_address=row['mac'])
                 .exclude(switch_asset=p.primary_asset, port_name=row['port'])
                 .order_by('-last_seen_at').first())
    if elsewhere is not None and elsewhere.last_seen_at < p.feed.as_of:
        return f'move from {elsewhere.switch_asset.name} {elsewhere.port_name}'
    return 'add port entry'


@transaction.atomic
def approve(proposals, user, *, confirm_weak=False):
    """Apply the eligible proposals. Returns counts including skipped reasons."""
    counts = {'approved': 0, 'moves': 0, 'skipped': 0}
    ordered = sorted(proposals, key=lambda p: (p.feed.as_of, p.feed_id, p.row_number))
    now = timezone.now()
    for p in ordered:
        ok, _reason = _eligible(p, confirm_weak)
        if not ok:
            counts['skipped'] += 1
            continue
        _kind, move = _apply_one(p, user)
        p.status, p.decided_by, p.decided_at = 'approved', user, now
        p.save(update_fields=['status', 'decided_by', 'decided_at'])
        counts['approved'] += 1
        counts['moves'] += 1 if move else 0
    return counts


def reject(proposals, user, note=''):
    now = timezone.now()
    n = 0
    for p in proposals:
        if p.status != 'pending':
            continue
        p.status, p.decided_by, p.decided_at, p.decision_note = 'rejected', user, now, note[:255]
        p.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note'])
        n += 1
    return n


def pending_for(organization, location):
    return (TopologyProposal.objects.filter(organization=organization, location=location, status='pending')
            .select_related('feed', 'primary_asset', 'peer_asset'))

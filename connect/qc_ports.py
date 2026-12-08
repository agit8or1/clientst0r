"""Administrator-approved Quick Connect initiator ports (roadmap 79.28).

As a Quick Connect responder this installation accepts an initiator whose
signed ``base`` is on port 443. An administrator may approve further ports
(an initiator behind a reverse proxy on 8443, for example). Each port is a
widening of what this installation accepts, so it follows the same rule as
widening Connect network changes (DESIGN.md §11, 79.13/79.14):

* proposed by an administrator with a fresh password,
* applied only after a *second* administrator approves it through
  tech_access protected changes (kind ``app_connection``), with the
  fingerprint of the current port list re-checked when it is applied,
* audited in the Connect chain and in AuditLog.

Removing a port narrows and is applied at once (fresh password). Ports are
validated: 1024-65535 only (443 is always accepted; other privileged ports
belong to other services), never a well-known database, cache, container
or cluster-control port, and at most MAX_PORTS of them.

The approved list only widens which initiator ``base`` the invitation
check accepts. Outbound requests to that initiator still use only the
connection's approved destination: host, the base's own port, approved
addresses and the certificate checks of 79.12 / 79.15.
"""
from __future__ import annotations

import hashlib
import json

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from . import audit_log, identity

DEFAULT_PORT = 443
MAX_PORTS = 4
MIN_PORT = 1024
# Never a Quick Connect port: well-known service ports a reverse proxy would
# not serve the application on, and that an attacker would like reached.
REFUSED_PORTS = frozenset({
    1433, 1521, 2049, 2375, 2376, 2379, 2380, 3306, 3389, 4369, 5432, 5672, 5900, 5984, 6379, 6443, 9000,
    9042, 9200, 9300, 10250, 10255, 11211, 15672, 25565, 27017, 27018, 50000,
})


class PortRefused(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def approved_ports() -> list:
    from .models import InstallationIdentity
    row = InstallationIdentity.objects.filter(pk=identity.get().pk).values_list('qc_initiator_ports',
                                                                             flat=True).first()
    out = []
    for p in row or []:
        try:
            p = int(p)
        except (TypeError, ValueError):
            continue
        if MIN_PORT <= p <= 65535 and p not in REFUSED_PORTS and p not in out:
            out.append(p)
    return sorted(out)


def allowed_initiator_ports() -> tuple:
    """What verify_invitation accepts as the initiator's base port."""
    return (DEFAULT_PORT, *[p for p in approved_ports() if p != DEFAULT_PORT])


def validate_port(raw, *, current=None) -> int:
    current = approved_ports() if current is None else current
    try:
        port = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValidationError('Enter a port number.')
    if port == DEFAULT_PORT:
        raise ValidationError('Port 443 is always accepted; nothing to approve.')
    if not 1 <= port <= 65535:
        raise ValidationError('A port is a number from 1 to 65535.')
    if port < MIN_PORT:
        raise ValidationError(f'Ports below {MIN_PORT} other than 443 belong to other services and are not accepted '
                              'for Quick Connect.')
    if port in REFUSED_PORTS:
        raise ValidationError(f'Port {port} is a well-known database, cache or cluster-control port and is never '
                              'accepted for Quick Connect.')
    if port in current:
        raise ValidationError(f'Port {port} is already approved.')
    if len(current) >= MAX_PORTS:
        raise ValidationError(f'At most {MAX_PORTS} ports besides 443. Remove one first.')
    return port


def fingerprint(payload, ports) -> str:
    raw = json.dumps({'payload': payload, 'ports': sorted(ports)}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _fresh(request) -> bool:
    from tech_access.protected import has_fresh_auth
    return request is not None and has_fresh_auth(request)


def _audit_admin(user, description, extra):
    from . import source_policy
    source_policy._audit_admin(user, description, extra)


def propose_add(port, request):
    """Stage an added port and open the second-administrator approval.
    Returns the ProtectedChange. Nothing is accepted until it is applied."""
    from tech_access.protected import can_widen_at_all, propose as tp
    from .models import ConnectChange
    user = request.user
    if identity.kill_switch_engaged():
        raise PortRefused('Connected applications are stopped by the emergency kill switch.')
    if not _fresh(request):
        raise PortRefused('Re-enter your password to approve a Quick Connect port.')
    current = approved_ports()
    port = validate_port(port, current=current)
    if not can_widen_at_all(user):
        raise PortRefused('Accepting another Quick Connect port needs a second administrator (an approver for '
                          'protected changes), and there is none other than you.')
    payload = {'op': 'add', 'port': port}
    fp = fingerprint(payload, current)
    with transaction.atomic():
        change = ConnectChange.objects.create(
            kind=ConnectChange.QC_PORTS, payload=payload, widening=True, fingerprint=fp,
            preview={'gains': [f'Quick Connect initiators on port {port}'], 'loses': [], 'widening': True,
                     'before': current, 'after': sorted(current + [port])},
            base_version=identity.get().connect_policy_version, proposed_by=user,
            status=ConnectChange.AWAITING_SECOND, note=f'Accept Quick Connect initiators on port {port}')
        pc = tp('app_connection', f'Agit8or Connect: accept Quick Connect initiators on port {port}',
                {'connect_change': change.pk, 'fingerprint': fp},
                [f'Quick Connect initiator port {port}'], user, request=request)
        change.protected_change_id = pc.pk
        change.save(update_fields=['protected_change_id'])
    audit_log.record('qc.initiator_port_proposed', 'pending', user=user,
                     detail={'port': port, 'change': change.pk, 'protected_change': pc.pk})
    return pc


def apply_change(change, approver, *, protected=False):
    """Applied by the tech_access applier after the second approval. The
    port list must still be what it was when the change was proposed."""
    from .models import ConnectChange, InstallationIdentity
    from .source_policy import ChangeRefused
    if not protected:
        raise ChangeRefused('Adding a Quick Connect port needs a second administrator.')
    if identity.kill_switch_engaged():
        raise ChangeRefused('Connected applications are stopped by the emergency kill switch.')
    ident = identity.get()
    with transaction.atomic():
        row = InstallationIdentity.objects.select_for_update().get(pk=ident.pk)
        change = ConnectChange.objects.select_for_update().get(pk=change.pk)
        if change.kind != ConnectChange.QC_PORTS or change.status != ConnectChange.AWAITING_SECOND:
            raise ChangeRefused('This change is no longer waiting to be applied.')
        current = approved_ports()
        if fingerprint(change.payload, current) != change.fingerprint:
            raise ChangeRefused('The approved ports changed since this was proposed. Propose it again.')
        port = int(change.payload.get('port') or 0)
        try:
            validate_port(port, current=current)
        except ValidationError as e:
            raise ChangeRefused(' '.join(e.messages))
        if approver is not None and approver.pk == change.proposed_by_id:
            raise ChangeRefused('A different administrator has to approve this.')
        row.qc_initiator_ports = sorted(current + [port])
        row.save(update_fields=['qc_initiator_ports'])
        change.status, change.approved_by, change.applied_at = ConnectChange.APPLIED, approver, timezone.now()
        change.save(update_fields=['status', 'approved_by', 'applied_at'])
    audit_log.record('qc.initiator_port_added', 'ok', user=approver,
                     detail={'port': port, 'change': change.pk, 'proposed_by': change.proposed_by_id})
    _audit_admin(approver, f'Agit8or Connect Quick Connect initiator port {port} approved',
                 {'port': port, 'change': change.pk})
    return change


def remove(port, request):
    """Narrowing: applied now by this administrator (fresh password)."""
    from .models import InstallationIdentity
    user = request.user
    if not _fresh(request):
        raise PortRefused('Re-enter your password to remove a Quick Connect port.')
    try:
        port = int(str(port).strip())
    except (TypeError, ValueError):
        raise ValidationError('Enter a port number.')
    ident = identity.get()
    with transaction.atomic():
        row = InstallationIdentity.objects.select_for_update().get(pk=ident.pk)
        current = approved_ports()
        if port not in current:
            raise ValidationError(f'Port {port} is not approved.')
        row.qc_initiator_ports = [p for p in current if p != port]
        row.save(update_fields=['qc_initiator_ports'])
    audit_log.record('qc.initiator_port_removed', 'ok', user=user, detail={'port': port})
    _audit_admin(user, f'Agit8or Connect Quick Connect initiator port {port} removed', {'port': port})
    return port

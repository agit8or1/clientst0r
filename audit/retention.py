"""Audit retention policies (roadmap 151.8, WP-11).

Each audit entry belongs to one class; each class has a minimum retention
period (AuditRetentionPolicy row, or the default below). Because the audit
log is a hash chain that is only ever shortened from its start
(audit.chain.prune_before), a clean-up removes entries oldest-first and stops
at the first entry that its class still keeps. So the effective retention is
"nothing younger than the longest period of any entry before it" — stated on
the integrity page, never hidden.

The vault class defaults to seven years (ARCHITECTURE §10.3). "Everything
else" defaults to 30 days, the floor ``manage.py audit_chain prune`` and the
Maintenance page already enforced, so installs that never touch this page
keep their behaviour for non-vault entries.
"""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

VAULT = 'vault'
OTHER = 'other'
MIN_DAYS = 30
MAX_DAYS = 36500

# class -> (label, default days, description)
CLASSES = {
    VAULT: ('Vault', 7 * 365, 'Credential disclosures, vault changes, vault security events and key changes'),
    OTHER: ('Everything else', MIN_DAYS, 'All other audit entries'),
}

VAULT_OBJECT_TYPES = ('password', 'personal_vault', 'personalvault', 'secure_note')


def vault_q():
    """Entries in the vault class."""
    return (Q(object_type__in=VAULT_OBJECT_TYPES) | Q(object_type__startswith='vault')
            | Q(extra_data__event_class='vault') | Q(extra_data__operation='credential_disclosure'))


def class_q(action_class):
    return vault_q() if action_class == VAULT else ~vault_q()


def keep_days():
    """{class: days} from the policy rows, defaults for classes without one.
    Raises on a database error (callers fail closed)."""
    from .models import AuditRetentionPolicy
    out = {k: v[1] for k, v in CLASSES.items()}
    for row in AuditRetentionPolicy.objects.filter(action_class__in=list(CLASSES)):
        out[row.action_class] = max(MIN_DAYS, int(row.keep_days))
    return out


def first_protected_seq(base_seq=0, now=None):
    """The smallest chain sequence number after ``base_seq`` that a retention
    policy still keeps, or None when every sealed entry is past its period."""
    from .models import AuditLog
    now = now or timezone.now()
    best = None
    for action_class, days in keep_days().items():
        seq = (AuditLog.objects.filter(chain_seq__gt=base_seq, timestamp__gte=now - timedelta(days=days))
               .filter(class_q(action_class)).order_by('chain_seq').values_list('chain_seq', flat=True).first())
        if seq is not None and (best is None or seq < best):
            best = seq
    return best


def rows():
    """Display rows for the integrity page: class, label, days, default."""
    from .models import AuditRetentionPolicy
    stored = {r.action_class: r for r in AuditRetentionPolicy.objects.filter(action_class__in=list(CLASSES))
              .select_related('updated_by')}
    days = keep_days()
    out = []
    for key, (label, default, description) in CLASSES.items():
        r = stored.get(key)
        out.append({'key': key, 'label': label, 'description': description, 'days': days[key],
                    'default': default, 'updated_by': r.updated_by if r else None,
                    'updated_at': r.updated_at if r else None})
    return out

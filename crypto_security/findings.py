"""Findings from the policy result of every record (158).

    refresh(organization, now=None) -> Outcome      creates, updates, reopens and resolves
    set_status(finding, status, user, note)         what people may set by hand
    assign(finding, user, actor)

One finding per rule (or evidence gap), algorithm and purpose at a customer.
Only evidence resolves a finding: a fresh record that meets the policy or is
switched off. A closed ticket or missing evidence never does. The customer's
switch row is locked, so two runs at once can't number or count twice.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from . import assessment, policies, switches, vocab
from .engine import risk, taxonomy
from .models import (
    BusinessContext,
    CryptoRecord,
    Finding,
    FindingEvent,
    FindingImpact,
    ScopeSwitch,
    ScoringConfig,
)

PURPOSE_LABELS = dict(vocab.PURPOSES)
GAP_ACTIONS = {
    'not_recognized': 'Find out which algorithm this is, for example from the vendor.',
    'no_rule': 'Decide with a security specialist whether it may be used. The policy says nothing about it.',
    'key_size_missing': 'Record the key size. Without it the policy cannot be applied.',
    'not_shown_in_use': 'Check whether it is in use. A capability alone does not show that.',
    'conflict': 'Check the setting on the asset and correct the source that is wrong.',
    'no_evidence': 'Collect evidence under an authorization.', 'stale_evidence': 'Collect new evidence.',
}
MEANING = {
    'critical': 'The policy does not allow this today, and it protects something important or exposed.',
    'high': 'This needs to be replaced ahead of normal planning.',
    'medium': 'This is being phased out. Schedule the replacement.',
    'low': 'This is fine today. Include the replacement in future planning.',
    'unknown': 'There is not enough current information to judge this.',
}


@dataclass
class Outcome:
    created: int = 0
    reopened: int = 0
    resolved: int = 0
    open: int = 0


class NotAllowed(RuntimeError):
    """The module, this customer or the emergency stop does not allow a run."""


def log(finding, kind, before='', after='', note='', actor=None):
    return FindingEvent.objects.create(finding=finding, kind=kind, before=before, after=after, note=note[:1000],
                                       actor=actor)


# --- reading -----------------------------------------------------------------------

def _contexts(organization):
    return {row.asset_key: row for row in BusinessContext.objects.filter(organization=organization)}


def _context(contexts, record, assets):
    row = contexts.get(record.asset_id or 0) or contexts.get(0)
    if row is None:
        return risk.Context(assets=assets)
    return risk.Context(row.exposure, row.criticality, row.data_class, row.lifetime, row.trust, row.no_fix, assets)


def _group(record, result):
    """What the finding is about, or None when nothing has to be done."""
    if result.outcome == 'not_in_use' or (result.outcome == 'compliant' and result.next_date is None):
        return None
    name = record.algorithm_key or record.algorithm_name.strip().lower()
    return (result.rule_id or result.reason, name, record.purpose)


def _collect(organization, profile, now):
    """({group: [(record, result)]}, {record id: group or None})"""
    groups, seen = defaultdict(list), {}
    rows = CryptoRecord.objects.filter(organization=organization, retired_at=None).select_related('current')
    for record, result in assessment.results(rows, profile, now):
        if result.reason == 'not_in_use_then':
            continue        # opens nothing, and settles nothing either
        group = seen[record.pk] = _group(record, result)
        if group:
            groups[group].append((record, result))
    return groups, seen


# --- writing -----------------------------------------------------------------------

def _digest(profile, group):
    return hashlib.sha256(json.dumps([profile.key, *group]).encode()).hexdigest()


def _explain(profile, result, best):
    rule = next((r for r in profile.rules if r['id'] == result.rule_id), None)
    source = profile.sources[rule['source']] if rule else None
    return {
        'why': assessment.REASONS[result.reason], 'meaning': MEANING.get(best.level, ''),
        'rule': rule['title'] if rule else '', 'note': (rule or {}).get('note', ''),
        'action': rule['action'] if rule and result.reason not in GAP_ACTIONS else GAP_ACTIONS.get(result.reason, ''),
        'source': {'title': source['title'], 'url': source['url']} if source else {},
        'factors': [list(pair) for pair in best.factors], 'missing': list(best.missing),
        'next_status': result.next_status, 'planned': result.planned,
    }


def _title(record, rule):
    """One rule can cover several algorithms, and each has its own finding."""
    known = taxonomy.get(record.algorithm_key)
    name = known.label if known else record.algorithm_name
    subject = rule if rule and name.lower() in rule.lower() else f'{rule} ({name})' if rule else name
    return f'{subject}: {PURPOSE_LABELS[record.purpose]}'[:300]


class _Run:
    def __init__(self, organization, profile, now):
        self.org, self.now, self.outcome = organization, now, Outcome()
        self.profile = profile
        self.version, self.weights = ScoringConfig.current()
        self.contexts = _contexts(organization)
        self.existing = {f.group_key: f for f in Finding.objects.select_for_update().filter(organization=organization)}
        self.next_number = (Finding.objects.filter(organization=organization).aggregate(n=Max('number'))['n'] or 0) + 1

    def rate(self, members):
        """[(record, result, Risk)], the most urgent first."""
        assets, today = len({r.asset_id for r, _ in members if r.asset_id}), timezone.localdate(self.now)
        rated = [(record, result, risk.classify(result, _context(self.contexts, record, assets), record.purpose, today,
                                                self.weights)) for record, result in members]
        return sorted(rated, key=lambda row: (-risk.RANK[row[2].level], -row[2].points, row[0].pk))

    def write(self, group, members):
        rated = self.rate(members)
        record, result, best = rated[0]
        explanation = _explain(self.profile, result, best)
        values = {
            'profile_version': self.profile.version, 'level': best.level, 'points': best.points,
            'scoring_version': self.version, 'explanation': explanation, 'deadline': result.next_date,
            'reason': result.reason, 'algorithm_name': record.algorithm_name, 'last_seen_at': self.now,
            'title': _title(record, explanation['rule'])}
        key = _digest(self.profile, group)
        finding = self.existing.get(key)
        if finding is None:
            finding = self.create(key, record, result, values)
        else:
            self.update(finding, values)
        self.impacts(finding, rated)
        return finding

    def create(self, key, record, result, values):
        finding = Finding.objects.create(
            organization=self.org, number=self.next_number, group_key=key, profile_key=self.profile.key,
            rule_id=result.rule_id, algorithm_key=record.algorithm_key, purpose=record.purpose,
            first_seen_at=self.now, **values)
        self.next_number += 1
        self.outcome.created += 1
        log(finding, 'created', after=finding.level)
        return finding

    def update(self, finding, values):
        if finding.level != values['level']:
            log(finding, 'classified', finding.level, values['level'], values['explanation']['why'])
        for name, value in values.items():
            setattr(finding, name, value)
        finding.save()

    def impacts(self, finding, rated):
        known = {row.record_id: row for row in finding.impacts.all()}
        fresh = []
        for record, result, one in rated:
            row = known.get(record.pk)
            if row is None:
                fresh.append(FindingImpact(finding=finding, record=record, outcome=result.outcome, level=one.level,
                                           points=one.points, first_seen_at=self.now))
            elif (row.outcome, row.level, row.points, row.cleared_at) != (result.outcome, one.level, one.points, None):
                back = row.cleared_at is not None
                row.outcome, row.level, row.points, row.cleared_at = result.outcome, one.level, one.points, None
                row.save()
                fresh += [row] if back else []
        FindingImpact.objects.bulk_create([row for row in fresh if row.pk is None], batch_size=500)
        if fresh and not finding.is_open:
            self.move(finding, 'reopened', 'It was found again.')
            self.outcome.reopened += 1

    def move(self, finding, status, note):
        before, finding.status = finding.status, status
        finding.resolved_at = self.now if status == 'resolved' else None
        finding.save()
        log(finding, 'status', before, status, note)

    def set_aside(self):
        """Findings of a policy that no longer applies here. They come back if it is chosen again."""
        for finding in [f for f in self.existing.values() if f.status not in Finding.CLOSED and f.profile_key != self.profile.key]:
            finding.impacts.filter(cleared_at=None).update(cleared_at=self.now)
            self.move(finding, 'not_applicable', f'Another policy applies now: {self.profile.title}')

    def clear(self, seen, written):
        """Clear impacts that current evidence settles; resolve what has none left."""
        by_group = {f.group_key: f.pk for f in written.values()}
        open_rows = FindingImpact.objects.filter(finding__organization=self.org, cleared_at=None).values_list(
            'pk', 'record_id', 'finding_id')
        settled = [pk for pk, record_id, finding_id in open_rows
                   if record_id in seen and self.settled(seen[record_id], finding_id, by_group)]
        for start in range(0, len(settled), 500):
            FindingImpact.objects.filter(pk__in=settled[start:start + 500]).update(cleared_at=self.now)
        for finding in Finding.objects.select_for_update().filter(organization=self.org).exclude(status__in=Finding.CLOSED).exclude(
                impacts__cleared_at=None):
            self.move(finding, 'resolved', 'Current evidence shows that nothing is left to do here.')
            self.outcome.resolved += 1

    def settled(self, group, finding_id, by_group):
        if group is None:
            return True
        # Covered by another rule now. A gap in the evidence settles nothing.
        return group[0] not in GAP_ACTIONS and by_group.get(_digest(self.profile, group)) != finding_id


def refresh(organization, now=None) -> Outcome:
    if not switches.module_enabled() or switches.suspended() or not switches.scope_enabled(organization.pk):
        raise NotAllowed('Cryptographic Security is off for this customer, or stopped.')
    now = now or timezone.now()
    with transaction.atomic():
        switch = ScopeSwitch.objects.select_for_update().get(organization=organization, site_key=0)
        profile = policies.profile_for(organization)
        groups, seen = _collect(organization, profile, now)
        run = _Run(organization, profile, now)
        run.set_aside()
        written = {group: run.write(group, members) for group, members in sorted(groups.items())}
        run.clear(seen, written)
        ScopeSwitch.objects.filter(pk=switch.pk).update(assessed_at=now)
        run.outcome.open = Finding.objects.filter(organization=organization).exclude(status__in=Finding.CLOSED).count()
    return run.outcome


# --- people ------------------------------------------------------------------------

BY_HAND = tuple((key, label) for key, label in Finding.STATUSES if key not in Finding.NOT_BY_HAND)
NEEDS_NOTE = frozenset({'false_positive', 'not_applicable', 'deferred'})


def set_status(finding, status, user, note=''):
    if status not in dict(BY_HAND):
        raise ValidationError('This state is set by evidence or by an approved exception.')
    if status in NEEDS_NOTE and not note.strip():
        raise ValidationError('Say why.')
    with transaction.atomic():
        row = Finding.objects.select_for_update().get(pk=finding.pk)
        if row.status == 'accepted_risk':
            raise ValidationError('An exception is in force. Revoke it first.')
        if row.status != status:
            log(row, 'status', row.status, status, note, user)
            row.status = status
            row.save()
    return row


def assign(finding, person, actor):
    from accounts.permission_utils import has_perm_for_org
    from psa.visibility import is_msp_staff
    if person is not None and not (person.is_active and is_msp_staff(person) and (
            person.is_superuser or has_perm_for_org(person, finding.organization, 'crypto_view_findings'))):
        raise ValidationError('This person has no access to the findings of this customer.')
    with transaction.atomic():
        row = Finding.objects.select_for_update().get(pk=finding.pk)
        if row.assignee_id != (person.pk if person else None):
            log(row, 'assigned', str(row.assignee or ''), str(person or ''), actor=actor)
            row.assignee = person
            row.save(update_fields=['assignee', 'updated_at'])
    return row


def exposure(organization):
    """Open findings by class. Accepted ones are counted apart, never as solved."""
    gross, accepted = Counter(), Counter()
    for level, status in Finding.objects.filter(organization=organization).exclude(
            status__in=Finding.CLOSED).values_list('level', 'status'):
        gross[level] += 1
        accepted[level] += status == 'accepted_risk'
    return [{'key': key, 'label': label, 'all': gross[key], 'accepted': accepted[key]}
            for key, label in risk.CLASSES if key in MEANING]

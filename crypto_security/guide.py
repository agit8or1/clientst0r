"""Guided setup and task guides (158).

The setup keeps no state of its own: whether a step is done is read from the
settings and records it is about. It can be left at any time, continued by
someone else, and never claims something that was undone since.
"""
from __future__ import annotations

from dataclasses import dataclass

from django.urls import reverse
from django.utils import timezone

from . import access, authorization, policies, switches
from .models import (
    AlertSubscription,
    BusinessContext,
    CollectionAuthorization,
    CryptoRecord,
    CryptoSecuritySettings,
    ProfileChoice,
    ReportSchedule,
    ScopeSwitch,
    Snapshot,
)

SETTINGS, READ, SCOPES = access.SETTINGS_PERM, 'crypto_view_findings', 'crypto_manage_authorization'


@dataclass(frozen=True)
class Step:
    title: str
    text: str
    state: str          # done, todo, optional
    now: str            # what is set at the moment
    url: str            # '' when this person can't do it
    action: str


def _setting(user, org, page='settings'):
    allowed = access.can_manage_install(user, 'crypto_manage_retention' if page == 'retention' else SETTINGS)
    return reverse(f'crypto_security:{page}') if allowed else ''


def _customer(user, org, page, perm):
    return reverse(f'crypto_security:{page}', args=[org.pk]) if access.has_perm(user, org, perm) else ''


def _on(key):
    return switches.feature_enabled(key)


def _switch_step(user, org):
    on = ScopeSwitch.objects.filter(organization=org, site_key=0, enabled=True).exists()
    return Step('Switch the module on for this customer', 'Until then nothing is collected, assessed or shown for the customer.',
                'done' if on else 'todo', 'On' if on else 'Off', _customer(user, org, 'customer', SCOPES), 'Open the customer')


def _collect_step(user, org):
    on = _on('collection_enabled')
    return Step('Allow collecting inventory', 'The switch for every customer. Without an approved authorization it still collects nothing. '
                'Integrations have their own switch and are optional.', 'done' if on else 'todo', 'On' if on else 'Off',
                _setting(user, org), 'Open settings')


def _scope_step(user, org):
    rows = authorization.current(org.pk)
    waiting = CollectionAuthorization.objects.filter(organization=org, status=CollectionAuthorization.DRAFT).count()
    names = ', '.join(sorted({row.get_source_display() for row in rows}))
    text = f'{waiting} waiting for approval' if waiting and not names else names or 'None'
    return Step('Choose the sources and approve what may be collected', 'An authorization names the source, the assets, the kinds of '
                'records, how sensitive they may be, how long it runs and how long evidence is kept. Read it again before you approve it.',
                'done' if names else 'todo', text, _customer(user, org, 'scope_list', SCOPES), 'Open authorizations')


def _policy_step(user, org):
    profile, own = policies.profile_for(org), ProfileChoice.objects.filter(organization=org).exists()
    return Step('Choose the policy', 'What counts as allowed depends on the publication you follow. A date in it may bind only some '
                'organizations; the policy page says which.', 'done' if own else 'optional',
                f'{profile.title}{"" if own else " (the standard choice)"}', _customer(user, org, 'customer_policy', 'crypto_manage_policies'),
                'Choose a policy')


def _facts_step(user, org):
    count = BusinessContext.objects.filter(organization=org).count()
    return Step('State what is important', 'Say what is reachable from the internet, critical, or has to stay secret for years. It decides '
                'the order of the work. What you leave out is shown as not known.', 'done' if count else 'todo',
                f'{count} stated' if count else 'Nothing stated', _customer(user, org, 'context_list', READ), 'Open business facts')


def _keep_step(user, org):
    on = CryptoSecuritySettings.get().cleanup_enabled
    return Step('Decide how long data is kept', 'Nothing is deleted until you switch it on.', 'done' if on else 'optional',
                'Expired records are deleted' if on else 'Everything is kept', _setting(user, org, 'retention'), 'Open periods')


def _switch(title, text, key, page_action='Open settings', note=''):
    def step(user, org):
        on = _on(key)
        return Step(title, text, 'done' if on else 'optional', ('On' + note) if on else 'Off', _setting(user, org), page_action)
    return step


def _message_step(user, org):
    on, mine = _on('notifications_enabled'), AlertSubscription.objects.filter(user=user).exists()
    url = _customer(user, org, 'finding_list', READ) and reverse('crypto_security:alert_list') if on else _setting(user, org)
    return Step('Choose your alerts', 'Nobody gets messages until they ask for them.', 'done' if on and mine else 'optional',
                'You receive alerts' if on and mine else 'On, but you receive nothing' if on else 'Off', url,
                'Open alerts' if on else 'Open settings')


def _report_step(user, org):
    on, count = _on('reports_enabled'), ReportSchedule.objects.filter(organization=org, active=True).count()
    url = _customer(user, org, 'schedule_list', 'crypto_schedule_reports') if on else _setting(user, org)
    return Step('Plan reports', 'Once a month is a good start.', 'done' if on and count else 'optional',
                f'{count} planned' if on else 'Off', url, 'Open schedules' if on else 'Open settings')


def _evidence_step(user, org):
    count = CryptoRecord.objects.filter(organization=org, retired_at=None).count()
    return Step('Bring in the first inventory', 'Import a file; the import page has a template. Each row is checked against the authorization '
                'before it is stored.', 'done' if count else 'todo', f'{count} records', _customer(user, org, 'import', 'crypto_import'),
                'Import')


def _baseline_step(user, org):
    last = Snapshot.objects.filter(organization=org).first()
    return Step('Assess and read the results', 'Look at the unknown ones too: they need evidence before anyone can say they are fine.',
                'done' if last else 'todo', f'Last on {timezone.localdate(last.taken_at)}' if last else 'Never',
                _customer(user, org, 'finding_list', READ), 'Open findings')


STEPS = (
    _switch_step, _collect_step, _scope_step, _policy_step, _facts_step, _evidence_step,
    _switch('Assess every day', 'Otherwise someone has to start each assessment.', 'scheduled_assessments_enabled'), _baseline_step,
    _keep_step, _message_step, _report_step,
    _switch('Show progress to the customer', 'Only totals, reports you publish and questions you ask.', 'portal_enabled'),
)


def setup(user, org):
    """(steps, how many are done, the first one that has to be done)"""
    steps = [step(user, org) for step in STEPS]
    return steps, sum(step.state == 'done' for step in steps), next((step for step in steps if step.state == 'todo'), None)


# --- tasks -------------------------------------------------------------------------

@dataclass(frozen=True)
class Task:
    title: str
    perm: str
    page: str
    steps: tuple
    switch: str = ''
    install: bool = False


TASKS = (
    Task('Authorize a source', SCOPES, 'scope_list', (
        'Choose "New authorization" and the source.', 'Name the assets, or every asset, and leave out what must never be read.',
        'Choose the kinds of records and write down why.', 'Check the preview: it counts the assets it covers today.',
        'Approve it with your password.')),
    Task('Import an inventory or a bill of materials', 'crypto_import', 'import', (
        'Take the template, or a CycloneDX file.', 'Remove passwords and keys; a file that holds any is refused.',
        'Read the preview: what is stored and what is refused, with the reason.', 'Confirm.')),
    Task('Choose a policy', 'crypto_manage_policies', 'customer_policy', (
        'Read to whom each policy applies.', 'Choose one.', 'Assess again: findings follow the new policy.')),
    Task('Create a policy of your own, or review a new version', 'crypto_manage_standards', 'policies', (
        'Import the file. Nothing changes yet.', 'Open it and read what differs, and for which customers.',
        'Someone with the permission approves it with a password.', 'You can go back to the version before.'), install=True),
    Task('Plan the migration', READ, 'plan_list', (
        'Give the serious findings an estimate.', 'Create a plan with a budget and compare the approaches.',
        'Look at the dates that are not met.', 'Approve it. Then create a project or a draft quote from it.')),
    Task('Create tickets', 'crypto_create_tickets', 'finding_list', (
        'Choose the findings.', 'Check the preview.', 'Create the ticket. Closing it later doesn\'t settle a finding: evidence does.'),
        switch='remediation_enabled'),
    Task('Ask for an exception', 'crypto_manage_exceptions', 'finding_list', (
        'Open the finding and choose "Ask for an exception".', 'Give a reason, the protection in the meantime and an end date.',
        'Someone else approves it.', 'You can ask the customer to agree first.')),
    Task('Check what vendors say', READ, 'vendor_list', (
        'Add the product with the document you read.', 'Without an answer, copy the prepared questions and send them yourself.',
        'Check the statement again after half a year.'), install=True),
    Task('Make a report for management or for technicians', 'crypto_generate_reports', 'report_center', (
        'Choose a report; the search helps.', 'Choose the period and for whom it is.', 'Read it, then download it.'),
        switch='reports_enabled'),
    Task('Publish a report to the customer', 'crypto_publish_reports', 'report_center', (
        'Make the report for "The customer".', 'Read all of it.', 'Publish it. The customer finds it in the portal.'),
        switch='reports_enabled'),
    Task('End the work for a customer', 'crypto_manage_retention', 'customer_data', (
        'Download the inventory and the reports the customer should have.', 'Switch the module off for the customer.',
        'Delete everything, or let the periods run out.')),
)


def tasks(user, org):
    """[(Task, address)] this person can do now."""
    for task in TASKS:
        if task.switch and not switches.feature_enabled(task.switch):
            continue
        if task.install and task.perm != READ:
            if access.can_manage_install(user, task.perm):
                yield task, reverse(f'crypto_security:{task.page}')
        elif access.has_perm(user, org, task.perm):
            yield task, reverse(f'crypto_security:{task.page}', args=[] if task.install else [org.pk])


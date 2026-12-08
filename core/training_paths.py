"""Training paths (113.11): per-role checklists of Clientst0r Docs sections,
with each user's own progress.

A path is an ordered list of steps; each step opens one section of a guide in
core/guides.py (`guide` slug + heading `anchor`). Paths are fixed here, not
stored: the guides are the single source, and core/tests/test_training_paths.py
fails when a step points at a guide or heading that no longer exists.

Which paths a user sees follows their dashboard preset
(core.dashboard_widgets.preset_for_user, the same role rule the dashboard
uses): MSP staff see every staff path, with the ones for their role marked
"for your role"; customer users see only the customer path. Progress
(core.models.TrainingStepProgress) is the user's own ticks and grants
nothing.
"""
from __future__ import annotations

from dataclasses import dataclass

from core.dashboard_widgets import (
    PRESET_ADMIN, PRESET_CUSTOMER, PRESET_L1, PRESET_L2, PRESET_L3, PRESET_MANAGER, PRESET_SALES,
    preset_for_user,
)

TECHS = (PRESET_ADMIN, PRESET_MANAGER, PRESET_L3, PRESET_L2, PRESET_L1)
STAFF = TECHS + (PRESET_SALES,)


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    guide: str
    anchor: str = ''
    why: str = ''


@dataclass(frozen=True)
class Path:
    key: str
    title: str
    summary: str
    icon: str
    roles: tuple          # presets the path is recommended for
    steps: tuple
    customer: bool = False  # the only kind a customer user sees


PATHS = (
    Path('first-day', 'Your first day', 'Find your way around, secure your account and work one ticket.',
         'fa-flag-checkered', STAFF, (
             Step('navigation', 'The dashboard and navigation', 'getting-started',
                  'the-dashboard-and-navigation', 'Where everything lives and how the sidebar is arranged.'),
             Step('customer', 'Choosing the customer you work for', 'getting-started',
                  'choosing-the-customer-you-work-for', 'Every page follows the customer you pick.'),
             Step('two-factor', 'Two-factor sign-in', 'your-account', 'two-factor-sign-in',
                  'Protect your account before you open customer data.'),
             Step('shortcuts', 'Dashboard and navigation shortcuts', 'your-account',
                  'dashboard-and-navigation-shortcuts', 'Ctrl+K, favourites and your dashboard layout.'),
             Step('ticket', 'Working a ticket', 'getting-started', 'working-a-ticket'),
             Step('help', 'Finding help: Clientst0r Docs', 'getting-started', 'finding-help-clientst0r-docs'),
         )),
    Path('technician', 'Technician essentials', 'The daily service-desk loop: queue, tickets, time and the '
         'customer record.', 'fa-screwdriver-wrench', TECHS, (
             Step('queue', 'My Queue', 'my-work', 'my-queue', 'What to work on next.'),
             Step('ticket-list', 'The ticket list', 'tickets', 'the-ticket-list'),
             Step('create-ticket', 'Creating a ticket', 'tickets', 'creating-a-ticket'),
             Step('work-ticket', 'Working a ticket', 'tickets', 'working-a-ticket'),
             Step('timesheet', 'My Timesheet', 'my-work', 'my-timesheet', 'Log time so it can be billed.'),
             Step('customer-360', 'Customer 360: where it lives', 'customer-360', 'where-it-lives'),
             Step('vault', 'Password Vault: reveal, copy and two-factor codes', 'password-vault',
                  'an-entry-reveal-copy-and-two-factor-codes'),
             Step('kb', 'Writing a knowledge base article', 'knowledge-base', 'writing-an-article'),
         )),
    Path('service-manager', 'Service manager', 'Dispatch, approvals, security alerts and billing readiness.',
         'fa-people-arrows', (PRESET_ADMIN, PRESET_MANAGER), (
             Step('dispatch', 'Dispatch Board', 'tickets', 'dispatch-board'),
             Step('timesheet-approvals', 'Timesheet Approvals', 'my-work', 'timesheet-approvals'),
             Step('schedule', 'My Schedule and Shift Schedule', 'my-work', 'my-schedule-and-shift-schedule'),
             Step('alerts', 'The security alert list', 'security-alerts-and-incidents', 'the-alert-list'),
             Step('incidents', 'Incidents', 'security-alerts-and-incidents', 'incidents'),
             Step('ready-billing', 'Ready for Billing', 'billing', 'ready-for-billing'),
             Step('kb-approval', 'Draft, review, approval and publishing', 'knowledge-base',
                  'draft-review-approval-and-publishing'),
         )),
    Path('administrator', 'Administrator', 'Set up the installation safely: modules, roles, security and '
         'backups.', 'fa-user-shield', (PRESET_ADMIN,), (
             Step('admin-page', 'The Administration page', 'admin-guide', 'the-administration-page'),
             Step('setup-assistant', 'Setup assistant', 'admin-guide', 'setup-assistant'),
             Step('modules', 'Modules: turning features on and off', 'admin-guide',
                  'modules-turning-features-on-and-off'),
             Step('roles', 'How roles combine', 'roles-and-access', 'how-roles-combine'),
             Step('security-features', 'Security Features', 'security-settings', 'security-features'),
             Step('key-escrow', 'Backups: key escrow', 'backup-and-restore',
                  'key-escrow-do-this-before-you-rely-on-backups', 'Do this before you rely on backups.'),
             Step('safety', 'Safety rules that no setting changes', 'admin-guide',
                  'safety-rules-that-no-setting-changes'),
         )),
    Path('sales', 'Sales', 'From lead to signed quote and renewal.', 'fa-handshake',
         (PRESET_ADMIN, PRESET_MANAGER, PRESET_SALES), (
             Step('deal-flow', 'How a deal moves through the CRM', 'crm', 'how-a-deal-moves-through-the-crm'),
             Step('pipeline', 'Pipeline', 'crm', 'pipeline'),
             Step('build-quote', 'Building a quote', 'quotes-and-licensing', 'building-a-quote'),
             Step('e-signature', 'Customer acceptance and e-signature', 'quotes-and-licensing',
                  'customer-acceptance-and-e-signature'),
             Step('renewals', 'Renewals', 'quotes-and-licensing', 'renewals'),
         )),
    Path('customer', 'Using the support portal', 'Raise and follow tickets, approvals and your '
         'notification settings.', 'fa-life-ring', (PRESET_CUSTOMER,), (
             Step('home', 'The home page: My Tickets', 'customer-portal', 'the-home-page-my-tickets'),
             Step('raise', 'Raising a ticket and guided requests', 'customer-portal',
                  'raising-a-ticket-and-guided-requests'),
             Step('follow', 'Following a ticket, replying and Cc', 'customer-portal',
                  'following-a-ticket-replying-and-cc'),
             Step('approvals', 'Approvals', 'customer-portal', 'approvals'),
             Step('notifications', 'Notification preferences, feedback and surveys', 'customer-portal',
                  'notification-preferences-feedback-and-surveys'),
         ), customer=True),
)
PATHS_BY_KEY = {p.key: p for p in PATHS}


def user_role(request):
    from core.middleware import get_request_organization
    return preset_for_user(request.user, get_request_organization(request))


def paths_for(request):
    """[(path, recommended)] this user may follow, recommended first."""
    role = user_role(request)
    is_customer = role == PRESET_CUSTOMER
    out = [(p, role in p.roles) for p in PATHS if p.customer == is_customer]
    out.sort(key=lambda pr: not pr[1])
    return out


def path_for(request, key):
    """The path if this user may follow it, else None."""
    for p, recommended in paths_for(request):
        if p.key == key:
            return p, recommended
    return None


def step_url(step):
    from django.urls import reverse
    url = reverse('core:guide', args=[step.guide])
    return f'{url}#{step.anchor}' if step.anchor else url


def done_keys(user, path):
    from core.models import TrainingStepProgress
    valid = {s.key for s in path.steps}
    return set(TrainingStepProgress.objects.filter(user=user, path_key=path.key, step_key__in=valid)
               .values_list('step_key', flat=True))


def progress(user, paths):
    """{path_key: (done, total)} in one query."""
    from core.models import TrainingStepProgress
    rows = TrainingStepProgress.objects.filter(user=user, path_key__in=[p.key for p in paths]
                                               ).values_list('path_key', 'step_key')
    done = {}
    for pk, sk in rows:
        done.setdefault(pk, set()).add(sk)
    return {p.key: (len(done.get(p.key, set()) & {s.key for s in p.steps}), len(p.steps)) for p in paths}

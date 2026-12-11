"""OPTIONAL AI demo fixture for the README media: Resolution Intelligence
(115.5 suggested solutions, 115.6 automatic internal notes) shown on a
Northwind Logistics ticket WITHOUT calling any model.

The application's own pipeline runs end to end — the ticket post_save signal
queues the automatic note, `resolution.process_triggers` claims it with the
assigned technician's access, `build_context` redacts and bounds the
evidence, `resolution_result.parse_note` / `parse_suggestions` validate the
answer, references are resolved against what the technician may open, and
the output is stored and audited. Only the provider call is replaced:
`policy_call.complete_for_org` returns the fixed JSON below and
`policy_call.model_label` reads "Demo fixture (no model called)", so every
screen that shows the output also says where it came from.

Nothing here is imported by the application. Isolated demo database only.

    DEMO_DIR=/var/tmp/clientst0r-demo PYTHONPATH=scripts/demo:. python scripts/demo/seed_ai_fixture.py
    ... seed_ai_fixture.py process     # only process queued automatic notes (used by the feature video)

Steps (idempotent; records are looked up before they are created):
- Service Intelligence: Troubleshooting suggestions and Automatic internal
  notes on; automatic notes when a ticket is created; Northwind's AI policy
  allows AI Troubleshoot and shares ticket text.
- A resolved history ticket (shared drives after a VPN reconnect) so the
  suggestions can cite a real earlier ticket.
- Ticket "Internet works but the shared drives don't open" from Dana
  Whitfield, assigned to Jordan Reyes: automatic note (pending review) and
  on-demand suggestions (pending review).
- Ticket "Scanner to folder fails on the warehouse copier", whose automatic
  note was accepted: it shows as an AI-labelled internal note in the
  conversation, and not in the portal.
"""
import os
import re
import sys

_ROOT = os.environ.get('DEMO_ROOT') or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT); sys.path.insert(0, os.path.join(_ROOT, 'scripts', 'demo')); os.chdir(_ROOT)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'demo_settings')
import django  # noqa: E402
django.setup()

from django.conf import settings  # noqa: E402

if 'demo' not in str(settings.DATABASES['default']['NAME']).lower() or \
        'sqlite' not in settings.DATABASES['default']['ENGINE']:
    sys.exit('Refusing to seed: this is not the demo database.')

import json  # noqa: E402
from datetime import timedelta  # noqa: E402

from django.contrib.auth import get_user_model  # noqa: E402
from django.utils import timezone  # noqa: E402

from assets.models import Contact  # noqa: E402
from core.models import Organization  # noqa: E402
from psa.models import Queue, Ticket, TicketComment, TicketPriority, TicketStatus, TicketType  # noqa: E402
from psa_ai.models import AIBusinessPolicy  # noqa: E402
from psa_ai.services import policy_call  # noqa: E402
from service_intelligence import resolution  # noqa: E402
from service_intelligence.models import (  # noqa: E402
    ResolutionOutput, ResolutionSettings, ResolutionTrigger, ServiceIntelligenceSettings)

FIXTURE_LABEL = 'Demo fixture (no model called)'
User = get_user_model()
org = Organization.objects.get(name='Northwind Logistics')
lead = User.objects.get(username='demo.tech')
dana = Contact.objects.filter(organization=org, first_name='Dana', last_name='Whitfield').first()
# Dana's portal account: the tickets read as her requests, as if submitted in the portal.
requester = User.objects.filter(username='demo.dwhitfield').first() or lead

SHARES_SUBJECT = "Internet works but the shared drives don't open"
SHARES_BODY = ("Since this morning I can browse the web and read email, but the S: and P: drives show a red X and "
               "\\\\nwl-fs01\\shared says the network path was not found. Two other people in dispatch have the "
               "same problem. I am working from the office today, not over the VPN. I restarted my laptop once.")
HISTORY_SUBJECT = "Shared drives don't open after VPN reconnect"
COPIER_SUBJECT = 'Scanner to folder fails on the warehouse copier'


def say(msg):
    print(f'  {msg}')


# --- the fixed "model" ------------------------------------------------------------

def _ids(user_text, prefix):
    return [m for m in re.findall(r'^\[([A-Z]+\d+)\]', user_text, re.M) if m.startswith(prefix)]


def _fixture_answer(system, user_text):
    obs = _ids(user_text, '') or ['T1']
    first = obs[:1]
    history = re.findall(r'^ticket (\S+)$', user_text, re.M)
    if 'Write an internal note' in user_text or 'internal note for the technicians' in system:
        if 'copier' in user_text.lower() or 'scan' in user_text.lower():
            return {
                'summary': 'Scan-to-folder from the warehouse copier stopped after the file server password change; '
                           'the copier still holds the old SMB credentials for the scan account.',
                'findings': [
                    {'text': 'Scans fail with "authentication error" since Monday.', 'basis': 'fact',
                     'evidence': first},
                    {'text': 'The scan account password was rotated on the file server last week.',
                     'basis': 'assumption'}],
                'suspected_cause': {'text': 'Stale credentials for the scan account stored on the copier.',
                                    'basis': 'hypothesis'},
                'proposed_resolution': 'Update the scan-to-folder credentials on the copier from the vault entry, '
                                       'then send a test scan.',
                'next_steps': ['Open the copier address book entry for the scan folder.',
                               'Enter the current scan account credentials (revealed from the vault).',
                               'Send a one-page test scan to the folder.'],
                'impact': 'Warehouse staff cannot scan delivery notes; they are emailing photos meanwhile.',
                'risks': ['Locking the scan account out with repeated wrong attempts.'],
                'rollback': ['Restore the previous address book entry from the copier backup.'],
                'verification': ['A test scan lands in \\\\nwl-fs01\\scans\\warehouse.']}
        return {
            'summary': 'Several dispatch users on the office LAN can reach the internet but not the file server by '
                       'name. The pattern points at name resolution or SMB authentication rather than the uplink.',
            'findings': [
                {'text': 'Internet and email work; mapped drives S: and P: fail with "network path not found".',
                 'basis': 'fact', 'evidence': first},
                {'text': 'At least three users in dispatch are affected; the user is on site, not on the VPN.',
                 'basis': 'fact', 'evidence': first},
                {'text': 'A similar ticket was resolved by correcting DNS settings handed out after a network change.',
                 'basis': 'assumption'}],
            'suspected_cause': {'text': 'Clients are resolving nwl-fs01 through a public DNS server instead of the '
                                        'domain controller, so the file server name does not resolve.',
                                'basis': 'hypothesis'},
            'proposed_resolution': 'Confirm which DNS servers the affected laptops use; if DHCP hands out a public '
                                   'resolver, restore the domain controller as the first DNS server and renew leases.',
            'next_steps': ['Ask for the output of ipconfig /all from one affected laptop.',
                           'Check the DHCP scope options for the dispatch VLAN.',
                           'Test name resolution and SMB reachability with the read-only commands in Suggested solutions.'],
            'impact': 'Dispatch cannot open shared route plans; work continues from local copies.',
            'risks': ['Changing DHCP options affects every device on the VLAN at its next lease renewal.'],
            'rollback': ['Restore the previous DHCP scope options from the switch configuration backup.'],
            'verification': ['nslookup nwl-fs01 returns the internal address from an affected laptop.',
                             'S: and P: reconnect after sign-out and sign-in.']}
    return {
        'summary': 'Office users reach the internet but not \\\\nwl-fs01. Check name resolution first, then SMB '
                   'reachability and authentication, before looking at the file server itself.',
        'likely_causes': [
            {'text': 'DNS: clients receive a public resolver from DHCP and cannot resolve internal names.',
             'basis': 'hypothesis', 'likelihood': 'high'},
            {'text': 'Several users are affected at once on the office LAN, which points at the network side '
                     'rather than one laptop.', 'basis': 'fact', 'likelihood': 'medium', 'evidence': first}],
        'alternative_causes': [
            {'text': 'SMB authentication: Kerberos failing because of time skew with the domain controller.',
             'basis': 'hypothesis', 'likelihood': 'medium'},
            {'text': 'The file server or its SMB service is down.', 'basis': 'hypothesis', 'likelihood': 'low'},
            {'text': 'A VPN client left a split-tunnel DNS setting behind.', 'basis': 'assumption',
             'likelihood': 'low'}],
        'diagnostic_sequence': [
            {'step': 'Confirm the DNS servers in use on one affected laptop.', 'command': 'ipconfig /all'},
            {'step': 'Resolve the file server name against the configured resolver.', 'command': 'nslookup nwl-fs01'},
            {'step': 'Check that SMB answers on the file server.',
             'command': 'Test-NetConnection nwl-fs01 -Port 445'},
            {'step': 'Compare the laptop clock with the domain controller.', 'command': 'w32tm /query /status'},
            {'step': 'List the current SMB connections and their state.', 'command': 'Get-SmbConnection'}],
        'suggested_commands': [
            {'command': 'ipconfig /all', 'purpose': 'Which DNS servers DHCP handed out'},
            {'command': 'nslookup nwl-fs01', 'purpose': 'Does the internal name resolve'},
            {'command': 'Test-NetConnection nwl-fs01 -Port 445', 'purpose': 'Is SMB reachable'},
            {'command': 'klist', 'purpose': 'Are Kerberos tickets present'}],
        'questions_for_customer': ['Did anything change on the network or Wi-Fi yesterday?',
                                   'Does \\\\10.20.0.15\\shared open when typed by address?'],
        'missing_information': ['ipconfig /all output from an affected laptop',
                                'Whether wired and wireless users are both affected'],
        'risks': ['Restarting the file server would interrupt users who still have access.'],
        'required_permissions': ['Read access to the DHCP scope and switch configuration',
                                 'Local administrator on one affected laptop for diagnostics'],
        'escalation': {'recommended': True, 'to': 'Network team (L3)',
                       'reason': 'If the DHCP scope is correct and DNS still fails, the cause is likely on the '
                                 'core switch or firewall.'},
        'complexity': 'medium',
        'skill_level': 'tier2',
        'rollback': ['Restore the previous DHCP scope options from the configuration backup.'],
        'verification_steps': ['nslookup returns the internal address', 'Mapped drives reconnect at sign-in',
                               'Customer confirms dispatch can open the route plans'],
        'references': [{'type': 'ticket', 'id': t, 'why': 'Same symptom; resolved by correcting DNS'}
                       for t in history[:2]]}


def _fake_complete(org_, policy, profile, system, user_text):
    text = json.dumps(_fixture_answer(system, user_text))
    return text, 1800, 650


def install_fixture():
    """Replace the provider call in this process only."""
    policy_call.complete_for_org = _fake_complete
    policy_call.model_label = lambda profile: FIXTURE_LABEL


# --- configuration ----------------------------------------------------------------

def configure():
    si = ServiceIntelligenceSettings.load()
    if si.pk is None:
        si.save()
    for f in ('troubleshooting_suggestions', 'automatic_internal_notes'):
        setattr(si, f, True)
    si.save()
    rs = ResolutionSettings.load()
    rs.notes_on_ticket_created = True
    rs.notes_on_customer_reply = True
    rs.save()
    pol = AIBusinessPolicy.objects.get(organization=org)
    for f, v in (('troubleshoot_enabled', True), ('share_ticket_text', True), ('ai_excluded', False)):
        if hasattr(pol, f):
            setattr(pol, f, v)
    pol.save()
    say('Service Intelligence: suggestions + automatic notes on (ticket created, customer reply)')


def _ticket(subject, body, *, status='new', assigned=True, **extra):
    t = Ticket.objects.filter(organization=org, subject=subject).first()
    if t:
        return t, False
    t = Ticket.objects.create(
        organization=org, subject=subject, contact=dana, description=body,
        priority=TicketPriority.objects.order_by('pk').first(), status=TicketStatus.objects.get(slug=status),
        queue=Queue.objects.order_by('pk').first(), ticket_type=TicketType.objects.order_by('pk').first(),
        created_by=requester, assigned_to=lead if assigned else None, client_can_view=True, **extra)
    return t, True


def history():
    t, created = _ticket(HISTORY_SUBJECT, 'After reconnecting to the VPN the S: drive is missing and '
                                          '\\\\nwl-fs01\\shared cannot be found. Internet works.')
    if created:
        resolved = TicketStatus.objects.filter(is_terminal=True).order_by('pk').first()
        Ticket.objects.filter(pk=t.pk).update(
            status=resolved or t.status, resolved_at=timezone.now() - timedelta(days=41),
            created_at=timezone.now() - timedelta(days=42),
            resolution_summary='The VPN profile pushed a public DNS server. Restored the domain controller as the '
                               'first resolver in the profile; drives reconnected after sign-in.')
    ResolutionTrigger.objects.filter(ticket=t, processed_at__isnull=True).delete()
    say(f'history ticket {t.ticket_number}')
    return t


def process():
    install_fixture()
    out = resolution.process_triggers()
    say(f'automatic notes: {out}')
    return out


def shares_ticket():
    t, created = _ticket(SHARES_SUBJECT, SHARES_BODY)
    process()
    if not ResolutionOutput.objects.filter(ticket=t, kind=ResolutionOutput.KIND_SUGGESTIONS).exists():
        install_fixture()
        resolution.generate(lead, t, ResolutionOutput.KIND_SUGGESTIONS)
    say(f'shares ticket {t.ticket_number}: outputs '
        f'{list(ResolutionOutput.objects.filter(ticket=t).values_list("kind", "status", "trigger"))}')
    return t


def copier_ticket():
    t, created = _ticket(COPIER_SUBJECT, 'The copier in the warehouse shows "authentication error" when we scan '
                                         'to the shared folder. It worked until Monday.', status='new')
    process()
    pending = ResolutionOutput.objects.filter(ticket=t, kind=ResolutionOutput.KIND_NOTE,
                                              status=ResolutionOutput.STATUS_PENDING).first()
    if pending:
        resolution.accept(lead, pending)
    if not TicketComment.objects.filter(ticket=t, is_internal=False, author=lead).exists():
        TicketComment.objects.create(ticket=t, author=lead, is_internal=False,
                                     body='Thanks Dana, I am looking at the copier now and will update you within '
                                          'the hour. You can keep emailing the delivery notes meanwhile.')
    say(f'copier ticket {t.ticket_number}: accepted note '
        f'{ResolutionOutput.objects.filter(ticket=t, status="accepted").exists()}')
    return t


if __name__ == '__main__':
    install_fixture()
    if sys.argv[1:] == ['process']:
        process()
        sys.exit(0)
    configure()
    history()
    shares_ticket()
    copier_ticket()

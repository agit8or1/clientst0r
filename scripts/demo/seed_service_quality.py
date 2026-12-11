"""Service Intelligence history for the README and gallery (no AI involved).

Run after seed_si.py. Uses the application's own functions, so every row is
what the product itself would have recorded:

- closure requirements (115.11): resolution documented and customer notified
  for the installation, required checklist steps for Northwind Logistics,
  time entries for the installation;
- a few weeks of reply checks (115.1) and response reviews (115.2, the
  built-in heuristic review, never a model) on synthetic replies by four
  technicians at the four client customers, through gate_public_reply and
  response_review.review(use_ai=False); dates are spread over the last 45 days
  so the communication quality report has trends to show;
- an onsite visit prepared (115.9) on the first onsite appointment, from the
  onsite example template, for the visit sheet.

Isolated demo database only (demo_settings). Every name and reply is invented.
Idempotent: skipped when its rows already exist.

    DEMO_DIR=/var/tmp/clientst0r-demo PYTHONPATH=scripts/demo:. python scripts/demo/seed_service_quality.py
"""
import os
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

from datetime import timedelta  # noqa: E402

from django.contrib.auth import get_user_model  # noqa: E402
from django.utils import timezone  # noqa: E402

from core.models import Organization  # noqa: E402
from psa.models import Ticket, TicketAppointment  # noqa: E402
from service_intelligence import field, response_review  # noqa: E402
from service_intelligence.communication import gate_public_reply  # noqa: E402
from service_intelligence.models import (  # noqa: E402
    ChecklistTemplate, ClosureRequirementPolicy, ReplyCheckRecord, ResponseReview, VisitPreparation)
from service_intelligence.models import quality as Q  # noqa: E402

User = get_user_model()
lead = User.objects.get(username='demo.tech')
nwl = Organization.objects.get(name='Northwind Logistics')

REPLIES = [
    # (technician, text) — a mix of clean replies and the habits the rules catch.
    ('demo.tech', 'Hi, I have restarted the print spooler and the queue is clear. Next step: please print a test '
                  'page and reply here if it fails again. I will check back tomorrow at 10:00.'),
    ('demo.tech', 'Thanks for the details. I can see the access point lost its uplink. I will replace the patch lead '
                  'this afternoon and update you by 15:00.'),
    ('demo.ipatel', 'Fixed the DNS issue ASAP, the DHCP scope had the wrong resolver. Should be ok now.'),
    ('demo.ipatel', 'Please send me your password so I can check the mailbox rules.'),
    ('demo.ipatel', 'I reset the MFA registration. Next step: sign in on your phone and approve the prompt; I will '
                    'confirm with you at 14:00.'),
    ('demo.mokafor', 'Done.'),
    ('demo.mokafor', 'The NAS RAID is rebuilding after the disk swap, ETA 6h. Do not power it off. I will confirm '
                     'when it finishes.'),
    ('demo.mokafor', 'The VPN profile had split tunnelling off, I changed the MTU and the IKEv2 settings, should be '
                     'ok.'),
    ('demo.lchen', 'Hello, the new laptop is imaged and enrolled. Next step: we will hand it over on Thursday at '
                   '09:00 at your desk; please bring your old laptop.'),
    ('demo.lchen', 'The certificate on the website renews automatically on the 14th. Nothing for you to do; I will '
                   'confirm after the renewal.'),
]


def say(msg):
    print(f'  {msg}')


def closure_policies():
    rows = [
        (Q.SCOPE_INSTALLATION, None, Q.REQ_RESOLUTION, True, 'Say what fixed it, in a sentence the next technician '
                                                             'can use.'),
        (Q.SCOPE_INSTALLATION, None, Q.REQ_NOTIFIED, False, 'Tell the customer what was done before closing.'),
        (Q.SCOPE_INSTALLATION, None, Q.REQ_TIME, False, 'Log the time, billable or not.'),
        (Q.SCOPE_CUSTOMER, nwl, Q.REQ_CHECKLIST, False, 'Northwind: finish the required checklist steps.'),
    ]
    for scope, org_, req, mandatory, guidance in rows:
        ClosureRequirementPolicy.objects.get_or_create(
            scope=scope, organization=org_, queue=None, ticket_type=None, priority=None, requirement=req,
            defaults=dict(mandatory=mandatory, guidance=guidance, created_by=lead, updated_by=lead))
    say(f'closure requirements: {ClosureRequirementPolicy.objects.count()}')


def communication_history():
    if ResponseReview.objects.exists():
        say('communication history: already there')
        return
    tickets = list(Ticket.objects.filter(organization__name__in=(
        'Northwind Logistics', 'Ridgeline Dental Group', 'Harbor Point Credit Union', 'Cascade Manufacturing'))
        .order_by('pk'))
    now = timezone.now()
    n = 0
    for round_ in range(3):
        for i, (username, text) in enumerate(REPLIES):
            user = User.objects.get(username=username)
            t = tickets[(i * 3 + round_ * 5) % len(tickets)]
            when = now - timedelta(days=3 + round_ * 14 + i, hours=i)
            before_r = set(ResponseReview.objects.values_list('pk', flat=True))
            before_c = set(ReplyCheckRecord.objects.values_list('pk', flat=True))
            response_review.review(t, user, text, use_ai=False)
            gate_public_reply(t, user, text, acknowledged=(i % 2 == 0))
            ResponseReview.objects.exclude(pk__in=before_r).update(created_at=when)
            ReplyCheckRecord.objects.exclude(pk__in=before_c).update(created_at=when)
            n += 1
    say(f'communication history: {n} replies, {ResponseReview.objects.count()} reviews, '
        f'{ReplyCheckRecord.objects.count()} check records')


def visit():
    appt = TicketAppointment.objects.filter(mode='onsite', technician=lead).order_by('start').first()
    if appt is None:
        say('visit: no onsite appointment')
        return
    if VisitPreparation.objects.filter(appointment=appt).exists():
        say('visit: already prepared')
        return
    tmpl = ChecklistTemplate.objects.filter(category='onsite').order_by('is_example', 'pk').first()
    prep, added = field.prepare_visit(appt.ticket, appt, tmpl, user=lead)
    say(f'visit prepared on {appt.ticket.ticket_number} (preparation {prep.pk}, {len(added)} steps)')


if __name__ == '__main__':
    closure_policies()
    communication_history()
    visit()

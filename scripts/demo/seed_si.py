"""Service Intelligence demo data for the acceptance pass (scripts/ux/si_acceptance.py).

Run after seed_demo.py and seed_c360.py. Adds to the demo's Northwind
Logistics customer:

- communication rules (115.1): two mandatory installation rules (asking for a
  password or code, a secret pasted in a reply), wording to avoid and
  unexplained acronyms for the customer, a reply-length rule for one contact;
- communication preferences (115.3) for the customer and for Dana Whitfield;
- a checklist template with a pass / fail branch (115.8), applied to a new
  ticket with the deciding step answered, so the process flow shows a taken
  and an untaken branch;
- a laptop standard for the customer (preferred Dell, approved Lenovo,
  prohibited Acer) and a draft quote and a draft requisition with an Acer
  laptop line (116.7);
- a technician whose client scope is two customers (116.33): demo.cmorgan.

Isolated demo database only (demo_settings). Every name is invented.
Idempotent: records are looked up before they are created.

    DEMO_DIR=/var/tmp/clientst0r-demo PYTHONPATH=scripts/demo:. python scripts/demo/seed_si.py
"""
import os
import sys
from decimal import Decimal

_ROOT = os.environ.get('DEMO_ROOT') or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT); sys.path.insert(0, os.path.join(_ROOT, 'scripts', 'demo')); os.chdir(_ROOT)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'demo_settings')
import django  # noqa: E402
django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

if 'demo.sqlite3' not in str(settings.DATABASES['default']['NAME']):
    sys.exit('Refusing to seed: this is not the demo database.')

from accounts.models import Membership, Role, UserProfile, UserType  # noqa: E402
from assets.models import Contact  # noqa: E402
from core.models import Organization  # noqa: E402
from customer360.models import StandardEntry, TechnologyCategory, TechnologyStandard  # noqa: E402
from psa.models import (  # noqa: E402
    PurchaseRequisition, PurchaseRequisitionLineItem, Queue, Quote, QuoteLineItem, Ticket, TicketChecklistItem,
    TicketPriority, TicketStatus, TicketType)
from service_intelligence import workflows as wf  # noqa: E402
from service_intelligence.models import (  # noqa: E402
    ChecklistTemplate, ChecklistTemplateStep, CommunicationPreference, CommunicationRule)

User = get_user_model()
org = Organization.objects.get(name='Northwind Logistics')
msp = Organization.objects.get(name='Beacon Managed IT')
lead = User.objects.get(username='demo.tech')          # Jordan Reyes, superuser technician
dana = Contact.objects.get(organization=org, first_name='Dana', last_name='Whitfield')

SI_TICKET = 'Warehouse office printer unreachable after the switch replacement'
STANDARDS_TITLE = 'Dispatch office laptops — 2 seats'


def say(msg):
    print(f'  si: {msg}')


# -- communication rules (115.1) -----------------------------------------------------------

def rule(name, rule_key, level, scope='installation', parameters=None, guidance='', mandatory=False, **target):
    r = CommunicationRule.objects.filter(name=name).first()
    if r is None:
        r = CommunicationRule(name=name, rule_key=rule_key, level=level, scope=scope, parameters=parameters or {},
                              guidance=guidance, mandatory=mandatory, created_by=lead, updated_by=lead, **target)
        r.clean()
        r.save()
    return r


rule('Never ask for passwords or codes', 'credential_request', 'correct', mandatory=True,
     guidance='Ask the customer to reset the password, or send a secure message.')
rule('No secrets in replies', 'secret_in_reply', 'correct', mandatory=True,
     guidance='Remove it and use a secure message instead.')
rule('Northwind: wording to avoid', 'banned_phrase', 'warn', scope='customer', organization=org,
     parameters={'values': ['ASAP => a time you can commit to', 'per my last email']},
     guidance='Northwind asked for plain, specific replies.')
rule('Northwind: explain network terms', 'unexplained_acronyms', 'acknowledge', scope='customer', organization=org,
     parameters={'values': ['SSID = wireless network name', 'DHCP = automatic address assignment',
                            'VLAN = network segment']},
     guidance='The warehouse supervisors are not network specialists.')
rule('Dana Whitfield: keep it short', 'too_long', 'info', scope='contact', contact=dana,
     parameters={'words': 150})
say('communication rules')

# -- communication preferences (115.3) -----------------------------------------------------

CommunicationPreference.objects.get_or_create(organization=org, contact=None, defaults=dict(
    technical_level='simple', preferred_length='short', format='summary_with_eta',
    notes='Plain English, no acronyms; say when the next update comes.', updated_by=lead))
CommunicationPreference.objects.get_or_create(organization=org, contact=dana, defaults=dict(
    technical_level='technical', format='step_by_step',
    notes='Dana is the IT contact; technical detail is welcome.', updated_by=lead))
say('communication preferences')

# -- branching checklist on a ticket (115.8) -----------------------------------------------

TEMPLATE_NAME = 'Network device unreachable'
tmpl = ChecklistTemplate.objects.filter(name=TEMPLATE_NAME).order_by('-version').first()
if tmpl is None:
    tmpl = ChecklistTemplate.objects.create(
        name=TEMPLATE_NAME, category='network', created_by=lead,
        description='Find out whether a device that stopped answering is a cabling or an addressing problem.')
    made = {}
    for n, (key, title, after, branch) in enumerate([
            ('scope', 'Confirm which device and since when', None, ''),
            ('ping', 'Ping the device from the switch', 'scope', ''),
            ('addr', 'Check the address reservation', 'ping', 'pass'),
            ('dns', 'Update the print server port', 'addr', ''),
            ('cable', 'Check the patch cable and switch port', 'ping', 'fail'),
            ('swap', 'Move the device to a known good port', 'cable', ''),
            ('confirm', 'Print a test page with the customer', None, '')], 1):
        made[key] = ChecklistTemplateStep.objects.create(
            template=tmpl, order=n, title=title, depends_on=made.get(after), branch_on=branch, required=True)
    wf.approve_template(tmpl, user=lead)
    wf.set_template_active(tmpl, True, user=lead)
    tmpl.refresh_from_db()

ticket = Ticket.objects.filter(organization=org, subject=SI_TICKET).first()
if ticket is None:
    ticket = Ticket.objects.create(
        organization=org, subject=SI_TICKET, contact=dana,
        description='The HP printer in the warehouse office stopped printing after the switch was replaced on '
                    'Friday. Other devices on the floor work.',
        priority=TicketPriority.objects.order_by('pk').first(), status=TicketStatus.objects.get(slug='new'),
        queue=Queue.objects.order_by('pk').first(), ticket_type=TicketType.objects.order_by('pk').first(),
        created_by=lead, assigned_to=lead)
if not ticket.checklist_items.exists():
    wf.apply_template(ticket, tmpl, user=lead)

    def item(label):
        return TicketChecklistItem.objects.get(ticket=ticket, label=label)
    wf.set_step_status(item('Confirm which device and since when'), 'done', user=lead)
    wf.set_step_status(item('Ping the device from the switch'), 'done', user=lead, outcome='pass')
say(f'branching checklist on {ticket.ticket_number}')

# -- technology standard and conflicting documents (116.7) ---------------------------------

laptops = TechnologyCategory.objects.get(slug='desktops-laptops')
std, _ = TechnologyStandard.objects.get_or_create(organization=org, category=laptops, defaults=dict(
    warranty_years=3, warranty_type='onsite', replacement_months=48, min_ram_gb=16, min_storage_gb=256))
for kind, maker in (('preferred', 'Dell'), ('approved', 'Lenovo'), ('prohibited', 'Acer')):
    StandardEntry.objects.get_or_create(standard=std, kind=kind, manufacturer_name=maker)

quote = Quote.objects.filter(client_org=org, title=STANDARDS_TITLE).first()
if quote is None:
    quote = Quote.objects.create(organization=msp, client_org=org, title=STANDARDS_TITLE, created_by=lead)
    for i, (desc, price) in enumerate((('Acer Aspire 5 laptop, 16 GB, 512 GB SSD', '849.00'),
                                       ('Setup and data transfer, 2 hours', '190.00'))):
        QuoteLineItem.objects.create(quote=quote, sort_order=i, description=desc, quantity=2,
                                     unit_price=Decimal(price))
pr = PurchaseRequisition.objects.filter(client_org=org, title=STANDARDS_TITLE).first()
if pr is None:
    pr = PurchaseRequisition.objects.create(organization=msp, client_org=org, title=STANDARDS_TITLE,
                                            requested_by=lead)
    PurchaseRequisitionLineItem.objects.create(requisition=pr, description='Acer Aspire 5 laptop', sku='NX.A5.512',
                                               quantity=2, unit_price=Decimal('849.00'))
say(f'standards conflict on {quote.quote_number} and {pr.pr_number}')

# -- a technician limited to two customers (116.33) ----------------------------------------

scoped, created = User.objects.get_or_create(username='demo.cmorgan', defaults=dict(
    first_name='Casey', last_name='Morgan', email='casey.morgan@beacon.example', is_staff=True))
if created:
    scoped.set_unusable_password()
    scoped.save()
profile, _ = UserProfile.objects.get_or_create(user=scoped)
profile.user_type = UserType.STAFF
profile.client_scope = 'selected'
profile.save()
in_scope = list(Organization.objects.filter(name__in=['Northwind Logistics', 'Ridgeline Dental Group']))
profile.scope_organizations.set(in_scope)
for o in in_scope:
    Membership.objects.get_or_create(user=scoped, organization=o, defaults=dict(role=Role.EDITOR, is_active=True))
say('scoped technician demo.cmorgan')
print('Service Intelligence demo data ready for Northwind Logistics')

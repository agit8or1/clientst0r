"""Customer 360 data for the Customer 360 guide (docs/CUSTOMER_360.md).

Fills one customer of the demo (Northwind Logistics) with a business profile,
contact roles, a versioned support policy with critical instructions and a
policy checklist, an SLA override, a ticket from a contact who is not an
authorized requestor, a domain with discovered observations and findings,
facility details for a site, vendor accounts, a cloud service, security
controls, backup and DR plans, lifecycle data, roadmap items (one converted to a
ticket and a project) and budget lines, a phone system with numbers and trunks,
door access, video and alarm systems (codes only as vault references to
placeholder entries), host names, a hosting service and a business application.

Isolated demo database only (demo_settings). The demo settings treat the
reserved .example TLD as a public suffix so the domain is not shown as an
internal name. Every name, address, domain and
number is invented; domains use the reserved .example TLD. Discovery runs
against an in-process fake resolver and fake HTTPS answers: nothing leaves the
machine. Idempotent: records are looked up before they are created, so a
second run changes nothing.

    DEMO_DIR=/var/tmp/clientst0r-demo PYTHONPATH=scripts/demo:. python scripts/demo/seed_c360.py
"""
import os
import sys
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

_ROOT = os.environ.get('DEMO_ROOT') or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT); sys.path.insert(0, os.path.join(_ROOT, 'scripts', 'demo')); os.chdir(_ROOT)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'demo_settings')
import django  # noqa: E402
django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.utils import timezone  # noqa: E402

if 'demo.sqlite3' not in str(settings.DATABASES['default']['NAME']):
    sys.exit('Refusing to seed: this is not the demo database.')

from assets.models import Asset, Contact, Service, Vendor  # noqa: E402
from backup_monitoring.models import RestoreTest  # noqa: E402
from core.models import Organization  # noqa: E402
from core.safe_http import FetchError, FetchResult  # noqa: E402
from customer360 import domain_discovery as dd  # noqa: E402
from customer360 import domain_findings  # noqa: E402
from customer360 import policies  # noqa: E402
from customer360 import verification as V  # noqa: E402
from customer360.models import (  # noqa: E402
    BackupPlan, CloudService, ContactRole, CustomerDomain, CustomerProfile, CustomerTerm,
    CustomerVendorAccount, DisasterRecoveryPlan, LocationFacility, PolicyChecklistRule, RecoveryObjective,
    RestoreTestDetail, SecurityAssessment, SecurityControl, SecurityException, TechnologyBudgetLine,
    TechnologyRoadmapItem)
from locations.models import Location  # noqa: E402
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType  # noqa: E402
from service_intelligence import workflows as wf  # noqa: E402
from service_intelligence.models import ChecklistTemplate, ChecklistTemplateStep  # noqa: E402

User = get_user_model()
now = timezone.now()
today = timezone.localdate()

org = Organization.objects.get(name='Northwind Logistics')
lead = User.objects.get(username='demo.tech')          # Jordan Reyes, superuser technician
manager = User.objects.get(username='demo.lchen')      # Lena Chen, account manager


def say(msg):
    print(f'  c360: {msg}')


# -- contacts and roles (116.4) -------------------------------------------------------------

def contact(first, last, **kw):
    c, _ = Contact.objects.get_or_create(organization=org, first_name=first, last_name=last, defaults=kw)
    return c


dana = contact('Dana', 'Whitfield')
aaron = contact('Aaron', 'Lindqvist')
mei = contact('Mei', 'Tanaka', title='IT Coordinator', email='mei.tanaka@northwind.example', phone='614-555-0142')
owen = contact('Owen', 'Castellano', title='Controller', email='owen.castellano@northwind.example',
               phone='614-555-0118')

ROLES = [
    (dana, ContactRole.DECISION_MAKER), (dana, ContactRole.AUTHORIZED_REQUESTOR), (dana, ContactRole.EMERGENCY),
    (mei, ContactRole.AUTHORIZED_REQUESTOR), (mei, ContactRole.TECHNICAL), (mei, ContactRole.SECURITY_COMPLIANCE),
    (mei, ContactRole.AFTER_HOURS), (owen, ContactRole.BILLING), (owen, ContactRole.PURCHASING_APPROVAL),
    (aaron, ContactRole.TECHNICAL),
]
for c, role in ROLES:
    r, created = ContactRole.objects.get_or_create(organization=org, contact=c, role=role,
                                                   defaults={'created_by': lead})
    if created:
        V.verify(r, manager, confidence='high', note='Confirmed with Dana Whitfield')
say('contact roles')

# -- profile (116.3) ------------------------------------------------------------------------

profile, created = CustomerProfile.objects.get_or_create(organization=org, defaults=dict(
    dba='Northwind Freight', industry='Logistics and warehousing', business_type='corporation',
    account_manager=manager, employee_count=85,
    special_instructions='Warehouse scanners run on the WH-SCAN wireless network; never restart NWL-WH-AP07 '
                         'during a shift change (06:00, 14:00, 22:00).',
    updated_by=lead))
if created:
    V.verify(profile, manager, confidence='high', note='Annual review with Dana Whitfield')
for term, meaning in [('WMS', 'Warehouse management system (RouteLedger)'),
                      ('Dock board', 'The wall display at each loading dock showing the next trailers'),
                      ('Night pick', 'The 22:00–06:00 picking shift at the Dayton Depot')]:
    CustomerTerm.objects.get_or_create(organization=org, term=term, defaults={'meaning': meaning, 'created_by': lead})
say('profile')

# -- SLA override (116.34) -----------------------------------------------------------------

p1 = TicketPriority.objects.order_by('pk').first()
if p1 is not None and not org.sla_overrides:
    org.sla_overrides = {p1.code: {'response_minutes': 15, 'resolution_minutes': 180}}
    org.save(update_fields=['sla_overrides', 'updated_at'])
say('SLA override')

# -- checklist template for the policy rule (116.12) ----------------------------------------

TEMPLATE_NAME = 'Northwind: new user setup'
tmpl = ChecklistTemplate.objects.filter(name=TEMPLATE_NAME).order_by('-version').first()
if tmpl is None:
    tmpl = ChecklistTemplate.objects.create(name=TEMPLATE_NAME, category='onboarding', created_by=lead,
                                            description='Accounts, scanner profile and badge for a new hire.')
    for n, title in enumerate(['Confirm the request came from an authorized requestor',
                               'Create the Microsoft 365 account and licence',
                               'Add the user to the WMS and the scanner profile',
                               'Request the building badge from facilities'], 1):
        ChecklistTemplateStep.objects.create(template=tmpl, order=n, title=title, required=True)
    wf.approve_template(tmpl, user=lead)
    wf.set_template_active(tmpl, True, user=lead)
    tmpl.refresh_from_db()
say('checklist template')

# -- support policy (116.10) ---------------------------------------------------------------

POLICY_V1 = {
    'support_hours': 'Monday–Friday 06:00–22:00 Eastern; the Dayton Depot night pick is covered by the on-call '
                     'technician.',
    'sla_notes': 'Scanner outages during a shift count as P1.',
    'requestor_rule': 'anyone',
    'change_approval': 'Changes to the firewall, WMS server or wireless need Dana Whitfield\'s approval by e-mail.',
    'maintenance_windows': 'Sunday 01:00–05:00 Eastern.',
    'onsite_access': 'Sign in at the Columbus HQ front desk; the server room key is with the office manager.',
    'remote_access': 'Through the RMM only. No third-party remote tools.',
    'purchasing_approval': 'Owen Castellano approves anything over $1,000.',
    'escalation': 'Unresolved P1 after 1 hour: call Dana Whitfield, then Mei Tanaka.',
    'technician_instructions': 'Never reboot NWL-DC01 during business hours.',
    'instructions_critical': False,
}
if not policies.current_policy(org):
    policies.save_version(org, POLICY_V1, lead, change_note='First version from the onboarding call')
    v2 = dict(POLICY_V1, requestor_rule='authorized', instructions_critical=True,
              technician_instructions='Never reboot NWL-DC01 or NWL-FS01 during business hours (06:00–22:00).\n'
                                      'Warehouse scanner problems: call the dock lead before touching AP07.',
              notification_requirements='Tell Mei Tanaka before any planned outage, at least 2 business days ahead.')
    policies.save_version(org, v2, manager, change_note='Only authorized requestors; critical instructions added')
policy = policies.current_policy(org)
if policy and not V.verification_for(policy).last_verified_at:
    V.verify(policy, manager, confidence='high', note='Reviewed with Dana Whitfield')
if not PolicyChecklistRule.objects.filter(organization=org).exists():
    ttype = TicketType.objects.filter(name__icontains='request').order_by('pk').first() or \
        TicketType.objects.order_by('pk').first()
    PolicyChecklistRule.objects.create(organization=org, ticket_type=ttype, template=tmpl,
                                       template_family=tmpl.family, template_name=str(tmpl), created_by=lead)
say('support policy')

# -- a ticket from a contact who is not an authorized requestor (116.11) ----------------------

SUBJECT = 'Dock 4 scanner keeps dropping off Wi-Fi'
if not Ticket.objects.filter(organization=org, subject=SUBJECT).exists():
    t = Ticket.objects.create(
        organization=org, subject=SUBJECT, contact=aaron,
        description='Scanner WH-SC-114 at dock 4 loses the WH-SCAN network every few minutes since this morning.',
        priority=TicketPriority.objects.order_by('pk')[1] if TicketPriority.objects.count() > 1 else p1,
        status=TicketStatus.objects.get(slug='new'), queue=Queue.objects.order_by('pk').first(),
        ticket_type=TicketType.objects.order_by('pk').first(), created_by=lead, assigned_to=lead)
    say(f'ticket {t.ticket_number}')

# -- locations and facility (116.13) --------------------------------------------------------

hq = Location.objects.get(organization=org, name='Columbus HQ')
fac, created = LocationFacility.objects.get_or_create(organization=org, location=hq, defaults=dict(
    shipping_address='Northwind Logistics — Receiving\n1180 Harbor Freight Way, Dock C\nColumbus, OH 43219',
    building_access='Front desk 07:00–18:00. After hours: call the on-call number in the support policy; '
                    'the night guard lets you in at the north door.',
    parking='Visitor spaces by the north entrance; never park in the truck lanes.',
    office_hours='Monday–Friday 07:00–18:00; warehouse staffed around the clock.',
    server_room='Ground floor behind reception, room 104. Key with the office manager.',
    network_closets='IDF-1 in the warehouse mezzanine above dock 2; IDF-2 in the break room ceiling.',
    demarc='Fiber demarc on the east wall of room 104, labelled LSF-44871.',
    wireless_notes='WH-SCAN is the scanner network (2.4 GHz only); NW-STAFF for laptops; NW-GUEST isolated.',
    emergency_procedures='Fire alarm panel at the north door. Shut off the UPS only on the fire officer\'s '
                         'instruction.',
    created_by=lead, updated_by=lead))
if created:
    fac.onsite_contacts.set([mei, aaron])
    V.verify(fac, lead, confidence='medium', note='Checked on the site visit')
say('facility')

# -- vendors (116.5) ------------------------------------------------------------------------

def vendor(name, category):
    from django.utils.text import slugify
    v = Vendor.objects.filter(name=name).first()
    if v is None:
        v = Vendor.objects.create(name=name, slug=slugify(name), category=category)
    elif not v.slug:
        v.slug = slugify(name)
        v.save(update_fields=['slug'])
    return v


isp = vendor('Lakeshore Fiber', 'isp')
registrar = vendor('Harborline Domains', 'registrar')
for v, kw in [
    (isp, dict(services_provided='1 Gbps dedicated fiber, Columbus HQ', account_number='LSF-44871',
               support_phone='800-555-0190', contract_start=date(2024, 3, 1),
               contract_end=today + timedelta(days=58), renewal_terms='36-month renewal, 60 days notice',
               auto_renew=True, primary_contact=dana)),
    (registrar, dict(services_provided='Domain registration and DNS hosting', account_number='HD-20931',
                     contract_end=today + timedelta(days=40), primary_contact=mei)),
]:
    acct, created = CustomerVendorAccount.objects.get_or_create(organization=org, vendor=v,
                                                                defaults=dict(kw, created_by=lead))
    if created:
        acct.locations.set([hq])
say('vendor accounts')

# -- domain with discovery (116.8 / 116.9) --------------------------------------------------

DOMAIN = 'northwind-logistics.example'
dom, created = CustomerDomain.objects.get_or_create(organization=org, name=DOMAIN, defaults=dict(
    ownership='customer', registrar='Harborline Domains', registrar_account_id='HD-20931',
    registered_on=date(2014, 5, 12), expires_on=today + timedelta(days=40), auto_renew=False,
    dns_host='Harborline Domains', nameservers='ns1.harborline-dns.example\nns2.harborline-dns.example',
    dnssec='disabled', website_host='Brightpath Hosting', cms='WordPress', cms_version='6.6',
    tls_provider="Let's Encrypt", email_host='Microsoft 365', email_filtering='Microsoft Defender for Office 365',
    spf_record='v=spf1 include:spf.protection.outlook.example -all', dkim_selectors='selector1, selector2',
    dmarc_record='v=DMARC1; p=quarantine; rua=mailto:dmarc@northwind-logistics.example',
    responsible_parties='Mei Tanaka (customer), Beacon Managed IT (DNS changes)',
    discovery_enabled=True, created_by=lead, updated_by=lead))

RDAP_BASE = 'https://rdap.registry.example/'
RDAP_JSON = '''{
  "ldhName": "NORTHWIND-LOGISTICS.EXAMPLE",
  "events": [{"eventAction": "registration", "eventDate": "2014-05-12T00:00:00Z"},
             {"eventAction": "expiration", "eventDate": "%s"}],
  "entities": [{"roles": ["registrar"], "handle": "4242",
                "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Harborline Domains LLC"]]]}],
  "nameservers": [{"ldhName": "NS1.HARBORLINE-DNS.EXAMPLE"}, {"ldhName": "ns2.harborline-dns.example."}],
  "status": ["client transfer prohibited"],
  "secureDNS": {"delegationSigned": false}
}''' % (today + timedelta(days=40)).strftime('%Y-%m-%dT00:00:00Z')
ZONE = {
    (DOMAIN, 'NS'): ['ns1.harborline-dns.example.', 'ns2.harborline-dns.example.'],
    (DOMAIN, 'A'): ['203.0.113.40'],
    (DOMAIN, 'MX'): ['0 northwind-logistics-example.mail.protection.outlook.example.'],
    (DOMAIN, 'TXT'): ['v=spf1 include:spf.protection.outlook.example -all'],
    ('spf.protection.outlook.example', 'TXT'): ['v=spf1 ip4:198.51.100.0/24 -all'],
    (f'_dmarc.{DOMAIN}', 'TXT'): ['v=DMARC1; p=none; rua=mailto:dmarc@northwind-logistics.example'],
    (f'selector1._domainkey.{DOMAIN}', 'TXT'): ['v=DKIM1; k=rsa; p=MIIB'],
}


class FakeDns:
    """In-process answers for the demo domain; nothing is sent."""

    def __init__(self, zone):
        self.zone = zone

    def query(self, name, rdtype):
        return {'records': list(self.zone.get((name, rdtype), [])), 'ad': False, 'rcode': 'NOERROR', 'error': None}


def fake_fetch(url, budget, *, max_bytes, accept=None):
    table = {dd.RDAP_BOOTSTRAP_URL: '{"services": [[["example"], ["%s"]]]}' % RDAP_BASE,
             f'{RDAP_BASE}domain/{DOMAIN}': RDAP_JSON}
    if url not in table:
        raise FetchError('Upstream returned HTTP 404')
    return FetchResult(url, 200, 'application/json', table[url])


def fake_tls(*args, **kwargs):
    expires = now + timedelta(days=62)
    return ('ok', {'host': DOMAIN}, {'host': DOMAIN, 'valid': True, 'issuer': "Let's Encrypt", 'subject': DOMAIN,
                                     'expires_at': expires.isoformat(), 'issued_at': None}, '')


if created or not dom.observations.exists():
    import socket

    def _no_network(*a, **k):
        raise RuntimeError('demo seed: no network')
    with mock.patch.object(dd, '_fetch', fake_fetch), mock.patch.object(dd, 'tls_handshake', fake_tls), \
            mock.patch.object(socket, 'create_connection', _no_network), \
            mock.patch.object(socket.socket, 'connect', _no_network):
        dd.discover_domain(dom, budget_seconds=10, triggered_by='schedule', dns_client=FakeDns(ZONE))
    domain_findings.sync_findings(dom)
say('domain')

# -- cloud (116.15) -------------------------------------------------------------------------

CloudService.objects.get_or_create(organization=org, name='Northwind Microsoft 365 tenant', defaults=dict(
    platform='m365', tenant_identifier='northwindlogistics.onmicrosoft.example',
    admin_portal_url='https://admin.microsoft.example/', auth_method='sso', backup_coverage='partial',
    backup_provider='Mailboxes only; SharePoint not covered', data_residency='United States',
    renewal_date=today + timedelta(days=120), billing_cycle='annual', created_by=lead))
say('cloud')

# -- security (116.17) ----------------------------------------------------------------------

def control(area, **kw):
    c, created = SecurityControl.objects.get_or_create(organization=org, area=area, defaults=dict(kw, created_by=lead))
    return c, created


c, created = control('mfa', requirement='required', required_level='All staff and admin accounts',
                     requirement_source='cyber_insurance', configured_state='configured',
                     configured_detail='Conditional access policy requires MFA for every user.',
                     configured_source='msp_configured', configured_at=now - timedelta(days=60),
                     verification_result='compliant', verified_at=now - timedelta(days=30), verified_by=lead,
                     verification_evidence='Sign-in log sample of 50 users, all with MFA.')
control('edr_av', requirement='required', requirement_source='msp_standard', configured_state='configured',
        configured_detail='EDR agent on every workstation and server.', configured_source='msp_configured',
        configured_at=now - timedelta(days=90))
control('patch_mgmt', requirement='required', requirement_source='msp_standard', configured_state='partial',
        configured_detail='Workstations monthly; servers by hand.', configured_source='msp_documentation',
        configured_at=now - timedelta(days=45))
control('removable_media', requirement='recommended', configured_state='not_configured',
        configured_source='customer_statement', configured_at=now - timedelta(days=20))
control('awareness_training', requirement='required', requirement_source='cyber_insurance',
        configured_state='configured', configured_source='customer_statement',
        configured_at=now - timedelta(days=400), verification_result='compliant',
        verified_at=now - timedelta(days=400), verified_by=lead, verification_valid_days=365,
        verification_evidence='Training completion report for 2025.')
if not SecurityException.objects.filter(organization=org).exists():
    SecurityException.objects.create(
        organization=org, area='removable_media', title='USB storage on the dock label printers',
        reason='The label printers load templates from USB sticks.', scope='Docks 1–6 label printers only',
        compensating_controls='Sticks are kept by the dock lead; EDR scans them on insert.',
        approver_contact=dana, approved_on=today - timedelta(days=30), expires_on=today + timedelta(days=150),
        created_by=lead)
if not SecurityAssessment.objects.filter(organization=org).exists():
    SecurityAssessment.objects.create(organization=org, assessed_on=today - timedelta(days=75),
                                      kind='insurance_questionnaire', assessor='Beacon Managed IT',
                                      summary='Cyber insurance renewal questionnaire completed with Mei Tanaka.',
                                      result='Accepted', next_due=today + timedelta(days=290), created_by=lead)
say('security')

# -- backup and DR (116.18) -----------------------------------------------------------------

dc = Asset.objects.get(organization=org, name='NWL-DC01')
fs = Asset.objects.get(organization=org, name='NWL-FS01')
plan, created = BackupPlan.objects.get_or_create(organization=org, name='Nightly server backup', defaults=dict(
    provider_name='Image backup to the NAS, replicated offsite', schedule='Daily 01:00',
    expected_frequency_hours=24, retention='30 daily, 12 monthly', offsite=True, offsite_location='Backup provider '
    'data centre, Cleveland', immutable=True, encrypted=True, created_by=lead))
if created:
    plan.protected_assets.set([dc, fs])
    V.verify(plan, lead, confidence='high', note='Job list checked in the backup console')
dr, created = DisasterRecoveryPlan.objects.get_or_create(organization=org, name='Columbus HQ recovery', defaults=dict(
    dr_location='Dayton Depot server closet', activation_criteria='Columbus HQ server room unusable for more than '
    '4 hours; Dana Whitfield decides.', created_by=lead))
if created:
    dr.emergency_contacts.set([dana, mei])
    RecoveryObjective.objects.create(plan=dr, asset=dc, rto_minutes=240, rpo_minutes=1440, recovery_order=1)
    RecoveryObjective.objects.create(plan=dr, asset=fs, rto_minutes=480, rpo_minutes=1440, recovery_order=2)
if not RestoreTest.objects.filter(organization=org, system_name='NWL-FS01').exists():
    rt = RestoreTest.objects.create(organization=org, system_name='NWL-FS01', tested_on=today - timedelta(days=21),
                                    result='passed', verified_by=lead, notes='Restored the Shipping share to a '
                                    'test folder and opened ten files.')
    RestoreTestDetail.objects.create(restore_test=rt, asset=fs, backup_plan=plan, duration_minutes=35)
say('backup and DR')

# -- lifecycle, roadmap and budget (116.19 / 116.20) ----------------------------------------

old, _ = Asset.objects.get_or_create(organization=org, name='NWL-APP02', defaults=dict(
    asset_type='server', os_name='Windows Server', os_version='2012 R2 Standard',
    purchase_date=date(2016, 2, 10), warranty_expiry=date(2021, 2, 10), hostname='nwl-app02'))
Asset.objects.filter(organization=org, name='NWL-FW01').update(warranty_expiry=today + timedelta(days=50))
if not TechnologyRoadmapItem.objects.filter(organization=org).exists():
    item = TechnologyRoadmapItem.objects.create(
        organization=org, title='Replace NWL-APP02 (Windows Server 2012 R2)', category='hardware', priority='high',
        status='approved', target_year=today.year + 1, target_quarter=1, estimated_cost=Decimal('7800.00'),
        description='Move the label service to a new virtual server and retire NWL-APP02.',
        source_finding='unsupported_os', source_asset=old, created_by=lead)
    item.assets.set([old])
    TechnologyBudgetLine.objects.create(organization=org, title=item.title, kind='capital_item',
                                        category='hardware', amount=Decimal('7800.00'),
                                        fiscal_year=today.year + 1, fiscal_quarter=1, status='approved',
                                        roadmap_item=item, created_by=lead)
    TechnologyRoadmapItem.objects.create(
        organization=org, title='Wi-Fi refresh in the Dayton Depot warehouse', category='network', priority='medium',
        status='proposed', target_year=today.year + 1, target_quarter=3, estimated_cost=Decimal('14500.00'),
        created_by=lead)
    TechnologyRoadmapItem.objects.create(
        organization=org, title='SharePoint backup for the Microsoft 365 tenant', category='cloud',
        priority='medium', status='scheduled', target_year=today.year + 1, target_quarter=1,
        estimated_cost=Decimal('1200.00'), created_by=lead)
    TechnologyBudgetLine.objects.create(organization=org, title='Laptop replacements (12)', kind='planned_purchase',
                                        category='hardware', amount=Decimal('16800.00'),
                                        fiscal_year=today.year + 1, fiscal_quarter=2, status='planned',
                                        created_by=lead)
say('roadmap and budget')

# -- shared helpers for the later sections ---------------------------------------------------

def vault_ref(title, username='', notes=''):
    """A vault entry the records below point at; the value is a placeholder."""
    from vault.models import Password
    p = Password.objects.filter(organization=org, title=title).first()
    if p is None:
        p = Password(title=title, organization=org, username=username, notes=notes, created_by=lead)
        p.set_password('Demo-Placeholder-0000')
        p.save()
    return p


def vendor_account(name, category, **kw):
    acct, _ = CustomerVendorAccount.objects.get_or_create(organization=org, vendor=vendor(name, category),
                                                          defaults=dict(kw, created_by=lead))
    return acct


dayton = Location.objects.get(organization=org, name='Dayton Depot')

# -- roadmap item conversions (116.20) -------------------------------------------------------

from django.test import RequestFactory  # noqa: E402
from customer360 import roadmap_conversions  # noqa: E402

app02_item = TechnologyRoadmapItem.objects.filter(organization=org, source_finding='unsupported_os').first()
if app02_item is not None and not app02_item.ticket_id:
    rq = RequestFactory().post('/customers/360/roadmap/convert/', REMOTE_ADDR='127.0.0.1')
    rq.user = lead
    for kind in ('ticket', 'project'):
        try:
            roadmap_conversions.convert(rq, org, app02_item, kind)
        except Exception as exc:  # noqa: BLE001 — the demo keeps going without it
            say(f'roadmap conversion {kind} skipped: {exc}')
say('roadmap conversions')

# -- phone systems (116.38) ------------------------------------------------------------------

from customer360.models import PhoneNumber, PhoneSystem, PhoneTrunk  # noqa: E402

voip = vendor_account('Bluefield Voice', 'voip', services_provided='Hosted PBX, 42 seats, SIP trunk at the Dayton '
                      'Depot', account_number='BFV-310552', support_phone='800-555-0147',
                      contract_start=date(2023, 9, 1), contract_end=today + timedelta(days=210),
                      renewal_terms='12-month renewal, 30 days notice', auto_renew=True, primary_contact=mei)
phone_admin = vault_ref('Bluefield Voice admin portal', 'admin@northwind.example', 'Hosted PBX administrator.')
port_pin = vault_ref('Bluefield Voice port-out PIN', notes='Account PIN for porting numbers out.')
pbx, created = PhoneSystem.objects.get_or_create(organization=org, name='Northwind hosted phones', defaults=dict(
    platform='hosted', product='Bluefield Cloud PBX', version='2026.3', vendor_account=voip,
    admin_portal_url='https://portal.bluefield-voice.example/', credential=phone_admin, endpoint_count=6,
    business_hours_routing='Main number rings the auto attendant. 1 Dispatch, 2 Accounts, 3 Warehouse; '
                           '0 rings the front desk.',
    after_hours_routing='After 18:00: the auto attendant offers 1 for the night dispatcher (Dayton Depot) and '
                        'sends everything else to the general voicemail.',
    holiday_routing='Holiday schedule from the portal: closed greeting, then the night dispatcher.',
    auto_attendant='"Thank you for calling Northwind Logistics. For dispatch press 1, accounts 2, the warehouse 3."',
    ring_groups='Dispatch: 4 desks at Columbus HQ, 30 s, then the dispatch queue. Warehouse: the dock leads\' '
                'handsets at both sites.',
    voicemail='General voicemail goes to frontdesk@northwind.example; personal boxes e-mail their owners.',
    notes='Desk phones are provisioned from the Bluefield portal; softphones for the drivers.', created_by=lead))
if created:
    pbx.locations.set([hq, dayton])
    V.verify(pbx, lead, confidence='high', note='Checked the routing in the provider portal')
NUMBERS = [
    ('+1 614 555 0100', 'main', 'Auto attendant', hq, 'complete', ''),
    ('+1 614 555 0101', 'did', 'Dispatch ring group', hq, 'none', ''),
    ('+1 937 555 0160', 'did', 'Dayton Depot dock lead', None, 'none',
     'Moved to the Dayton Depot in October; the emergency address still has to be registered.'),
    ('+1 614 555 0109', 'fax', 'Accounts fax to e-mail', hq, 'none', ''),
    ('+1 800 555 0175', 'toll_free', 'Auto attendant', None, 'complete', 'Customer service line'),
]
for number, ntype, assigned, e911, porting, notes in NUMBERS:
    if not PhoneNumber.objects.filter(organization=org, number=number).exists():
        PhoneNumber.objects.create(organization=org, phone_system=pbx, number=number, number_type=ntype,
                                   assigned_to=assigned, carrier=voip, porting_status=porting,
                                   porting_date=date(2023, 9, 14) if porting == 'complete' else None,
                                   porting_pin=port_pin if porting == 'complete' else None,
                                   emergency_location=e911, notes=notes, created_by=lead)
if not PhoneTrunk.objects.filter(organization=org).exists():
    PhoneTrunk.objects.create(organization=org, phone_system=pbx, name='Dayton Depot SIP trunk', trunk_type='sip',
                              carrier=voip, channels=8, location=dayton, circuit_id='BFV-SIP-7782',
                              notes='Fails over to the hosted PBX if the depot loses internet.', created_by=lead)
    PhoneTrunk.objects.create(organization=org, phone_system=pbx, name='Fire panel and elevator lines',
                              trunk_type='pots', channels=2, location=hq, circuit_id='POTS 614-555-0190/0191',
                              notes='Copper lines kept for the fire panel and the elevator.',
                              created_by=lead)
say('phone systems')

# -- physical security (116.39) --------------------------------------------------------------

from customer360.models import (  # noqa: E402
    AccessControlSystem, AccessDoor, Camera, IntrusionAlarmSystem, VideoSurveillanceSystem)

secco = vendor_account('Keystone Security Integrators', 'security', services_provided='Door access and cameras, '
                       'installed and serviced', account_number='KSI-5583', support_phone='614-555-0133')
monitor_co = vendor_account('Sentinel Alarm Monitoring', 'alarm', services_provided='24/7 alarm monitoring',
                            account_number='SAM-88120', support_phone='800-555-0122', primary_contact=dana)
acs, created = AccessControlSystem.objects.get_or_create(organization=org, name='Columbus HQ door access', defaults=dict(
    platform='Keystone Access Cloud', hosting='hosted', provider_account=secco, installer_account=secco,
    admin_portal_url='https://access.keystone-security.example/',
    admin_credential=vault_ref('Door access admin portal', 'it@northwind.example'),
    uses_cards=True, uses_mobile=True,
    provisioning_procedure='New hire ticket: Mei Tanaka requests the badge; issue a card from the stock in room 104 '
                           'and add the warehouse group only for warehouse staff.',
    deprovisioning_procedure='Leaver ticket: disable the badge in the portal the same day and collect the card.',
    integrations='Directory sync from Microsoft 365 for names only; badges are assigned by hand.', created_by=lead))
if created:
    acs.locations.set([hq])
    acs.authorized_contacts.set([dana, mei])
    for name, reader, sched in [('Front entrance', 'card', 'Unlocked 07:00–18:00 weekdays; badge otherwise.'),
                                ('Warehouse dock door', 'card_keypad', 'Badge and PIN at all times.'),
                                ('Server room 104', 'card', 'IT and the office manager only.')]:
        AccessDoor.objects.create(organization=org, system=acs, name=name, location=hq, reader_type=reader,
                                  schedule=sched, created_by=lead)
    V.verify(acs, lead, confidence='medium', note='Walked the doors on the site visit')
vss, created = VideoSurveillanceSystem.objects.get_or_create(organization=org, name='Columbus HQ cameras', defaults=dict(
    system_type='nvr', platform='Keystone NVR 16', installer_account=secco, retention_days=30,
    storage='16 TB in the NVR, room 104', remote_viewing='Keystone mobile app over the HQ VPN only.',
    export_procedure='Footage requests by e-mail from Dana Whitfield; export to an encrypted USB stick and log it '
                     'on the ticket.',
    admin_credential=vault_ref('Camera NVR admin', 'admin'), created_by=lead))
if created:
    vss.locations.set([hq])
    vss.viewers.set([dana, mei])
    vss.exporters.set([dana])
    for name, place, ctype in [('Front entrance', 'Above the north door', 'dome'),
                               ('Dock 1–3', 'Warehouse wall, facing the dock doors', 'bullet'),
                               ('Parking lot', 'North-east corner pole', 'ptz')]:
        Camera.objects.create(organization=org, system=vss, name=name, location=hq, placement=place,
                              camera_type=ctype, created_by=lead)
dvss, created = VideoSurveillanceSystem.objects.get_or_create(organization=org, name='Dayton Depot cameras',
                                                              defaults=dict(system_type='cloud',
                                                                            platform='Keystone Cloud Video',
                                                                            provider_account=secco, created_by=lead))
if created:
    dvss.locations.set([dayton])
    Camera.objects.create(organization=org, system=dvss, name='Depot gate', location=dayton, camera_type='bullet',
                          placement='Gate post', created_by=lead)
alarm, created = IntrusionAlarmSystem.objects.get_or_create(organization=org, name='Columbus HQ alarm', defaults=dict(
    panel='Keystone IP panel KP-200', panel_location='Panel in room 104; keypads at the north door and dock 1',
    monitoring_account=monitor_co, installer_account=secco, account_number='SAM-88120-01',
    zones='1 North door, 2 Dock doors, 3 Office motion, 4 Server room door',
    schedule='Armed 22:00–06:00 when the warehouse is closed; the night pick disarms the dock zone only.',
    passcode=vault_ref('Alarm monitoring verbal passcode', notes='Verbal passcode for Sentinel.'),
    call_order='Dana Whitfield, then Mei Tanaka; after hours the monitoring company calls the on-call technician.',
    alarm_procedure='Do not reset the panel. Call Sentinel with the account number, give the verbal passcode from '
                    'the vault, then tell Dana Whitfield.', created_by=lead))
if created:
    alarm.locations.set([hq])
    alarm.call_list.set([dana, mei])
    alarm.alarm_codes.set([vault_ref('Alarm arm / disarm code (IT)', notes='Code for the IT user.')])
    V.verify(alarm, lead, confidence='high', note='Call list confirmed with Sentinel')
say('physical security')

# -- host names and hosting services (116.37) -----------------------------------------------

from customer360.models import CustomerHostname, HostingService, HostnameObservation  # noqa: E402

webhost = vendor_account('Brightpath Hosting', 'web_host', services_provided='Managed WordPress for the website',
                         account_number='BPH-40117', support_phone='888-555-0164')
site_host, created = HostingService.objects.get_or_create(organization=org, name='Website hosting', defaults=dict(
    service_type='managed_wordpress', vendor_account=webhost, plan='Business WP', account_id='BPH-40117',
    control_panel_url='https://my.brightpath-hosting.example/',
    credential=vault_ref('Website hosting control panel', 'it@northwind.example'),
    server='203.0.113.40', region='US East', renewal_date=today + timedelta(days=24), auto_renew=False,
    backup_responsibility='provider', backup_details='Daily snapshots kept 14 days by the provider.',
    provider_support='support@brightpath-hosting.example, 888-555-0164', created_by=lead))
if created:
    site_host.domains.set([dom])
    site_host.contacts.set([mei])
    V.verify(site_host, lead, confidence='high', note='Plan and renewal checked in the control panel')
HOSTS = [
    ('www.northwind-logistics.example', 'website', False, '203.0.113.40', site_host, None,
     "Let's Encrypt", today + timedelta(days=62), 'Brightpath Hosting'),
    ('track.northwind-logistics.example', 'website', False, '203.0.113.40', site_host, None,
     "Let's Encrypt", today + timedelta(days=48), 'Brightpath Hosting'),
    ('mail.northwind-logistics.example', 'mail', False, 'northwind-logistics-example.mail.protection.outlook.example',
     None, None, 'Microsoft', None, 'Beacon Managed IT'),
    ('vpn.northwind-logistics.example', 'remote_access', False, '198.51.100.17', None, 'NWL-FW01',
     'Harborline Domains', today + timedelta(days=12), 'Beacon Managed IT'),
    ('wms.northwind-logistics.example', 'application', False, '198.51.100.21', None, 'NWL-APP02',
     "Let's Encrypt", today + timedelta(days=75), 'RouteLedger support'),
    ('dc01.corp.northwind.local', 'other', True, '10.20.0.10', None, 'NWL-DC01', '', None, 'Beacon Managed IT'),
]
for fqdn, purpose, internal, points, hosting, asset_name, tls, tls_exp, resp in HOSTS:
    if CustomerHostname.objects.filter(organization=org, fqdn=fqdn).exists():
        continue
    h = CustomerHostname.objects.create(
        organization=org, fqdn=fqdn, domain=None if internal else dom, is_internal=internal, purpose=purpose,
        points_to=points, hosting_service=hosting,
        asset=Asset.objects.filter(organization=org, name=asset_name).first() if asset_name else None,
        tls_provider=tls, tls_expires_on=tls_exp, owner_contact=mei, responsible=resp, created_by=lead)
    if fqdn.startswith(('vpn.', 'www.')):
        # Check DNS against the in-process fake resolver; the VPN answer differs from the documented address.
        from customer360 import hostnames as hn
        answer = '198.51.100.18' if fqdn.startswith('vpn.') else points
        hn.check_hostname(h, budget_seconds=5, triggered_by='check_now',
                          dns_client=FakeDns({(fqdn, 'A'): [answer]}))
say('host names and hosting')

# -- business application (116.16) ----------------------------------------------------------

from customer360.models import BusinessApplication  # noqa: E402

wms_vendor = vendor_account('RouteLedger', 'line_of_business',
                            services_provided='RouteLedger WMS licences and vendor support',
                            account_number='RL-77310', support_phone='877-555-0133',
                            contract_end=today + timedelta(days=150), renewal_terms='Annual, 60 days notice',
                            primary_contact=mei)
wms_service, _ = Service.objects.get_or_create(organization=org, name='RouteLedger WMS', defaults=dict(
    description='Warehouse management: receiving, pick lists, dock scheduling and shipping labels for both sites.',
    status='operational', criticality='critical', owner=lead))
if not BusinessApplication.objects.filter(service=wms_service).exists():
    wms = BusinessApplication.objects.create(
        service=wms_service, version='11.4.2', vendor_account=wms_vendor, department='Warehouse operations',
        business_owner=dana, hosting='on_prem',
        update_requirements='Vendor-approved builds only; RouteLedger applies updates remotely in the '
                            'Sunday 02:00–05:00 window after a database backup.',
        compatibility_restrictions='Label printing needs the Zebra ZPL driver 5.x; the client runs on '
                                   'Windows 10/11 only.',
        backup_requirements='Nightly SQL backup before 01:00 and a copy kept off the server for 30 days.',
        known_issues='Dock 4 scanners lose their session after Wi-Fi roaming; re-sign in on the scanner.',
        notes='Moving to a new virtual server with the NWL-APP02 replacement (roadmap).', created_by=lead)
    wms.server_assets.set(Asset.objects.filter(organization=org, name='NWL-APP02'))
    wms.database_assets.set(Asset.objects.filter(organization=org, name='NWL-FS01'))
    wms.locations.set([hq, dayton])
    wms.support_contacts.set([mei, aaron])
    wms.credentials.set([vault_ref('RouteLedger WMS administrator', 'wmsadmin', 'Application administrator.')])
    V.verify(wms, lead, confidence='high', note='Version and servers checked with RouteLedger support')
say('business application')

# Custom section (116.23): one section for every customer with one record, so
# the Custom tab is shown (and checked by scripts/ux/c360_acceptance.py).
from customer360 import custom_sections as _cs  # noqa: E402
from customer360.models import CustomSection, CustomSectionRecord  # noqa: E402
insurance, _ = CustomSection.objects.get_or_create(key='cyber-insurance', defaults=dict(
    title='Cyber insurance', icon='fa-shield-halved', applies_to_all=True, repeatable=True, created_by=lead,
    description='Policies the customer holds and what they require of the MSP.',
    fields=_cs.parse_fields('provider | Insurance provider | text | required\n'
                            'policy_type | Policy type | choice | required | choices: Cyber; General\n'
                            'covers_ransom | Covers ransomware | boolean\n'
                            'renewal | Renewal date | date')))
if not CustomSectionRecord.objects.filter(organization=org, section=insurance).exists():
    CustomSectionRecord.objects.create(organization=org, section=insurance, data={
        'provider': 'Lakeshore Mutual', 'policy_type': 'Cyber', 'covers_ransom': True, 'renewal': '2027-03-01'})
say('custom section')
print('Customer 360 demo data ready for', org.name)

"""Threat & Exposure (Phase 118) data for the guide-tea-dashboard figure.

Turns the module on in the demo, records control answers for the four client
customers (a weaker posture months ago, a better one now), stores real scores
with the app's own engine (threat_exposure.recalc) at three points in time so
the dashboard has 30-day changes, adds internet-facing services, a location
gap, assessments, an accepted risk and the findings the app generates from
those records (threat_exposure.findings_generate). Cascade Manufacturing is
left with too few answers, so it shows "Insufficient data".

Isolated demo database only. Idempotent: skips when scores exist. Nothing
calls out: no AI, no integration, no e-mail.
"""
import os, sys, random
from datetime import timedelta

_ROOT = os.environ.get('DEMO_ROOT') or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT); sys.path.insert(0, os.path.join(_ROOT, 'scripts', 'demo')); os.chdir(_ROOT)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'demo_settings')
import django; django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

if 'demo' not in str(settings.DATABASES['default'].get('NAME', '')).lower():
    raise SystemExit('seed_tea.py runs only against the demo database')

from core.models import Organization, SystemSetting
from locations.models import Location
from threat_exposure import findings_generate, recalc
from threat_exposure.models import (Assessment, ControlAssessment, ControlDefinition, ExternalService,
                                    RiskException, ScoreResult)

User = get_user_model()
now = timezone.now()
today = timezone.localdate()
lead = User.objects.get(username='demo.tech')

ss = SystemSetting.get_settings()
if not ss.threat_exposure_enabled:
    ss.threat_exposure_enabled = True
    ss.save(update_fields=['threat_exposure_enabled'])

CUSTOMERS = ['Northwind Logistics', 'Ridgeline Dental Group', 'Harbor Point Credit Union', 'Cascade Manufacturing']
orgs = {o.name: o for o in Organization.objects.filter(name__in=CUSTOMERS)}


def seed():

    # State mixes: (state, weight). Earlier rounds are weaker than "now".
    GOOD = [('verified_effective', 6), ('enabled_unverified', 3), ('partially_implemented', 1), ('missing', 1),
            ('unknown', 1)]
    FAIR = [('verified_effective', 3), ('enabled_unverified', 3), ('partially_implemented', 2), ('missing', 2),
            ('misconfigured', 1), ('unknown', 2)]
    WEAK = [('verified_effective', 1), ('enabled_unverified', 2), ('partially_implemented', 2), ('missing', 4),
            ('failed', 1), ('unknown', 3)]
    # (customer, [mix 100 days ago, 45 days ago, now], share of controls answered)
    PLAN = [
        ('Northwind Logistics', [WEAK, FAIR, GOOD], 1.0),
        ('Ridgeline Dental Group', [FAIR, GOOD, GOOD], 0.9),
        ('Harbor Point Credit Union', [GOOD, FAIR, FAIR], 0.95),   # deteriorating
        ('Cascade Manufacturing', [WEAK, WEAK, WEAK], 0.08),       # insufficient data
    ]
    ROUNDS = (100, 45, 0)

    controls = list(ControlDefinition.objects.filter(default_scope='customer').order_by('sort_order'))
    controls = [c for c in controls if not c.applies_when and not c.critical_override]
    override_controls = list(ControlDefinition.objects.filter(default_scope='customer', applies_when=[])
                             .exclude(critical_override=''))
    # Critical conditions by (customer, round): a public remote desktop without MFA at Northwind until it was
    # fixed, and critical systems without a recoverable backup at Harbor Point now.
    CONDITIONS = {
        ('Northwind Logistics', 100): {'remote-access-no-public-remote-desktop-without-mfa': 'missing'},
        ('Harbor Point Credit Union', 0): {'backup-recoverable-backups-for-critical-systems': 'failed'},
    }


    def pick(rng, mix):
        states, weights = zip(*mix)
        return rng.choices(states, weights=weights)[0]


    def answer(org, control, state, **kw):
        prov = 'technician_verified' if state in ('verified_effective', 'missing', 'failed', 'misconfigured') else 'manual'
        defaults = dict(state=state, provenance=prov, observed_at=now - timedelta(days=3),
                        evidence_source='technician')
        defaults.update(kw)
        row = ControlAssessment.objects.filter(organization=org, control=control, scope_kind='customer').first()
        if row is None:
            row = ControlAssessment(organization=org, control=control, **defaults)
        else:
            for k, v in defaults.items():
                setattr(row, k, v)
        row.save()


    SERVICES = {
        'Northwind Logistics': [('Customer shipment portal', 'customer_portal'), ('Driver VPN', 'vpn')],
        'Ridgeline Dental Group': [('Patient booking site', 'public_website'), ('Imaging remote desktop', 'rdp')],
        'Harbor Point Credit Union': [('Online banking front end', 'customer_portal'), ('Staff webmail', 'exchange_owa')],
    }
    for name, svcs in SERVICES.items():
        for svc_name, app_type in svcs:
            ExternalService.objects.get_or_create(organization=orgs[name], name=svc_name,
                                                  defaults={'exposure': 'internet_facing', 'app_type': app_type,
                                                            'criticality': 'business_critical'})

    for name, mixes, share in PLAN:
        org = orgs[name]
        rng = random.Random(name)
        chosen = [c for c in controls if rng.random() < share]
        for days_ago, mix in zip(ROUNDS, mixes):
            r = random.Random(f'{name}-{days_ago}')
            for c in chosen:
                answer(org, c, pick(r, mix))
            if share >= 0.5:
                cond = CONDITIONS.get((name, days_ago), {})
                for c in override_controls:
                    answer(org, c, cond.get(c.key, 'verified_effective'))
            row = recalc.recalculate(org, force=True)
            if days_ago and row is not None:
                ScoreResult.objects.filter(pk=row.pk).update(computed_at=now - timedelta(days=days_ago))
        print(f'  {name}: {row.final_score if row else None} ({row.band if row else "-"})')

    # Service-scoped answers, so each internet-facing service gets its own score.
    svc_controls = list(ControlDefinition.objects.filter(default_scope='service').order_by('sort_order'))
    for svc in ExternalService.objects.filter(organization__in=orgs.values()):
        r = random.Random(svc.name)
        mix = WEAK if svc.organization.name == 'Harbor Point Credit Union' else FAIR
        for c in svc_controls:
            state = 'verified_effective' if c.critical_override else pick(r, mix)
            ControlAssessment.objects.get_or_create(
                organization=svc.organization, control=c, scope_kind='service', external_service=svc,
                defaults={'state': state, 'observed_at': now - timedelta(days=5),
                          'provenance': 'technician_verified' if state != 'enabled_unverified' else 'manual'})

    # A location gap for the highest-risk locations list.
    loc_ctl = ControlDefinition.objects.filter(category='internal_network').order_by('-weight', 'sort_order').first()
    for name in ('Harbor Point Credit Union', 'Northwind Logistics'):
        loc = Location.objects.filter(organization=orgs[name]).first()
        if loc and loc_ctl:
            ControlAssessment.objects.get_or_create(
                organization=orgs[name], control=loc_ctl, scope_kind='location', location=loc,
                defaults={'state': 'missing', 'provenance': 'technician_verified', 'observed_at': now})

    # Assessments: current, stale and in progress.
    Assessment.objects.create(organization=orgs['Northwind Logistics'], status='approved', lead_technician=lead,
                              approved_at=now - timedelta(days=20), completed_at=now - timedelta(days=21),
                              next_review_on=today + timedelta(days=160))
    Assessment.objects.create(organization=orgs['Ridgeline Dental Group'], status='approved', lead_technician=lead,
                              approved_at=now - timedelta(days=420), completed_at=now - timedelta(days=421))
    Assessment.objects.create(organization=orgs['Harbor Point Credit Union'], status='approved', lead_technician=lead,
                              approved_at=now - timedelta(days=60), completed_at=now - timedelta(days=61),
                              next_review_on=today + timedelta(days=120))
    Assessment.objects.create(organization=orgs['Cascade Manufacturing'], status='draft', lead_technician=lead,
                              started_on=today - timedelta(days=4))

    RiskException.objects.create(organization=orgs['Ridgeline Dental Group'],
                                 identified_risk='Imaging workstation runs an unsupported operating system',
                                 decision='accepted_risk', expires_on=today + timedelta(days=21))

    for name in CUSTOMERS:
        org = orgs[name]
        recalc.recalculate(org, force=True)
        findings_generate.sync(org, user=lead)
    print('  threat & exposure demo data seeded')


if ScoreResult.objects.filter(organization__in=orgs.values()).exists():
    print('  threat & exposure demo data already there')
else:
    seed()

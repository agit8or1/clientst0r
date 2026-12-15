"""
Create the synthetic threat intelligence demonstration (119.30).

    python manage.py seed_threat_intel_demo --user <username>                 # create or refresh
    python manage.py seed_threat_intel_demo --user <username> --enable-switches
    python manage.py seed_threat_intel_demo --reset                           # delete the demo customers

Seven invented "Demo TI ..." customers (manual documentation, NinjaOne, Datto
RMM, Rem0te, CSV import, an unaffected product, insufficient information), a
disabled demo intelligence source and the synthetic advisory CVE-2099-0001,
run through the real pipeline: inventory, correlation, scoring, a remediation
campaign. See threat_exposure/demo_intel.py. Nothing is fetched, no RMM is
called, no AI is used and nothing is sent. Meant for demonstration and test
installs; every row is marked as demo data and --reset removes it.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Create the synthetic threat intelligence demonstration (seven demo customers, one synthetic advisory).'

    def add_arguments(self, parser):
        parser.add_argument('--user', help='Staff user recorded as the campaign owner (default: first superuser).')
        parser.add_argument('--enable-switches', action='store_true',
                            help='Turn on Threat & Exposure, "Threat intelligence" and "Customer impact assessment" '
                                 '(nothing else; feeds stay off).')
        parser.add_argument('--reset', action='store_true', help='Delete the demo customers, source and advisory.')

    def handle(self, *args, **o):
        from threat_exposure import access, demo_intel
        if o['reset']:
            return self._reset()
        User = get_user_model()
        if o['user']:
            user = User.objects.filter(username=o['user'], is_active=True).first()
            if user is None:
                raise CommandError(f'No active user {o["user"]}.')
        else:
            user = User.objects.filter(is_superuser=True, is_active=True).order_by('pk').first()
            if user is None:
                raise CommandError('No active superuser; pass --user.')
        if o['enable_switches']:
            from core.models import SystemSetting
            ss = SystemSetting.get_settings()
            ss.threat_exposure_enabled = True
            ss.save(update_fields=['threat_exposure_enabled'])
            SystemSetting.forget_request_copy()
            st = access.module_settings()
            st.threat_intel_enabled = st.intel_impact_enabled = True
            st.save(update_fields=['threat_intel_enabled', 'intel_impact_enabled'])
        if not access.intel_feature_enabled('intel_impact_enabled'):
            raise CommandError('Threat & Exposure, "Threat intelligence" and "Customer impact assessment" must be on '
                               '(or pass --enable-switches).')
        try:
            demo = demo_intel.build(user)
        except ValueError as exc:
            raise CommandError(str(exc))
        from threat_exposure.models import AdvisoryMatch
        for key, label in demo_intel.CUSTOMERS:
            org = demo.orgs[key]
            statuses = sorted(set(AdvisoryMatch.objects.filter(organization=org, threat=demo.threat, is_current=True)
                                  .values_list('status', flat=True)))
            self.stdout.write(f'{label}: {", ".join(statuses) or "not matched"}')
        self.stdout.write(self.style.SUCCESS(
            f'Demo ready: {demo.threat.canonical_key}, campaign "{demo.campaign.title}" with '
            f'{demo.campaign.targets.count()} customer target(s).'))

    def _reset(self):
        from core.models import Organization
        from threat_exposure import demo_intel
        from threat_exposure.models import Advisory, IntelSource, RemediationCampaign, Threat
        orgs = Organization.objects.filter(name__startswith=demo_intel.PREFIX + ' ',
                                           description__startswith='DEMO CLIENT')
        n = orgs.count()
        RemediationCampaign.objects.filter(threat__canonical_key=demo_intel.ADVISORY_ID).delete()
        Advisory.objects.filter(intel_source__key=demo_intel.SOURCE_KEY).delete()
        Threat.objects.filter(canonical_key=demo_intel.ADVISORY_ID).delete()
        IntelSource.objects.filter(key=demo_intel.SOURCE_KEY).delete()
        from threat_exposure.models import ConnectorDefinition
        ConnectorDefinition.objects.filter(key='demo-csv').delete()
        for org in orgs:
            org.delete()
        self.stdout.write(self.style.SUCCESS(f'Removed {n} demo customer(s) and the synthetic advisory.'))

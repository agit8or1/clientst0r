"""Threat & Exposure and Threat Intelligence data for the guide figures
(118.28 / 119.30): guide-tea-wizard, guide-tea-portal and the guide-ti-* set.

Runs after seed_tea.py. Turns on, in the demo only, the Threat & Exposure
switches the pages need (threat intelligence, customer impact, remediation
campaigns, customer-facing risk visibility, customer questionnaires), runs the
app's own ``seed_threat_intel_demo`` (seven invented "Demo TI" customers and the
synthetic advisory CVE-2099-0001 through the real pipeline; nothing is fetched,
no RMM is called, no AI is used) and starts an assessment for Harbor Point
Credit Union through the wizard service, so the wizard page shows one in
progress.

Isolated demo database only. Idempotent.
"""
import os
import sys

_ROOT = os.environ.get('DEMO_ROOT') or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, 'scripts', 'demo'))
os.chdir(_ROOT)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'demo_settings')
import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.management import call_command  # noqa: E402

if 'demo' not in str(settings.DATABASES['default'].get('NAME', '')).lower():
    raise SystemExit('seed_ti.py runs only against the demo database')

from core.models import Organization  # noqa: E402
from threat_exposure import access  # noqa: E402
from threat_exposure.models import Threat  # noqa: E402
from threat_exposure.wizard import service  # noqa: E402

st = access.module_settings()
for field in ('customer_visibility_enabled', 'questionnaires_enabled', 'intel_campaigns_enabled'):
    setattr(st, field, True)
st.save(update_fields=['customer_visibility_enabled', 'questionnaires_enabled', 'intel_campaigns_enabled'])

if not Threat.objects.filter(canonical_key='CVE-2099-0001').exists():
    # --enable-switches turns on the module, "Threat intelligence" and
    # "Customer impact assessment"; feeds stay off.
    call_command('seed_threat_intel_demo', user='demo.tech', enable_switches=True)

harbor = Organization.objects.get(name='Harbor Point Credit Union')
if service.current(harbor) is None:
    service.start(get_user_model().objects.get(username='demo.tech'), harbor)
print('threat intelligence demo and an in-progress assessment for Harbor Point ready')

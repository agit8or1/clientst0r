"""51.91: the report widget "delayed events" (monitoring_coverage, category
'delayed') lists events projected from RMM alerts only where the viewer's
RMM rule (integrations.rmm_visibility) reaches, as the event list does.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from accounts.models import UserType
from accounts.tests_access_groups import bare_role
from core.models import Organization
from events import models as M
from reports.widget_sources import get_widget_data, msp_wide_viewer, viewer_for


def _staff(username, role, scope='all', scope_orgs=()):
    u = User.objects.create_user(username, f'{username}@msp.test', 'pw-Strong-123')
    p = u.profile
    p.user_type = UserType.STAFF
    p.global_role_template = role
    p.client_scope = scope
    p.save()
    if scope_orgs:
        p.scope_organizations.set(scope_orgs)
    return User.objects.get(pk=u.pk)


class DelayedEventsRMMScopeTests(TestCase):
    def setUp(self):
        self.a = Organization.objects.create(name='Wid Alpha 5191', slug='w5191-a')
        self.b = Organization.objects.create(name='Wid Bravo 5191', slug='w5191-b')
        now = timezone.now()
        for i, (org, source) in enumerate(((self.a, M.SOURCE_RMM), (self.b, M.SOURCE_RMM),
                                           (self.a, M.SOURCE_SECURITY))):
            M.OperationalEvent.objects.create(
                organization=org, source=source, source_id=i + 1, dedup_key=f'w5191-{i}',
                title=f"EVT-{'rmm' if source == M.SOURCE_RMM else 'sec'}-{org.slug}", status='open',
                delivered_late=True, first_seen_at=now, last_seen_at=now)
        rmm_role = bare_role('Wid 51.91 rmm', events_view=True, integrations_view=True,
                             reports_view_dashboards=True)
        no_rmm = bare_role('Wid 51.91 no rmm', events_view=True, reports_view_dashboards=True)
        self.full = _staff('w5191-full', rmm_role)
        self.only_a = _staff('w5191-a', rmm_role, 'selected', [self.a])
        self.no_rmm = _staff('w5191-nor', no_rmm)

    def titles(self, viewer):
        data = get_widget_data('monitoring_coverage', {'category': 'delayed'}, viewer)
        return {row[0] for row in data['rows']}

    def test_rmm_events_follow_the_viewer_rmm_rule(self):
        self.assertEqual(self.titles(viewer_for(self.full, True)),
                         {'EVT-rmm-w5191-a', 'EVT-rmm-w5191-b', 'EVT-sec-w5191-a'})
        self.assertEqual(self.titles(viewer_for(self.only_a, True)),
                         {'EVT-rmm-w5191-a', 'EVT-sec-w5191-a'})
        # events_view without RMM access: the RMM-projected rows are hidden.
        self.assertEqual(self.titles(viewer_for(self.no_rmm, True)), {'EVT-sec-w5191-a'})

    def test_system_render_for_every_client_unchanged(self):
        self.assertEqual(len(self.titles(msp_wide_viewer())), 3)

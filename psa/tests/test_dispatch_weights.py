"""Phase 114.9 — adjustable weights for the technician suggestions and travel
time in the score. The defaults keep the earlier scores; changed weights act
on both ranking paths alike; travel points count only while dispatch locations
are on, for technicians who share their position; only a superuser can change
the weights, and each change is audited."""
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditLog
from field_ops import geo_dispatch
from psa.tests._base import TEST_MIDDLEWARE
from psa.tests.test_dispatch_shifts_geo import FAR, NEAR, Fixture, _geo_on, _ticket
from psa.routing.tests import _login
from resourcing.models import RankingWeights, UserSkill
from resourcing.views import RankingFacts, rank_techs_for_ticket


def _by_user(rows):
    return {r['user'].pk: r for r in rows}


class WeightTests(Fixture, TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.build()
        UserSkill.objects.create(user=cls.far_tech, name='printer')
        cls.ticket = _ticket(cls.org, subject='Printer jam on the second floor')

    def test_defaults_keep_the_earlier_points(self):
        w = RankingWeights.load()
        self.assertFalse(RankingWeights.objects.exists())
        self.assertEqual((w.skill_match, w.customer_member, w.working_now, w.on_leave, w.busy, w.busy_threshold,
                          w.preferred, w.avoided, w.sla_working, w.sla_busy), (30, 20, 15, 50, 30, 5, 40, 100, 20, 20))

    def test_changed_weights_apply_to_both_paths(self):
        base = _by_user(rank_techs_for_ticket(self.ticket))
        w = RankingWeights.load()
        w.skill_match = 100
        w.save()
        plain = _by_user(rank_techs_for_ticket(self.ticket))
        shared = _by_user(rank_techs_for_ticket(self.ticket, facts=RankingFacts()))
        self.assertEqual(plain[self.far_tech.pk]['score'] - base[self.far_tech.pk]['score'], 70)
        self.assertEqual({k: v['score'] for k, v in plain.items()}, {k: v['score'] for k, v in shared.items()})

    def test_travel_counts_only_with_locations_on(self):
        for u, where in ((self.near_tech, NEAR), (self.far_tech, FAR)):
            geo_dispatch.set_consent(u, True)
        off = _by_user(rank_techs_for_ticket(self.ticket))
        self.assertFalse(any('away' in r for row in off.values() for r in row['reasons']))
        _geo_on()
        for u, where in ((self.near_tech, NEAR), (self.far_tech, FAR)):
            self.assertTrue(geo_dispatch.record_ping(u, *where))
        for rows in (rank_techs_for_ticket(self.ticket), rank_techs_for_ticket(self.ticket, facts=RankingFacts())):
            on = _by_user(rows)
            near_gain = on[self.near_tech.pk]['score'] - off[self.near_tech.pk]['score']
            far_gain = on[self.far_tech.pk]['score'] - off[self.far_tech.pk]['score']
            self.assertGreater(near_gain, far_gain)
            self.assertTrue(0 < near_gain <= 20)
            self.assertTrue(any(r.endswith(' away') for r in on[self.near_tech.pk]['reasons']))
            # No shared position: no travel points.
            self.assertEqual(on[self.idle_tech.pk]['score'], off[self.idle_tech.pk]['score'])

    def test_travel_weight_zero_turns_it_off(self):
        _geo_on()
        geo_dispatch.set_consent(self.near_tech, True)
        geo_dispatch.record_ping(self.near_tech, *NEAR)
        w = RankingWeights.load()
        w.nearby = 0
        w.save()
        row = _by_user(rank_techs_for_ticket(self.ticket))[self.near_tech.pk]
        self.assertFalse(any('away' in r for r in row['reasons']))


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WeightSettingsTests(Fixture, TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.build()

    def test_superuser_saves_clamps_and_audits(self):
        _login(self.client, self.admin)
        r = self.client.get(reverse('psa:settings'))
        self.assertContains(r, 'id="rank_skill_match"')
        r = self.client.post(reverse('psa:settings'), {
            'action': 'save_ranking_weights', 'rank_skill_match': '45', 'rank_avoided': '99999',
            'rank_busy_threshold': '0', 'rank_nearby': 'abc'})
        self.assertEqual(r.status_code, 302)
        w = RankingWeights.objects.get(pk=1)
        self.assertEqual((w.skill_match, w.avoided, w.busy_threshold, w.nearby), (45, 1000, 1, 20))
        log = AuditLog.objects.filter(object_type='resourcing.RankingWeights').latest('pk')
        self.assertEqual(log.extra_data['changed_fields']['skill_match'], {'from': 30, 'to': 45})
        self.client.post(reverse('psa:settings'), {'action': 'reset_ranking_weights'})
        w.refresh_from_db()
        self.assertEqual((w.skill_match, w.avoided, w.busy_threshold), (30, 100, 5))

    def test_technician_cannot_change_weights(self):
        _login(self.client, self.near_tech)
        r = self.client.post(reverse('psa:settings'), {'action': 'save_ranking_weights', 'rank_skill_match': '99'})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(RankingWeights.objects.exists())

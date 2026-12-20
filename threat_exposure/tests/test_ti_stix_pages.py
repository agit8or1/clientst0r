"""119.8: STIX relationships across TAXII pages and runs (StixContext).
Synthetic STIX objects through the fake transport; nothing is downloaded."""
import json

from threat_exposure.feeds import taxii
from threat_exposure.models import Advisory, IntelSource
from threat_exposure.tests.test_ti_news import COLLECTION, OBJECTS, TAXII, Routes, _NewsBase

CAMP = 'campaign--11111111-1111-4111-8111-111111111111'
CAMP2 = 'campaign--22222222-2222-4222-8222-222222222222'
IDENT = 'identity--33333333-3333-4333-8333-333333333333'
LOC = 'location--44444444-4444-4444-8444-444444444444'
IND = 'indicator--55555555-5555-4555-8555-555555555555'
RED = 'marking-definition--5e57c739-391a-4eb3-b6be-7d15ca92d5ed'


def campaign(oid, name, **kw):
    return dict({'type': 'campaign', 'spec_version': '2.1', 'id': oid, 'name': name,
                 'created': '2026-12-01T00:00:00Z', 'modified': '2026-12-01T00:00:00Z'}, **kw)


def rel(n, src, rtype, dst, **kw):
    return dict({'type': 'relationship', 'spec_version': '2.1', 'id': f'relationship--{n:08d}-0000-4000-8000-000000000000',
                 'source_ref': src, 'relationship_type': rtype, 'target_ref': dst}, **kw)


IDENTITY = {'type': 'identity', 'spec_version': '2.1', 'id': IDENT, 'name': 'Hospitals', 'identity_class': 'class',
            'sectors': ['healthcare']}
LOCATION = {'type': 'location', 'spec_version': '2.1', 'id': LOC, 'region': 'europe', 'country': 'DE'}
INDICATOR = {'type': 'indicator', 'spec_version': '2.1', 'id': IND, 'name': 'C2 address', 'pattern_type': 'stix',
             'pattern': "[ipv4-addr:value = '203.0.113.9']", 'valid_from': '2026-12-01T00:00:00Z'}


def page(objects, more=False, nxt=None):
    body = {'more': more, 'objects': objects}
    if nxt:
        body['next'] = nxt
    return 200, TAXII, json.dumps(body).encode()


class StixCrossPageTests(_NewsBase):
    def taxii_source(self):
        return IntelSource.objects.create(key='taxii-x', label='x', kind='taxii', url=COLLECTION, enabled=True,
                                          rate_limit_per_minute=600, checkpoint={'fetcher': 'taxii'},
                                          auth_mode='none')

    def two_pages(self, first, second):
        return Routes({OBJECTS + '?limit=1000': page(first, True, 'p2'),
                       OBJECTS + '?limit=1000&next=p2': page(second)})

    def threat(self, src, oid):
        return Advisory.objects.get(intel_source=src, source_advisory_id=oid).threat

    def test_targets_and_indicates_resolved_across_pages_of_one_run(self):
        src = self.taxii_source()
        # Page 1: the identity, the location, the indicator and the relationships; page 2: the campaign.
        first = [IDENTITY, LOCATION, INDICATOR, rel(1, CAMP, 'targets', IDENT), rel(2, CAMP, 'targets', LOC),
                 rel(3, IND, 'indicates', CAMP)]
        run, _a = self.run_with(src, self.two_pages(first, [campaign(CAMP, 'Operation Glass Harbor')]))
        self.assertTrue(run.ok, run.error)
        t = self.threat(src, CAMP)
        self.assertIn('healthcare', t.industries)
        self.assertTrue({'europe', 'DE'} <= set(t.regions))
        adv = Advisory.objects.get(intel_source=src, source_advisory_id=CAMP)
        self.assertIn('1 indicator(s) in the feed: stix', adv.description)
        self.assertNotIn('_indicators', json.dumps(adv.references))
        self.assertEqual(src.checkpoint['stix_ctx']['pending'], [])
        self.assertIn(CAMP, src.checkpoint['stix_ctx']['seen'])

    def test_relationship_of_a_later_run_adds_facts_to_the_stored_threat(self):
        src = self.taxii_source()
        run, _a = self.run_with(src, Routes({OBJECTS + '?limit=1000': page([campaign(CAMP, 'Operation Glass Harbor'),
                                                                           IDENTITY])}))
        self.assertTrue(run.ok, run.error)
        self.assertNotIn('healthcare', self.threat(src, CAMP).industries)
        src.last_attempt_at = None
        src.save()
        later = Routes(matchers=[(lambda u: u.startswith(OBJECTS),
                                  page([LOCATION, rel(1, CAMP, 'targets', IDENT), rel(2, CAMP, 'targets', LOC)]))])
        run, _a = self.run_with(src, later)
        self.assertTrue(run.ok, run.error)
        t = self.threat(src, CAMP)
        self.assertIn('healthcare', t.industries)
        self.assertIn('DE', t.regions)
        self.assertEqual(run.records_updated, 1)

    def test_relationship_before_its_threat_waits_pending_across_runs(self):
        src = self.taxii_source()
        run, _a = self.run_with(src, Routes({OBJECTS + '?limit=1000': page([IDENTITY,
                                                                           rel(1, CAMP2, 'targets', IDENT)])}))
        self.assertTrue(run.ok, run.error)
        self.assertEqual(src.checkpoint['stix_ctx']['pending'], [[CAMP2, 'targets', IDENT]])
        src.last_attempt_at = None
        src.save()
        later = Routes(matchers=[(lambda u: u.startswith(OBJECTS), page([campaign(CAMP2, 'Cobalt Lantern')]))])
        run, _a = self.run_with(src, later)
        self.assertTrue(run.ok, run.error)
        self.assertIn('healthcare', self.threat(src, CAMP2).industries)
        self.assertEqual(src.checkpoint['stix_ctx']['pending'], [])

    def test_marking_on_an_earlier_page_and_restricted_relationships(self):
        src = self.taxii_source()
        marking = {'type': 'marking-definition', 'spec_version': '2.1', 'id': 'marking-definition--custom-red',
                   'name': 'TLP:RED', 'definition_type': 'tlp', 'definition': {'tlp': 'red'}}
        first = [marking, IDENTITY, rel(1, CAMP2, 'targets', IDENT, object_marking_refs=[RED])]
        second = [campaign(CAMP, 'Red Only', object_marking_refs=['marking-definition--custom-red']),
                  campaign(CAMP2, 'Cobalt Lantern')]
        run, _a = self.run_with(src, self.two_pages(first, second))
        self.assertTrue(run.ok, run.error)
        self.assertFalse(Advisory.objects.filter(intel_source=src, source_advisory_id=CAMP).exists())
        self.assertNotIn('healthcare', self.threat(src, CAMP2).industries)    # the RED relationship is ignored

    def test_context_is_bounded(self):
        ctx = taxii.StixContext()
        for n in range(taxii.SEEN_MAX + 10):
            ctx.mark_seen(f'campaign--{n}')
        for n in range(taxii.REFS_MAX + 10):
            ctx.remember({'type': 'location', 'id': f'location--{n}', 'country': 'DE'})
        ctx.pending = [['a', 'targets', 'b']] * (taxii.PENDING_MAX + 10)
        cp = ctx.as_checkpoint()
        self.assertEqual(len(cp['seen']), taxii.SEEN_MAX)
        self.assertEqual(len(cp['refs']), taxii.REFS_MAX)
        self.assertEqual(len(cp['pending']), taxii.PENDING_MAX)
        self.assertNotIn('campaign--0', ctx._seen_set)
        # A malformed checkpoint is read defensively.
        ctx = taxii.StixContext({'refs': {'x': 'not a dict'}, 'pending': [['a', 'b'], 5, ['a', 'targets', 'b']],
                                 'seen': [1, 'campaign--1']})
        self.assertEqual((ctx.refs, ctx.pending, ctx.seen), ({}, [['a', 'targets', 'b']], ['campaign--1']))

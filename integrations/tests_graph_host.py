"""Requests with a Microsoft 365 token go to graph.microsoft.com only."""
from unittest import mock

from django.test import SimpleTestCase

from integrations.providers import m365

ELSEWHERE = ('https://graph.example.test/v1.0/users?$skiptoken=a', 'http://graph.microsoft.com/v1.0/users',
             'https://graph.microsoft.com.example.test/v1.0/users', 'https://graph.microsoft.com@example.test/users',
             'https://user:pw@graph.microsoft.com/v1.0/users', 'https://graph.microsoft.com:8443/v1.0/users',
             'https://graph.microsoft.com\\@example.test/', 'https://graph.microsoft.com/#x', 'https://[bad/users',
             ' https://graph.microsoft.com/v1.0/users', 'users', '')


class GraphHostTests(SimpleTestCase):
    def setUp(self):
        self.p = m365.M365Provider('t', 'c', 's')
        self.p._token = 'tok'

    def answers(self, *pages):
        return mock.patch.object(m365.requests, 'get', side_effect=[
            mock.Mock(json=mock.Mock(return_value=page), raise_for_status=mock.Mock()) for page in pages])

    def test_a_link_to_another_place_is_never_requested(self):
        for link in ELSEWHERE:
            with self.subTest(link=link), self.assertRaises(m365.GraphPagingError):
                m365.graph_url(link)
        for link in ELSEWHERE[:-1]:
            with self.subTest(link=link), self.answers({'value': [1], '@odata.nextLink': link}) as get:
                with self.assertRaises(m365.GraphPagingError):
                    self.p._get_all('/users')
                self.assertEqual(get.call_count, 1)

    def test_pages_on_graph_are_followed(self):
        link = 'https://graph.microsoft.com/v1.0/users?$skiptoken=a'
        with self.answers({'value': [1], '@odata.nextLink': link}, {'value': [2]}) as get:
            self.assertEqual(self.p._get_all('/users'), [1, 2])
        self.assertEqual(get.call_args.args[0], link)

    def test_a_repeated_link_ends(self):
        page = {'value': [1], '@odata.nextLink': 'https://graph.microsoft.com/v1.0/users?$skiptoken=a'}
        with self.answers(page, page, page), self.assertRaises(m365.GraphPagingError):
            self.p._get_all('/users')

    def test_every_kind_of_request_is_checked(self):
        with mock.patch.object(m365, 'requests') as requests:
            for call in (self.p._get, self.p._get_raw):
                self.assertRaises(m365.GraphPagingError, call, ELSEWHERE[0])
            for call in (self.p._patch, self.p._post):
                self.assertRaises(m365.GraphPagingError, call, ELSEWHERE[0], {})
            self.assertEqual(requests.method_calls, [])

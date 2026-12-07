"""116.27: per-user choice of which Customer 360 sections show as tabs on the
customer page; the others stay under More."""
import re

from django.test import override_settings
from django.urls import reverse

from core.a11y_lint import check_html, summarize
from psa.tests._base import TEST_MIDDLEWARE

from .test_foundation import Base, _tabs


def _more(html):
    m = re.search(r'data-cw-more-menu>(.*?)</ul>', html, re.S)
    return re.findall(r'data-key="([a-z]+)"', m.group(1)) if m else []


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WorkspaceTabsTests(Base):

    def url(self, org):
        return reverse('customer360:workspace_tabs', args=[org.pk])

    def test_page_lists_sections_and_saves_choice_for_this_user_only(self):
        self.login(self.su, self.a)
        r = self.client.get(self.url(self.a))
        self.assertEqual(r.status_code, 200)
        found = check_html(r.content.decode())
        self.assertEqual(found, [], summarize(found))
        self.assertContains(r, 'value="roles"')
        offered = re.findall(r'name="show" value="([a-z]+)"', r.content.decode())
        r = self.client.post(self.url(self.a), {'show': [k for k in offered if k != 'roles']})
        self.assertRedirects(r, reverse('accounts:organization_detail', args=[self.a.pk]),
                             fetch_redirect_response=False)
        self.su.profile.refresh_from_db()
        self.assertEqual(self.su.profile.workspace_tucked_tabs, ['roles'])
        html = self.workspace(self.su, self.a).content.decode()
        self.assertNotIn('roles', _tabs(html))
        self.assertIn('roles', _more(html))
        self.assertIn(self.url(self.a), html)
        # Still reachable, and shown as a tab while it is the open one.
        html = self.workspace(self.su, self.a, tab='roles').content.decode()
        self.assertIn('roles', _tabs(html))
        # Another user's tabs are unchanged.
        self.assertIn('roles', _tabs(self.workspace(self.editor, self.a).content.decode()))

    def test_keys_not_offered_here_keep_their_choice(self):
        self.su.profile.workspace_tucked_tabs = ['elsewhere']
        self.su.profile.save()
        self.login(self.su, self.a)
        self.client.post(self.url(self.a), {'show': []})
        self.su.profile.refresh_from_db()
        tucked = self.su.profile.workspace_tucked_tabs
        self.assertIn('elsewhere', tucked)
        self.assertIn('roles', tucked)
        # Ticking again brings it back.
        self.client.post(self.url(self.a), {'show': ['roles']})
        self.su.profile.refresh_from_db()
        self.assertNotIn('roles', self.su.profile.workspace_tucked_tabs)
        self.assertIn('elsewhere', self.su.profile.workspace_tucked_tabs)

    def test_customer_users_and_out_of_reach_customers_get_404(self):
        self.login(self.customer, self.a)
        self.assertEqual(self.client.get(self.url(self.a)).status_code, 404)
        self.login(self.editor, self.a)
        self.assertEqual(self.client.get(self.url(self.b)).status_code, 404)
        self.assertEqual(self.client.post(self.url(self.b), {'show': []}).status_code, 404)

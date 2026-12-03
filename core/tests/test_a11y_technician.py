"""63.9: the technician pages added with the RMM workspace (Phase 63) are in
the sidebar, and every control on them has a label or accessible name.
Checker: core/a11y_lint.py. Visible focus is checked in a browser by
scripts/ux/layout_acceptance.py."""
from django.test import override_settings
from django.urls import reverse

from core.a11y_lint import check_html, summarize
from core.tests.test_page_budgets import PageBudgetBase

# Landing pages that must be reachable from the sidebar or a section's tabs.
LANDING = ['assets:device_workspace_home', 'ticket_routing:alerts', 'ticket_routing:triage',
           'support_workflows:admin', 'tech_access:index']
# Further pages (forms) that must have zero findings.
FORMS = ['ticket_routing:alert_rule_new', 'ticket_routing:alert_maintenance', 'support_workflows:admin_new']


@override_settings(AGIT8OR_CONNECT_ENABLED=True)
class TechnicianPagesA11yTests(PageBudgetBase):

    def setUp(self):
        super().setUp()
        from assets.models import Asset
        self.asset = Asset.objects.create(organization=self.orgs[0], name='ws-srv-1', asset_type='server')
        self.login(self.superuser, self.orgs[0])

    def pages(self):
        return ([reverse(n) for n in LANDING + FORMS]
                + [reverse('assets:device_workspace', args=[self.asset.pk])])

    def test_controls_have_labels_and_names(self):
        problems = {}
        for path in self.pages():
            response = self.client.get(path, follow=True)
            self.assertEqual(response.status_code, 200, path)
            found = check_html(response.content.decode())
            if found:
                problems[path] = found
        self.assertEqual(problems, {}, '\n'.join(f'{p} ({len(f)})\n{summarize(f)}' for p, f in problems.items()))

    def test_pages_reachable_from_navigation(self):
        html = self.client.get(reverse('core:dashboard'), follow=True).content.decode()
        for name in LANDING:
            path = reverse(name)
            if f'href="{path}"' in html:
                continue
            # Tabs: the page is linked from its section's own tab strip.
            page = self.client.get(path, follow=True).content.decode()
            with self.subTest(page=name):
                self.assertIn(f'href="{path}"', page, f'{name} has no sidebar entry or tab')


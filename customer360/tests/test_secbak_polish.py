"""Customer 360 Security / Backup tab polish.

* The Security table's Edit / Verify buttons were a seventh column that was cut
  off at 1440 px (the table scrolled sideways). Edit now sits in the Documented /
  configured cell and Verify in the Verified compliance cell, so the table has
  the six state columns only.
* A restore test's "Tested by" fell back to the user object (the username)
  when no name was typed; it now shows the full name, then the username.
"""
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from backup_monitoring.models import RestoreTest
from core.a11y_lint import check_html
from customer360.tests.test_security_backup import _Base


class SecurityTableFitsTests(_Base):

    def html(self, user):
        r = self.login(user).get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=security')
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def table(self, html):
        start = html.index('id="c360-security"')
        return html[start:html.index('</table>', start)]

    def test_actions_sit_in_their_state_cells_not_a_seventh_column(self):
        html = self.html(self.tech)
        self.assertEqual(check_html(html), [])
        table = self.table(html)
        thead = table[table.index('<thead>'):table.index('</thead>')]
        self.assertEqual(thead.count('<th scope="col"'), 6)
        self.assertNotIn('visually-hidden">Actions', thead)
        self.assertNotIn('text-nowrap', table)
        rows = table.count('<th scope="row"')
        self.assertEqual(rows, 30)  # 23 areas + seven network / backup areas (116.42)
        # Every row has six cells (one row header and five state cells) and one Edit and one Verify.
        self.assertEqual(table.count('<td '), rows * 5)
        self.assertEqual(table.count('data-c360-security-edit'), rows)
        self.assertEqual(table.count('data-c360-security-verify'), rows)
        # Edit in the Documented / configured cell, Verify in the Verified compliance cell.
        row = table[table.index('<tr data-area="mfa"'):]
        row = row[:row.index('</tr>')]
        configured = row[row.index('data-state="configured"'):row.index('data-state="observed"')]
        verified = row[row.index('data-state="verified"'):row.index('data-state="reading"')]
        self.assertIn(reverse('customer360:security_control_edit', args=[self.org.pk, 'mfa']), configured)
        self.assertIn(reverse('customer360:security_control_verify', args=[self.org.pk, 'mfa']), verified)

    def test_read_only_user_gets_no_actions(self):
        self.control()   # a read-only user sees the tab once something is recorded
        table = self.table(self.html(self.viewer))
        self.assertNotIn('data-c360-security-edit', table)
        self.assertNotIn('data-c360-security-verify', table)

    def test_actions_keep_their_width_on_a_phone(self):
        css = (Path(settings.BASE_DIR) / 'static/css/customer360.css').read_text()
        self.assertIn('.c360-sec-actions { display: flex; flex-wrap: wrap;', css)
        self.assertIn('.c360-sec-actions .btn { width: auto; }', css)


class RestoreTestedByNameTests(_Base):

    def html(self):
        r = self.login(self.tech).get(reverse('accounts:organization_detail', args=[self.org.pk]) + '?tab=backup')
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_full_name_then_username_then_typed_name(self):
        named = User.objects.create_user('jreyes-secbak', 'j@x.test', 'pw', first_name='Jordan', last_name='Reyes')
        bare = User.objects.create_user('nobody-secbak', 'n@x.test', 'pw')
        today = timezone.localdate()
        RestoreTest.objects.create(organization=self.org, system_name='A', tested_on=today, result='passed',
                                   verified_by=named)
        RestoreTest.objects.create(organization=self.org, system_name='B', tested_on=today, result='passed',
                                   verified_by=bare)
        RestoreTest.objects.create(organization=self.org, system_name='C', tested_on=today, result='passed',
                                   verified_by=named, verified_by_name='Typed Name')
        html = self.html()
        self.assertIn('data-tested-by>Jordan Reyes</td>', html)
        self.assertNotIn('data-tested-by>jreyes-secbak', html)
        self.assertIn('data-tested-by>nobody-secbak</td>', html)
        self.assertIn('data-tested-by>Typed Name</td>', html)

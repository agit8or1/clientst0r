"""LDAP distinguished names from settings are checked before use (roadmap 117.80).

Group and base DNs come from Directory Services settings or a superuser's group
mapping, never from the sign-in form; they must still parse as DNs, and the user
DN only ever reaches a filter escaped."""
from unittest import mock

from django.test import SimpleTestCase

from accounts import ldap_backend as lb


class ValidDnTests(SimpleTestCase):
    def test_valid_and_invalid_dns(self):
        for dn in ('cn=App Users,ou=Groups,dc=example,dc=com', 'CN=Smith\\, J,OU=x,DC=y'):
            self.assertTrue(lb.valid_dn(dn), dn)
        for dn in ('', '   ', 'not a dn', 'cn=a\x00,dc=x', None, 42):
            self.assertFalse(lb.valid_dn(dn), repr(dn))

    def test_settings_validation_reports_bad_dns(self):
        cfg = lb.LDAPConfig(server_uris=['ldaps://dc.example.com'], user_search_base='not a dn',
                            user_search_filter='(sAMAccountName=%(user)s)', require_group='also bad',
                            staff_group='cn=staff,dc=example,dc=com')
        errors, _warnings = cfg.validate()
        self.assertTrue(any(e.startswith('User Search Base is not a valid') for e in errors), errors)
        self.assertTrue(any(e.startswith('Required group is not a valid') for e in errors), errors)
        self.assertFalse(any(e.startswith('Staff group') for e in errors), errors)

    def test_group_membership_never_queries_with_a_non_dn(self):
        conn = mock.Mock()
        cfg = mock.Mock(group_type='active_directory')
        self.assertFalse(lb.is_group_member(conn, cfg, 'x)(objectClass=*', 'cn=u,dc=x'))
        conn.search_s.assert_not_called()

    def test_user_dn_is_escaped_in_the_membership_filter(self):
        conn = mock.Mock()
        conn.search_s.return_value = []
        cfg = mock.Mock(group_type='active_directory')
        lb.is_group_member(conn, cfg, 'cn=g,dc=x', 'cn=a*)(uid=*,dc=x')
        flt = conn.search_s.call_args[0][2]
        self.assertNotIn('a*)(', flt)
        self.assertIn('\\2a\\29\\28', flt)

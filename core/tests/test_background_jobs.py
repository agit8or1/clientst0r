"""153.81 background task review: bounds on outbound calls of scheduled jobs."""
from django.conf import settings
from django.core.mail import get_connection
from django.test import SimpleTestCase, override_settings


class EmailTimeoutTests(SimpleTestCase):
    """Mail sent with django.core.mail and no explicit connection (digests,
    licensing, warranty and KB reminders, threaded replies) used Django's
    default of no socket timeout: one unanswering SMTP server blocked the
    scheduler run for hours."""

    def test_default_smtp_connection_has_a_timeout(self):
        self.assertGreater(settings.EMAIL_TIMEOUT, 0)
        self.assertLessEqual(settings.EMAIL_TIMEOUT, 120)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend')
    def test_backend_carries_it(self):
        conn = get_connection()
        self.assertEqual(conn.timeout, settings.EMAIL_TIMEOUT)

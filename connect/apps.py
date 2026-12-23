from django.apps import AppConfig


class ConnectConfig(AppConfig):
    name = 'connect'
    verbose_name = 'Agit8or Connect'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        # Registers the protected-change applier for elevated app grants.
        from . import approvals  # noqa: F401
        from . import signals  # noqa: F401  (ticket lifecycle to profile peers)
        # 79.77: connected-application signals in the customer health score
        # (left out while Connect is off).
        from django.apps import apps
        if apps.is_installed('health_score'):
            from .health_signals import register as register_health
            register_health()
        self._sweep_tls_leftovers()

    @staticmethod
    def _sweep_tls_leftovers():
        """Startup sweep: TLS material a killed worker may have left in the
        fallback private directory (or in the temp dir, from releases that
        wrote the mTLS key there per request)."""
        # Runs whether or not Connect is switched on (that is a database
        # setting, not readable at start-up): it only removes this user's own
        # leftover files, so an installation that turned Connect off is
        # cleaned too.
        try:
            from agit8or_connect.adapters.safe_http import sweep_leftovers
            sweep_leftovers()
        except Exception:  # never block start-up
            import logging
            logging.getLogger('connect').warning('Connect TLS leftover sweep failed', exc_info=True)

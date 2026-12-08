from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'
    verbose_name = 'Accounts'

    def ready(self):
        # Encrypt TOTP seeds / hash backup codes stored by django-otp.
        # Not wrapped in try/except on purpose: if this cannot be installed,
        # starting up would write 2FA secrets in plaintext.
        from .otp_storage import install
        install()
        # Authorization memo invalidation + role audit trail on every change.
        from . import signals
        signals.connect_related()
        # Sign out everywhere: login stamps + epoch moves on deactivation / 2FA removal.
        from . import session_epoch
        session_epoch.connect()
        # Break-glass accounts: alert on every use (roadmap 111.4).
        from . import break_glass
        break_glass.connect()

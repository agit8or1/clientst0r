from django.apps import AppConfig


class VaultConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'vault'
    verbose_name = 'Vault'

    def ready(self):
        # 151.5: revoke extension tokens on password change / 2FA reset.
        from .extension_auth import connect_signals
        connect_signals()

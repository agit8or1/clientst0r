from django.apps import AppConfig


class VaultConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'vault'
    verbose_name = 'Vault'

    def ready(self):
        from django.contrib.auth.signals import user_logged_in
        from .security import login_stamp
        user_logged_in.connect(login_stamp, dispatch_uid='vault.login_stamp')

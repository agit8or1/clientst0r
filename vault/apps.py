from django.apps import AppConfig


def _stamp_vault_session(sender, request=None, user=None, **kwargs):
    """151.14: every sign-in (password, 2FA, passkey, SSO, LDAP, portal, test
    force_login: all send user_logged_in) records the user's vault session
    generation, so a lockdown or its recovery ends this session's vault use."""
    from .lockdown import stamp_session
    stamp_session(request, user)


class VaultConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'vault'
    verbose_name = 'Vault'

    def ready(self):
        # 151.5: revoke extension tokens on password change / 2FA reset.
        from .extension_auth import connect_signals
        connect_signals()
        # 151.14: stamp the vault session generation on every login path.
        from django.contrib.auth.signals import user_logged_in
        user_logged_in.connect(_stamp_vault_session, dispatch_uid='vault_session_generation_stamp')
        # 151.13: privilege, policy and key change monitors (notify only).
        from .monitors import connect as connect_monitors
        connect_monitors()

from django.apps import AppConfig


class CryptoSecurityConfig(AppConfig):
    name = 'crypto_security'
    verbose_name = 'Cryptographic Security & Post-Quantum Readiness'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        from .panels import register
        register()
        from .retention import protect_held
        protect_held()

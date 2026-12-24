from django.apps import AppConfig


class TelephonyConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'telephony'
    verbose_name = 'Phone system integration'

    def ready(self):
        from . import signals  # noqa: F401  phone index upkeep (only while telephony is on)

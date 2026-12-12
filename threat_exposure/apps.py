from django.apps import AppConfig


class ThreatExposureConfig(AppConfig):
    name = 'threat_exposure'
    verbose_name = 'Threat & Exposure Assessment'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        # 118.15: the assessment wizard's steps in customer onboarding.
        from django.apps import apps
        if apps.is_installed('onboarding'):
            from .onboarding_steps import register
            register()

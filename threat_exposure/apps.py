from django.apps import AppConfig


class ThreatExposureConfig(AppConfig):
    name = 'threat_exposure'
    verbose_name = 'Threat & Exposure Assessment'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        # 118.16: the Threat & Exposure section of Customer 360 (shown only
        # while the module is on and the user holds threat_view_scores).
        from .views_overview import register
        register()
        # 118.27: the optional Threat & Exposure component of the customer health score.
        from django.apps import apps
        if apps.is_installed('health_score'):
            from .health_component import register as register_health
            register_health()
        # 118.15: the assessment wizard's steps in customer onboarding.
        if apps.is_installed('onboarding'):
            from .onboarding_steps import register
            register()

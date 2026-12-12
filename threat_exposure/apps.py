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

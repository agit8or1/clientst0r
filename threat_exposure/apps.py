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
        # 118.15: the assessment wizard's steps in customer onboarding.
        from django.apps import apps
        if apps.is_installed('onboarding'):
            from .onboarding_steps import register
            register()
        # 118.23: report types for the existing scheduled-report delivery.
        from .report_schedule import register as register_report_types
        register_report_types()
        # 118.20 / 118.21: scenario, roadmap and projected-risk report sections.
        from .report_providers import register as register_report_sections
        register_report_sections()

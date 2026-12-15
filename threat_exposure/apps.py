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
        # 118.23: report types for the existing scheduled-report delivery.
        from .report_schedule import register as register_report_types
        register_report_types()
        # 118.20 / 118.21: scenario, roadmap and projected-risk report sections.
        from .report_providers import register as register_report_sections
        register_report_sections()
        # 119.6: core vulnerability feeds (KEV, NVD, EPSS, Vulnrichment, CVE List) and the advisory store sinks.
        from .feeds.registry import register as register_core_feeds
        register_core_feeds()
        # 119.7: ecosystem, vendor and CERT feed fetchers, lifecycle and supersedence stores.
        from .feeds.ecosystem import register as register_ecosystem_feeds; register_ecosystem_feeds()  # noqa: E702
        # 119.8: news RSS / Atom and TAXII fetchers, the news store, the non-CVE step of the advisory sink.
        from .feeds.rss import register as register_news_feeds; register_news_feeds()  # noqa: E702
        # 119.12: reassessment triggers (record saves, the advisory ingest's material-change hook).
        from .ti_reassess import connect as connect_reassessment; connect_reassessment()  # noqa: E702
        # 119.14: a material change of a threat reopens its acknowledgements and dismissals.
        from .triage import register as register_triage; register_triage()  # noqa: E702
        # 119.28: threat intelligence report sections (report_builder.INTEL_SECTIONS).
        from .workflows.reports import register as register_intel_sections; register_intel_sections()  # noqa: E702

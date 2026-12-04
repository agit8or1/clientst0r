from django.apps import AppConfig


class ServiceIntelligenceConfig(AppConfig):
    name = 'service_intelligence'
    verbose_name = 'Service Intelligence'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        from service_intelligence.panel_sections import register_all
        register_all()
        # 115.5 / 115.6 Resolution Intelligence: ticket-event hooks and panel sections.
        from . import resolution_panel, resolution_signals  # noqa: F401
        resolution_panel.register()

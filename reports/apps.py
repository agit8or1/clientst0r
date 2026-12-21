from django.apps import AppConfig


class ReportsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'reports'
    verbose_name = 'Reports and Analytics'

    def ready(self):
        # 116.43: the IT roadmap and budget section of the business review report.
        from .it_roadmap_section import register
        register()

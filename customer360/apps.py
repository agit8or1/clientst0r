import importlib
import pkgutil

from django.apps import AppConfig


class Customer360Config(AppConfig):
    name = 'customer360'
    verbose_name = 'Customer 360'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        # Each area registers its sections and verifiable records in its own
        # customer360/register_<area>.py module (no shared file to edit).
        package = importlib.import_module(self.name)
        for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda i: i.name):
            if info.name.startswith('register_'):
                importlib.import_module(f'{self.name}.{info.name}')

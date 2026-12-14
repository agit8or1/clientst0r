"""Base of the Phase 119 threat intelligence task commands (119.2).

Each command maps to one or more TI_TASKS entries (threat_exposure.jobs) and
does nothing while the module, "Threat intelligence" or its switch is off,
saying why (AUDIT G15). Never calls out on its own: the owning id's runner
does the work through the safe client."""
from django.core.management.base import BaseCommand

from threat_exposure import jobs


class TICommand(BaseCommand):
    task = ''

    def task_for(self, options):
        return self.task

    def handle(self, *args, **options):
        task = self.task_for(options)
        jobs.run_ti_task(task, self.stdout.write, **{k: v for k, v in options.items()
                                                    if k not in {'verbosity', 'settings', 'pythonpath',
                                                                 'traceback', 'no_color', 'force_color',
                                                                 'skip_checks'}})

"""Create the built-in example checklist templates that are missing
(drafts, inactive; see service_intelligence/workflow_examples.py)."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Create the built-in example checklist templates (drafts, inactive) that do not exist yet.'

    def handle(self, *args, **options):
        from service_intelligence.models import ChecklistTemplate, ChecklistTemplateStep
        from service_intelligence.workflow_examples import seed_examples
        n = seed_examples(ChecklistTemplate, ChecklistTemplateStep)
        self.stdout.write(f'Created {n} example template(s).')

"""Scheduler job `identity_tick` (roadmap 111.2 / 111.4): open due access
reviews, send one overdue reminder per review, and retry break-glass alert
e-mails that could not be sent at the time of use."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Open due access reviews, remind overdue ones, retry break-glass alerts.'

    def handle(self, *args, **options):
        from accounts import access_reviews, break_glass
        result = access_reviews.tick()
        resent = break_glass.retry_unsent()
        self.stdout.write(f"Access reviews opened: {result['opened']}, reminders: {result['reminded']}; "
                          f"break-glass alerts re-sent: {resent}")

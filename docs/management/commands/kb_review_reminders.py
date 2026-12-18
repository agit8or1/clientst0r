"""
v3.17.245 — Phase 22 v1: email KB owners about overdue articles.

Run daily. An article is in an owner's reminder at most once every
REMIND_EVERY_DAYS (7): `Document.review_reminder_sent_at` is set when the
reminder that listed it was sent (153.85; before, the docstring promised this
de-duplication but nothing stored it, so any extra run re-mailed every owner).

Usage:
    python manage.py kb_review_reminders [--dry-run]
"""
from collections import defaultdict
from datetime import timedelta

from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.utils import timezone

from docs.models import Document, SearchQueryLog

REMIND_EVERY_DAYS = 7


class Command(BaseCommand):
    help = 'Email KB owners about articles overdue for review.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help="Don't actually send mail; just print what would be sent.",
        )

    def handle(self, *, dry_run=False, **kwargs):
        # Find candidate articles. We re-evaluate `is_review_overdue`
        # in Python because the property reads from multiple fields
        # with fallbacks, which is hard to express in a single ORM
        # query. The base filter narrows the set to articles that
        # could possibly be overdue (review_interval_days > 0,
        # published, not archived).
        recently = timezone.now() - timedelta(days=REMIND_EVERY_DAYS)
        candidates = (Document.objects.published()
                      .filter(review_interval_days__gt=0, is_template=False)
                      .exclude(review_reminder_sent_at__gt=recently)
                      .select_related('owner'))

        # Group by owner to send a digest rather than one email per
        # article — owners hate the latter.
        per_owner = defaultdict(list)
        for doc in candidates:
            if not doc.owner or not doc.owner.email:
                continue
            # Rechecked at send time: the owner must still be active and
            # still able to read the article (titles are not sent to someone
            # whose access was removed since they were made owner).
            if not _owner_may_read(doc.owner, doc):
                continue
            if doc.is_review_overdue:
                per_owner[doc.owner].append(doc)

        sent = 0
        for owner, docs in per_owner.items():
            subject = f'KB review reminder — {len(docs)} article(s) overdue'
            lines = [
                f'Hi {owner.first_name or owner.username},',
                '',
                f'You own {len(docs)} KB article(s) past their review date:',
                '',
            ]
            for d in docs:
                anchor = d.last_reviewed_at or d.published_at or d.created_at
                lines.append(f'  - {d.title} (last reviewed: {timezone.localtime(anchor).date() if anchor else "never"})')
            lines += [
                '',
                'Open each article and click "Mark reviewed" once you\'ve confirmed it\'s still accurate.',
                'Articles you no longer own can be reassigned with the Owner field in the article edit form.',
            ]
            body = '\n'.join(lines)
            if dry_run:
                self.stdout.write(self.style.WARNING(
                    f'[DRY RUN] {owner.email} ({len(docs)} articles)'
                ))
            else:
                try:
                    send_mail(subject, body, None, [owner.email], fail_silently=False)
                    sent += 1
                    Document.objects.filter(pk__in=[d.pk for d in docs]).update(
                        review_reminder_sent_at=timezone.now())
                except Exception as exc:
                    self.stdout.write(self.style.ERROR(
                        f'send to {owner.email} failed: {exc}'
                    ))
        # This daily job also enforces the 90-day retention on the
        # zero-result search log (KB analytics).
        pruned = 0
        if not dry_run:
            pruned = SearchQueryLog.prune()
        self.stdout.write(self.style.SUCCESS(
            f'Pruned {pruned} search log row(s) older than '
            f'{SearchQueryLog.RETENTION_DAYS} days.'
        ))
        self.stdout.write(self.style.SUCCESS(
            f'KB review reminder run @ {timezone.now().isoformat()}: '
            f'{len(per_owner)} owners, {sent} sent, dry_run={dry_run}'
        ))


def _owner_may_read(owner, doc):
    if not owner.is_active:
        return False
    from accounts.permission_utils import has_perm_for_org
    from docs.permissions import customer_may_see
    if not customer_may_see(owner, doc):
        return False
    return has_perm_for_org(owner, None if doc.is_global else doc.organization_id, 'docs_view')

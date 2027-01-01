"""Roadmap 102.17: the day of the month a contract is billed on.

A contract that is between two long months right now (agreed for the 31st,
next billing date 28 February, last invoice for the period from 31 January)
gets its day back. A contract that already moved to an earlier day is left on
it: moving it again would change the dates the customer is billed on.
"""
from calendar import monthrange

from django.db import migrations, models


def _in_month(on, day):
    return on.replace(day=min(day, monthrange(on.year, on.month)[1]))


def keep_day(apps, schema_editor):
    Contract = apps.get_model('psa', 'Contract')
    Invoice = apps.get_model('psa', 'Invoice')
    db = schema_editor.connection.alias
    rows = (Contract.objects.using(db).exclude(billing_frequency='none')
            .filter(next_billing_date__isnull=False, start_date__isnull=False, start_date__day__gte=29)
            .values_list('pk', 'start_date', 'next_billing_date'))
    for pk, start, nxt in list(rows):
        day = start.day
        if nxt.day == day or _in_month(nxt, day) != nxt:
            continue
        last = (Invoice.objects.using(db)
                .filter(source_contract_id=pk, is_credit_memo=False, billing_period_start__isnull=False)
                .order_by('-billing_period_start').values_list('billing_period_start', flat=True).first())
        # The last period must really have started on that day: a shorter
        # month proves nothing about a contract that moved a year ago.
        if last is None or last.day == day:
            Contract.objects.using(db).filter(pk=pk).update(billing_day=day)


class Migration(migrations.Migration):

    dependencies = [
        ('psa', '0130_email_ingestion_gates'),
    ]

    operations = [
        migrations.AddField(
            model_name='contract',
            name='billing_day',
            field=models.PositiveSmallIntegerField(blank=True, editable=False, help_text='Day of the month this contract is billed on. Follows the next billing date.', null=True),
        ),
        migrations.RunPython(keep_day, migrations.RunPython.noop),
    ]

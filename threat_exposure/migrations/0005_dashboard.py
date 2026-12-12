# 118.19 MSP-wide dashboard: the per-category residuals of each stored score
# (ScoreResult.category_scores), so the dashboard reads them for every
# customer without loading the full "Why this score?" breakdown. Existing
# rows are filled from their breakdown.

from django.db import migrations, models


def _category_scores(breakdown):
    out = {}
    for cat in (breakdown or {}).get('categories', []) or []:
        key = cat.get('category')
        if not key:
            continue
        applicable = bool(cat.get('applicable', True))
        out[key] = {'residual': cat.get('residual') if applicable else None, 'band': cat.get('band') or '',
                    'completeness': cat.get('completeness'), 'applicable': applicable}
    return out


def backfill(apps, schema_editor):
    ScoreResult = apps.get_model('threat_exposure', 'ScoreResult')
    for row in ScoreResult.objects.exclude(breakdown={}).only('pk', 'breakdown').iterator(chunk_size=200):
        scores = _category_scores(row.breakdown)
        if scores:
            ScoreResult.objects.filter(pk=row.pk).update(category_scores=scores)


class Migration(migrations.Migration):

    dependencies = [
        ('threat_exposure', '0004_merge_stage_b'),
    ]

    operations = [
        migrations.AddField(
            model_name='scoreresult',
            name='category_scores',
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]

# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 1 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('advisor', '0001_initial')]

    initial = True

    dependencies = [
        ('core', '0107_scheduledtask_connect_tasks'),
        ('psa', '0087_pricing_snapshots'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='AdvisorRun',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('started_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('finished_at', models.DateTimeField(blank=True, null=True)),
                    ('period_end', models.DateField(blank=True, null=True)),
                    ('customers', models.PositiveIntegerField(default=0)),
                    ('raised', models.PositiveIntegerField(default=0)),
                    ('updated', models.PositiveIntegerField(default=0)),
                    ('resolved', models.PositiveIntegerField(default=0)),
                    ('coverage', models.JSONField(blank=True, default=dict, help_text='Detector key -> {"evaluated": bool, "reason": str}.')),
                    ('error', models.TextField(blank=True)),
                ],
                options={
                    'db_table': 'advisor_runs',
                    'ordering': ['-started_at'],
                },
            ),
            migrations.CreateModel(
                name='AdvisorSettings',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('lookback_months', models.PositiveSmallIntegerField(choices=[(3, '3 months'), (6, '6 months'), (12, '12 months')], default=3, help_text='Trailing window the detectors evaluate (full calendar months).')),
                    ('target_margin_pct', models.DecimalField(decimal_places=2, default=Decimal('35'), help_text='Gross margin the advisor prices towards (percent of revenue).', max_digits=5)),
                    ('loss_margin_pct', models.DecimalField(decimal_places=2, default=Decimal('0'), help_text='A customer whose gross margin is below this is loss-making.', max_digits=6)),
                    ('margin_decline_pts', models.DecimalField(decimal_places=2, default=Decimal('10'), help_text='Drop in margin (percentage points) versus the prior period that raises a finding.', max_digits=5)),
                    ('overage_pct', models.DecimalField(decimal_places=2, default=Decimal('20'), help_text='Support hours above the included hours by this percent count as over contract.', max_digits=6)),
                    ('overage_months', models.PositiveSmallIntegerField(default=2, help_text='Months over contract (within the window) before a finding is raised.')),
                    ('unused_allowance_pct', models.DecimalField(decimal_places=2, default=Decimal('40'), help_text='Average use of included hours below this percent counts as unused allowance.', max_digits=5)),
                    ('unbilled_min_amount', models.DecimalField(decimal_places=2, default=Decimal('100'), help_text='Unbilled billable work worth at least this much raises a finding.', max_digits=10)),
                    ('unbilled_stale_days', models.PositiveSmallIntegerField(default=14, help_text='Billable time younger than this is not yet counted as unbilled.')),
                    ('leakage_min_hours', models.DecimalField(decimal_places=2, default=Decimal('2'), help_text='Hours of billable work with no contract or charge that raise a finding.', max_digits=8)),
                    ('renewal_min_days', models.PositiveSmallIntegerField(default=60)),
                    ('renewal_max_days', models.PositiveSmallIntegerField(default=90)),
                    ('cost_increase_pct', models.DecimalField(decimal_places=2, default=Decimal('5'), help_text='Unit cost increase (percent) that must be matched by a price change.', max_digits=5)),
                    ('tier_fit_pct', models.DecimalField(decimal_places=2, default=Decimal('120'), help_text="Consumption at this percent of a plan's included hours suggests a higher plan.", max_digits=6)),
                    ('after_hours_share_pct', models.DecimalField(decimal_places=2, default=Decimal('20'), help_text='Share of hours worked outside business hours that suggests an after-hours rate.', max_digits=5)),
                    ('business_hours_start', models.PositiveSmallIntegerField(default=8)),
                    ('business_hours_end', models.PositiveSmallIntegerField(default=18)),
                    ('disabled_detectors', models.JSONField(blank=True, default=list, help_text='Detector keys not run for this scope.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.OneToOneField(blank=True, help_text='Customer these thresholds apply to. Empty = install-wide default.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='advisor_settings', to='core.organization')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'advisor settings',
                    'verbose_name_plural': 'advisor settings',
                    'db_table': 'advisor_settings',
                },
            ),
            migrations.CreateModel(
                name='Finding',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('detector', models.CharField(db_index=True, max_length=60)),
                    ('period_key', models.CharField(help_text='e.g. "3m:2026-10" (window and last month).', max_length=40)),
                    ('period_start', models.DateField()),
                    ('period_end', models.DateField()),
                    ('subject_key', models.CharField(blank=True, default='', help_text='Narrows the finding to one record, e.g. "contract:12".', max_length=60)),
                    ('severity', models.CharField(choices=[('critical', 'Critical'), ('high', 'High'), ('medium', 'Medium'), ('low', 'Low'), ('info', 'Information')], default='medium', max_length=10)),
                    ('status', models.CharField(choices=[('open', 'Open'), ('resolved', 'Resolved (no longer detected)'), ('superseded', 'Superseded by a later period')], db_index=True, default='open', max_length=12)),
                    ('assessment', models.CharField(choices=[('raised', 'Raised'), ('incomplete', 'Could not be evaluated: missing inputs')], default='raised', max_length=12)),
                    ('title', models.CharField(max_length=300)),
                    ('summary', models.TextField(help_text='Deterministic plain-language summary.')),
                    ('is_complete', models.BooleanField(default=True)),
                    ('missing_inputs', models.JSONField(blank=True, default=list)),
                    ('facts', models.JSONField(blank=True, default=dict, help_text='The facts the detector used, with sources.')),
                    ('evidence', models.JSONField(blank=True, default=dict, help_text='Detector-specific figures and the thresholds applied.')),
                    ('facts_hash', models.CharField(blank=True, default='', max_length=64)),
                    ('version', models.PositiveIntegerField(default=1)),
                    ('first_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_evaluated_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('resolved_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('client_org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='advisor_findings', to='core.organization')),
                ],
                options={
                    'db_table': 'advisor_findings',
                    'ordering': ['-last_evaluated_at'],
                    'indexes': [models.Index(fields=['client_org', 'status'], name='advisor_fin_client__101a67_idx'), models.Index(fields=['status', 'severity'], name='advisor_fin_status_861adf_idx')],
                    'constraints': [models.UniqueConstraint(condition=models.Q(('status', 'open')), fields=('client_org', 'detector', 'period_key', 'subject_key'), name='advisor_one_open_finding_per_period')],
                },
            ),
            migrations.CreateModel(
                name='Narrative',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('finding_version', models.PositiveIntegerField()),
                    ('status', models.CharField(choices=[('accepted', 'Accepted (every figure verified)'), ('rejected', 'Rejected (contained a figure not in the facts)')], max_length=10)),
                    ('text', models.TextField(blank=True, help_text='Kept only when accepted.')),
                    ('rejected_figures', models.JSONField(blank=True, default=list)),
                    ('model_label', models.CharField(blank=True, max_length=100)),
                    ('payload_hash', models.CharField(blank=True, max_length=64)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('finding', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='narratives', to='advisor.finding')),
                ],
                options={
                    'db_table': 'advisor_narratives',
                    'ordering': ['-created_at'],
                    'constraints': [models.UniqueConstraint(fields=('finding', 'finding_version'), name='advisor_one_narrative_per_version')],
                },
            ),
            migrations.CreateModel(
                name='Recommendation',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('key', models.CharField(help_text='Stable within the finding, e.g. "price_increase:contract:12".', max_length=80)),
                    ('rec_type', models.CharField(choices=[('price_increase', 'Price increase'), ('renegotiate', 'Renegotiate'), ('after_hours_rate', 'After-hours rate'), ('per_device_price', 'Per-device price'), ('bundle_review', 'Bundle review'), ('upsell', 'Upsell'), ('tier_change', 'Tier change')], max_length=20)),
                    ('title', models.CharField(max_length=300)),
                    ('rationale', models.TextField(blank=True)),
                    ('proposed', models.JSONField(blank=True, default=dict, help_text='Proposed numbers: current, proposed, change, unit.')),
                    ('work', models.JSONField(blank=True, default=dict, help_text='Show your work: formula, inputs (values + record links), assumptions, unknowns.')),
                    ('status', models.CharField(choices=[('open', 'Open'), ('accepted', 'Accepted (draft created)'), ('dismissed', 'Dismissed'), ('implemented', 'Implemented')], db_index=True, default='open', max_length=12)),
                    ('dismiss_reason', models.TextField(blank=True)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('implemented_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('contract', models.ForeignKey(blank=True, help_text='The contract this recommendation is about (never modified).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='advisor_recommendations', to='psa.contract')),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('draft_contract', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.contract')),
                    ('draft_quote', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='psa.quote')),
                    ('finding', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='recommendations', to='advisor.finding')),
                ],
                options={
                    'db_table': 'advisor_recommendations',
                    'ordering': ['pk'],
                    'constraints': [models.UniqueConstraint(fields=('finding', 'key'), name='advisor_recommendation_key_once')],
                },
            ),
        ]),
    ]

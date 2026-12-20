# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 2 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('service_intelligence', '0007_field'), ('service_intelligence', '0008_insights')]

    dependencies = [
        ('core', '0131_missing_doc_tickets'),
        ('psa', '0109_missing_doc_tickets'),
        ('service_intelligence', '0006_resolution'),
        ('vault', '0016_password_encrypted_notes'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='checklisttemplatestep',
            name='phase',
            field=models.CharField(blank=True, choices=[('', 'Any time'), ('pre', 'Before the visit'), ('onsite', 'On site'), ('post', 'After the visit')], default='', max_length=8),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='VisitPreparation',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('template_version', models.PositiveIntegerField(blank=True, null=True)),
                    ('access_requirements', models.TextField(blank=True, help_text='Badges, keys, parking, escort, opening hours. Never passwords or codes: link the vault entry.', max_length=5000)),
                    ('tools', models.TextField(blank=True, help_text='Tools and equipment to bring, one per line.', max_length=5000)),
                    ('notes', models.TextField(blank=True, help_text='Anything else the technician should know.', max_length=5000)),
                    ('version', models.PositiveIntegerField(default=1)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('access_entries', models.ManyToManyField(blank=True, help_text='Vault entries for authorised access methods (linked, never copied).', related_name='+', to='vault.password')),
                    ('appointment', models.OneToOneField(blank=True, help_text='The onsite appointment this visit prepares.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='visit_preparation', to='psa.ticketappointment')),
                    ('documents', models.ManyToManyField(blank=True, help_text='Documentation and knowledge base articles to review.', related_name='+', to='docs.document')),
                    ('prepared_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('site_contact', models.ForeignKey(blank=True, help_text="The customer's contact on site.", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.contact')),
                    ('template', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='service_intelligence.checklisttemplate')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='visit_preparations', to='psa.ticket')),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'si_visit_preparations',
                    'ordering': ['-created_at'],
                },
            ),
            migrations.CreateModel(
                name='VisitPart',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('description', models.CharField(max_length=300)),
                    ('quantity', models.PositiveIntegerField(default=1)),
                    ('sort_order', models.PositiveIntegerField(default=0)),
                    ('inventory_item', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='inventory.inventoryitem')),
                    ('replaces_asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.asset')),
                    ('preparation', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='parts', to='service_intelligence.visitpreparation')),
                ],
                options={
                    'db_table': 'si_visit_parts',
                    'ordering': ['sort_order', 'pk'],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('service_intelligence', '0007_field').Migration.operations[3],  # RunPython
        migrations.AddField(
            model_name='checklisttemplate',
            name='recommend_keywords',
            field=models.CharField(blank=True, help_text='Comma-separated words; a ticket whose subject contains one is recommended this template.', max_length=500),
        ),
        migrations.AddField(
            model_name='checklisttemplate',
            name='recommend_priorities',
            field=models.ManyToManyField(blank=True, help_text='Recommend for tickets of these priorities.', related_name='+', to='psa.ticketpriority'),
        ),
        migrations.AddField(
            model_name='checklisttemplate',
            name='recommend_queues',
            field=models.ManyToManyField(blank=True, help_text='Recommend for tickets in these queues.', related_name='+', to='psa.queue'),
        ),
        migrations.AddField(
            model_name='checklisttemplate',
            name='recommend_ticket_types',
            field=models.ManyToManyField(blank=True, help_text='Recommend for tickets of these types.', related_name='+', to='psa.tickettype'),
        ),
        migrations.AddField(
            model_name='checklisttemplatestep',
            name='subtasks',
            field=models.JSONField(blank=True, default=list),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='ChecklistSubtask',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('title', models.CharField(max_length=300)),
                    ('order', models.PositiveIntegerField(default=0)),
                    ('required', models.BooleanField(default=True)),
                    ('is_done', models.BooleanField(default=False)),
                    ('done_at', models.DateTimeField(blank=True, null=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('done_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('item', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='si_subtasks', to='psa.ticketchecklistitem')),
                ],
                options={
                    'db_table': 'si_checklist_subtasks',
                    'ordering': ['order', 'pk'],
                },
            ),
            migrations.CreateModel(
                name='IntelligenceOutput',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('kind', models.CharField(choices=[('workflow', 'Proposed workflow'), ('closure_review', 'Closure review'), ('knowledge', 'Knowledge suggestions'), ('coaching', 'Coaching summary')], max_length=20)),
                    ('status', models.CharField(choices=[('pending', 'Waiting for review'), ('accepted', 'Approved'), ('dismissed', 'Dismissed'), ('superseded', 'Replaced by a newer one')], default='pending', max_length=12)),
                    ('source', models.CharField(choices=[('heuristic', 'Built-in rules'), ('ai', 'AI-generated')], default='heuristic', max_length=10)),
                    ('result', models.JSONField(blank=True, default=dict)),
                    ('model_label', models.CharField(blank=True, max_length=150)),
                    ('input_tokens', models.PositiveIntegerField(default=0)),
                    ('output_tokens', models.PositiveIntegerField(default=0)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('ticket', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='si_intelligence_outputs', to='psa.ticket')),
                ],
                options={
                    'db_table': 'si_intelligence_outputs',
                    'ordering': ['-created_at', '-pk'],
                    'indexes': [models.Index(fields=['ticket', 'kind', 'status'], name='si_intellig_ticket__414fd2_idx'), models.Index(fields=['status', 'created_at'], name='si_intellig_status_1ae869_idx')],
                },
            ),
            migrations.CreateModel(
                name='ResponseReview',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('source', models.CharField(choices=[('heuristic', 'Built-in checks'), ('ai', 'Built-in checks and AI review')], default='heuristic', max_length=10)),
                    ('score', models.PositiveSmallIntegerField(blank=True, help_text='0–100; empty when scoring is not available.', null=True)),
                    ('concern_counts', models.JSONField(blank=True, default=dict, help_text='{category: number of concerns}')),
                    ('concerns', models.JSONField(blank=True, default=list, help_text='[{category, message}] — never the reply text itself.')),
                    ('word_count', models.PositiveIntegerField(default=0)),
                    ('rewrites_offered', models.PositiveSmallIntegerField(default=0)),
                    ('rewrites_accepted', models.PositiveSmallIntegerField(default=0)),
                    ('rewrites_rejected', models.PositiveSmallIntegerField(default=0)),
                    ('model_label', models.CharField(blank=True, max_length=150)),
                    ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='core.organization')),
                    ('ticket', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='psa.ticket')),
                    ('user', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'si_response_reviews',
                    'ordering': ['-created_at', '-pk'],
                    'indexes': [models.Index(fields=['organization', 'created_at'], name='si_response_organiz_255c4b_idx'), models.Index(fields=['user', 'created_at'], name='si_response_user_id_f78627_idx')],
                },
            ),
        ]),
    ]

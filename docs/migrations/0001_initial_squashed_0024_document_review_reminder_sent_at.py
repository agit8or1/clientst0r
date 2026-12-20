# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 24 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


from importlib import import_module


def _historical(app, name):
    """An original migration module: its data steps are used as they are."""
    return import_module(f'{app}.migrations.{name}')


class Migration(migrations.Migration):

    replaces = [('docs', '0001_initial'), ('docs', '0002_document_content_type_document_is_archived_and_more'), ('docs', '0003_document_is_global'), ('docs', '0004_diagram_diagramannotation_diagramversion_and_more'), ('docs', '0005_add_diagram_thumbnail'), ('docs', '0006_seed_initial_templates'), ('docs', '0007_add_document_preview_image'), ('docs', '0008_make_organization_nullable'), ('docs', '0009_make_diagram_organization_nullable'), ('docs', '0010_alter_documentcategory_organization'), ('docs', '0011_add_file_upload_to_documents'), ('docs', '0012_add_system_package_scan'), ('docs', '0013_document_is_client_visible'), ('docs', '0014_document_is_featured_in_portal_and_more'), ('docs', '0015_document_is_draft_document_last_reviewed_at_and_more'), ('docs', '0016_document_lifecycle'), ('docs', '0017_agreements'), ('docs', '0018_agreement_files_signers_reminders'), ('docs', '0019_kb_dead_links'), ('docs', '0020_agreement_reminder_opt_out'), ('docs', '0021_global_kb_portal_visible'), ('docs', '0022_kb_audience_customer_groups'), ('docs', '0023_document_ai_drafts'), ('docs', '0024_document_review_reminder_sent_at')]

    initial = True

    dependencies = [
        ('core', '0112_update_channel_two_channels'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='Document',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(max_length=255)),
                    ('slug', models.SlugField(max_length=255)),
                    ('body', models.TextField()),
                    ('is_published', models.BooleanField(default=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='documents_created', to=settings.AUTH_USER_MODEL)),
                    ('last_modified_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='documents_modified', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='documents', to='core.organization')),
                    ('tags', models.ManyToManyField(blank=True, related_name='documents', to='core.tag')),
                    ('content_type', models.CharField(choices=[('html', 'HTML (WYSIWYG)'), ('markdown', 'Markdown')], default='html', max_length=20)),
                    ('is_archived', models.BooleanField(default=False)),
                    ('is_template', models.BooleanField(default=False, help_text='Is this a reusable template?')),
                    ('category', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='documents', to='docs.documentcategory')),
                    ('is_global', models.BooleanField(default=False, help_text='Global KB - visible to all organizations')),
                    ('preview_image', models.ImageField(blank=True, help_text='Preview image for template (300x200)', null=True, upload_to='documents/previews/')),
                ],
                options={
                    'db_table': 'documents',
                    'ordering': ['-updated_at'],
                    'indexes': [models.Index(fields=['organization', 'slug'], name='documents_organiz_0ebaee_idx'), models.Index(fields=['is_published'], name='documents_is_publ_29be10_idx')],
                    'unique_together': {('organization', 'slug')},
                },
            ),
            migrations.CreateModel(
                name='DocumentVersion',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('version_number', models.PositiveIntegerField()),
                    ('title', models.CharField(max_length=255)),
                    ('body', models.TextField()),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                    ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='versions', to='docs.document')),
                    ('content_type', models.CharField(default='markdown', max_length=20)),
                    ('template_version', models.PositiveIntegerField(blank=True, help_text='For template documents: the template version this snapshot holds.', null=True)),
                ],
                options={
                    'db_table': 'document_versions',
                    'ordering': ['-version_number'],
                    'unique_together': {('document', 'version_number')},
                },
            ),
            migrations.CreateModel(
                name='DocumentCategory',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=255)),
                    ('slug', models.SlugField(max_length=255)),
                    ('description', models.TextField(blank=True)),
                    ('icon', models.CharField(default='folder', help_text='Font Awesome icon name', max_length=50)),
                    ('order', models.IntegerField(default=0)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='document_categories', to='core.organization')),
                    ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='subcategories', to='docs.documentcategory')),
                ],
                options={
                    'verbose_name_plural': 'Document categories',
                    'db_table': 'document_categories',
                    'ordering': ['order', 'name'],
                    'unique_together': {('organization', 'slug')},
                },
            ),
            migrations.CreateModel(
                name='DocumentFlag',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('color', models.CharField(choices=[('blue', 'Blue'), ('green', 'Green'), ('purple', 'Purple'), ('red', 'Red'), ('yellow', 'Yellow')], default='yellow', max_length=20)),
                    ('notes', models.TextField(blank=True)),
                    ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='flags', to='docs.document')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='document_flags', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'document_flags',
                    'unique_together': {('user', 'document')},
                },
            ),
            migrations.CreateModel(
                name='Diagram',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('title', models.CharField(max_length=255)),
                    ('slug', models.SlugField(max_length=255)),
                    ('description', models.TextField(blank=True)),
                    ('diagram_xml', models.TextField(help_text='.drawio XML format')),
                    ('png_export', models.FileField(blank=True, help_text='PNG export of diagram', null=True, upload_to='diagrams/png/')),
                    ('svg_export', models.FileField(blank=True, help_text='SVG export of diagram', null=True, upload_to='diagrams/svg/')),
                    ('diagram_type', models.CharField(choices=[('network', 'Network Diagram'), ('process', 'Process Flow'), ('architecture', 'System Architecture'), ('rack', 'Rack Layout'), ('floorplan', 'Floor Plan'), ('org', 'Organizational Chart'), ('erd', 'Entity Relationship Diagram'), ('flowchart', 'Flowchart'), ('other', 'Other')], default='other', max_length=50)),
                    ('is_global', models.BooleanField(default=False, help_text='Global diagram - visible to all organizations')),
                    ('is_published', models.BooleanField(default=True)),
                    ('is_template', models.BooleanField(default=False, help_text='Diagram template - can be cloned')),
                    ('last_edited_at', models.DateTimeField(auto_now=True)),
                    ('version_number', models.PositiveIntegerField(default=1)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='diagrams_created', to=settings.AUTH_USER_MODEL)),
                    ('last_modified_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='diagrams_modified', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='diagrams', to='core.organization')),
                    ('tags', models.ManyToManyField(blank=True, related_name='diagrams', to='core.tag')),
                    ('thumbnail', models.ImageField(blank=True, help_text='Thumbnail preview (300x200)', null=True, upload_to='diagrams/thumbnails/')),
                ],
                options={
                    'db_table': 'diagrams',
                    'ordering': ['-last_edited_at'],
                    'indexes': [models.Index(fields=['organization', 'slug'], name='diagrams_organiz_1a1b80_idx'), models.Index(fields=['diagram_type'], name='diagrams_diagram_cd6a16_idx'), models.Index(fields=['is_global', 'is_published'], name='diagrams_is_glob_3d8038_idx')],
                    'unique_together': {('organization', 'slug')},
                },
            ),
            migrations.CreateModel(
                name='DiagramAnnotation',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('text', models.TextField()),
                    ('annotation_type', models.CharField(choices=[('comment', 'Comment'), ('issue', 'Issue'), ('note', 'Note'), ('suggestion', 'Suggestion')], default='note', max_length=20)),
                    ('position_x', models.IntegerField(blank=True, null=True)),
                    ('position_y', models.IntegerField(blank=True, null=True)),
                    ('is_resolved', models.BooleanField(default=False)),
                    ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='diagram_annotations', to=settings.AUTH_USER_MODEL)),
                    ('diagram', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='annotations', to='docs.diagram')),
                ],
                options={
                    'db_table': 'diagram_annotations',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['diagram', '-created_at'], name='diagram_ann_diagram_555caa_idx')],
                },
            ),
            migrations.CreateModel(
                name='DiagramVersion',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('version_number', models.PositiveIntegerField()),
                    ('diagram_xml', models.TextField(help_text='Snapshot of diagram XML')),
                    ('change_notes', models.TextField(blank=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                    ('diagram', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='versions', to='docs.diagram')),
                ],
                options={
                    'db_table': 'diagram_versions',
                    'ordering': ['-version_number'],
                    'indexes': [models.Index(fields=['diagram', '-version_number'], name='diagram_ver_diagram_d811a4_idx')],
                    'unique_together': {('diagram', 'version_number')},
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='document',
            unique_together={('organization', 'slug')},
        ),
        migrations.AlterUniqueTogether(
            name='documentversion',
            unique_together={('document', 'version_number')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='diagram',
            unique_together={('organization', 'slug')},
        ),
        migrations.AlterUniqueTogether(
            name='diagramversion',
            unique_together={('diagram', 'version_number')},
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('docs', '0006_seed_initial_templates').Migration.operations[0],  # RunPython
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='document',
            name='organization',
            field=models.ForeignKey(blank=True, help_text='Organization for org-specific docs. NULL for global KB articles.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='documents', to='core.organization'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='diagram',
            name='organization',
            field=models.ForeignKey(blank=True, help_text='Organization for org-specific diagrams. NULL for global diagram templates.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='diagrams', to='core.organization'),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='documentcategory',
            name='organization',
            field=models.ForeignKey(blank=True, help_text='Organization for org-specific categories. NULL for global KB categories.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='document_categories', to='core.organization'),
        ),
        migrations.AddField(
            model_name='document',
            name='file',
            field=models.FileField(blank=True, help_text='Uploaded file (PDF, DOCX, images, etc.)', null=True, upload_to='documents/files/%Y/%m/'),
        ),
        migrations.AddField(
            model_name='document',
            name='file_size',
            field=models.BigIntegerField(blank=True, help_text='File size in bytes', null=True),
        ),
        migrations.AddField(
            model_name='document',
            name='file_type',
            field=models.CharField(blank=True, help_text='MIME type of uploaded file', max_length=100),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='document',
            name='body',
            field=models.TextField(blank=True),
        ),
        migrations.AlterField(
            model_name='document',
            name='content_type',
            field=models.CharField(choices=[('html', 'HTML (WYSIWYG)'), ('markdown', 'Markdown'), ('file', 'Uploaded File')], default='html', max_length=20),
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='diagram',
            name='diagram_type',
            field=models.CharField(choices=[('erd', 'Entity Relationship Diagram'), ('floorplan', 'Floor Plan'), ('flowchart', 'Flowchart'), ('network', 'Network Diagram'), ('org', 'Organizational Chart'), ('other', 'Other'), ('process', 'Process Flow'), ('rack', 'Rack Layout'), ('architecture', 'System Architecture')], default='other', max_length=50),
        ),
        migrations.AddField(
            model_name='document',
            name='is_client_visible',
            field=models.BooleanField(default=False, help_text='Visible to clients in the customer portal /portal/kb/ — global articles surface to every portal user, org-scoped articles only to that client.'),
        ),
        migrations.AddField(
            model_name='document',
            name='is_featured_in_portal',
            field=models.BooleanField(default=False, help_text='v3.17.234: pin this article to the top of the customer portal KB list. Useful for "How to file a support ticket", common FAQs, etc.'),
        ),
        migrations.AddField(
            model_name='document',
            name='portal_view_count',
            field=models.PositiveIntegerField(default=0, help_text='v3.17.234: incremented every time a portal user opens this article. Used to surface popular content + track engagement.'),
        ),
        migrations.AddField(
            model_name='document',
            name='is_draft',
            field=models.BooleanField(default=False, help_text='Pending approval — hidden from the regular KB list and the customer portal until an approver publishes.'),
        ),
        migrations.AddField(
            model_name='document',
            name='last_reviewed_at',
            field=models.DateTimeField(blank=True, help_text='When the owner last marked this article reviewed. Drives the review reminder cron.', null=True),
        ),
        migrations.AddField(
            model_name='document',
            name='owner',
            field=models.ForeignKey(blank=True, help_text='Person responsible for keeping this article current. Receives review reminders.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='documents_owned', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='document',
            name='published_at',
            field=models.DateTimeField(blank=True, help_text='When the article was first published.', null=True),
        ),
        migrations.AddField(
            model_name='document',
            name='requires_approval',
            field=models.BooleanField(default=False, help_text='When true, edits move the article into a draft state until an approver publishes it.'),
        ),
        migrations.AddField(
            model_name='document',
            name='review_interval_days',
            field=models.PositiveIntegerField(default=90, help_text='Send a review reminder this many days after the last review. 0 = never remind.'),
        ),
        migrations.AddField(
            model_name='document',
            name='last_viewed_at',
            field=models.DateTimeField(blank=True, help_text='Last time anyone opened this document (staff or portal).', null=True),
        ),
        migrations.AddField(
            model_name='document',
            name='source_template',
            field=models.ForeignKey(blank=True, help_text='Template this document was created from.', limit_choices_to={'is_template': True}, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='derived_documents', to='docs.document'),
        ),
        migrations.AddField(
            model_name='document',
            name='source_template_version',
            field=models.PositiveIntegerField(blank=True, help_text='Template version this document was created from.', null=True),
        ),
        migrations.AddField(
            model_name='document',
            name='staff_view_count',
            field=models.PositiveIntegerField(default=0, help_text='Times staff opened this document in the web UI.'),
        ),
        migrations.AddField(
            model_name='document',
            name='template_reviewed_version',
            field=models.PositiveIntegerField(blank=True, help_text='Template version this document was last reviewed against.', null=True),
        ),
        migrations.AddField(
            model_name='document',
            name='template_version',
            field=models.PositiveIntegerField(default=1, help_text='Templates only: increments each time the template content changes.'),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='SearchQueryLog',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('query', models.CharField(db_index=True, help_text='Normalized: lower-case, single spaces.', max_length=200)),
                    ('source', models.CharField(choices=[('global', 'Global search'), ('docs', 'Documents'), ('global_kb', 'Global KB'), ('portal_kb', 'Customer portal KB')], default='global', max_length=20)),
                    ('result_count', models.PositiveIntegerField(default=0)),
                    ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                    ('organization', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'docs_search_query_logs',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['result_count', 'created_at'], name='docs_search_result__f2e62e_idx')],
                },
            ),
            migrations.CreateModel(
                name='Agreement',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('organization_name', models.CharField(blank=True, max_length=255)),
                    ('title', models.CharField(help_text='Copied from the document; kept if it is deleted.', max_length=255)),
                    ('kind', models.CharField(choices=[('msa', 'Master services agreement (MSA)'), ('sow', 'Statement of work (SOW)'), ('policy', 'Policy acknowledgment'), ('other', 'Other agreement')], default='msa', max_length=10)),
                    ('mode', models.CharField(choices=[('signature', 'Signature (drawn signature, name, e-mail)'), ('acknowledgment', 'Acknowledgment (“I have read and accept”)')], default='signature', max_length=20)),
                    ('audience', models.CharField(choices=[('one', 'One person signs for the customer'), ('each', 'Every portal user of the customer')], default='one', max_length=10)),
                    ('is_active', models.BooleanField(default=True, help_text='Open for signing in the customer portal.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('document', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='agreement', to='docs.document')),
                    ('organization', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='agreements', to='core.organization')),
                    ('allowed_signers', models.ManyToManyField(blank=True, help_text='With "only the people named": who may sign.', related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('reminder_interval_days', models.PositiveSmallIntegerField(default=7, help_text='Days between reminders.')),
                    ('reminders_enabled', models.BooleanField(default=True, help_text='E-mail outstanding signers a reminder.')),
                    ('signer_rule', models.CharField(choices=[('any', 'Any portal user of the customer'), ('org_admins', 'Customer org admins only'), ('named', 'Only the people named below')], default='any', help_text='Who may sign or acknowledge for the customer.', max_length=12)),
                ],
                options={
                    'db_table': 'docs_agreements',
                    'ordering': ['organization_name', 'title'],
                },
            ),
            migrations.CreateModel(
                name='AgreementRevision',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('version_number', models.PositiveIntegerField()),
                    ('title', models.CharField(max_length=255)),
                    ('body', models.TextField(blank=True)),
                    ('content_type', models.CharField(max_length=20)),
                    ('content_hash', models.CharField(help_text='SHA-256 of content.json (title, editor type, body).', max_length=64)),
                    ('rendered_html', models.TextField(help_text='The sanitised body exactly as the signer saw it.')),
                    ('snapshot_html', models.TextField(help_text='Standalone HTML snapshot, as issued.')),
                    ('snapshot_hash', models.CharField(max_length=64)),
                    ('pdf', models.BinaryField(blank=True, null=True)),
                    ('pdf_hash', models.CharField(blank=True, max_length=64)),
                    ('issued_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('agreement', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='revisions', to='docs.agreement')),
                    ('issued_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('file_data', models.BinaryField(blank=True, null=True)),
                    ('file_name', models.CharField(blank=True, max_length=255)),
                    ('file_sha256', models.CharField(blank=True, max_length=64)),
                    ('file_size', models.BigIntegerField(blank=True, null=True)),
                    ('file_type', models.CharField(blank=True, max_length=100)),
                ],
                options={
                    'db_table': 'docs_agreement_revisions',
                    'ordering': ['-version_number'],
                    'constraints': [models.UniqueConstraint(fields=('agreement', 'version_number'), name='docs_agreement_revision_unique')],
                },
            ),
            migrations.CreateModel(
                name='AgreementSignature',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('organization_name', models.CharField(max_length=255)),
                    ('organization_ref', models.PositiveIntegerField(help_text='Customer id at signing (kept if it is deleted).')),
                    ('user_ref', models.PositiveIntegerField(blank=True, help_text='Signer account id at signing.', null=True)),
                    ('username', models.CharField(max_length=150)),
                    ('agreement_kind', models.CharField(choices=[('msa', 'Master services agreement (MSA)'), ('sow', 'Statement of work (SOW)'), ('policy', 'Policy acknowledgment'), ('other', 'Other agreement')], max_length=10)),
                    ('method', models.CharField(choices=[('signature', 'Signature (drawn signature, name, e-mail)'), ('acknowledgment', 'Acknowledgment (“I have read and accept”)')], max_length=20)),
                    ('signed_by_name', models.CharField(max_length=200)),
                    ('signed_by_email', models.EmailField(max_length=254)),
                    ('signed_by_title', models.CharField(blank=True, max_length=200)),
                    ('signature_data', models.TextField(blank=True, help_text='Drawn signature (data:image/png), signature mode only.')),
                    ('signed_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                    ('user_agent', models.CharField(blank=True, max_length=400)),
                    ('content_hash', models.CharField(max_length=64)),
                    ('snapshot_hash', models.CharField(max_length=64)),
                    ('pdf_hash', models.CharField(blank=True, max_length=64)),
                    ('evidence_hash', models.CharField(help_text='SHA-256 of evidence.json.', max_length=64)),
                    ('organization', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('revision', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='signatures', to='docs.agreementrevision')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='agreement_signatures', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'docs_agreement_signatures',
                    'ordering': ['-signed_at'],
                    'indexes': [models.Index(fields=['organization', 'revision'], name='docs_agreem_organiz_93dc99_idx')],
                },
            ),
            migrations.CreateModel(
                name='AgreementReminder',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('email', models.EmailField(max_length=254)),
                    ('sent_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('revision', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='reminders', to='docs.agreementrevision')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'docs_agreement_reminders',
                    'ordering': ['-sent_at'],
                    'indexes': [models.Index(fields=['revision', 'user', 'sent_at'], name='docs_agreem_revisio_4b3bdc_idx')],
                },
            ),
            migrations.CreateModel(
                name='KBExternalLink',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('url', models.TextField()),
                    ('url_hash', models.CharField(max_length=64, unique=True)),
                    ('last_checked_at', models.DateTimeField(blank=True, null=True)),
                    ('ok', models.BooleanField(help_text='None = not checked (e.g. not a public address).', null=True)),
                    ('status_code', models.PositiveSmallIntegerField(blank=True, null=True)),
                    ('error', models.CharField(blank=True, max_length=255)),
                ],
                options={
                    'db_table': 'docs_kb_external_links',
                },
            ),
            migrations.CreateModel(
                name='KBDeadLink',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('url', models.TextField()),
                    ('url_hash', models.CharField(max_length=64)),
                    ('kind', models.CharField(choices=[('internal', 'Internal'), ('external', 'External')], max_length=10)),
                    ('reason', models.CharField(max_length=255)),
                    ('status_code', models.PositiveSmallIntegerField(blank=True, null=True)),
                    ('first_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('last_seen_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='dead_links', to='docs.document')),
                    ('target_document', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
                ],
                options={
                    'db_table': 'docs_kb_dead_links',
                    'ordering': ['kind', '-first_seen_at'],
                    'constraints': [models.UniqueConstraint(fields=('document', 'url_hash'), name='docs_kb_dead_link_unique')],
                },
            ),
            migrations.CreateModel(
                name='AgreementReminderOptOut',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('email', models.EmailField(max_length=254)),
                    ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                    ('agreement', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='reminder_opt_outs', to='docs.agreement')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'docs_agreement_reminder_opt_outs',
                    'constraints': [models.UniqueConstraint(fields=('agreement', 'user'), name='uniq_agreement_reminder_opt_out')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        _historical('docs', '0021_global_kb_portal_visible').Migration.operations[0],  # RunPython
        migrations.AddField(
            model_name='document',
            name='audience',
            field=models.CharField(choices=[('all', 'Every customer'), ('selected', 'Selected customers and groups')], default='all', max_length=10),
        ),
        migrations.AddField(
            model_name='document',
            name='shared_with',
            field=models.ManyToManyField(blank=True, related_name='shared_kb_articles', to='core.organization'),
        ),
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='CustomerGroup',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('name', models.CharField(max_length=120, unique=True)),
                    ('description', models.CharField(blank=True, max_length=255)),
                    ('organizations', models.ManyToManyField(blank=True, related_name='customer_groups', to='core.organization')),
                ],
                options={
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='DocumentAIDraft',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('body', models.TextField()),
                    ('content_type', models.CharField(default='html', max_length=20)),
                    ('standard', models.CharField(blank=True, max_length=50)),
                    ('gaps', models.JSONField(blank=True, default=list)),
                    ('base_hash', models.CharField(max_length=64)),
                    ('state', models.CharField(choices=[('pending', 'Waiting for review'), ('accepted', 'Accepted'), ('discarded', 'Discarded'), ('superseded', 'Replaced by a newer review')], default='pending', max_length=12)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='ai_drafts', to='docs.document')),
                ],
                options={
                    'db_table': 'document_ai_drafts',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['document', 'state'], name='document_ai_documen_54df1b_idx')],
                },
            ),
        ]),
        migrations.AddField(
            model_name='document',
            name='shared_with_groups',
            field=models.ManyToManyField(blank=True, related_name='kb_articles', to='docs.customergroup'),
        ),
        migrations.AddField(
            model_name='document',
            name='review_reminder_sent_at',
            field=models.DateTimeField(blank=True, editable=False, help_text='When the owner was last reminded about this article; the reminder job reminds again at most every 7 days (153.85).', null=True),
        ),
    ]

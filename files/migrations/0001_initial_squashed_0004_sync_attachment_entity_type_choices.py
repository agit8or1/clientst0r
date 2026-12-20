# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 4 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import django.db.models.deletion
import files.models
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('files', '0001_initial'), ('files', '0002_alter_attachment_entity_type'), ('files', '0003_alter_attachment_entity_type'), ('files', '0004_sync_attachment_entity_type_choices')]

    initial = True

    dependencies = [
        ('auth', '0001_initial'),
        ('core', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Attachment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('entity_type', models.CharField(choices=[('asset', 'Asset'), ('document', 'Document'), ('password', 'Password'), ('contact', 'Contact'), ('vendor', 'Vendor'), ('equipment_model', 'Equipment Model'), ('vehicle', 'Vehicle'), ('damage_report', 'Damage Report'), ('fuel_log', 'Fuel Log'), ('vehicle_receipt', 'Vehicle Receipt')], max_length=50)),
                ('entity_id', models.PositiveIntegerField()),
                ('file', models.FileField(max_length=500, upload_to=files.models.attachment_upload_path)),
                ('original_filename', models.CharField(max_length=255)),
                ('file_size', models.PositiveIntegerField()),
                ('content_type', models.CharField(max_length=100)),
                ('description', models.TextField(blank=True)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='attachments', to='core.organization')),
                ('uploaded_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='attachments_uploaded', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'attachments',
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['organization', 'entity_type', 'entity_id'], name='attachments_organiz_189221_idx')],
            },
        ),
    ]

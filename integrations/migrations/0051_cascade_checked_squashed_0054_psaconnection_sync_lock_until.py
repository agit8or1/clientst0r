# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 4 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.deletion
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('integrations', '0051_cascade_checked'), ('integrations', '0052_portal_url_strip_prefs'), ('integrations', '0053_rmm_more_providers'), ('integrations', '0054_psaconnection_sync_lock_until')]

    dependencies = [
        ('docs', '0023_document_ai_drafts'),
        ('integrations', '0050_rem0te_revision3_routes'),
        ('psa', '0117_cascade_checked'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='linkedclouddocument',
            name='asset',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='linked_cloud_documents', to='assets.asset'),
        ),
        migrations.AlterField(
            model_name='linkedclouddocument',
            name='document',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='linked_cloud_documents', to='docs.document'),
        ),
        migrations.AlterField(
            model_name='linkedclouddocument',
            name='ticket',
            field=models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='linked_cloud_documents', to='psa.ticket'),
        ),
        migrations.AddField(
            model_name='accountingconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='distributorconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='grandstreamconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='m365connection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='omadaconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='paymentconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='psaconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='taxconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='unificonnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.AddField(
            model_name='warrantyconnection',
            name='management_portal_url',
            field=models.URLField(blank=True, default='', help_text="The web console this connection is managed in (opened in a new tab from the dashboard). Leave blank to use the provider's standard console, or this connection's page in Clientst0r when there is none. https only; never include a password or token.", max_length=500, verbose_name='Management portal URL'),
        ),
        migrations.CreateModel(
            name='IntegrationStripPreference',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('visible', models.BooleanField(default=True, help_text='Show the strip on the dashboard.')),
                ('icons_only', models.BooleanField(default=False, help_text='Icons without provider names.')),
                ('problems_only', models.BooleanField(default=False, help_text='Only connections that are not healthy.')),
                ('pinned', models.JSONField(blank=True, default=list, help_text='Keys always shown first, in this order.')),
                ('order', models.JSONField(blank=True, default=list, help_text='Preferred order of the other keys.')),
                ('hidden', models.JSONField(blank=True, default=list, help_text='Keys never shown on the strip.')),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='integration_strip_pref', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'integrations_strip_preference',
            },
        ),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterField(
            model_name='rmmconnection',
            name='provider_type',
            field=models.CharField(choices=[('atera', 'Atera'), ('connectwise_automate', 'ConnectWise Automate'), ('connectwise_rmm', 'ConnectWise RMM'), ('datto_rmm', 'Datto RMM'), ('kaseya_vsa', 'Kaseya VSA 10'), ('meshcentral', 'MeshCentral'), ('nable_ncentral', 'N-able N-central'), ('nable_nsight', 'N-able N-sight'), ('ninjaone', 'NinjaOne'), ('pulseway', 'Pulseway'), ('rem0te', 'Rem0te'), ('syncro_rmm', 'Syncro RMM'), ('tactical_rmm', 'Tactical RMM')], max_length=50),
        ),
        migrations.AddField(
            model_name='psaconnection',
            name='sync_lock_until',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]

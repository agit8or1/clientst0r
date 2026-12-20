# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 4 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('assets', '0028_asset_image'), ('assets', '0029_serial_events'), ('assets', '0030_acquisition_and_replacement'), ('assets', '0031_vendor_category')]

    dependencies = [
        ('core', '0083_existing_installs_follow_main'),
        ('hardware', '0001_initial'),
        ('psa', '0076_service_request_approvers'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='asset',
            name='artwork_face',
            field=models.CharField(choices=[('front', 'Front'), ('rear', 'Rear')], default='front', max_length=10),
        ),
        migrations.AddField(
            model_name='asset',
            name='artwork_model',
            field=models.ForeignKey(blank=True, help_text='Catalog model whose artwork to show when the asset is not in the hardware inventory', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='hardware.hardwaremodel'),
        ),
        migrations.AddField(
            model_name='asset',
            name='image_source',
            field=models.CharField(choices=[('none', 'No image'), ('photo', 'Photo'), ('artwork', 'Hardware artwork')], default='none', max_length=10),
        ),
        migrations.AddField(
            model_name='asset',
            name='photo',
            field=models.ImageField(blank=True, help_text='Photo of the asset (re-encoded on upload; location data removed)', null=True, upload_to='assets/photos/%Y/%m/'),
        ),
        migrations.CreateModel(
            name='SerialEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('serial_number', models.CharField(max_length=255)),
                ('serial_key', models.CharField(db_index=True, max_length=255)),
                ('event_type', models.CharField(choices=[('received', 'Received on purchase order'), ('assigned', 'Assigned to asset'), ('unassigned', 'Removed from asset'), ('moved_in', 'Moved in from another customer'), ('moved_out', 'Moved to another customer'), ('rma_opened', 'RMA opened'), ('rma_sent', 'Sent to vendor (RMA)'), ('rma_received_by_vendor', 'Received by vendor (RMA)'), ('rma_replaced', 'Replaced under RMA'), ('rma_refunded', 'Refunded under RMA'), ('rma_closed', 'RMA closed'), ('rma_cancelled', 'RMA cancelled'), ('replacement_received', 'Received as an RMA replacement'), ('returned', 'Returned'), ('retired', 'Retired'), ('disposed', 'Disposed'), ('note', 'Note')], max_length=30)),
                ('occurred_at', models.DateTimeField(db_index=True)),
                ('asset_name', models.CharField(blank=True, max_length=255)),
                ('notes', models.TextField(blank=True)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('asset', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='serial_events', to='assets.asset')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='serial_events', to='core.organization')),
                ('purchase_order', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='serial_events', to='psa.purchaseorder')),
                ('receipt_line', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='serial_events', to='psa.poreceiptline')),
                ('rma', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='serial_events', to='assets.rmareturn')),
            ],
            options={
                'db_table': 'asset_serial_events',
                'ordering': ['occurred_at', 'id'],
                'indexes': [models.Index(fields=['organization', 'serial_key'], name='asset_seria_organiz_00fbb1_idx'), models.Index(fields=['asset', 'occurred_at'], name='asset_seria_asset_i_b91a03_idx')],
            },
        ),
        migrations.AddField(
            model_name='asset',
            name='purchase_cost',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='What the asset cost to acquire', max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='asset',
            name='purchase_reference',
            field=models.CharField(blank=True, help_text='Purchase order or invoice number', max_length=100),
        ),
        migrations.AddField(
            model_name='asset',
            name='purchased_from',
            field=models.CharField(blank=True, help_text='Who it was bought from (distributor, reseller or the customer)', max_length=200),
        ),
        migrations.AddField(
            model_name='asset',
            name='replaced_by',
            field=models.ForeignKey(blank=True, help_text='The newer asset that took over from this one', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='replaces', to='assets.asset'),
        ),
        migrations.AddField(
            model_name='asset',
            name='replaced_on',
            field=models.DateField(blank=True, help_text='When it was replaced', null=True),
        ),
        migrations.AddField(
            model_name='vendor',
            name='category',
            field=models.CharField(blank=True, choices=[('isp', 'Internet service provider'), ('telecom', 'Telecom'), ('voip', 'VoIP / PBX'), ('registrar', 'Domain registrar'), ('dns', 'DNS provider'), ('web_developer', 'Web developer'), ('web_host', 'Web host'), ('cloud', 'Cloud provider'), ('colocation', 'Colocation'), ('software', 'Software'), ('hardware', 'Hardware'), ('printers', 'Printers / copiers'), ('security', 'Security'), ('alarm', 'Alarm / surveillance'), ('access_control', 'Access control'), ('backup', 'Backup / disaster recovery'), ('cyber_insurance', 'Cyber insurance'), ('line_of_business', 'Line-of-business vendor'), ('consultant', 'Consultant'), ('other_it', 'Other MSP / IT department')], db_index=True, default='', help_text='Kind of provider (ISP, registrar, VoIP, ...)', max_length=32),
        ),
    ]

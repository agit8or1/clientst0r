"""Phase 116.6 / 116.7: technology categories, standards, entries and overrides.

Additive only. Seeds the install-wide technology category catalog; the reverse
removes only the seeded rows that no standard uses.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


CATEGORIES = [
    # slug, name, group, match keywords, catalog type keys
    ('desktops-laptops', 'Desktops and laptops', 'hardware',
     'desktop, laptop, notebook, workstation, ultrabook, all-in-one, latitude, thinkpad, elitebook, optiplex',
     'workstation, laptop'),
    ('servers', 'Servers', 'hardware', 'server, poweredge, proliant, thinksystem', 'server, blade_server, blade_chassis'),
    ('storage-nas', 'Storage / NAS', 'hardware', 'nas, san, storage array, synology, qnap, jbod',
     'storage, storage_shelf'),
    ('firewalls', 'Firewalls', 'hardware', 'firewall, utm, fortigate, sonicwall, pfsense, opnsense', 'firewall'),
    ('switches', 'Switches', 'hardware', 'switch, switches', 'switch'),
    ('wireless-aps', 'Wireless access points', 'hardware', 'access point, wireless ap, wap, wifi ap',
     'access_point, wireless_controller'),
    ('ups', 'UPS', 'hardware', 'ups, uninterruptible, battery backup', 'ups'),
    ('printers-scanners', 'Printers and scanners', 'hardware', 'printer, scanner, mfp, multifunction, copier', ''),
    ('monitors', 'Monitors', 'hardware', 'monitor, display', ''),
    ('docking-stations', 'Docking stations', 'hardware', 'dock, docking station, port replicator', ''),
    ('mobile-devices', 'Mobile devices', 'hardware', 'smartphone, iphone, android phone, tablet, ipad, mobile device', ''),
    ('telephone-systems', 'Telephone systems', 'hardware', 'pbx, voip, ip phone, desk phone, handset, sip', 'phone'),
    ('security-cameras', 'Security cameras', 'hardware', 'camera, nvr, cctv, dvr', 'camera'),
    ('access-control', 'Access control', 'hardware', 'access control, badge reader, door controller, keycard', ''),
    ('operating-systems', 'Operating systems', 'software', 'windows 10, windows 11, windows server, macos, linux, ubuntu', ''),
    ('productivity-software', 'Productivity software', 'software', 'microsoft 365, office 365, google workspace, microsoft office', ''),
    ('virtualization', 'Virtualization', 'software', 'vmware, vsphere, esxi, hyper-v, proxmox, hypervisor', ''),
    ('cloud-platforms', 'Cloud platforms', 'platform', 'azure, aws, google cloud, gcp', ''),
    ('backup-software', 'Backup software', 'software', 'backup, veeam, datto, acronis', ''),
    ('endpoint-security', 'Endpoint security', 'software', 'antivirus, edr, xdr, endpoint protection, defender, sentinelone', ''),
    ('remote-access', 'Remote access', 'software', 'remote access, remote desktop, vpn client, remote support', ''),
]


def seed_categories(apps, schema_editor):
    TechnologyCategory = apps.get_model('customer360', 'TechnologyCategory')
    for i, (slug, name, group, keywords, types) in enumerate(CATEGORIES):
        TechnologyCategory.objects.get_or_create(slug=slug, defaults={
            'name': name, 'group': group, 'match_keywords': keywords,
            'equipment_types': types, 'sort_order': (i + 1) * 10})


def unseed_categories(apps, schema_editor):
    TechnologyCategory = apps.get_model('customer360', 'TechnologyCategory')
    TechnologyCategory.objects.filter(slug__in=[c[0] for c in CATEGORIES],
                                      standards__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('assets', '0030_acquisition_and_replacement'),
        ('core', '0128_systemsetting_portal_health'),
        ('customer360', '0004_vendors'),
        ('docs', '0022_kb_audience_customer_groups'),
        ('hardware', '0001_initial'),
        ('pricing', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='TechnologyCategory',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('slug', models.SlugField(max_length=60, unique=True)),
                ('name', models.CharField(max_length=100)),
                ('group', models.CharField(choices=[('hardware', 'Hardware'), ('software', 'Software'), ('platform', 'Platform / service')], default='hardware', max_length=20)),
                ('match_keywords', models.CharField(blank=True, help_text='Comma-separated words that identify this category in a product name or price book category (e.g. "laptop, notebook, desktop").', max_length=500)),
                ('equipment_types', models.CharField(blank=True, help_text='Comma-separated catalog type keys (assets.EquipmentModel.equipment_type, hardware.HardwareModel.category) that belong to this category.', max_length=300)),
                ('sort_order', models.PositiveIntegerField(default=0)),
                ('is_active', models.BooleanField(default=True)),
            ],
            options={
                'verbose_name_plural': 'technology categories',
                'db_table': 'c360_technology_categories',
                'ordering': ['sort_order', 'name'],
            },
        ),
        migrations.CreateModel(
            name='TechnologyStandard',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('minimum_specifications', models.TextField(blank=True)),
                ('min_cpu_cores', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('min_ram_gb', models.PositiveIntegerField(blank=True, null=True)),
                ('min_storage_gb', models.PositiveIntegerField(blank=True, null=True)),
                ('budget_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ('budget_currency', models.CharField(blank=True, default='', max_length=3)),
                ('budget_unit', models.CharField(blank=True, default='', help_text='e.g. per device, per user, per site.', max_length=40)),
                ('warranty_years', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('warranty_type', models.CharField(blank=True, choices=[('', 'Any'), ('onsite', 'Onsite / next business day'), ('advance_exchange', 'Advance exchange'), ('depot', 'Return to depot'), ('carry_in', 'Carry-in'), ('software_support', 'Software maintenance / support')], default='', max_length=20)),
                ('replacement_months', models.PositiveSmallIntegerField(blank=True, help_text='Planned replacement lifecycle in months.', null=True)),
                ('approval_requirement', models.CharField(choices=[('none', 'No approval needed (warn only)'), ('manager', 'Manager approval for exceptions'), ('customer', 'Customer approval for exceptions')], default='none', max_length=10)),
                ('notes', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('approved_distributors', models.ManyToManyField(blank=True, help_text='Distributors / vendors purchases in this category go through.', related_name='c360_standard_distributors', to='assets.vendor')),
                ('category', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='standards', to='customer360.technologycategory')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(blank=True, help_text='Empty: the install default every customer inherits.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='c360_technology_standards', to='core.organization')),
                ('standard_configuration', models.ForeignKey(blank=True, help_text='Document describing the standard build / configuration.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='docs.document')),
                ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'c360_technology_standards',
                'ordering': ['category__sort_order', 'category__name'],
            },
        ),
        migrations.CreateModel(
            name='StandardEntry',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('preferred', 'Preferred'), ('approved', 'Approved alternative'), ('prohibited', 'Prohibited'), ('exception', 'Approved exception')], max_length=12)),
                ('manufacturer_name', models.CharField(blank=True, max_length=200)),
                ('product_name', models.CharField(blank=True, max_length=200)),
                ('reason', models.TextField(blank=True, help_text='Why (required for an exception).')),
                ('expires_on', models.DateField(blank=True, help_text='Exceptions only: when it lapses.', null=True)),
                ('sort_order', models.PositiveIntegerField(default=0)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('equipment_model', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='assets.equipmentmodel')),
                ('hardware_model', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='hardware.hardwaremodel')),
                ('manufacturer', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='hardware.manufacturer')),
                ('price_book_item', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='pricing.pricebookitem')),
                ('standard', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='entries', to='customer360.technologystandard')),
            ],
            options={
                'verbose_name_plural': 'standard entries',
                'db_table': 'c360_standard_entries',
                'ordering': ['kind', 'sort_order', 'pk'],
            },
        ),
        migrations.CreateModel(
            name='StandardOverride',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('subject_type', models.CharField(choices=[('quote', 'Quote'), ('requisition', 'Purchase requisition'), ('purchase_order', 'Purchase order'), ('ticket_kit', 'Ticket job kit')], max_length=20)),
                ('subject_id', models.PositiveIntegerField()),
                ('product_key', models.CharField(max_length=300)),
                ('product_label', models.CharField(blank=True, max_length=300)),
                ('finding_kind', models.CharField(choices=[('prohibited', 'Prohibited'), ('not_approved', 'Not approved'), ('below_minimum', 'Below minimum'), ('missing_warranty', 'Missing warranty'), ('unknown', 'Unknown product')], max_length=20)),
                ('justification', models.TextField()),
                ('customer_approval_reference', models.CharField(blank=True, help_text='Who at the customer approved, and how (required when the standard needs customer approval).', max_length=255)),
                ('approved_by_name', models.CharField(blank=True, max_length=150)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='c360_standard_overrides', to='core.organization')),
                ('category', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='customer360.technologycategory')),
            ],
            options={
                'db_table': 'c360_standard_overrides',
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['subject_type', 'subject_id'], name='c360_standa_subject_f9b535_idx')],
            },
        ),
        migrations.AddConstraint(
            model_name='technologystandard',
            constraint=models.UniqueConstraint(condition=models.Q(('organization__isnull', False)), fields=('category', 'organization'), name='c360_standard_one_per_customer_category'),
        ),
        migrations.AddConstraint(
            model_name='technologystandard',
            constraint=models.UniqueConstraint(condition=models.Q(('organization__isnull', True)), fields=('category',), name='c360_standard_one_default_per_category'),
        ),
        migrations.RunPython(seed_categories, unseed_categories),
    ]

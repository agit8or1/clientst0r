# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 2 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('locations', '0010_wan_vendor_account'), ('locations', '0011_dashboard_map_view')]

    dependencies = [
        ('customer360', '0004_vendors'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='wan',
            name='vendor_account',
            field=models.ForeignKey(blank=True, help_text="The customer's ISP account (Customer 360)", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='wan_links', to='customer360.customervendoraccount'),
        ),
        migrations.CreateModel(
            name='DashboardMapView',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('view_key', models.CharField(max_length=40)),
                ('latitude', models.DecimalField(decimal_places=6, max_digits=9)),
                ('longitude', models.DecimalField(decimal_places=6, max_digits=9)),
                ('zoom', models.PositiveSmallIntegerField()),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'location_dashboard_map_views',
                'constraints': [models.UniqueConstraint(fields=('user', 'view_key'), name='uniq_loc_dash_map_view')],
            },
        ),
    ]

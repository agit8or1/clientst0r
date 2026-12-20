# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 2 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('pulse', '0001_initial'), ('pulse', '0002_response_reminded_at')]

    initial = True

    dependencies = [
        ('accounts', '0047_roletemplate_office_edit_in_m365'),
        ('assets', '0029_serial_events'),
        ('core', '0098_pulse_enabled'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='PulseOptOut',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('email', models.EmailField(max_length=254, unique=True)),
                    ('via', models.CharField(blank=True, max_length=20)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                ],
                options={
                    'db_table': 'pulse_opt_outs',
                    'ordering': ['email'],
                },
            ),
            migrations.CreateModel(
                name='PulseCheck',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('intro', models.TextField(blank=True, help_text='Shown above the questions and in the e-mail.')),
                    ('is_active', models.BooleanField(default=True)),
                    ('schedule', models.CharField(choices=[('none', 'Not repeated (send by hand)'), ('monthly', 'Monthly'), ('quarterly', 'Quarterly')], default='none', max_length=20)),
                    ('send_day', models.PositiveSmallIntegerField(default=1, help_text='Day of the month (1-28) a repeated check is sent; quarterly checks go out in the first month of each quarter.')),
                    ('starts_on', models.DateField(default=django.utils.timezone.localdate, help_text='Repeated sends start on or after this date.')),
                    ('response_days', models.PositiveSmallIntegerField(default=14, help_text='How many days the link in each send stays open.')),
                    ('all_organizations', models.BooleanField(default=False, help_text='Every active client (internal and subcontractor organizations are left out).')),
                    ('audience', models.CharField(choices=[('all', 'Everyone with a portal account at the organization'), ('roles', 'Only people with the roles below'), ('specific', 'Only the people chosen below')], default='all', max_length=20)),
                    ('audience_roles', models.JSONField(blank=True, default=list, help_text='Role groups for the "roles" audience.')),
                    ('include_contacts', models.BooleanField(default=False, help_text="Everyone audience: also send to the organization's contacts that have an e-mail address.")),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('audience_role_templates', models.ManyToManyField(blank=True, help_text='Named roles for the "roles" audience (primary or additional role).', related_name='pulse_checks', to='accounts.roletemplate')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='pulse_checks_created', to=settings.AUTH_USER_MODEL)),
                    ('organizations', models.ManyToManyField(blank=True, related_name='pulse_checks', to='core.organization')),
                    ('specific_contacts', models.ManyToManyField(blank=True, related_name='pulse_checks_chosen', to='assets.contact')),
                    ('specific_users', models.ManyToManyField(blank=True, related_name='pulse_checks_chosen', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'pulse_checks',
                    'ordering': ['name'],
                },
            ),
            migrations.CreateModel(
                name='PulseQuestion',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('order', models.PositiveSmallIntegerField(default=0)),
                    ('kind', models.CharField(choices=[('rating', 'Rating 1-5'), ('nps', 'Likelihood to recommend 0-10'), ('yes_no', 'Yes / no'), ('text', 'Free text')], default='rating', max_length=10)),
                    ('text', models.CharField(max_length=500)),
                    ('required', models.BooleanField(default=True)),
                    ('pulse_check', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='questions', to='pulse.pulsecheck')),
                ],
                options={
                    'db_table': 'pulse_questions',
                    'ordering': ['order', 'pk'],
                },
            ),
            migrations.CreateModel(
                name='PulseSend',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('trigger', models.CharField(choices=[('manual', 'Sent by hand'), ('schedule', 'Scheduled')], default='manual', max_length=10)),
                    ('period_key', models.CharField(blank=True, max_length=10, null=True)),
                    ('questions', models.JSONField(default=list)),
                    ('intro', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('expires_at', models.DateTimeField()),
                    ('recipient_count', models.PositiveIntegerField(default=0)),
                    ('emailed_count', models.PositiveIntegerField(default=0)),
                    ('opted_out_count', models.PositiveIntegerField(default=0)),
                    ('pulse_check', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sends', to='pulse.pulsecheck')),
                    ('sent_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='pulse_sends', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'pulse_sends',
                    'ordering': ['-created_at'],
                    'constraints': [models.UniqueConstraint(fields=('pulse_check', 'period_key'), name='pulse_send_one_per_period')],
                },
            ),
            migrations.CreateModel(
                name='PulseResponse',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('email', models.EmailField(max_length=254)),
                    ('name', models.CharField(blank=True, max_length=255)),
                    ('token_hash', models.CharField(db_index=True, max_length=64, unique=True)),
                    ('email_status', models.CharField(choices=[('sent', 'E-mailed'), ('failed', 'E-mail failed'), ('not_sent', 'Not e-mailed (no outgoing e-mail)')], default='not_sent', max_length=10)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('answers', models.JSONField(blank=True, default=dict)),
                    ('responded_at', models.DateTimeField(blank=True, null=True)),
                    ('responded_via', models.CharField(blank=True, max_length=10)),
                    ('responded_ip', models.GenericIPAddressField(blank=True, null=True)),
                    ('contact', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='pulse_responses', to='assets.contact')),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='pulse_responses', to='core.organization')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='pulse_responses', to=settings.AUTH_USER_MODEL)),
                    ('send', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='responses', to='pulse.pulsesend')),
                    ('reminded_at', models.DateTimeField(blank=True, null=True)),
                ],
                options={
                    'db_table': 'pulse_responses',
                    'ordering': ['organization__name', 'email'],
                    'indexes': [models.Index(fields=['organization', 'responded_at'], name='pulse_respo_organiz_2c2354_idx'), models.Index(fields=['user', 'responded_at'], name='pulse_respo_user_id_fd5240_idx')],
                    'constraints': [models.UniqueConstraint(fields=('send', 'organization', 'email'), name='pulse_response_one_per_recipient')],
                },
            ),
        ]),
    ]

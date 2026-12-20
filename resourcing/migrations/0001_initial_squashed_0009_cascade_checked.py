# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 9 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.deletion
import core.migration_ops
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('resourcing', '0001_initial'), ('resourcing', '0002_billabletarget_holiday_leaverequest'), ('resourcing', '0003_techcostrate'), ('resourcing', '0004_shift_schedule'), ('resourcing', '0005_techcostrate_burden'), ('resourcing', '0006_billable_target_changes'), ('resourcing', '0007_ranking_weights'), ('resourcing', '0008_sla_calendars'), ('resourcing', '0009_cascade_checked')]

    initial = True

    dependencies = [
        ('psa', '0115_sla_calendars'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='UserCertification',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(help_text='e.g. "Microsoft 365 Certified: Modern Desktop Administrator"', max_length=200)),
                    ('issuer', models.CharField(blank=True, help_text='e.g. Microsoft, Cisco, CompTIA, AWS', max_length=120)),
                    ('credential_id', models.CharField(blank=True, max_length=120)),
                    ('issued_at', models.DateField(blank=True, null=True)),
                    ('expires_at', models.DateField(blank=True, help_text='Leave blank if no expiry.', null=True)),
                    ('verification_url', models.URLField(blank=True)),
                    ('attachment', models.FileField(blank=True, help_text='PDF or image of the certificate.', null=True, upload_to='certifications/%Y/%m/')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='resourcing_certifications', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'resourcing_user_certifications',
                    'ordering': ['-issued_at', 'name'],
                },
            ),
            migrations.CreateModel(
                name='WorkingHours',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('weekday', models.PositiveSmallIntegerField(choices=[(0, 'Monday'), (1, 'Tuesday'), (2, 'Wednesday'), (3, 'Thursday'), (4, 'Friday'), (5, 'Saturday'), (6, 'Sunday')])),
                    ('start_time', models.TimeField()),
                    ('end_time', models.TimeField()),
                    ('is_active', models.BooleanField(default=True)),
                    ('notes', models.CharField(blank=True, max_length=200)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='resourcing_working_hours', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'resourcing_working_hours',
                    'ordering': ['user', 'weekday', 'start_time'],
                },
            ),
            migrations.CreateModel(
                name='UserSkill',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('proficiency', models.CharField(choices=[('beginner', 'Beginner'), ('intermediate', 'Intermediate'), ('advanced', 'Advanced'), ('expert', 'Expert')], default='intermediate', max_length=20)),
                    ('years_experience', models.PositiveSmallIntegerField(blank=True, null=True)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='resourcing_skills', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'resourcing_user_skills',
                    'ordering': ['name'],
                    'unique_together': {('user', 'name')},
                },
            ),
            migrations.CreateModel(
                name='BillableTarget',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('target_hours_per_week', models.DecimalField(decimal_places=2, default=32, help_text='Hours per week the tech should bill against client work.', max_digits=5)),
                    ('is_active', models.BooleanField(default=True)),
                    ('notes', models.CharField(blank=True, max_length=200)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='resourcing_billable_target', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'resourcing_billable_targets',
                },
            ),
            migrations.CreateModel(
                name='Holiday',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('date', models.DateField()),
                    ('is_recurring_yearly', models.BooleanField(default=False, help_text='If true, the date applies every year (only month + day matter).')),
                    ('notes', models.CharField(blank=True, max_length=200)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('organization', models.ForeignKey(blank=True, help_text='NULL = applies to every org (e.g. national holidays).', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='resourcing_holidays', to='core.organization')),
                    ('calendar', models.ForeignKey(blank=True, help_text='Only for this SLA calendar. Blank = shared holiday.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='holidays', to='psa.slacalendar')),
                ],
                options={
                    'db_table': 'resourcing_holidays',
                    'ordering': ['date', 'name'],
                    'indexes': [models.Index(fields=['organization', 'date'], name='resourcing__organiz_fd3524_idx')],
                },
            ),
            migrations.CreateModel(
                name='LeaveRequest',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('leave_type', models.CharField(choices=[('vacation', 'Vacation'), ('sick', 'Sick Leave'), ('personal', 'Personal Day'), ('bereavement', 'Bereavement'), ('jury_duty', 'Jury Duty'), ('parental', 'Parental Leave'), ('unpaid', 'Unpaid Leave'), ('other', 'Other')], default='vacation', max_length=20)),
                    ('start_date', models.DateField()),
                    ('end_date', models.DateField()),
                    ('is_half_day', models.BooleanField(default=False, help_text='Half-day flag — only meaningful when start_date == end_date.')),
                    ('notes', models.TextField(blank=True)),
                    ('status', models.CharField(choices=[('pending', 'Pending'), ('approved', 'Approved'), ('denied', 'Denied'), ('cancelled', 'Cancelled')], default='pending', max_length=20)),
                    ('decided_at', models.DateTimeField(blank=True, null=True)),
                    ('decision_note', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('approver', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='resourcing_leave_requests', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'resourcing_leave_requests',
                    'ordering': ['-start_date', '-created_at'],
                    'indexes': [models.Index(fields=['user', 'status'], name='resourcing__user_id_47402c_idx'), models.Index(fields=['start_date', 'end_date'], name='resourcing__start_d_6675fb_idx')],
                },
            ),
            migrations.CreateModel(
                name='TechCostRate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('rate_per_hour', models.DecimalField(decimal_places=2, help_text='Loaded cost per hour. When the burden fields below are set (base_hourly at least), this is computed from them on save.', max_digits=8)),
                    ('effective_from', models.DateField(help_text='Rate applies from this date forward (inclusive). The most recent effective_from <= a given report date wins.')),
                    ('notes', models.CharField(blank=True, max_length=200)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='resourcing_cost_rates', to=settings.AUTH_USER_MODEL)),
                    ('base_hourly', models.DecimalField(blank=True, decimal_places=2, help_text='Base wage per hour before payroll tax, benefits and overhead.', max_digits=8, null=True)),
                    ('benefits_pct', models.DecimalField(blank=True, decimal_places=3, help_text='Benefits as a % of base wage.', max_digits=6, null=True)),
                    ('overhead_alloc', models.DecimalField(blank=True, decimal_places=2, help_text='Overhead allocated per hour (tools, licences, office), added after the percentages.', max_digits=8, null=True)),
                    ('payroll_tax_pct', models.DecimalField(blank=True, decimal_places=3, help_text='Employer payroll taxes as a % of base wage.', max_digits=6, null=True)),
                ],
                options={
                    'db_table': 'resourcing_tech_cost_rates',
                    'ordering': ['-effective_from', 'user__username'],
                    'indexes': [models.Index(fields=['user', '-effective_from'], name='resourcing__user_id_5b6db8_idx')],
                    'unique_together': {('user', 'effective_from')},
                },
            ),
            migrations.CreateModel(
                name='ShiftTemplate',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=100)),
                    ('start_time', models.TimeField()),
                    ('end_time', models.TimeField(help_text='At or before the start = ends the next day.')),
                    ('is_on_call', models.BooleanField(default=False, help_text='Technicians on this shift count as on call for ticket routing.')),
                    ('color', models.CharField(blank=True, default='', help_text='Optional CSS colour for the schedule, e.g. #0d6efd.', max_length=20)),
                    ('notes', models.CharField(blank=True, max_length=200)),
                    ('is_active', models.BooleanField(default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                ],
                options={
                    'db_table': 'resourcing_shift_templates',
                    'ordering': ['start_time', 'name'],
                },
            ),
            migrations.CreateModel(
                name='ShiftAssignment',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('weekdays', models.JSONField(default=list, help_text='0=Monday .. 6=Sunday')),
                    ('effective_from', models.DateField()),
                    ('effective_until', models.DateField(blank=True, null=True)),
                    ('notes', models.CharField(blank=True, max_length=200)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('team', models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='resourcing_shift_assignments', to='auth.group')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=core.deletion.CASCADE_CHECKED, related_name='resourcing_shift_assignments', to=settings.AUTH_USER_MODEL)),
                    ('template', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='assignments', to='resourcing.shifttemplate')),
                ],
                options={
                    'db_table': 'resourcing_shift_assignments',
                    'ordering': ['effective_from', 'pk'],
                    'indexes': [models.Index(fields=['user', 'effective_from'], name='resourcing__user_id_364463_idx'), models.Index(fields=['team', 'effective_from'], name='resourcing__team_id_b288c4_idx')],
                    'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('team__isnull', True), ('user__isnull', False)), models.Q(('team__isnull', False), ('user__isnull', True)), _connector='OR'), name='resourcing_shift_user_xor_team')],
                },
            ),
            migrations.CreateModel(
                name='BillableTargetChange',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('effective_from', models.DateField()),
                    ('target_hours_per_week', models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True)),
                    ('notes', models.CharField(blank=True, max_length=200)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('changed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='resourcing_billable_target_changes', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'db_table': 'resourcing_billable_target_changes',
                    'ordering': ['effective_from', 'created_at', 'pk'],
                    'indexes': [models.Index(fields=['user', 'effective_from'], name='resourcing__user_id_dcb775_idx')],
                },
            ),
            migrations.CreateModel(
                name='RankingWeights',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('skill_match', models.PositiveSmallIntegerField(default=30, help_text='Per matching skill.')),
                    ('customer_member', models.PositiveSmallIntegerField(default=20, help_text="The technician is a member of the ticket's customer.")),
                    ('working_now', models.PositiveSmallIntegerField(default=15, help_text='Inside a shift or working hours now.')),
                    ('on_leave', models.PositiveSmallIntegerField(default=50, help_text='Subtracted: on approved leave today.')),
                    ('busy', models.PositiveSmallIntegerField(default=30, help_text='Subtracted: at or above the open-ticket limit.')),
                    ('busy_threshold', models.PositiveSmallIntegerField(default=5, help_text='Open tickets that count as busy.')),
                    ('preferred', models.PositiveSmallIntegerField(default=40, help_text="The customer's preferred technician.")),
                    ('avoided', models.PositiveSmallIntegerField(default=100, help_text='Subtracted: the customer asked for someone else.')),
                    ('sla_working', models.PositiveSmallIntegerField(default=20, help_text='SLA overdue or due soon: added when working now, subtracted when not.')),
                    ('sla_busy', models.PositiveSmallIntegerField(default=20, help_text='SLA overdue or due soon: subtracted again when busy.')),
                    ('nearby', models.PositiveSmallIntegerField(default=20, help_text='Travel time: full points at the site, none at the limit below. Used only while dispatch locations are switched on.')),
                    ('nearby_minutes', models.PositiveSmallIntegerField(default=60, help_text='Estimated travel minutes at which the travel points reach zero.')),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('updated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name': 'Technician suggestion weights',
                    'verbose_name_plural': 'Technician suggestion weights',
                },
            ),
        ]),
    ]

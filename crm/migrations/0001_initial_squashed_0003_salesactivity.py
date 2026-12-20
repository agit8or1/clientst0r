# Squashed migration (roadmap 51.158), generated: a new database applies this file instead of
# the 3 migrations in `replaces`; a database that has applied them keeps them and
# records this one as applied. Models created here are written in their state at the end of
# each stretch between data steps; data steps are the original operations, imported from the
# original files, which stay and are never edited. Regenerate rather than hand-edit.
import core.migration_ops
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    replaces = [('crm', '0001_initial'), ('crm', '0002_lead_score_commissionrule_commission_and_more'), ('crm', '0003_salesactivity')]

    initial = True

    dependencies = [
        ('core', '0049_systemsetting_crm_enabled'),
        ('psa', '0022_purchaseorder_source_quote'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        core.migration_ops.CreateModels([
            migrations.CreateModel(
                name='Campaign',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('channel', models.CharField(blank=True, choices=[('email', 'Email'), ('cold_call', 'Cold Call'), ('referral', 'Referral'), ('event', 'Event'), ('social', 'Social Media'), ('paid_ads', 'Paid Ads'), ('content', 'Content / SEO'), ('partner', 'Partner'), ('other', 'Other')], max_length=40)),
                    ('start_date', models.DateField(blank=True, null=True)),
                    ('end_date', models.DateField(blank=True, null=True)),
                    ('budget', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                    ('is_active', models.BooleanField(default=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='crm_campaigns', to='core.organization')),
                ],
                options={
                    'db_table': 'crm_campaigns',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'is_active'], name='crm_campaig_organiz_02a2e9_idx')],
                },
            ),
            migrations.CreateModel(
                name='Lead',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('company_name', models.CharField(max_length=200)),
                    ('contact_first_name', models.CharField(blank=True, max_length=80)),
                    ('contact_last_name', models.CharField(blank=True, max_length=80)),
                    ('contact_email', models.EmailField(blank=True, max_length=254)),
                    ('contact_phone', models.CharField(blank=True, max_length=40)),
                    ('contact_title', models.CharField(blank=True, max_length=120)),
                    ('website', models.URLField(blank=True)),
                    ('industry', models.CharField(blank=True, max_length=80)),
                    ('employee_count', models.PositiveIntegerField(blank=True, null=True)),
                    ('estimated_value', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                    ('status', models.CharField(choices=[('new', 'New'), ('contacted', 'Contacted'), ('qualified', 'Qualified'), ('disqualified', 'Disqualified'), ('converted', 'Converted')], default='new', max_length=20)),
                    ('source', models.CharField(blank=True, help_text='Free-form source label (web form, referral name, etc.)', max_length=40)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('assigned_to', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('campaign', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='leads', to='crm.campaign')),
                    ('converted_to_org', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='core.organization')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_leads', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='MSP tenant that owns this lead.', on_delete=django.db.models.deletion.CASCADE, related_name='crm_leads', to='core.organization')),
                    ('converted_to_opportunity', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='crm.opportunity')),
                    ('score', models.PositiveSmallIntegerField(default=0, help_text='0-100 auto-computed by the lead scoring service. Higher = hotter.')),
                ],
                options={
                    'db_table': 'crm_leads',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'status', '-created_at'], name='crm_leads_organiz_72ae7f_idx'), models.Index(fields=['assigned_to', 'status'], name='crm_leads_assigne_da8127_idx'), models.Index(fields=['campaign'], name='crm_leads_campaig_c0672e_idx')],
                },
            ),
            migrations.CreateModel(
                name='Opportunity',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=200)),
                    ('description', models.TextField(blank=True)),
                    ('stage', models.CharField(choices=[('discovery', 'Discovery'), ('qualified', 'Qualified'), ('proposal', 'Proposal'), ('negotiation', 'Negotiation'), ('closed_won', 'Closed Won'), ('closed_lost', 'Closed Lost')], default='discovery', max_length=20)),
                    ('estimated_value', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                    ('probability_pct', models.PositiveSmallIntegerField(default=20, help_text='Subjective close probability 0-100. Default 20%.')),
                    ('expected_close_date', models.DateField(blank=True, null=True)),
                    ('actual_close_date', models.DateField(blank=True, null=True)),
                    ('lost_reason', models.CharField(blank=True, max_length=200)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('assigned_to', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='crm_opportunities_owned', to=settings.AUTH_USER_MODEL)),
                    ('campaign', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='opportunities', to='crm.campaign')),
                    ('client_org', models.ForeignKey(help_text='Prospect or customer the deal is with.', on_delete=django.db.models.deletion.CASCADE, related_name='crm_opportunities_client', to='core.organization')),
                    ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(help_text='MSP tenant that owns the opportunity.', on_delete=django.db.models.deletion.CASCADE, related_name='crm_opportunities_msp', to='core.organization')),
                    ('quote', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='opportunities', to='psa.quote')),
                    ('source_lead', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='opportunities', to='crm.lead')),
                ],
                options={
                    'verbose_name_plural': 'Opportunities',
                    'db_table': 'crm_opportunities',
                    'ordering': ['-created_at'],
                    'indexes': [models.Index(fields=['organization', 'stage', '-created_at'], name='crm_opportu_organiz_d0e407_idx'), models.Index(fields=['client_org', 'stage'], name='crm_opportu_client__cd690b_idx'), models.Index(fields=['assigned_to', 'stage'], name='crm_opportu_assigne_8722e4_idx')],
                },
            ),
            migrations.CreateModel(
                name='CommissionRule',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('name', models.CharField(max_length=120)),
                    ('is_active', models.BooleanField(default=True)),
                    ('priority', models.PositiveIntegerField(default=100, help_text='Lower number = higher priority (matches first).')),
                    ('min_value', models.DecimalField(decimal_places=2, default=0, help_text='Only opportunities with estimated_value >= this. 0 = no floor.', max_digits=12)),
                    ('rate_pct', models.DecimalField(decimal_places=2, default=0, help_text='Commission as a % of opportunity estimated_value.', max_digits=5)),
                    ('flat_amount', models.DecimalField(decimal_places=2, default=0, help_text='Fixed bonus on top of % (or instead, when rate_pct=0).', max_digits=12)),
                    ('notes', models.TextField(blank=True)),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('applies_to_user', models.ForeignKey(blank=True, help_text='Restrict to a specific tech/sales user. Blank = applies to anyone.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='crm_commission_rules', to='core.organization')),
                ],
                options={
                    'db_table': 'crm_commission_rules',
                    'ordering': ['priority', 'name'],
                    'indexes': [models.Index(fields=['organization', 'is_active', 'priority'], name='crm_commiss_organiz_18b874_idx')],
                },
            ),
            migrations.CreateModel(
                name='Commission',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('amount', models.DecimalField(decimal_places=2, max_digits=12)),
                    ('status', models.CharField(choices=[('pending', 'Pending Review'), ('approved', 'Approved'), ('paid', 'Paid'), ('cancelled', 'Cancelled')], default='pending', max_length=20)),
                    ('earned_at', models.DateTimeField(auto_now_add=True)),
                    ('approved_at', models.DateTimeField(blank=True, null=True)),
                    ('paid_at', models.DateTimeField(blank=True, null=True)),
                    ('paid_reference', models.CharField(blank=True, help_text='Payroll reference / batch ID.', max_length=80)),
                    ('notes', models.TextField(blank=True)),
                    ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ('opportunity', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='commissions', to='crm.opportunity')),
                    ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='crm_commissions', to=settings.AUTH_USER_MODEL)),
                    ('rule', models.ForeignKey(blank=True, help_text='Which rule produced this commission (audit).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='commissions', to='crm.commissionrule')),
                ],
                options={
                    'db_table': 'crm_commissions',
                    'ordering': ['-earned_at'],
                    'indexes': [models.Index(fields=['user', 'status'], name='crm_commiss_user_id_d5eaef_idx'), models.Index(fields=['opportunity'], name='crm_commiss_opportu_961196_idx')],
                    'unique_together': {('opportunity', 'user')},
                },
            ),
            migrations.CreateModel(
                name='SalesActivity',
                fields=[
                    ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                    ('activity_type', models.CharField(choices=[('call', 'Phone Call'), ('email', 'Email'), ('meeting', 'Meeting'), ('demo', 'Demo'), ('note', 'Note'), ('proposal_sent', 'Proposal Sent'), ('contract_signed', 'Contract Signed'), ('inbound', 'Inbound (auto-captured)'), ('other', 'Other')], default='note', max_length=20)),
                    ('subject', models.CharField(max_length=200)),
                    ('body', models.TextField(blank=True)),
                    ('occurred_at', models.DateTimeField(default=django.utils.timezone.now, help_text='When the activity actually happened (manual entry can backdate).')),
                    ('duration_minutes', models.PositiveIntegerField(blank=True, help_text='Optional — for calls / meetings.', null=True)),
                    ('outcome', models.CharField(blank=True, help_text='Free-form: "Booked discovery call next week"', max_length=200)),
                    ('source', models.CharField(blank=True, choices=[('manual', 'Manual'), ('web_form', 'Web Form'), ('imap', 'Email (IMAP)'), ('api', 'REST API')], default='manual', max_length=40)),
                    ('raw_payload', models.JSONField(blank=True, default=dict, help_text='For inbound activities — store the raw email/form data for audit.')),
                    ('created_at', models.DateTimeField(auto_now_add=True)),
                    ('updated_at', models.DateTimeField(auto_now=True)),
                    ('client_org', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='crm_sales_activities_client', to='core.organization')),
                    ('lead', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='activities', to='crm.lead')),
                    ('opportunity', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='activities', to='crm.opportunity')),
                    ('organization', models.ForeignKey(help_text='MSP tenant that owns the activity log.', on_delete=django.db.models.deletion.CASCADE, related_name='crm_sales_activities_msp', to='core.organization')),
                    ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ],
                options={
                    'verbose_name_plural': 'Sales activities',
                    'db_table': 'crm_sales_activities',
                    'ordering': ['-occurred_at'],
                    'indexes': [models.Index(fields=['organization', '-occurred_at'], name='crm_sales_a_organiz_a5fc1d_idx'), models.Index(fields=['lead', '-occurred_at'], name='crm_sales_a_lead_id_d5315d_idx'), models.Index(fields=['opportunity', '-occurred_at'], name='crm_sales_a_opportu_37076e_idx'), models.Index(fields=['client_org', '-occurred_at'], name='crm_sales_a_client__328c4e_idx')],
                },
            ),
        ]),
        core.migration_ops.FlushDeferredSQL(
        ),
        migrations.AlterUniqueTogether(
            name='commission',
            unique_together={('opportunity', 'user')},
        ),
    ]

"""Search within one customer (116.27): the hidden ``search`` section and the
searchable records of every Customer 360 section (customer360.profile_search).

A new section adds its records with one ``register_source`` entry. Only plain
text fields are listed; vault references (credentials, porting PINs, alarm
passcodes and codes) and account identifiers are never searched.
"""
from . import profile_search as ps
from .sections import register_section


def _name(obj):
    return getattr(obj, 'name', '') or ''


def _tab(key, anchor=''):
    return lambda obj, org: ps.tab_url(org, key, anchor)


def _phone_url(obj, org):
    system_id = getattr(obj, 'phone_system_id', None)
    if system_id:
        return ps.url_for('customer360:phone_system_detail', org.pk, system_id)
    return ps.url_for('customer360:phone_overview', org.pk)


def _register():
    from . import models as M

    src = ps.register_source
    # Profile
    src('profile', 'profile', 'Business profile', M.CustomerProfile,
        ('dba', 'industry', 'special_instructions'),
        title=lambda o: o.dba or 'Business profile', url=_tab('profile'))
    src('terms', 'profile', 'Terminology', M.CustomerTerm, ('term', 'meaning'),
        title=lambda o: o.term, url=_tab('profile'), order_by=('term',))
    # Contact roles
    src('roles', 'roles', 'Contact role', M.ContactRole,
        ('contact__first_name', 'contact__last_name', 'contact__title', 'contact__email'),
        title=lambda o: f'{o.contact.first_name} {o.contact.last_name} — {o.get_role_display()}'.strip(),
        url=_tab('roles'), order_by=('contact__last_name', 'contact__first_name', 'role'))
    # Support policy
    src('policy', 'policy', 'Support policy', M.SupportPolicy,
        ('support_hours', 'sla_notes', 'emergency_procedure', 'change_approval', 'maintenance_windows',
         'onsite_access', 'remote_access', 'procedure_notes', 'software_install_approval', 'purchasing_approval',
         'escalation', 'notification_requirements', 'technician_instructions'),
        title=lambda o: 'Support policy', url=lambda o, org: ps.url_for('customer360:policy_detail', org.pk))
    # Locations
    src('facilities', 'locations', 'Facility details', M.LocationFacility,
        ('location__name', 'shipping_address', 'building_access', 'parking', 'office_hours', 'server_room',
         'network_closets', 'demarc', 'wireless_notes', 'emergency_procedures', 'notes'),
        title=lambda o: o.location.name,
        url=lambda o, org: ps.url_for('customer360:site_sheet', org.pk, o.location_id),
        order_by=('location__name',))
    # Domains & DNS (with host names and hosting services)
    src('domains', 'domains', 'Domain', M.CustomerDomain,
        ('name', 'registrar', 'dns_host', 'website_host', 'website_developer', 'website_maintainer', 'cms',
         'cdn_proxy', 'tls_provider', 'email_host', 'email_filtering', 'marketing_platforms',
         'delivery_platforms', 'responsible_parties', 'notes'),
        title=_name, url=lambda o, org: ps.url_for('customer360:domain_detail', o.pk),
        filters={'is_archived': False}, order_by=('name',))
    src('hostnames', 'domains', 'Host name', M.CustomerHostname,
        ('fqdn', 'points_to', 'tls_provider', 'responsible', 'notes'),
        title=lambda o: o.fqdn, url=lambda o, org: ps.url_for('customer360:hostname_detail', o.pk),
        filters={'is_archived': False}, order_by=('fqdn',))
    src('hosting', 'domains', 'Hosting service', M.HostingService,
        ('name', 'plan', 'server', 'region', 'backup_details', 'provider_support', 'notes'),
        title=_name, url=lambda o, org: ps.url_for('customer360:hosting_detail', o.pk),
        filters={'is_archived': False}, order_by=('name',))
    # Cloud & Applications
    src('cloud', 'cloud', 'Cloud service', M.CloudService,
        ('name', 'tenant_identifier', 'backup_provider', 'data_residency', 'notes'),
        title=_name, url=lambda o, org: ps.url_for('customer360:cloud_detail', org.pk, o.pk),
        filters={'archived': False}, order_by=('name',))
    src('applications', 'cloud', 'Business application', M.BusinessApplication,
        ('service__name', 'version', 'department', 'update_requirements', 'compatibility_restrictions',
         'backup_requirements', 'known_issues', 'notes'),
        title=lambda o: o.service.name, url=lambda o, org: ps.url_for('customer360:app_detail', org.pk, o.pk),
        org_field='service__organization', filters={'archived': False}, order_by=('service__name',))
    # Phone systems
    src('phonesystems', 'phone', 'Phone system', M.PhoneSystem,
        ('name', 'product', 'version', 'business_hours_routing', 'after_hours_routing', 'holiday_routing',
         'auto_attendant', 'ring_groups', 'voicemail', 'notes'),
        title=_name, url=lambda o, org: ps.url_for('customer360:phone_system_detail', org.pk, o.pk),
        filters={'archived': False}, order_by=('name',))
    src('phonenumbers', 'phone', 'Phone number', M.PhoneNumber, ('number', 'digits', 'assigned_to', 'notes'),
        title=lambda o: o.number, url=_phone_url, filters={'archived': False}, order_by=('digits',))
    src('phonetrunks', 'phone', 'Trunk / circuit', M.PhoneTrunk, ('name', 'circuit_id', 'notes'),
        title=_name, url=_phone_url, filters={'archived': False}, order_by=('name',))
    # Vendors
    src('vendors', 'vendors', 'Vendor account', M.CustomerVendorAccount,
        ('vendor__name', 'services_provided', 'vendor_primary_contact', 'vendor_technical_contact',
         'support_phone', 'support_email', 'sla', 'escalation_procedure', 'billing_party', 'renewal_terms',
         'notes'),
        title=lambda o: o.vendor.name,
        url=lambda o, org: ps.url_for('customer360:vendor_account_detail', org.pk, o.pk),
        filters={'archived': False}, order_by=('vendor__name',))
    # Lifecycle & Roadmap
    src('roadmap', 'lifecycle', 'Roadmap item', M.TechnologyRoadmapItem, ('title', 'description'),
        title=lambda o: o.title, url=lambda o, org: ps.url_for('customer360:roadmap_detail', org.pk, o.pk),
        filters={'archived': False}, order_by=('title',))
    # Technology Standards
    src('overrides', 'standards', 'Standards override', M.StandardOverride,
        ('product_label', 'category__name', 'justification', 'customer_approval_reference', 'approved_by_name'),
        title=lambda o: o.product_label or o.category.name, url=_tab('standards'), order_by=('product_label',))
    # Security
    src('controls', 'security', 'Security control', M.SecurityControl,
        ('required_level', 'policy_text', 'configured_detail', 'verification_evidence', 'notes'),
        title=lambda o: f'{o.get_area_display()} — {o.get_requirement_display()}',
        url=_tab('security'), order_by=('area', 'requirement'))
    # Backup & DR
    src('backupplans', 'backup', 'Backup plan', M.BackupPlan,
        ('name', 'provider_name', 'schedule', 'retention', 'offsite_location', 'replication_target', 'notes'),
        title=_name, url=_tab('backup'), order_by=('name',))
    src('drplans', 'backup', 'DR plan', M.DisasterRecoveryPlan,
        ('name', 'dr_location', 'activation_criteria', 'notes'),
        title=_name, url=_tab('backup'), order_by=('name',))
    # Physical security (passcodes and alarm codes are vault entries: never searched)
    src('accesscontrol', 'physicalsecurity', 'Access control system', M.AccessControlSystem,
        ('name', 'platform', 'provisioning_procedure', 'deprovisioning_procedure', 'integrations', 'notes'),
        title=_name, url=_tab('physicalsecurity'), order_by=('name',))
    src('doors', 'physicalsecurity', 'Door', M.AccessDoor, ('name', 'schedule', 'notes'),
        title=_name, url=_tab('physicalsecurity'), order_by=('name',))
    src('video', 'physicalsecurity', 'Video surveillance system', M.VideoSurveillanceSystem,
        ('name', 'platform', 'storage', 'remote_viewing', 'export_procedure', 'notes'),
        title=_name, url=_tab('physicalsecurity'), order_by=('name',))
    src('cameras', 'physicalsecurity', 'Camera', M.Camera, ('name', 'placement', 'coverage_notes'),
        title=_name, url=_tab('physicalsecurity'), order_by=('name',))
    src('alarms', 'physicalsecurity', 'Intrusion alarm system', M.IntrusionAlarmSystem,
        ('name', 'panel', 'panel_location', 'zones', 'schedule', 'call_order', 'alarm_procedure', 'notes'),
        title=_name, url=_tab('physicalsecurity'), order_by=('name',))

    register_section('search', 'Search', 'fa-magnifying-glass', 'customer360/sections/search.html', order=999,
                     visible=ps.section_visible, context=ps.section_context, group='profile', show_tab=False)


_register()

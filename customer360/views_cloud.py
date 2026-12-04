"""116.15 / 116.16 pages: a customer's cloud services and line-of-business
applications.

Every view answers 404 to customer users and for customers outside the
user's reach (customer360.access.get_org_or_404), and for a record of
another customer reached through this customer's URL. Changes need
``assets_edit`` at the customer (403 otherwise) and write an AuditLog entry.
Nothing is ever hard-deleted here: archive / restore.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import access, cloud
from .forms_cloud import BusinessApplicationForm, CloudServiceForm
from .models import BusinessApplication, CloudService
from .verification import verification_for

CLOUD_AUDITED = ('platform', 'name', 'is_active', 'tenant_identifier', 'admin_portal_url', 'vendor_account_id',
                 'reseller_id', 'm365_connection_id', 'auth_method', 'backup_coverage', 'backup_provider',
                 'data_residency', 'renewal_date', 'billing_cycle', 'auto_renew', 'renewal_notice_days',
                 'credential_id')
CLOUD_M2M = ('admin_contacts', 'admin_users', 'depends_on', 'license_subscriptions', 'documents')
APP_AUDITED = ('version', 'vendor_account_id', 'department', 'business_owner_id', 'hosting', 'cloud_service_id',
               'license_subscription_id', 'recovery_procedure_id', 'update_requirements',
               'compatibility_restrictions', 'backup_requirements', 'known_issues')
APP_M2M = ('server_assets', 'database_assets', 'depends_on', 'locations', 'support_contacts', 'documents',
           'kb_articles', 'credentials')


def _snapshot(obj, fields, m2m):
    out = {f: (None if getattr(obj, f) is None else str(getattr(obj, f))) for f in fields}
    for name in m2m:
        out[name] = sorted(getattr(obj, name).values_list('pk', flat=True))
    if isinstance(obj, BusinessApplication):
        s = obj.service
        out.update({'name': s.name, 'purpose': s.description, 'criticality': s.criticality,
                    'technical_owner_id': s.owner_id})
    return out


def _diff(before, after):
    changed = sorted(k for k in after if after[k] != before.get(k))
    return {'changed': changed, 'before': {k: before.get(k) for k in changed},
            'after': {k: after[k] for k in changed}}


def _next(request):
    return request.get_full_path()


# -- cloud services ------------------------------------------------------------------------

def _cloud_or_404(org, pk):
    return get_object_or_404(CloudService.objects.select_related('organization'), pk=pk, organization=org)


@login_required
def cloud_list(request, org_id):
    org = access.get_org_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    rows = CloudService.objects.filter(organization=org, archived=show_archived).order_by('name')
    return render(request, 'customer360/cloud/cloud_list.html', {
        'organization': org, 'services': rows, 'show_archived': show_archived,
        'can_edit': cloud.can_edit(request, org), 'today': timezone.localdate(),
    })


@login_required
def cloud_detail(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    svc = _cloud_or_404(org, pk)
    figures = cloud.service_license_figures(svc)
    return render(request, 'customer360/cloud/cloud_detail.html', {
        'organization': org, 'svc': svc,
        'credential': cloud.credential_reference(request.user, svc),
        'admin_contacts': svc.admin_contacts.filter(organization=org),
        'admin_users': svc.admin_users.all(),
        'depends_on': svc.depends_on.filter(organization=org),
        'dependents': svc.dependents.filter(organization=org, archived=False),
        'applications': svc.applications.filter(archived=False).select_related('service'),
        'documents': svc.documents.filter(organization=org),
        'figures': figures, 'hints': cloud.license_hints(figures),
        'licensing_link': cloud.licensing_link_allowed(request, org),
        'm365': svc.m365_connection if svc.m365_connection_id and
        svc.m365_connection.organization_id == org.pk else None,
        'can_edit': cloud.can_edit(request, org),
        'verification': verification_for(svc), 'next': _next(request),
    })


@login_required
def cloud_create(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    if request.method == 'POST':
        form = CloudServiceForm(request.POST, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                svc = form.save(commit=False)
                svc.organization = org
                svc.created_by = svc.updated_by = request.user
                svc.save()
                form.save_m2m()
                cloud.sync_renewal(svc)
                cloud.audit(request, 'create', org, 'cloud_service', svc, f'Cloud service added: {svc}',
                            extra={'after': _snapshot(svc, CLOUD_AUDITED, CLOUD_M2M)})
            messages.success(request, f'Cloud service "{svc}" added.')
            return redirect('customer360:cloud_detail', org_id=org.pk, pk=svc.pk)
    else:
        initial = {}
        if request.GET.get('platform') in dict(CloudService.PLATFORM_CHOICES):
            initial['platform'] = request.GET['platform']
        form = CloudServiceForm(organization=org, user=request.user, initial=initial)
    return render(request, 'customer360/cloud/cloud_form.html', {'organization': org, 'form': form, 'action': 'Add'})


@login_required
def cloud_edit(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    svc = _cloud_or_404(org, pk)
    access.require_edit(request, org)
    if svc.archived:
        messages.info(request, 'Restore the cloud service before editing it.')
        return redirect('customer360:cloud_detail', org_id=org.pk, pk=svc.pk)
    before = _snapshot(svc, CLOUD_AUDITED, CLOUD_M2M)
    if request.method == 'POST':
        form = CloudServiceForm(request.POST, instance=svc, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                svc = form.save(commit=False)
                svc.updated_by = request.user
                svc.save()
                form.save_m2m()
                cloud.sync_renewal(svc)
                cloud.audit(request, 'update', org, 'cloud_service', svc, f'Cloud service updated: {svc}',
                            extra=_diff(before, _snapshot(svc, CLOUD_AUDITED, CLOUD_M2M)))
            messages.success(request, f'Cloud service "{svc}" updated.')
            return redirect('customer360:cloud_detail', org_id=org.pk, pk=svc.pk)
    else:
        form = CloudServiceForm(instance=svc, organization=org, user=request.user)
    return render(request, 'customer360/cloud/cloud_form.html',
                  {'organization': org, 'form': form, 'svc': svc, 'action': 'Edit'})


def _set_archived(obj, user, restore):
    obj.archived = not restore
    obj.archived_at = None if restore else timezone.now()
    obj.archived_by = None if restore else user
    obj.updated_by = user
    obj.save(update_fields=['archived', 'archived_at', 'archived_by', 'updated_by', 'updated_at'])


@login_required
@require_POST
def cloud_archive(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    svc = _cloud_or_404(org, pk)
    access.require_edit(request, org)
    restore = request.POST.get('restore') == '1'
    with transaction.atomic():
        _set_archived(svc, request.user, restore)
        cloud.sync_renewal(svc)
        cloud.audit(request, 'update' if restore else 'delete', org, 'cloud_service', svc,
                    f'Cloud service {"restored" if restore else "archived"}: {svc}',
                    extra={'archived': svc.archived})
    messages.success(request, f'Cloud service "{svc}" {"restored" if restore else "archived"}.')
    if restore:
        return redirect('customer360:cloud_detail', org_id=org.pk, pk=svc.pk)
    return redirect('customer360:cloud_list', org_id=org.pk)


# -- line-of-business applications ------------------------------------------------------------------

def _app_or_404(org, pk):
    return get_object_or_404(BusinessApplication.objects.select_related('service', 'service__owner'),
                             pk=pk, service__organization=org)


@login_required
def app_list(request, org_id):
    org = access.get_org_or_404(request, org_id)
    show_archived = request.GET.get('archived') == '1'
    rows = (BusinessApplication.objects.filter(service__organization=org, archived=show_archived)
            .select_related('service', 'cloud_service', 'business_owner').order_by('service__name'))
    return render(request, 'customer360/cloud/app_list.html', {
        'organization': org, 'applications': rows, 'show_archived': show_archived,
        'can_edit': cloud.can_edit(request, org),
    })


@login_required
def app_detail(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    app = _app_or_404(org, pk)
    from docs.models import Document
    figures = [cloud.subscription_figures(app.license_subscription)] if (
        app.license_subscription_id and app.license_subscription.organization_id == org.pk) else []
    return render(request, 'customer360/cloud/app_detail.html', {
        'organization': org, 'app': app, 'service': app.service,
        'credentials': cloud.credential_references(request.user, app),
        'support_contacts': app.support_contacts.filter(organization=org),
        'documents': app.documents.filter(organization=org),
        'kb_articles': app.kb_articles.filter(is_global=True),
        'recovery_doc': Document.objects.filter(pk=app.recovery_procedure_id).first()
        if app.recovery_procedure_id else None,
        'locations': app.locations.all(),
        'figures': figures, 'hints': cloud.license_hints(figures),
        'licensing_link': cloud.licensing_link_allowed(request, org),
        'can_edit': cloud.can_edit(request, org),
        'verification': verification_for(app), 'next': _next(request),
    })


@login_required
def app_impact(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    app = _app_or_404(org, pk)
    return render(request, 'customer360/cloud/app_impact.html', {
        'organization': org, 'app': app, 'impact': cloud.impact(app, request.user),
    })


@login_required
def app_create(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org)
    if request.method == 'POST':
        form = BusinessApplicationForm(request.POST, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                app = form.save_application(request.user)
                cloud.audit(request, 'create', org, 'business_application', app,
                            f'Business application added: {app}',
                            extra={'after': _snapshot(app, APP_AUDITED, APP_M2M)})
            messages.success(request, f'Application "{app}" added.')
            return redirect('customer360:app_detail', org_id=org.pk, pk=app.pk)
    else:
        form = BusinessApplicationForm(organization=org, user=request.user)
    return render(request, 'customer360/cloud/app_form.html', {'organization': org, 'form': form, 'action': 'Add'})


@login_required
def app_edit(request, org_id, pk):
    org = access.get_org_or_404(request, org_id)
    app = _app_or_404(org, pk)
    access.require_edit(request, org)
    if app.archived:
        messages.info(request, 'Restore the application before editing it.')
        return redirect('customer360:app_detail', org_id=org.pk, pk=app.pk)
    before = _snapshot(app, APP_AUDITED, APP_M2M)
    if request.method == 'POST':
        form = BusinessApplicationForm(request.POST, instance=app, organization=org, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                app = form.save_application(request.user)
                cloud.audit(request, 'update', org, 'business_application', app,
                            f'Business application updated: {app}',
                            extra=_diff(before, _snapshot(app, APP_AUDITED, APP_M2M)))
            messages.success(request, f'Application "{app}" updated.')
            return redirect('customer360:app_detail', org_id=org.pk, pk=app.pk)
    else:
        form = BusinessApplicationForm(instance=app, organization=org, user=request.user)
    return render(request, 'customer360/cloud/app_form.html',
                  {'organization': org, 'form': form, 'app': app, 'action': 'Edit'})


@login_required
@require_POST
def app_archive(request, org_id, pk):
    """Archive or restore the profile. The assets.Service stays as it is."""
    org = access.get_org_or_404(request, org_id)
    app = _app_or_404(org, pk)
    access.require_edit(request, org)
    restore = request.POST.get('restore') == '1'
    with transaction.atomic():
        _set_archived(app, request.user, restore)
        cloud.audit(request, 'update' if restore else 'delete', org, 'business_application', app,
                    f'Business application {"restored" if restore else "archived"}: {app}',
                    extra={'archived': app.archived})
    messages.success(request, f'Application "{app}" {"restored" if restore else "archived"}.')
    if restore:
        return redirect('customer360:app_detail', org_id=org.pk, pk=app.pk)
    return redirect('customer360:app_list', org_id=org.pk)

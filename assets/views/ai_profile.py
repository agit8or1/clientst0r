"""Asset profile generation and AI documentation for an asset.

assets.views.ai_profile: moved verbatim from assets/views.py (roadmap 153.71).
"""
import html as html_lib

from core.error_responses import public_error
from django.shortcuts import redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils.html import format_html
from django.views.decorators.http import require_POST
from core.middleware import get_request_organization
from core.decorators import require_write
from core.tenancy import get_org_object_or_404
from ..models import Asset
from monitoring.access import org_flag_required, owner


@login_required
@require_POST
@require_write
@org_flag_required(('assets_view', 'docs_create', 'docs_edit'), owner(Asset))
def asset_generate_profile(request, pk):
    """
    Generate (or regenerate) a profile document for an asset and link it.
    Builds a rich HTML document from the asset's fields + any linked RMM device data.
    Redirects to the newly created/updated document.
    """
    from django.utils.text import slugify
    from django.utils import timezone
    from docs.models import Document

    org = get_request_organization(request)
    if org:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    else:
        asset = get_object_or_404(Asset, pk=pk)

    # Gather RMM device data if linked
    rmm = None
    rmm_software = []
    try:
        from integrations.rmm_association import exposed_devices
        from integrations.rmm_visibility import can_see_rmm_data, scope_devices
        # RMM data goes into the document only for a technician who may see
        # it (integrations.rmm_visibility): the profile is a Document that
        # customer users with docs access can read.
        if not can_see_rmm_data(request.user, asset.organization):
            raise LookupError
        rmm = scope_devices(exposed_devices(asset), request.user).prefetch_related('software').first()
        if rmm:
            rmm_software = list(rmm.software.order_by('name')[:150])
    except Exception:
        pass

    # Build HTML content
    now = timezone.now().strftime('%Y-%m-%d %H:%M')
    asset_type_label = asset.get_asset_type_display()

    def row(label, value):
        if not value:
            return ''
        return format_html('<tr><th class="u-w-35pct">{}</th><td>{}</td></tr>', label, value)

    # Identity section
    identity_rows = (
        row('Asset Type', asset_type_label) +
        row('Serial Number', asset.serial_number) +
        row('Asset Tag', asset.asset_tag) +
        row('Manufacturer', asset.manufacturer) +
        row('Model', asset.model)
    )

    # Network section — prefer asset fields, fall back to RMM device values
    net_hostname = asset.hostname or (rmm.hostname if rmm else '')
    net_ip = str(asset.ip_address) if asset.ip_address else (str(rmm.ip_address) if rmm and rmm.ip_address else '')
    net_mac = asset.mac_address or (rmm.mac_address if rmm else '')
    network_rows = (
        row('Hostname', net_hostname) +
        row('IP Address', net_ip) +
        row('MAC Address', net_mac)
    )

    # OS / Hardware section
    hw_rows = (
        row('Operating System', asset.os_name) +
        row('OS Version', asset.os_version) +
        row('CPU', asset.cpu) +
        row('RAM', f'{asset.ram_gb} GB' if asset.ram_gb else '') +
        row('Storage', asset.storage)
    )

    # RMM section
    rmm_section = ''
    if rmm:
        rmm_rows = (
            row('RMM Provider', rmm.connection.get_provider_type_display() if rmm.connection else '') +
            row('External ID', rmm.external_id) +
            row('Device Type', rmm.device_type) +
            row('Online', format_html('<span class="badge bg-{}">{}</span>', *(('success', 'Yes') if rmm.is_online else ('secondary', 'No')))) +
            row('Last Seen', rmm.last_seen.strftime('%Y-%m-%d %H:%M') if rmm.last_seen else '') +
            row('Site/Client', rmm.site_name) +
            row('OS (RMM)', f'{rmm.os_type} {rmm.os_version}'.strip())
        )
        if rmm_rows:
            rmm_section = f'''
<div class="card mb-3">
  <div class="card-header bg-info text-white"><i class="fas fa-plug me-2"></i>RMM Agent</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">{rmm_rows}</table>
  </div>
</div>'''

    # Alerts section
    alerts_section = ''
    if rmm:
        active_alerts = list(rmm.alerts.filter(status='active').order_by('-triggered_at')[:10])
        if active_alerts:
            alert_rows = ''.join(
                f'<tr>'
                f'<td><span class="badge bg-{"danger" if a.severity == "critical" else "warning" if a.severity == "warning" else "info"}">{html_lib.escape(str(a.severity))}</span></td>'
                f'<td>{html_lib.escape(str(a.alert_type))}</td>'
                f'<td>{html_lib.escape(a.message[:120])}</td>'
                f'<td>{a.triggered_at.strftime("%Y-%m-%d %H:%M") if a.triggered_at else ""}</td>'
                f'</tr>'
                for a in active_alerts
            )
            alerts_section = f'''
<div class="card mb-3">
  <div class="card-header bg-warning"><i class="fas fa-exclamation-triangle me-2"></i>Active Alerts</div>
  <div class="card-body p-0">
    <table class="table table-sm mb-0">
      <thead><tr><th>Severity</th><th>Type</th><th>Message</th><th>Triggered</th></tr></thead>
      <tbody>{alert_rows}</tbody>
    </table>
  </div>
</div>'''

    software_section = ''
    if rmm_software:
        total_sw = rmm.software.count()
        sw_rows = ''.join(
            f'<tr><td>{html_lib.escape(sw.name)}</td><td class="text-muted">{html_lib.escape(sw.version or "")}</td></tr>'
            for sw in rmm_software
        )
        more_note = f'<p class="text-muted small px-3 mb-2">Showing {len(rmm_software)} of {total_sw} installed applications.</p>' if total_sw > len(rmm_software) else ''
        software_section = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-cubes me-2"></i>Installed Software ({total_sw})</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">
      <thead><tr><th>Application</th><th>Version</th></tr></thead>
      <tbody>{sw_rows}</tbody>
    </table>
    {more_note}
  </div>
</div>'''

    notes_section = ''
    if asset.notes:
        notes_section = f'''
<div class="card mb-3">
  <div class="card-header"><i class="fas fa-sticky-note me-2"></i>Notes</div>
  <div class="card-body"><p class="mb-0 u-ws-pre-wrap">{html_lib.escape(asset.notes)}</p></div>
</div>'''

    online_badge = ''
    if rmm:
        online_badge = (' <span class="badge bg-success ms-2">Online</span>' if rmm.is_online
                        else ' <span class="badge bg-secondary ms-2">Offline</span>')

    content = f'''<div class="container-fluid p-0">

<div class="alert alert-secondary d-flex justify-content-between align-items-center mb-3">
  <span><i class="fas fa-info-circle me-2"></i>Auto-generated profile — last updated {now}</span>
  <span class="badge bg-primary">{html_lib.escape(str(asset_type_label))}</span>
</div>

<h4 class="mb-3"><i class="fas fa-server me-2"></i>{html_lib.escape(asset.name)}{online_badge}</h4>

<div class="row">
  <div class="col-md-6">
    <div class="card mb-3">
      <div class="card-header"><i class="fas fa-id-card me-2"></i>Identity</div>
      <div class="card-body p-0">
        <table class="table table-sm table-striped mb-0">{identity_rows or "<tr><td class='text-muted'>No identity data recorded.</td></tr>"}</table>
      </div>
    </div>
  </div>
  <div class="col-md-6">
    <div class="card mb-3">
      <div class="card-header"><i class="fas fa-network-wired me-2"></i>Network</div>
      <div class="card-body p-0">
        <table class="table table-sm table-striped mb-0">{network_rows or "<tr><td class='text-muted'>No network data recorded.</td></tr>"}</table>
      </div>
    </div>
  </div>
</div>

<div class="card mb-3">
  <div class="card-header"><i class="fas fa-microchip me-2"></i>Hardware &amp; OS</div>
  <div class="card-body p-0">
    <table class="table table-sm table-striped mb-0">{hw_rows or "<tr><td class='text-muted'>No hardware data recorded.</td></tr>"}</table>
  </div>
</div>

{rmm_section}
{alerts_section}
{software_section}
{notes_section}

</div>'''

    # Create or update document
    doc = asset.profile_document
    if doc:
        doc.title = f'{asset.name} — Device Profile'
        doc.body = content
        doc.content_type = 'html'
        doc.save()
        messages.success(request, f'Profile document updated for {asset.name}.')
    else:
        base_slug = slugify(f'{asset.name}-profile')
        slug = base_slug
        counter = 1
        while Document.objects.filter(organization=asset.organization, slug=slug).exists():
            slug = f'{base_slug}-{counter}'
            counter += 1
        doc = Document.objects.create(
            organization=asset.organization,
            title=f'{asset.name} — Device Profile',
            body=content,
            content_type='html',
            slug=slug,
        )
        asset.profile_document = doc
        asset.save(update_fields=['profile_document'])
        messages.success(request, f'Profile document created for {asset.name}.')

    return redirect('docs:document_detail', slug=doc.slug)


@login_required
@require_write
@org_flag_required(('assets_view', 'docs_create', 'docs_edit'), owner(Asset))
def asset_ai_doc(request, pk):
    """
    Generate AI-powered documentation for an asset using a selected template.
    AJAX POST — returns JSON {success, url, title} or {success:false, error}.

    v3.17.468: top-level try/except so an unexpected exception never
    returns an HTML 500 page (issue #130 — Ollama caller was getting
    "Unexpected token '<', '<html>'... is not valid JSON" because the
    Django debug HTML was reaching the frontend's JSON.parse).
    """
    from django.http import JsonResponse
    import logging as _logging
    _ai_log = _logging.getLogger('assets')

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    # The master switch, which this endpoint did not consult before v3.17.569
    # — it asked only whether a provider was configured.
    from core.ai_gate import AI_DISABLED_MESSAGE, ai_features_enabled
    if not ai_features_enabled():
        return JsonResponse({'success': False, 'error': AI_DISABLED_MESSAGE}, status=400)

    try:
        return _asset_ai_doc_inner(request, pk)
    except Exception as exc:  # noqa: BLE001 — last-resort JSON catcher
        return JsonResponse(
            {'success': False, 'error': public_error(exc, 'AI generation failed', log=_ai_log)},
            status=500,
        )


def _asset_ai_doc_inner(request, pk):
    """Body of `asset_ai_doc` — split out so the outer wrapper can
    always return JSON even when this raises."""
    from django.http import JsonResponse
    from django.utils.text import slugify
    from docs.models import Document
    from docs.services.ai_documentation_generator import AIDocumentationGenerator
    from docs.services.llm_providers import is_llm_configured
    import json

    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return JsonResponse({
            'success': False,
            'error': f'LLM provider not configured. Go to Settings → AI to configure {provider_name}.',
        }, status=400)

    from django.shortcuts import get_object_or_404
    org = get_request_organization(request)
    if org:
        asset = get_org_object_or_404(Asset, org, pk=pk)
    else:
        asset = get_object_or_404(Asset, pk=pk)

    try:
        body = json.loads(request.body)
    except (ValueError, TypeError):
        body = {}

    template_type = body.get('template_type', 'general')
    user_notes = body.get('user_notes', '').strip()

    # Build asset data dict for the AI
    asset_data = {
        'name': asset.name,
        'type': asset.get_asset_type_display(),
        'asset_tag': asset.asset_tag,
        'serial_number': asset.serial_number,
        'manufacturer': asset.manufacturer,
        'model': asset.model,
        'hostname': asset.hostname,
        'ip_address': str(asset.ip_address) if asset.ip_address else '',
        'mac_address': asset.mac_address,
        'os_name': asset.os_name,
        'os_version': asset.os_version,
        'cpu': asset.cpu,
        'ram_gb': f'{asset.ram_gb} GB' if asset.ram_gb else '',
        'storage': asset.storage,
        'notes': asset.notes,
        'location': str(asset.organization.name) if asset.organization else '',
    }

    # Append RMM data if available
    import logging as _logging
    _rmm_log = _logging.getLogger('assets')
    try:
        from integrations.rmm_association import exposed_devices
        rmm = exposed_devices(asset).first()
        if rmm:
            asset_data['rmm_provider'] = rmm.connection.get_provider_type_display() if rmm.connection else ''
            asset_data['rmm_status'] = 'Online' if rmm.is_online else 'Offline'
            asset_data['rmm_last_seen'] = rmm.last_seen.strftime('%Y-%m-%d %H:%M') if rmm.last_seen else ''
            asset_data['rmm_site'] = rmm.site_name
            asset_data['rmm_os'] = f'{rmm.os_type} {rmm.os_version}'.strip()
    except Exception as e:
        _rmm_log.warning(f'asset_ai_doc: RMM data fetch failed for asset {pk}: {e}')

    try:
        from integrations.rmm_association import exposed_devices
        rmm_obj = exposed_devices(asset).first()
        if rmm_obj:
            sw_qs = rmm_obj.software.order_by('name')
            total_sw = sw_qs.count()
            if total_sw > 0:
                sw_lines = [
                    sw.name + (f' {sw.version}' if sw.version else '')
                    for sw in sw_qs[:80]
                ]
                suffix = f' (+ {total_sw - len(sw_lines)} more)' if total_sw > len(sw_lines) else ''
                asset_data['installed_software'] = '; '.join(sw_lines) + suffix
    except Exception as e:
        _rmm_log.warning(f'asset_ai_doc: software fetch failed for asset {pk}: {e}')

    generator = AIDocumentationGenerator(organization=asset.organization, user=request.user)
    result = generator.generate_asset_documentation(asset_data, template_type, user_notes)

    if not result.get('success'):
        return JsonResponse({'success': False, 'error': result.get('error', 'Generation failed')}, status=500)

    doc_title = result['title']
    doc_content = result['content']

    # Update existing AI doc or create a new one
    doc = asset.ai_document
    if doc:
        doc.title = doc_title
        doc.body = doc_content
        doc.content_type = 'html'
        doc.save()
    else:
        base_slug = slugify(f'{asset.name}-ai-doc')
        slug = base_slug
        counter = 1
        while Document.objects.filter(organization=asset.organization, slug=slug).exists():
            slug = f'{base_slug}-{counter}'
            counter += 1
        doc = Document.objects.create(
            organization=asset.organization,
            title=doc_title,
            body=doc_content,
            content_type='html',
            slug=slug,
        )
        asset.ai_document = doc
        asset.save(update_fields=['ai_document'])

    from django.urls import reverse
    return JsonResponse({
        'success': True,
        'title': doc_title,
        'url': reverse('docs:document_detail', kwargs={'slug': doc.slug}),
    })

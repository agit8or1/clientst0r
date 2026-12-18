"""Microsoft 365 connection views and sync.

integrations.views.m365: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from core.middleware import get_request_organization
from ..models import M365Connection
from ..forms import M365ConnectionForm
from ..ownership import get_connection_or_404, integration_access
from core.credential_destination import audit_destination_change
from audit.guard import audited_change
from .common import _owner_choices_for, logger


# ============================================================================
# M365 Integration Views
# ============================================================================

@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_create(request):
    """Create new M365 connection."""
    org = get_request_organization(request)
    choices = _owner_choices_for(request, org)

    if request.method == 'POST':
        form = M365ConnectionForm(request.POST, organization=org, owner_choices=choices)
        if form.is_valid():
            connection = form.save()
            messages.success(request, f"M365 connection '{connection.name}' created.")
            return redirect('integrations:m365_detail', pk=connection.pk)
    else:
        form = M365ConnectionForm(organization=org, owner_choices=choices)

    return render(request, 'integrations/m365_form.html', {'form': form, 'action': 'Create'})


@login_required
@integration_access('read')
def m365_detail(request, pk):
    """View M365 connection details and cached data."""
    connection = get_connection_or_404(request, M365Connection, pk, 'read')
    data = connection.cached_data or {}
    raw_mailbox = data.get('mailbox_usage', [])
    first_mb = raw_mailbox[0] if raw_mailbox else {}
    mailbox_permission_error = bool(first_mb.get('permission_error') or first_mb.get('_permission_error'))
    mailbox_rows = [] if mailbox_permission_error else [
        r for r in raw_mailbox
        if not r.get('permission_error') and not r.get('_permission_error')
    ]
    onedrive_usage = data.get('onedrive_usage', [])
    return render(request, 'integrations/m365_detail.html', {
        'connection': connection,
        'users': data.get('users', []),
        'licenses': data.get('licenses', []),
        'teams': data.get('teams', []),
        'sharepoint_sites': data.get('sharepoint_sites', []),
        'roles': data.get('roles', []),
        'mailbox_rows': mailbox_rows,
        'mailbox_permission_error': mailbox_permission_error,
        'shared_mailboxes': data.get('shared_mailboxes', []),
        'onedrive_usage': onedrive_usage,
    })


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_edit(request, pk):
    """Edit M365 connection."""
    org = get_request_organization(request)
    connection = get_connection_or_404(request, M365Connection, pk, 'admin')

    if request.method == 'POST':
        form = M365ConnectionForm(request.POST, instance=connection, organization=org)
        if form.is_valid():
            form.save()
            audit_destination_change(request, connection, getattr(form, 'destination_changes', None),
                                     'integrations.M365Connection')
            messages.success(request, f"M365 connection '{connection.name}' updated.")
            return redirect('integrations:m365_detail', pk=connection.pk)
    else:
        form = M365ConnectionForm(instance=connection, organization=org)

    return render(request, 'integrations/m365_form.html', {'form': form, 'connection': connection, 'action': 'Edit'})


@login_required
@integration_access('admin')
@audited_change('integration_settings_change')
def m365_delete(request, pk):
    """Delete M365 connection."""
    connection = get_connection_or_404(request, M365Connection, pk, 'admin')

    if request.method == 'POST':
        name = connection.name
        connection.delete()
        messages.success(request, f"M365 connection '{name}' deleted.")
        return redirect('integrations:integration_list')

    return render(request, 'integrations/m365_confirm_delete.html', {'connection': connection})


@login_required
@integration_access('write')
@require_POST
def m365_test(request, pk):
    """Test M365 connection."""
    from integrations.providers.m365 import M365Provider
    connection = get_connection_or_404(request, M365Connection, pk, 'write')
    creds = connection.get_credentials()
    provider = M365Provider(connection.tenant_id, creds.get('client_id', ''), creds.get('client_secret', ''))
    result = provider.test_connection()
    if result['success']:
        messages.success(request, f"\u2713 {result['message']}")
    else:
        from ..health import redact_for
        messages.error(request, f"\u2717 {redact_for(connection, result['error'])}")
    return redirect('integrations:m365_detail', pk=pk)


@login_required
@integration_access('write')
@require_POST
def m365_sync(request, pk):
    """Sync M365 data and regenerate documentation."""
    from integrations.providers.m365 import M365Provider
    from django.utils import timezone
    from django.utils.text import slugify
    from docs.models import Document
    import html as html_lib
    connection = get_connection_or_404(request, M365Connection, pk, 'write')
    creds = connection.get_credentials()

    provider = M365Provider(connection.tenant_id, creds.get('client_id', ''), creds.get('client_secret', ''))
    try:
        data = provider.sync()
        connection.cached_data = data
        connection.last_sync_at = timezone.now()
        connection.last_sync_status = 'ok'
        connection.last_error = ''

        now_utc = timezone.now().strftime('%Y-%m-%dT%H:%M:%SZ')
        now_display = timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M')
        users = data.get('users', [])
        licenses = data.get('licenses', [])
        teams = data.get('teams', [])
        sites = data.get('sharepoint_sites', [])
        roles = data.get('roles', [])
        ca_policies = data.get('conditional_access_policies', [])
        secure_score = data.get('secure_score', {})
        devices = data.get('devices', [])
        sp_usage = data.get('sharepoint_usage', [])
        defender_alerts = data.get('defender_alerts', [])
        onedrive_usage = data.get('onedrive_usage', [])

        def _safe_section(fn, label):
            try:
                return fn()
            except Exception as exc:
                logger.error(f"M365 sync: error building {label} section: {exc}")
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-exclamation-triangle me-2"></i>Could not render <strong>{label}</strong> section: {html_lib.escape(str(exc))}</div>'

        def _build_users():
            user_rows = ''
            for u in users[:200]:
                name = html_lib.escape(u.get('displayName') or '\u2014')
                upn = html_lib.escape(u.get('userPrincipalName') or '\u2014')
                title = html_lib.escape(u.get('jobTitle') or '\u2014')
                dept = html_lib.escape(u.get('department') or '\u2014')
                user_rows += f'<tr><td>{name}</td><td>{upn}</td><td>{title}</td><td>{dept}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-users me-2"></i>Licensed Users ({len(users)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>UPN</th><th>Title</th><th>Department</th></tr></thead>
    <tbody>{user_rows or "<tr><td colspan='4' class='text-muted'>No users found.</td></tr>"}</tbody>
  </table></div></div>'''

        def _build_licenses():
            lic_rows = ''
            for lic in licenses:
                sku = html_lib.escape(lic.get('skuPartNumber') or '\u2014')
                consumed = lic.get('consumedUnits') or 0
                available = (lic.get('prepaidUnits') or {}).get('enabled') or 0
                lic_rows += f'<tr><td>{sku}</td><td>{consumed}</td><td>{available}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-key me-2"></i>Assigned Licenses ({len(licenses)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>License SKU</th><th>Assigned</th><th>Available</th></tr></thead>
    <tbody>{lic_rows or "<tr><td colspan='3' class='text-muted'>No licenses found.</td></tr>"}</tbody>
  </table></div></div>'''

        def _build_mailbox_usage():
            raw_mb = data.get('mailbox_usage', [])
            if raw_mb and raw_mb[0].get('permission_error'):
                perm = raw_mb[0].get('required', 'MailboxSettings.Read / Reports.Read.All')
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-key me-2"></i><strong>Mailbox Usage</strong> — missing permission: <code>{html_lib.escape(perm)}</code>. Add this to your Azure AD app registration and grant admin consent.</div>'
            mb_rows = [r for r in raw_mb if not r.get('permission_error')]
            if not mb_rows:
                return '<div class="card mb-3"><div class="card-header"><i class="fas fa-envelope me-2"></i>Mailbox Usage</div><div class="card-body"><p class="text-muted mb-0">No mailbox data returned. Ensure <code>Reports.Read.All</code> is granted and the M365 sync has run.</p></div></div>'
            # v3.17.489 / issue #133 — if any row is still anonymized
            # after the UPN-join de-anonymization in m365.sync(), show
            # a hint about the tenant admin setting that disables the
            # MS Graph privacy hashing entirely.
            anon_remaining = sum(1 for r in mb_rows if r.get('_anonymized'))
            anon_banner = ''
            if anon_remaining:
                anon_banner = (
                    f'<div class="alert alert-info small mb-3">'
                    f'<i class="fas fa-info-circle me-2"></i>'
                    f'<strong>{anon_remaining} of {len(mb_rows)} mailbox rows</strong> still '
                    f'show anonymized names (we couldn\'t match them to a user via UPN). '
                    f'To stop Microsoft Graph from anonymizing report data at all, '
                    f'a tenant admin can turn off "Concealed names" at: '
                    f'<a href="https://admin.microsoft.com/Adminportal/Home#/Settings/Services/:/Settings/L1/Reports" target="_blank" rel="noopener">'
                    f'M365 Admin Center → Settings → Org settings → Reports</a> → '
                    f'uncheck <em>"Display anonymous identifiers instead of names, '
                    f'group names, and sites in all reports"</em> → Save. Re-run the M365 sync after.'
                    f'</div>'
                )
            def _fmt_bytes(b):
                try:
                    b = int(b)
                    if b >= 1_073_741_824:
                        return f'{b/1_073_741_824:.1f} GB'
                    return f'{b/1_048_576:.1f} MB'
                except Exception:
                    return '\u2014'
            rows_html = ''
            for r in mb_rows[:500]:
                name = html_lib.escape(r.get('displayName') or '\u2014')
                upn = html_lib.escape(r.get('userPrincipalName') or '\u2014')
                rtype = html_lib.escape(r.get('recipientType') or '\u2014')
                storage = _fmt_bytes(r.get('storageUsedInBytes') or 0)
                items = r.get('itemCount') or 0
                last_active = html_lib.escape(r.get('lastActivityDate') or '\u2014')
                rows_html += f'<tr><td>{name}</td><td>{upn}</td><td>{rtype}</td><td>{storage}</td><td>{items}</td><td>{last_active}</td></tr>'
            return f'''{anon_banner}<div class="card mb-3">
  <div class="card-header"><i class="fas fa-envelope me-2"></i>Mailbox Usage ({len(mb_rows)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>UPN</th><th>Type</th><th>Storage Used</th><th>Items</th><th>Last Active</th></tr></thead>
    <tbody>{rows_html or "<tr><td colspan='6' class='text-muted'>No mailbox data.</td></tr>"}</tbody>
  </table></div></div>'''

        def _build_shared_mailboxes():
            shared_mbs = data.get('shared_mailboxes', [])
            if not shared_mbs:
                return ''
            smb_rows = ''
            for u in shared_mbs[:100]:
                sname = html_lib.escape(u.get('displayName') or '\u2014')
                mail = html_lib.escape(u.get('mail') or u.get('userPrincipalName') or '\u2014')
                smb_rows += f'<tr><td>{sname}</td><td>{mail}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-envelope me-2"></i>Shared Mailboxes ({len(shared_mbs)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>Address</th></tr></thead>
    <tbody>{smb_rows}</tbody>
  </table></div></div>'''

        def _build_teams():
            if not teams:
                return ''
            team_rows = ''
            for t in teams:
                tname = html_lib.escape(t.get('displayName') or '\u2014')
                vis = html_lib.escape(t.get('visibility') or 'Private')
                desc = html_lib.escape((t.get('description') or '')[:80])
                team_rows += f'<tr><td>{tname}</td><td>{vis}</td><td>{desc}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-comments me-2"></i>Microsoft Teams ({len(teams)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>Visibility</th><th>Description</th></tr></thead>
    <tbody>{team_rows}</tbody>
  </table></div></div>'''

        def _build_sharepoint():
            if not sites:
                return ''
            sp_rows = ''
            for s in sites[:50]:
                sname = html_lib.escape(s.get('displayName') or '\u2014')
                url = html_lib.escape(s.get('webUrl') or '')
                sp_rows += f'<tr><td>{sname}</td><td><a href="{url}" target="_blank">{url}</a></td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-globe me-2"></i>SharePoint Sites ({len(sites)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>URL</th></tr></thead>
    <tbody>{sp_rows}</tbody>
  </table></div></div>'''

        def _build_entra_devices():
            if not devices:
                return ''
            dev_rows = ''
            for d in devices[:200]:
                dname = html_lib.escape(d.get('displayName') or '\u2014')
                os_name = html_lib.escape(d.get('operatingSystem') or '\u2014')
                os_ver = html_lib.escape(d.get('operatingSystemVersion') or '')
                trust = html_lib.escape(d.get('trustType') or '\u2014')
                compliant = '\u2705' if d.get('isCompliant') else ('\u274c' if d.get('isManaged') else '\u2014')
                dev_rows += f'<tr><td>{dname}</td><td>{os_name} {os_ver}</td><td>{trust}</td><td>{compliant}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-laptop me-2"></i>Entra ID Devices ({len(devices)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Device</th><th>OS</th><th>Join Type</th><th>Compliant</th></tr></thead>
    <tbody>{dev_rows}</tbody>
  </table></div></div>'''

        def _build_roles():
            if not roles:
                return ''
            role_rows = ''
            for r in roles:
                rname = html_lib.escape(r.get('displayName') or '\u2014')
                members = r.get('members') or []
                member_names = ', '.join(html_lib.escape(m.get('displayName') or '') for m in members[:5])
                if len(members) > 5:
                    member_names += f' +{len(members)-5} more'
                role_rows += f'<tr><td>{rname}</td><td>{len(members)}</td><td>{member_names}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-shield-alt me-2"></i>Entra ID Roles ({len(roles)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Role</th><th>Members</th><th>Assigned To</th></tr></thead>
    <tbody>{role_rows}</tbody>
  </table></div></div>'''

        def _build_ca_policies():
            ca_rows = ''
            for p in ca_policies:
                if not isinstance(p, dict):
                    continue
                pname = html_lib.escape(p.get('displayName') or '\u2014')
                state = str(p.get('state') or 'unknown')
                badge = {'enabled': 'bg-success', 'disabled': 'bg-secondary', 'enabledForReportingButNotEnforced': 'bg-warning text-dark'}.get(state, 'bg-secondary')
                state_label = html_lib.escape(state.replace('enabledForReportingButNotEnforced', 'Report-only'))
                modified = (p.get('modifiedDateTime') or p.get('createdDateTime') or '')[:10]
                ca_rows += f'<tr><td>{pname}</td><td><span class="badge {badge}">{state_label}</span></td><td>{modified}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-lock me-2"></i>Conditional Access Policies ({len(ca_policies)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Policy</th><th>State</th><th>Modified</th></tr></thead>
    <tbody>{ca_rows or "<tr><td colspan='3' class='text-muted'>No CA policies (may need Policy.Read.All permission).</td></tr>"}</tbody>
  </table></div></div>'''

        def _build_secure_score():
            if not secure_score:
                return ''
            current = float(secure_score.get('currentScore') or 0)
            maximum = float(secure_score.get('maxScore') or 0)
            pct = float(secure_score.get('percentageScore') or (round(current / maximum * 100, 1) if maximum else 0))
            score_date = (secure_score.get('createdDateTime') or '')[:10]
            bar_colour = 'bg-danger' if pct < 40 else ('bg-warning' if pct < 70 else 'bg-success')
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-shield-alt me-2"></i>Microsoft Secure Score</div>
  <div class="card-body">
    <div class="d-flex align-items-center mb-2">
      <span class="display-6 fw-bold me-3">{current:.0f}</span>
      <span class="text-muted">/ {maximum:.0f} points &nbsp;({pct:.1f}%)</span>
      <span class="ms-auto text-muted small">as of {score_date}</span>
    </div>
    <div class="progress u-h-12px">
      <div class="progress-bar {bar_colour}" data-ui-width="{min(pct,100):.1f}%"></div>
    </div>
  </div>
</div>'''

        def _build_sp_usage():
            if not sp_usage:
                return ''
            if sp_usage[0].get('permission_error'):
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-key me-2"></i><strong>SharePoint Storage Usage</strong> — missing permission: <code>{sp_usage[0].get("required")}</code>. Add this to your Azure AD app registration.</div>'
            if sp_usage[0].get('no_sites'):
                return '<div class="alert alert-info mb-3"><i class="fas fa-info-circle me-2"></i><strong>SharePoint Storage</strong> — no sites returned by the Graph API. Ensure admin consent has been granted for <code>Sites.Read.All</code> and that your tenant has SharePoint Online enabled.</div>'
            sp_rows = ''
            for s in sp_usage[:100]:
                sname = html_lib.escape(s.get('siteUrl') or s.get('siteName') or s.get('displayName') or '\u2014')
                owner = html_lib.escape(s.get('ownerDisplayName') or s.get('ownerPrincipalName') or '\u2014')
                used_bytes = s.get('storageUsedInBytes') or s.get('storageUsedInMB', 0)
                alloc_bytes = s.get('storageAllocatedInBytes') or s.get('storageAllocatedInMB', 0)
                # Handle MB vs bytes — report API returns bytes
                if used_bytes > 1_000_000:
                    used_gb = round(used_bytes / 1_073_741_824, 2)
                    alloc_gb = round(alloc_bytes / 1_073_741_824, 2) if alloc_bytes else 0
                else:
                    used_gb = round(used_bytes / 1024, 2)
                    alloc_gb = round(alloc_bytes / 1024, 2) if alloc_bytes else 0
                pct = round(used_gb / alloc_gb * 100, 1) if alloc_gb else 0
                bar = f'<div class="progress u-h-6px u-minw-60px"><div class="progress-bar {"bg-danger" if pct>85 else "bg-warning" if pct>60 else "bg-success"}" data-ui-width="{min(pct,100):.1f}%"></div></div>'
                sp_rows += f'<tr><td class="small">{sname}</td><td class="small">{owner}</td><td class="small">{used_gb:.2f} GB</td><td class="small">{alloc_gb:.2f} GB</td><td>{bar} {pct:.1f}%</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-chart-pie me-2"></i>SharePoint Storage Usage ({len(sp_usage)} sites)</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Site</th><th>Owner</th><th>Used</th><th>Quota</th><th>Usage</th></tr></thead>
    <tbody>{sp_rows}</tbody>
  </table></div></div>'''

        def _build_onedrive_usage():
            if not onedrive_usage:
                return ''
            if onedrive_usage[0].get('permission_error'):
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-key me-2"></i><strong>OneDrive Storage</strong> — missing permission: <code>{onedrive_usage[0].get("required")}</code>. Add <code>Reports.Read.All</code> to your Azure AD app registration.</div>'
            od_rows = ''
            for u in onedrive_usage[:200]:
                uname = html_lib.escape(u.get('displayName') or u.get('userPrincipalName') or '—')
                upn = html_lib.escape(u.get('userPrincipalName') or '—')
                used_bytes = u.get('storageUsedInBytes') or 0
                alloc_bytes = u.get('storageAllocatedInBytes') or 0
                file_count = u.get('fileCount') or 0
                last_act = html_lib.escape(u.get('lastActivityDate') or '—')
                used_gb = round(used_bytes / 1_073_741_824, 2) if used_bytes > 1_000_000 else round(used_bytes / 1024, 2)
                alloc_gb = round(alloc_bytes / 1_073_741_824, 2) if alloc_bytes > 1_000_000 else round(alloc_bytes / 1024, 2)
                pct = round(used_gb / alloc_gb * 100, 1) if alloc_gb else 0
                bar = f'<div class="progress u-h-6px u-minw-60px"><div class="progress-bar {"bg-danger" if pct>85 else "bg-warning" if pct>60 else "bg-success"}" data-ui-width="{min(pct,100):.1f}%"></div></div>'
                od_rows += f'<tr><td class="small">{uname}</td><td class="small text-muted">{upn}</td><td class="small">{used_gb:.2f} GB</td><td class="small">{alloc_gb:.2f} GB</td><td>{bar} {pct:.1f}%</td><td class="small">{file_count:,}</td><td class="small">{last_act}</td></tr>'
            if not od_rows:
                return '<div class="card mb-3"><div class="card-header"><i class="fas fa-cloud me-2"></i>OneDrive Storage</div><div class="card-body"><p class="text-muted mb-0">No OneDrive activity found in the last 30 days.</p></div></div>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-cloud me-2"></i>OneDrive Storage ({len(onedrive_usage)} users)</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Name</th><th>User</th><th>Used</th><th>Quota</th><th>Usage</th><th>Files</th><th>Last Activity</th></tr></thead>
    <tbody>{od_rows}</tbody>
  </table></div></div>'''

        def _build_defender():
            if not defender_alerts:
                return '<div class="card mb-3"><div class="card-header"><i class="fas fa-shield-virus me-2"></i>Microsoft Defender Alerts</div><div class="card-body"><p class="text-muted mb-0"><i class="fas fa-check-circle text-success me-1"></i>No active Defender alerts found.</p></div></div>'
            if defender_alerts[0].get('permission_error'):
                return f'<div class="alert alert-warning mb-3"><i class="fas fa-key me-2"></i><strong>Defender Alerts</strong> — missing permission: <code>{defender_alerts[0].get("required")}</code>. Add <code>SecurityAlert.Read.All</code> to your Azure AD app registration (Application permission) and grant admin consent. <span class="text-muted">If you have already added it and granted consent, re-run the sync — a token issued before consent won\'t carry the new permission.</span></div>'
            if defender_alerts[0].get('unavailable'):
                # Issue #143: permission is fine, but the tenant isn't onboarded/
                # licensed for Microsoft Defender. Show a neutral note, not a
                # scary "you're missing a permission" warning.
                reason = html_lib.escape(defender_alerts[0].get('reason') or '')
                return f'<div class="card mb-3"><div class="card-header"><i class="fas fa-shield-virus me-2"></i>Microsoft Defender Alerts</div><div class="card-body"><p class="text-muted mb-1"><i class="fas fa-circle-info me-1"></i>Defender alerts are unavailable for this tenant. This does not affect the rest of the M365 sync.</p><p class="small text-muted mb-0">{reason}</p></div></div>'
            sev_badge = {'high': 'bg-danger', 'medium': 'bg-warning text-dark', 'low': 'bg-info text-dark', 'informational': 'bg-secondary'}
            da_rows = ''
            for a in defender_alerts[:50]:
                title = html_lib.escape(a.get('title') or '\u2014')
                sev = (a.get('severity') or 'informational').lower()
                status = html_lib.escape(a.get('status') or '—')
                source = html_lib.escape(a.get('serviceSource') or a.get('category') or '—')
                # Format timestamp: Graph API returns UTC ISO 8601; render as local time via JS
                raw_ts = a.get('createdDateTime') or ''
                created = f'<span class="local-time" data-utc="{html_lib.escape(raw_ts)}">{raw_ts[:16].replace("T", " ")} UTC</span>' if raw_ts else '—'
                # Username: assignedTo or first entry in userStates
                assigned = a.get('assignedTo') or ''
                if not assigned:
                    user_states = a.get('userStates') or []
                    if user_states and isinstance(user_states, list):
                        assigned = (user_states[0].get('userPrincipalName') or
                                    user_states[0].get('accountName') or '')
                user_cell = html_lib.escape(assigned) if assigned else '<span class="text-muted">—</span>'
                badge = sev_badge.get(sev, 'bg-secondary')
                da_rows += f'<tr><td>{title}</td><td><span class="badge {badge}">{sev}</span></td><td>{status}</td><td>{source}</td><td>{user_cell}</td><td>{created}</td></tr>'
            return f'''<div class="card mb-3">
  <div class="card-header"><i class="fas fa-shield-virus me-2"></i>Microsoft Defender Alerts ({len(defender_alerts)})</div>
  <div class="card-body p-0"><table class="table table-sm table-striped mb-0">
    <thead><tr><th>Alert</th><th>Severity</th><th>Status</th><th>Source</th><th>User</th><th>Date</th></tr></thead>
    <tbody>{da_rows}</tbody>
  </table></div></div>'''

        score_section    = _safe_section(_build_secure_score,     'Secure Score')
        users_section    = _safe_section(_build_users,            'Users')
        licenses_section = _safe_section(_build_licenses,         'Licenses')
        mailbox_section  = _safe_section(_build_mailbox_usage,    'Mailbox Usage')
        smb_section      = _safe_section(_build_shared_mailboxes, 'Shared Mailboxes')
        teams_section    = _safe_section(_build_teams,            'Teams')
        sp_section       = _safe_section(_build_sharepoint,       'SharePoint')
        devices_section  = _safe_section(_build_entra_devices,    'Entra Devices')
        roles_section    = _safe_section(_build_roles,            'Roles')
        ca_section       = _safe_section(_build_ca_policies,      'Conditional Access')
        sp_usage_section    = _safe_section(_build_sp_usage,         'SharePoint Usage')
        onedrive_section    = _safe_section(_build_onedrive_usage,  'OneDrive Usage')
        defender_section    = _safe_section(_build_defender,         'Defender Alerts')

        m365_synced_by = request.user.get_full_name() or request.user.username if request.user.is_authenticated else ''
        m365_synced_by_html = f' by <strong>{html_lib.escape(m365_synced_by)}</strong>' if m365_synced_by else ''
        content = f'''<div class="container-fluid p-0">
<div class="alert alert-secondary d-flex justify-content-between align-items-center mb-3">
  <span><i class="fas fa-info-circle me-2"></i>Auto-generated from Microsoft 365 \u2014 last updated <span class="local-time" data-utc="{now_utc}">{now_display}</span>{m365_synced_by_html}</span>
  <span class="badge bg-primary">Tenant: {html_lib.escape(connection.tenant_id[:8])}...</span>
</div>
{score_section}
{defender_section}
{users_section}
{licenses_section}
{mailbox_section}
{smb_section}
{teams_section}
{sp_section}
{sp_usage_section}
{onedrive_section}
{devices_section}
{roles_section}
{ca_section}
</div>'''

        doc_title = f'{connection.name} \u2014 M365 Tenant Documentation'
        if connection.organization_id is None:
            # Platform-owned: the data stays on this page for platform staff.
            # Customer documentation is written only by a customer's own
            # connection, so a shared controller or the MSP's own tenant
            # never lands in one customer's documents.
            pass
        elif connection.doc:
            connection.doc.title = doc_title
            connection.doc.body = content
            connection.doc.content_type = 'html'
            connection.doc.save()
        else:
            base_slug = slugify(f'{connection.name}-m365-tenant')
            slug = base_slug
            counter = 1
            while Document.objects.filter(organization=connection.organization, slug=slug).exists():
                slug = f'{base_slug}-{counter}'
                counter += 1
            doc = Document.objects.create(
                organization=connection.organization,
                title=doc_title,
                body=content,
                content_type='html',
                slug=slug,
            )
            connection.doc = doc

        connection.save()
        from customer360.infra_sync import after_m365_sync  # 116.14 Entra tenant, never raises
        after_m365_sync(connection)
        extras = []
        if ca_policies:
            extras.append(f"{len(ca_policies)} CA policies")
        if secure_score:
            extras.append(f"secure score {secure_score.get('currentScore', 0):.0f}/{secure_score.get('maxScore', 0):.0f}")
        extra_str = (', ' + ', '.join(extras)) if extras else ''
        from .. import health as _health
        _health.record_sync(connection, 'm365', status=_health.STATUS_SUCCESS,
                            updated=len(users) + len(licenses) + len(teams))
        messages.success(request, f"\u2713 M365 sync complete. {len(users)} users, {len(licenses)} licenses, {len(teams)} teams{extra_str}.")
    except Exception as e:
        from .. import health as _health
        err = _health.redact_for(connection, e)
        _health.record_sync(connection, 'm365', status=_health.STATUS_ERROR, error=err)
        messages.error(request, f"Sync failed: {err}")

    return redirect('integrations:m365_detail', pk=pk)

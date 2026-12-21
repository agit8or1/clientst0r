"""PSA report list, runner and CSV export.

reports.views.psa_reports: moved verbatim from reports/views.py (roadmap 153.71).
"""
from core import csv_safe
from django.shortcuts import render, redirect
from audit.guard import audited_export
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponse
from ..access import require_msp_wide_perm, report_scope_ids


# ---------------------------------------------------------------------------
# PSA reports — Workstream 6
# ---------------------------------------------------------------------------

@login_required
@require_msp_wide_perm('tickets_view', legacy='staff')
def psa_reports_list(request):
    """Catalog of PSA reports — click one to run it ad-hoc against the
    user's accessible orgs (or a specific picked client)."""
    from ..generators import PSA_REPORT_DEFINITIONS
    return render(request, 'reports/psa_list.html', {
        'definitions': PSA_REPORT_DEFINITIONS,
        # Customer sentiment (OPTIONAL AI, 56.10): a card only while switched on.
        'sentiment_enabled': _sentiment_enabled(),
    })


def _sentiment_enabled():
    from psa_ai.services.sentiment import enabled
    return enabled()


@login_required
@require_msp_wide_perm('tickets_view', legacy='staff')
@audited_export('report_export:psa_report_run')
def psa_report_run(request, report_type):
    """Run an ad-hoc PSA report. URL params:
       ?days=<n>&client=<org_id>
    Renders the result inline. CSV export via &format=csv."""
    from ..generators import get_report_generator, PSA_REPORT_DEFINITIONS
    cls = get_report_generator(report_type)
    if cls is None or not report_type.startswith('psa_'):
        messages.error(request, 'Unknown PSA report.')
        return redirect('reports:psa_reports_list')

    # Tenant scope
    from core.models import Organization
    client_id = request.GET.get('client') or ''
    # 117.4: the viewer's customers (client scope for MSP staff), for the
    # picker and, with no client picked, for the report's rows.
    scope_ids = report_scope_ids(request)
    clients = Organization.objects.filter(is_active=True).order_by('name')
    if scope_ids is not None:
        clients = clients.filter(id__in=scope_ids)

    org = None
    if client_id:
        org = clients.filter(pk=client_id).first()
        if org is None:
            messages.error(request, "You don't have access to that client.")
            return redirect('reports:psa_reports_list')

    parameters = {'days': request.GET.get('days', 30)}
    generator = cls(organization=org, parameters=parameters, scope_ids=scope_ids)
    data = generator.generate()

    definition = next((d for d in PSA_REPORT_DEFINITIONS if d['type'] == report_type), None)

    fmt = (request.GET.get('format') or 'html').lower()
    if fmt == 'csv':
        return _psa_report_csv(report_type, data)

    return render(request, 'reports/psa_run.html', {
        'definition': definition,
        'data': data,
        'clients': clients,
        'selected_org': org,
        'days': parameters['days'],
        'report_type': report_type,
    })


def _psa_report_csv(report_type, data):
    """Stream a CSV of the rows. Column set per report."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{report_type}.csv"'
    writer = csv_safe.writer(response)

    if 'rows' in data and isinstance(data['rows'], list):
        rows = data['rows']
        if not rows:
            writer.writerow(['(no data)'])
            return response
        keys = list(rows[0].keys())
        writer.writerow(keys)
        for r in rows:
            writer.writerow([r.get(k, '') for k in keys])
        return response

    if 'by_queue' in data:  # PSATicketsByDimensionReport
        writer.writerow(['Dimension', 'Bucket', 'Count'])
        for r in data.get('by_queue', []):
            writer.writerow(['queue', r.get('queue__name'), r.get('count')])
        for r in data.get('by_type', []):
            writer.writerow(['type', r.get('ticket_type__name'), r.get('count')])
        for r in data.get('by_priority', []):
            writer.writerow(['priority', f"{r.get('priority__code', '')} {r.get('priority__name', '')}", r.get('count')])
        return response

    writer.writerow(['key', 'value'])
    for k, v in data.items():
        writer.writerow([k, v])
    return response

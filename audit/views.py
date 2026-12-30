"""
Audit views - View audit logs
"""
from core import csv_safe
from django.shortcuts import render, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, StreamingHttpResponse
from django.utils import timezone
from datetime import datetime
import json
from core.middleware import get_request_organization
from core.decorators import require_admin
from .models import AuditLog


@login_required
@require_admin
def audit_log_list(request):
    """
    List audit logs for current organization with filtering.
    Only admins can view audit logs.
    """
    org = get_request_organization(request)

    # Start with all logs for this organization
    logs = AuditLog.objects.filter(organization=org).select_related('user')

    # Calculate stats before filtering
    all_logs = AuditLog.objects.filter(organization=org)
    today = timezone.localdate()

    total_count = all_logs.count()
    today_count = all_logs.filter(timestamp__date=today).count()
    unique_users = all_logs.values('username').distinct().count()
    failed_count = all_logs.filter(success=False).count()

    # Apply filters
    action_filter = request.GET.get('action')
    user_filter = request.GET.get('user')
    object_type_filter = request.GET.get('object_type')
    date_from = request.GET.get('date_from')
    date_to = request.GET.get('date_to')

    if action_filter:
        logs = logs.filter(action=action_filter)

    if user_filter:
        logs = logs.filter(username__icontains=user_filter)

    if object_type_filter:
        logs = logs.filter(object_type=object_type_filter)

    if date_from:
        try:
            from_date = datetime.strptime(date_from, '%Y-%m-%d').date()  # noqa: DTZ007 - a calendar date, no instant (117.137)
            logs = logs.filter(timestamp__date__gte=from_date)
        except ValueError:
            pass

    if date_to:
        try:
            to_date = datetime.strptime(date_to, '%Y-%m-%d').date()  # noqa: DTZ007 - a calendar date, no instant (117.137)
            logs = logs.filter(timestamp__date__lte=to_date)
        except ValueError:
            pass

    # Order by timestamp descending
    logs = logs.order_by('-timestamp')

    # Handle export
    export_format = request.GET.get('export')
    if export_format in ['csv', 'json']:
        # A sensitive export: recorded before any row leaves, refused when
        # it cannot be recorded (117.10).
        from .guard import UNAVAILABLE_MESSAGE, AuditUnavailable, require_audit
        try:
            require_audit('audit_log_export', request=request, user=request.user, action='export',
                          organization=org, object_type='audit_log',
                          description=f'Audit log exported as {export_format.upper()}',
                          extra_data={'format': export_format,
                                      'filters': {k: v for k, v in request.GET.items() if k != 'export'}})
        except AuditUnavailable:
            return HttpResponse(UNAVAILABLE_MESSAGE, status=503, content_type='text/plain')
        return export_audit_logs(logs, export_format)

    # Limit to 1000 most recent for performance with DataTables
    logs = logs[:1000]

    # Get distinct values for filters
    actions = AuditLog.objects.filter(organization=org).values_list('action', flat=True).distinct()
    object_types = AuditLog.objects.filter(organization=org).values_list('object_type', flat=True).distinct()

    from audit.models import AuditChainState
    chain_state = AuditChainState.objects.filter(pk=1).first() if request.user.is_superuser else None

    return render(request, 'audit/audit_log_list.html', {
        'chain_state': chain_state,
        'logs': logs,
        'total_count': total_count,
        'today_count': today_count,
        'unique_users': unique_users,
        'failed_count': failed_count,
        'actions': sorted(set(actions)),
        'object_types': sorted(set(filter(None, object_types))),
        'current_action': action_filter,
        'current_user': user_filter,
        'current_object_type': object_type_filter,
        'date_from': date_from,
        'date_to': date_to,
    })


def export_audit_logs(logs, format_type):
    """Export audit logs as CSV or JSON."""
    if format_type == 'csv':
        # Streamed (153.82): one row at a time from the database, never the
        # whole export in memory. Same rows, order and bytes as before.
        def rows():
            yield ['Timestamp', 'User', 'Action', 'Object Type', 'Object ID', 'Object', 'IP Address', 'Success',
                   'Details']
            for log in csv_safe.iter_rows(logs, 5000):  # Limit export to 5000 rows; bounded memory on MariaDB too
                yield [
                    log.timestamp.strftime('%Y-%m-%d %H:%M:%S'),
                    log.username or 'System',
                    log.action,
                    log.object_type or '',
                    log.object_id or '',
                    log.object_repr or '',
                    log.ip_address or '',
                    'Yes' if log.success else 'No',
                    log.description or '',
                ]
        return csv_safe.streaming_response(
            rows(), f'audit_logs_{timezone.now().strftime("%Y%m%d_%H%M%S")}.csv')

    elif format_type == 'json':
        # Streamed (153.86): the bytes of json.dumps(<every row>, indent=2), one
        # entry at a time (each entry indented one level, ",\n" between them,
        # "[]" when empty), rows read in key chunks like the CSV.
        def chunks():
            first = True
            for log in csv_safe.iter_rows(logs, 5000):  # Limit export to 5000 rows
                entry = json.dumps({
                    'timestamp': log.timestamp.isoformat(),
                    'user': log.username or 'System',
                    'action': log.action,
                    'object_type': log.object_type or '',
                    'object_id': log.object_id,
                    'object_repr': log.object_repr or '',
                    'ip_address': log.ip_address or '',
                    'success': log.success,
                    'description': log.description or '',
                    'user_agent': log.user_agent or '',
                }, indent=2)
                yield ('[\n' if first else ',\n') + '\n'.join('  ' + line for line in entry.split('\n'))
                first = False
            yield '[]' if first else '\n]'

        response = StreamingHttpResponse(chunks(), content_type='application/json')
        response['Content-Disposition'] = f'attachment; filename="audit_logs_{timezone.now().strftime("%Y%m%d_%H%M%S")}.json"'
        return response


@login_required
@require_admin
def audit_log_detail(request, pk):
    """
    View detailed audit log entry.
    Only admins can view audit logs.
    """
    org = get_request_organization(request)
    log = get_object_or_404(AuditLog, pk=pk, organization=org)

    from psa.visibility import is_msp_staff

    from .middleware import redact_path, redacted_extra
    shown_extra = redacted_extra(log.extra_data, log.path)
    if not is_msp_staff(request.user) and isinstance(shown_extra, dict):
        # What was typed or searched is for MSP staff; customer administrators
        # see who did what, and when.
        shown_extra = {k: v for k, v in shown_extra.items() if k not in ('form_data', 'query_params')}
    return render(request, 'audit/audit_log_detail.html', {
        'log': log,
        'shown_extra': shown_extra,
        'shown_path': redact_path(log.path),
    })

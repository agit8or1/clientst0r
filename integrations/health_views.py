"""63.21 Integration health page and its Retry now action."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST

from . import health_overview as ho


def _staff(user):
    from psa.visibility import is_msp_staff
    return bool(user.is_superuser or is_msp_staff(user))


@login_required
@require_GET
def health_page(request):
    """Stored status only: no provider is called while this page renders."""
    if not _staff(request.user):
        raise PermissionDenied('Integration health is shown to MSP staff only.')
    all_rows = ho.collect(request)
    state = request.GET.get('state', '')
    rows = [r for r in all_rows if r.state == state] if state in ho.STATUS_LABELS else all_rows
    groups = {}
    for r in rows:
        groups.setdefault(r.group, []).append(r)
    return render(request, 'integrations/health_overview.html', {
        'rows': rows,
        'summary': ho.summary(all_rows),
        'groups': sorted(groups.items()),
        'state_filter': state if state in ho.STATUS_LABELS else '',
        'state_label': ho.STATUS_LABELS.get(state, ('',))[0],
    })


@login_required
@require_POST
def health_retry(request, source, pk):
    if not _staff(request.user):
        raise PermissionDenied('Integration health is shown to MSP staff only.')
    try:
        _source, conn = ho.request_retry(request, source, pk)
    except LookupError:
        raise Http404
    except ho.RetryRefused as exc:
        messages.error(request, str(exc))
        return redirect('integrations:health')
    messages.success(request, 'Retry queued. The page shows the result once the sync finishes; refresh in a minute.')
    return redirect('integrations:health')

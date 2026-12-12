from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from .disclosure import step_up_satisfied
from .security import change_lock, key_required, protect
from .security_models import VaultEvent, VaultState


@login_required
@never_cache
@csrf_protect
@require_http_methods(['GET', 'POST'])
def console(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    if request.method == 'POST':
        if request.POST.get('confirm') != 'LOCK' or not step_up_satisfied(request):
            raise PermissionDenied('Confirm identity and type LOCK.')
        change_lock(True, request.user.pk)
        return redirect('vault:security_console')
    return render(request, 'vault/security_console.html', {
        'locked': VaultState.objects.filter(pk=1, locked=True).exists(),
        'events': VaultEvent.objects.exclude(kind='access').order_by('-pk')[:50],
        'required': key_required(),
    })


def personal_guard(view):
    @wraps(view)
    @transaction.atomic
    def guarded(request, *args, **kwargs):
        protect(request, None, 'web')
        return view(request, *args, **kwargs)
    return guarded

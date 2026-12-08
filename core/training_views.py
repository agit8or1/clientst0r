"""Training paths (113.11): the list, one path's checklist, and ticking a step.
See core/training_paths.py."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from . import training_paths as tp


@login_required
def training_index(request):
    paths = tp.paths_for(request)
    prog = tp.progress(request.user, [p for p, _r in paths])
    rows = []
    for p, recommended in paths:
        done, total = prog[p.key]
        rows.append({'path': p, 'recommended': recommended, 'done': done, 'total': total,
                     'percent': int(round(100 * done / total)) if total else 0})
    return render(request, 'core/training/index.html', {'rows': rows})


@login_required
def training_path(request, key):
    found = tp.path_for(request, key)
    if found is None:
        raise Http404('No such training path')
    path, recommended = found
    done = tp.done_keys(request.user, path)
    steps = [{'step': s, 'url': tp.step_url(s), 'done': s.key in done} for s in path.steps]
    next_step = next((s for s in steps if not s['done']), None)
    return render(request, 'core/training/path.html', {
        'path': path, 'recommended': recommended, 'steps': steps, 'next_step': next_step,
        'done': len(done), 'total': len(path.steps),
        'percent': int(round(100 * len(done) / len(path.steps))) if path.steps else 0,
    })


@login_required
@require_POST
def training_step_toggle(request, key, step):
    from core.models import TrainingStepProgress
    found = tp.path_for(request, key)
    if found is None:
        raise Http404('No such training path')
    path, _recommended = found
    s = next((x for x in path.steps if x.key == step), None)
    if s is None:
        raise Http404('No such step')
    row = TrainingStepProgress.objects.filter(user=request.user, path_key=path.key, step_key=s.key)
    if request.POST.get('done') == '1':
        TrainingStepProgress.objects.get_or_create(user=request.user, path_key=path.key, step_key=s.key)
    else:
        row.delete()
    if len(tp.done_keys(request.user, path)) == len(path.steps) and request.POST.get('done') == '1':
        messages.success(request, f'You finished “{path.title}”.')
    return redirect('core:training_path', key=path.key)


@login_required
@require_POST
def training_reset(request, key):
    from core.models import TrainingStepProgress
    found = tp.path_for(request, key)
    if found is None:
        raise Http404('No such training path')
    TrainingStepProgress.objects.filter(user=request.user, path_key=found[0].key).delete()
    messages.info(request, 'Progress cleared.')
    return redirect('core:training_path', key=found[0].key)

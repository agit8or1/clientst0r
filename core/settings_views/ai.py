"""AI and LLM provider settings and the connection test.

core.settings_views.ai: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from core.ai_models import (
    CLAUDE_MODEL_IDS, CURRENT_CLAUDE_MODELS, PREVIOUS_CLAUDE_MODELS, is_valid_claude_model,
)
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from django.contrib import messages
from .common import is_superuser, logger


# Secret fields on Settings → AI & LLM: form field -> .env variable. Their
# saved values are never sent back to the browser: the page shows "A key is
# set", an empty submission keeps the saved key, and clear_<field> removes it.
AI_SECRET_FIELDS = {
    'anthropic_api_key': 'ANTHROPIC_API_KEY',
    'moonshot_api_key': 'MOONSHOT_API_KEY',
    'minimax_api_key': 'MINIMAX_API_KEY',
    'minimax_coding_api_key': 'MINIMAX_CODING_API_KEY',
    'openai_api_key': 'OPENAI_API_KEY',
    'google_maps_api_key': 'GOOGLE_MAPS_API_KEY',
    'regrid_api_key': 'REGRID_API_KEY',
    'attom_api_key': 'ATTOM_API_KEY',
}

# Provider name used by the page's Test buttons -> .env variable of its key.
_LLM_PROVIDER_KEY_ENV = {
    'anthropic': 'ANTHROPIC_API_KEY',
    'moonshot': 'MOONSHOT_API_KEY',
    'minimax': 'MINIMAX_API_KEY',
    'minimax_coding': 'MINIMAX_CODING_API_KEY',
    'openai': 'OPENAI_API_KEY',
}


def _ai_env_path():
    from django.conf import settings as django_settings
    return django_settings.BASE_DIR / '.env'


def _read_ai_env():
    """KEY=value pairs from the app's .env file (empty when there is none)."""
    env_path = _ai_env_path()
    env_values = {}
    if env_path.exists():
        with open(env_path, 'r') as f:
            for line in f:
                line = line.strip()
                if '=' in line and not line.startswith('#'):
                    key, value = line.split('=', 1)
                    env_values[key] = value
    return env_values


def _saved_ai_key(env_name):
    """The key saved in .env, for a Test button pressed with the field left
    blank (the page never holds the saved key itself)."""
    if not env_name:
        return ''
    return _read_ai_env().get(env_name, '')


def _env_line_value(value) -> str:
    """A value that stays on its own .env line (no CR, LF or NUL)."""
    return str(value or '').replace('\r', '').replace('\n', '').replace('\x00', '')


def _write_env_lines(env_path, lines):
    """Write .env; a file created here gets mode 0600."""
    import os
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.writelines(lines)


def _submitted_ai_secret(request, field, current):
    """New value of a secret field: cleared, replaced, or kept as saved."""
    if request.POST.get(f'clear_{field}'):
        return ''
    # A line break would start a new line in .env: drop any.
    submitted = request.POST.get(field, '').replace('\r', '').replace('\n', '').strip()
    return submitted or current


def _ai_updates(request, env_values, fields):
    """The .env values to write for the submitted fields among ``fields``.

    Only a field present in the POST (or a secret's clear_ box) is written; a
    field that is not on the submitted screen keeps its saved value (113.15:
    every provider has its own screen, so one screen never resets another
    provider's key or model).
    """
    from ..settings_provider_screens import AI, AI_ENV_FIELDS

    def current(field):
        env_name, default = AI_ENV_FIELDS[field]
        return env_values.get(env_name, default)

    updates = {}
    for field in fields:
        env_name, _default = AI_ENV_FIELDS[field]
        if field in AI_SECRET_FIELDS:
            if field in request.POST or request.POST.get(f'clear_{field}'):
                updates[env_name] = _submitted_ai_secret(request, field, current(field))
            continue
        if field not in request.POST:
            continue
        value = request.POST.get(field, '')
        if field == 'llm_provider':
            value = value.strip()
            if AI.get(value) is None:
                messages.error(request, 'Unknown LLM provider; the active provider was kept.')
                continue
        elif field == 'claude_model':
            value = value.strip()
            if not is_valid_claude_model(value):
                # Unknown or malformed (it is written into .env): keep what was saved.
                continue
        elif field == 'ollama_base_url':
            value = value.strip()
            if value:
                # Same outbound policy the Ollama calls use (117.94); a refused
                # address keeps what was saved.
                from docs.services.llm_providers import validate_ollama_url
                from core.safe_http import UnsafeURLError
                try:
                    validate_ollama_url(value)
                except UnsafeURLError:
                    messages.warning(request, 'That Ollama address is not allowed; the saved address was kept.')
                    continue
        elif field in ('minimax_group_id', 'ollama_model'):
            value = value.strip()
        updates[env_name] = value
    return updates


def _write_ai_env(request, updates):
    """Write ``updates`` into .env and reload the application."""
    import os

    env_path = _ai_env_path()
    lines = []
    if env_path.exists():
        with open(env_path, 'r') as f:
            lines = f.readlines()

    for key, value in updates.items():
        # One line per setting: a line break or NUL in any submitted value
        # (model names, URLs and IDs too, not only the secrets) would
        # start another .env line.
        value = _env_line_value(value)
        found = False
        for i, line in enumerate(lines):
            if line.strip().startswith(f'{key}='):
                lines[i] = f'{key}={value}\n'
                found = True
                break
        if not found:
            lines.append(f'{key}={value}\n')

    # Write back to .env (create parent directory if needed). A new file
    # holds API keys, so it is created readable by this account only; an
    # existing file keeps the permissions it has.
    env_path.parent.mkdir(parents=True, exist_ok=True)
    _write_env_lines(env_path, lines)

    # Automatically reload Gunicorn to apply changes (using HUP signal)
    try:
        import subprocess
        import signal

        result = subprocess.run(['ps', 'aux'], capture_output=True, text=True, timeout=5)
        gunicorn_pid = None
        for line in result.stdout.split('\n'):
            if 'gunicorn' in line and 'master' in line:
                parts = line.split()
                if len(parts) > 1:
                    gunicorn_pid = int(parts[1])
                    break

        if gunicorn_pid:
            # Send HUP signal to reload workers (doesn't require sudo)
            os.kill(gunicorn_pid, signal.SIGHUP)
            messages.success(request, 'AI settings updated successfully. Application reloaded automatically.')
        else:
            messages.warning(request, 'AI settings updated. The application will restart shortly. '
                                      'Please refresh the page if needed.')

    except PermissionError:
        # If we don't have permission to send signal, try systemctl restart with sudo
        try:
            result = subprocess.run(
                # v3.17.518: needs the .service suffix — sudoers matches
                # arguments literally, so the bare unit name could never
                # match a scoped NOPASSWD rule.
                ['sudo', 'systemctl', 'restart', 'clientst0r-gunicorn.service'],
                capture_output=True, text=True, timeout=10)
            if result.returncode == 0:
                messages.success(request, 'AI settings updated successfully. Application restarted automatically.')
            else:
                messages.warning(request, 'AI settings updated. The application will restart shortly. '
                                          'Please refresh the page if needed.')
        except Exception:
            messages.warning(request, 'AI settings updated. The application will restart shortly. '
                                      'Please refresh the page if needed.')

    except Exception:
        messages.warning(request, 'AI settings updated. The application will restart shortly. '
                                  'Please refresh the page if needed.')


def _ai_page_context(env_values):
    """What both AI pages show: whether each key is set (never the key) and the saved models."""
    from ..settings_provider_screens import AI, AI_ENV_FIELDS

    def cur(field):
        env_name, default = AI_ENV_FIELDS[field]
        return env_values.get(env_name, default)

    key_set = {field: bool(env_values.get(env_name, '').strip())
               for field, env_name in AI_SECRET_FIELDS.items()}
    active = cur('llm_provider')
    tiles = []
    for spec in AI.available:
        configured = all(key_set.get(f) if f in AI_SECRET_FIELDS else bool(str(cur(f)).strip())
                         for f in spec.required)
        tiles.append({'spec': spec, 'url': AI.new_url_for(spec), 'configured': configured,
                      'active': spec.key == active, 'status': ''})
    current_claude_model = cur('claude_model')
    return {
        'category': AI,
        'setting_tiles': tiles,
        'llm_providers': AI.available,
        'current_llm_provider': active,
        'key_set': key_set,
        'current_claude_model': current_claude_model,
        'current_claude_models': CURRENT_CLAUDE_MODELS,
        'previous_claude_models': PREVIOUS_CLAUDE_MODELS,
        'claude_model_listed': current_claude_model in CLAUDE_MODEL_IDS,
        'current_moonshot_model': cur('moonshot_model'),
        'current_minimax_group_id': cur('minimax_group_id'),
        'current_minimax_model': cur('minimax_model'),
        'current_minimax_coding_model': cur('minimax_coding_model'),
        'current_openai_model': cur('openai_model'),
        'current_ollama_url': cur('ollama_base_url'),
        'current_ollama_model': cur('ollama_model'),
        'current_tab': 'ai',
    }


@login_required
@user_passes_test(is_superuser)
def settings_ai(request):
    """AI and LLM settings: the active provider, a tile per LLM provider and
    the mapping / property-data keys. Each provider's key and model are on its
    own screen (settings_ai_provider, 113.15)."""
    from ..settings_provider_screens import AI_ENV_FIELDS

    env_values = _read_ai_env()
    if request.method == 'POST':
        # Every known field is accepted here (older forms and scripts post
        # the whole set); only the submitted ones are written.
        updates = _ai_updates(request, env_values, tuple(AI_ENV_FIELDS))
        if updates:
            _write_ai_env(request, updates)
        return redirect('core:settings_ai')

    return render(request, 'core/settings_ai.html', _ai_page_context(env_values))


@login_required
@user_passes_test(is_superuser)
def settings_ai_provider(request, provider):
    """One LLM provider's screen: only its key, model and help (113.15)."""
    from django.http import Http404
    from ..settings_provider_screens import AI, AI_ENV_FIELDS

    spec = AI.get(provider)
    if spec is None:
        raise Http404('Unknown LLM provider')
    env_values = _read_ai_env()
    if request.method == 'POST':
        updates = _ai_updates(request, env_values, spec.fields)
        make_active = request.POST.get('make_active') == 'on'
        if make_active:
            # A provider becomes active only with what it needs to answer.
            merged = {f: updates.get(AI_ENV_FIELDS[f][0], env_values.get(AI_ENV_FIELDS[f][0], ''))
                      for f in spec.required}
            missing = [spec.labels.get(f, f) for f, v in merged.items() if not str(v).strip()]
            if missing:
                messages.error(request, f'{spec.label} was not made the active provider: '
                                        f'{", ".join(missing)} missing.')
            else:
                updates['LLM_PROVIDER'] = spec.key
        if updates:
            _write_ai_env(request, updates)
        return redirect('core:settings_ai_provider', provider=spec.slug)

    ctx = _ai_page_context(env_values)
    ctx.update(AI.screen_context(spec, heading=spec.label))
    return render(request, 'core/settings_ai.html', ctx)


@login_required
@user_passes_test(is_superuser)
@require_POST
def test_llm_connection(request):
    """Test LLM provider API connection."""
    from django.http import JsonResponse
    from docs.services.llm_providers import get_llm_provider
    import json

    try:
        data = json.loads(request.body)
        provider_name = data.get('provider', '').strip().lower()
        if not str(data.get('api_key') or '').strip():
            # The page never holds the saved key: test the saved one.
            data['api_key'] = _saved_ai_key(_LLM_PROVIDER_KEY_ENV.get(provider_name))

        if not provider_name:
            return JsonResponse({
                'success': False,
                'error': 'Provider name is required'
            }, status=400)

        # Build provider kwargs based on provider type
        provider_kwargs = {}

        if provider_name == 'anthropic':
            api_key = data.get('api_key', '').strip()
            model = data.get('model', 'claude-sonnet-4-5-20250929')
            if not api_key:
                return JsonResponse({
                    'success': False,
                    'error': 'Anthropic API key is required'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'model': model}

        elif provider_name == 'moonshot':
            api_key = data.get('api_key', '').strip()
            model = data.get('model', 'moonshot-v1-8k')
            if not api_key:
                return JsonResponse({
                    'success': False,
                    'error': 'Moonshot API key is required'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'model': model}

        elif provider_name == 'minimax':
            api_key = data.get('api_key', '').strip()
            group_id = data.get('group_id', '').strip()
            model = data.get('model', 'abab6.5-chat')
            if not api_key or not group_id:
                return JsonResponse({
                    'success': False,
                    'error': 'MiniMax requires both API key and Group ID'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'group_id': group_id, 'model': model}

        elif provider_name == 'minimax_coding':
            api_key = data.get('api_key', '').strip()
            model = data.get('model', 'MiniMax-M2.5')
            if not api_key:
                return JsonResponse({
                    'success': False,
                    'error': 'MiniMax Coding API key is required'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'model': model}

        elif provider_name == 'openai':
            api_key = data.get('api_key', '').strip()
            model = data.get('model', 'gpt-4o')
            if not api_key:
                return JsonResponse({
                    'success': False,
                    'error': 'OpenAI API key is required'
                }, status=400)
            provider_kwargs = {'api_key': api_key, 'model': model}

        elif provider_name == 'ollama':
            base_url = data.get('base_url', 'http://localhost:11434').strip()
            model = data.get('model', 'llama3.2').strip()
            provider_kwargs = {'base_url': base_url, 'model': model}

        else:
            return JsonResponse({
                'success': False,
                'error': f'Unknown provider: {provider_name}'
            }, status=400)

        # Get provider instance
        provider = get_llm_provider(provider_name, **provider_kwargs)
        if not provider:
            return JsonResponse({
                'success': False,
                'error': f'Failed to initialize provider: {provider_name}'
            }, status=500)

        # Test connection
        result = provider.test_connection()
        return JsonResponse(result)

    except json.JSONDecodeError:
        return JsonResponse({
            'success': False,
            'error': 'Invalid JSON in request body'
        }, status=400)
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'LLM connection test failed', log=logger)
        }, status=500)

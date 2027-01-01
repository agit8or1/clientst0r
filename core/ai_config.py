"""Provider keys and settings stored in the database (roadmap 59.25, 59.26).

The LLM provider, its API keys and models and the map / property data keys
used to be read from `.env` (which the settings page rewrote, then reloaded
the web workers). They are now fields of `SystemSetting`; the keys are
`EncryptedTextField`s sealed with the master key. Nothing here reads the
process environment.

Also here (59.26): the Mapbox and Bing Maps keys (same page), the Have I Been
Pwned key (Settings -> Security) and the browser push contact address (Service
Desk settings). The push key pair itself is the `psa.WebPushVapidKey` row.

`get(name)` takes the old variable name (`ANTHROPIC_API_KEY`, `CLAUDE_MODEL`,
...) so callers read as before. The stored value wins; when it is blank the
Django setting of the same name is used (empty in production, set only by
tests and development overrides), then the built-in default.

Values are read through `SystemSetting.get_settings_for_request()`, the
per-request copy, never a shared cache: decrypted keys stay in the process.
"""
from __future__ import annotations

from django.conf import settings as django_settings
from django.db import DatabaseError

# Old variable name -> SystemSetting field.
FIELDS = {
    'LLM_PROVIDER': 'llm_provider',
    'ANTHROPIC_API_KEY': 'anthropic_api_key',
    'CLAUDE_MODEL': 'claude_model',
    'MOONSHOT_API_KEY': 'moonshot_api_key',
    'MOONSHOT_MODEL': 'moonshot_model',
    'MINIMAX_API_KEY': 'minimax_api_key',
    'MINIMAX_GROUP_ID': 'minimax_group_id',
    'MINIMAX_MODEL': 'minimax_model',
    'MINIMAX_CODING_API_KEY': 'minimax_coding_api_key',
    'MINIMAX_CODING_MODEL': 'minimax_coding_model',
    'OPENAI_API_KEY': 'openai_api_key',
    'OPENAI_MODEL': 'openai_model',
    'OLLAMA_BASE_URL': 'ollama_base_url',
    'OLLAMA_MODEL': 'ollama_model',
    'GOOGLE_MAPS_API_KEY': 'google_maps_api_key',
    'REGRID_API_KEY': 'regrid_api_key',
    'ATTOM_API_KEY': 'attom_api_key',
    'MAPBOX_ACCESS_TOKEN': 'mapbox_access_token',
    'BING_MAPS_API_KEY': 'bing_maps_api_key',
    'HIBP_API_KEY': 'hibp_api_key',
    'WEBPUSH_VAPID_SUBJECT': 'webpush_vapid_subject',
}

# Encrypted in the database; never shown, logged or audited by value.
SECRETS = frozenset(n for n in FIELDS if n.endswith(('_API_KEY', '_ACCESS_TOKEN')))
SECRET_FIELDS = frozenset(FIELDS[n] for n in SECRETS)

DEFAULTS = {
    'LLM_PROVIDER': 'anthropic',
    'CLAUDE_MODEL': 'claude-sonnet-4-5-20250929',
    'MOONSHOT_MODEL': 'moonshot-v1-8k',
    'MINIMAX_MODEL': 'abab6.5-chat',
    'MINIMAX_CODING_MODEL': 'MiniMax-M2.5',
    'OPENAI_MODEL': 'gpt-4o',
    'OLLAMA_BASE_URL': 'http://localhost:11434',
    'OLLAMA_MODEL': 'llama3.2',
}


def _row():
    try:
        from core.models import SystemSetting
        return SystemSetting.get_settings_for_request()
    except (DatabaseError, LookupError):  # before migrate, or the app registry is not ready
        return None


def stored(name) -> str:
    """The value saved in the database ('' when none)."""
    row = _row()
    return str(getattr(row, FIELDS[name], '') or '') if row is not None else ''


def get(name, default=None) -> str:
    """Stored value, else the Django setting override, else `default`, else the built-in default."""
    value = stored(name)
    if value:
        return value
    override = getattr(django_settings, name, '')
    if override:
        return str(override)
    if default is not None:
        return default
    return DEFAULTS.get(name, '')


def configured(name) -> bool:
    return bool(get(name, ''))

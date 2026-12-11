"""Production refuses to start with a missing, placeholder or weak secret.

config/settings.py already stops when SECRET_KEY, API_KEY_SECRET or APP_MASTER_KEY is absent with DEBUG off.
A value copied unchanged from .env.example (or from documentation), a very short value, or one secret reused
for another purpose is just as unsafe -- anyone can read the placeholder -- so it fails the same way, with a
message that says which variable to replace and how to generate a value. Nothing is logged or printed about
the values themselves.
"""
from __future__ import annotations

MIN_LENGTH = 32
# Fragments of the placeholders shipped in .env.example and the docs, plus Django's insecure development prefix.
PLACEHOLDER_MARKERS = ('replace-me', 'replace_me', 'change-me', 'change_me', 'changeme', 'your-secret',
                       'your_secret', 'django-insecure', 'placeholder', 'example-key', 'secret-key-here')
GENERATE = 'python3 -c "import secrets; print(secrets.token_urlsafe(50))"'


class InsecureSecret(ValueError):
    pass


def problems(name: str, value: str | None) -> list[str]:
    value = value or ''
    out = []
    lowered = value.lower()
    if any(m in lowered for m in PLACEHOLDER_MARKERS):
        out.append(f'{name} is still a placeholder value')
    elif len(value) < MIN_LENGTH:
        out.append(f'{name} is shorter than {MIN_LENGTH} characters')
    elif len(set(value)) < 8:
        out.append(f'{name} has too few distinct characters to be random')
    return out


def check_production_secrets(secret_key: str, api_key_secret: str, app_master_key: str = '',
                             debug: bool = False, ai_gateway: bool = False) -> None:
    """Raise InsecureSecret (a ValueError, like the existing missing-secret checks) when production would run
    on a guessable or reused secret. DEBUG installs and the AI gateway worker (which gets throwaway per-process
    values and no master key) are not checked."""
    if debug or ai_gateway:
        return
    found = problems('SECRET_KEY', secret_key) + problems('API_KEY_SECRET', api_key_secret)
    if secret_key and api_key_secret and secret_key == api_key_secret:
        found.append('API_KEY_SECRET must differ from SECRET_KEY')
    if app_master_key and any(m in app_master_key.lower() for m in PLACEHOLDER_MARKERS):
        found.append('APP_MASTER_KEY is still a placeholder value')
    if found:
        raise InsecureSecret('Refusing to start in production: ' + '; '.join(found) + '. Set a new random value '
                             f'in .env (for example: {GENERATE}; APP_MASTER_KEY: base64 of 32 random bytes) '
                             'and restart. Changing SECRET_KEY signs everyone out; changing API_KEY_SECRET '
                             'invalidates issued API keys; never change APP_MASTER_KEY without '
                             '`manage.py rotate_encryption_key`.')

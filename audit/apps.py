import logging

from django.apps import AppConfig


class SecretLogFilter(logging.Filter):
    """Masks API keys, bearer credentials and private keys in log lines
    (roadmap 117.9): a key pasted into an error message or a third-party
    library's debug output never reaches the log files in plaintext."""

    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:
            return True
        from .redaction import redact_text
        cleaned = redact_text(message)
        if cleaned != message:
            record.msg, record.args = cleaned, ()
        return True


def install_log_filter():
    """Attach SecretLogFilter to every handler configured so far."""
    handlers = set(logging.root.handlers)
    for logger in list(logging.root.manager.loggerDict.values()):
        handlers.update(getattr(logger, 'handlers', []) or [])
    for handler in handlers:
        if not any(isinstance(f, SecretLogFilter) for f in handler.filters):
            handler.addFilter(SecretLogFilter())


class AuditConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'audit'
    verbose_name = 'Audit'

    def ready(self):
        install_log_filter()
        from django.contrib.auth.signals import user_login_failed

        from .middleware import note_failed_sign_in
        user_login_failed.connect(note_failed_sign_in, dispatch_uid='audit.note_failed_sign_in')

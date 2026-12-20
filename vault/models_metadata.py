"""Sensitive metadata policy and its model field — roadmap 151.17 (see vault.metadata)."""
from django import forms
from django.conf import settings
from django.core.validators import MaxLengthValidator
from django.db import models


class VaultMetadataPolicy(models.Model):
    """Install-wide (one row, pk=1): which ``vault.Password`` metadata columns
    are stored encrypted from now on. Off by default; existing rows are
    converted by ``manage.py vault_protect_metadata``."""
    notes_encrypted = models.BooleanField(default=False)
    encrypted_fields = models.JSONField(default=list, blank=True,
                                        help_text='Indexed metadata stored encrypted with a blind index.')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'vault_metadata_policy'

    def __str__(self):
        return 'Vault metadata protection policy'


class MetadataTextField(models.TextField):
    """Metadata that the policy may store encrypted (151.17).

    The attribute is always the clear value. Writes (save, ``update()``,
    ``bulk_update``) seal it when ``vault.metadata`` says the column is encrypted
    now; reads open sealed values and pass clear ones through, so mixed rows
    (before / after the conversion command) both read correctly. Lookups are not
    sealed (``get_prep_value`` is untouched), so ``filter(username='')`` keeps
    working; searching an encrypted column goes through ``vault.metadata.search_q``.

    ``form_max_length`` keeps the form / API limit of the old CharField while the
    column itself is TEXT (a ciphertext is longer than its value)."""

    def __init__(self, *args, form_max_length=None, **kwargs):
        self.form_max_length = form_max_length
        if form_max_length:
            kwargs.setdefault('validators', [MaxLengthValidator(form_max_length)])
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.form_max_length:
            kwargs['form_max_length'] = self.form_max_length
            if kwargs.get('validators') and len(kwargs['validators']) == 1 and \
                    isinstance(kwargs['validators'][0], MaxLengthValidator):
                kwargs.pop('validators')
        return name, path, args, kwargs

    def from_db_value(self, value, expression, connection):
        from vault import secret_fields as sf
        if value and sf.is_sealed(value):
            try:
                return sf.unseal(value, self._aad())
            except sf.SecretFieldError:
                return value  # never overwrite what cannot be read
        return value

    def _aad(self):
        from vault.metadata import aad_for
        return aad_for(self.name)

    def _sealed_for_storage(self, value):
        from vault import metadata
        from vault import secret_fields as sf
        if not value or not isinstance(value, str) or sf.is_sealed(value):
            return value
        if metadata.is_encrypted(self.name):
            return sf.seal(value, self._aad())
        return value

    def get_db_prep_save(self, value, connection):
        return super().get_db_prep_save(self._sealed_for_storage(value), connection)

    def value_to_string(self, obj):
        return self._sealed_for_storage(self.value_from_object(obj))

    def formfield(self, **kwargs):
        if self.form_max_length:
            kwargs.setdefault('max_length', self.form_max_length)
            kwargs.setdefault('widget', forms.TextInput)
            return models.Field.formfield(self, form_class=forms.CharField, **kwargs)
        return super().formfield(**kwargs)

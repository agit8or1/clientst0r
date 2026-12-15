"""Stored values of secret columns, read and compared without the field converters.

The vault conversion and rollback tooling (vault.crypto.jobs, vault.migration_tools,
vault.secret_fields_v3) has to see what a secret column holds *as stored*: an
EncryptedTextField decrypts on load and encrypts on save, so a plain queryset would
hand back plaintext or re-encrypt a value that is already sealed.

These helpers used to be hand-written SQL with quoted identifiers. They are now
ORM expressions (audit 2026-12-15, scanner diagnostics B608/B610/S608/S610):

* ``raw(name)`` is the column of model field ``name`` typed as a plain TextField.
  It compiles to the bare (alias-qualified, quoted) column, and because its
  output field is a TextField, neither the encrypted field's ``from_db_value``
  nor its ``get_db_prep_value`` runs: reads return the stored text and lookups
  compare against the stored text.
* Field names are resolved by the ORM against the model's own fields; anything
  else raises ``FieldError`` (``column_field`` maps a database column name to its
  field and refuses unknown columns), so no identifier from data ever reaches SQL.
* Every value is a bound parameter.
"""
from __future__ import annotations

from django.core.exceptions import FieldDoesNotExist
from django.db.models import ExpressionWrapper, F, Q, TextField, Value

RAW_PREFIX = '_raw_'


def raw(name: str) -> ExpressionWrapper:
    """Field `name`'s column as stored (no field converters)."""
    return ExpressionWrapper(F(name), output_field=TextField())


def column_field(model, column: str) -> str:
    """The name of the concrete field of `model` stored in `column`; FieldDoesNotExist otherwise."""
    for f in model._meta.concrete_fields:
        if f.column == column:
            return f.name
    raise FieldDoesNotExist(f'{model._meta.label} has no column {column!r}')


def _aliases(names):
    return {f'{RAW_PREFIX}{i}': raw(n) for i, n in enumerate(names)}


def rows(qs, names, limit=None):
    """[(pk, raw value of each field in `names`...)] of `qs`, in the order of
    `qs`, at most `limit` rows."""
    names = list(names)
    al = _aliases(names)
    out = qs.annotate(**al).values_list('pk', *al.keys())
    if limit is not None:
        out = out[:int(limit)]
    return list(out)


def stored_equals(qs, values: dict):
    """`qs` narrowed to rows whose fields hold exactly `values` as stored
    ({field name: raw value or None for NULL})."""
    names = list(values)
    al = _aliases(names)
    cond = Q()
    for (alias, _expr), name in zip(al.items(), names):
        v = values[name]
        cond &= Q(**{f'{alias}__isnull': True}) if v is None else Q(**{alias: v})
    return qs.alias(**al).filter(cond)


def set_stored(model, pk, name: str, old, new) -> int:
    """Compare-and-set of one column: writes `new` as stored text where the row
    `pk` still holds `old`. Returns the number of rows changed (0 or 1)."""
    qs = stored_equals(model._base_manager.filter(pk=pk), {name: old})
    return qs.update(**{name: Value(new, output_field=TextField())})


def stored_value(model, pk, name: str):
    """The stored value of field `name` of row `pk` (None when there is no row)."""
    got = rows(model._base_manager.filter(pk=pk), [name])
    return got[0][1] if got else None

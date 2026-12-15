"""Lossless JSON encoding of the scoring engine's inputs and model (118.18).

An assessment snapshot keeps the exact `AssessmentInputs` and `ScoringModel`
the engine scored, so the assessment can be computed again as it was at the
time (`decode` then `scoring.compute`) and two snapshots can be compared with
`scoring.compare` (methodology change vs posture change).

Format: a dataclass is ``{"__dc__": <name>, <field>: <value>, ...}`` with
fields equal to their default left out (the decoder restores them); a
datetime is ``{"__dt__": <ISO 8601>}``, a date ``{"__d__": ...}``. Lists are
decoded as tuples (every sequence in the engine dataclasses is a tuple). The
mappings of a ScoringModel are restored read-only, as the engine builds them.

`pack` / `unpack` add zlib + base64 around the JSON, which keeps a snapshot of
a large customer (hundreds of control rows) small.
"""
from __future__ import annotations

import base64
import dataclasses
import json
import zlib
from datetime import date, datetime
from types import MappingProxyType

from . import scoring
from .scoring import config as scoring_config
from .scoring import inputs as scoring_inputs

FORMAT = 1
LEGACY_MODEL_VERSION = 'tea-2026.1'
WEIGHTED_MODEL_VERSION = 'tea-2026.2'   # 119.11: before the contextual method (tea-2026.3)

_CLASSES = {cls.__name__: cls for cls in (
    scoring_inputs.AssessmentInputs, scoring_inputs.CustomerProfile, scoring_inputs.Scope,
    scoring_inputs.CategoryApplicability, scoring_inputs.ControlResult, scoring_inputs.Finding,
    scoring_inputs.Incident, scoring_inputs.ThreatIntelMatch, scoring_inputs.ScoreAdjustment,
    scoring_config.ScoringModel, scoring_config.OverrideRule,
)}
_READ_ONLY_MAPPINGS = (scoring_config.ScoringModel,)


def _default(f):
    if f.default is not dataclasses.MISSING:
        return f.default
    if f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
        return f.default_factory()  # type: ignore[misc]
    return dataclasses.MISSING


def encode(value):
    """Plain JSON-safe data for an engine dataclass (recursively)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        name = type(value).__name__
        if name not in _CLASSES:
            raise TypeError(f'{name} is not an engine dataclass')
        out = {'__dc__': name}
        for f in dataclasses.fields(value):
            v = getattr(value, f.name)
            d = _default(f)
            # 119.11: a model's version is always written, so a later default never relabels it.
            if d is not dataclasses.MISSING and _same(v, d) and not (name == 'ScoringModel' and f.name == 'version'):
                continue
            out[f.name] = encode(v)
        return out
    if isinstance(value, datetime):
        return {'__dt__': value.isoformat()}
    if isinstance(value, date):
        return {'__d__': value.isoformat()}
    if isinstance(value, (MappingProxyType, dict)):
        for k in value:
            if not isinstance(k, str):
                raise TypeError('only text keys can be encoded')
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, frozenset, set)):
        items = sorted(value) if isinstance(value, (frozenset, set)) else value
        return [encode(v) for v in items]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f'cannot encode {type(value).__name__}')


def _same(a, b):
    try:
        return type(a) is type(b) and a == b or (isinstance(a, (dict, MappingProxyType))
                                                 and isinstance(b, (dict, MappingProxyType)) and dict(a) == dict(b))
    except Exception:  # noqa: BLE001 - incomparable values are simply kept
        return False


def decode(data):
    """The engine dataclass (or value) `encode` produced."""
    if isinstance(data, dict):
        if '__dt__' in data:
            return datetime.fromisoformat(data['__dt__'])
        if '__d__' in data:
            return date.fromisoformat(data['__d__'])
        if '__dc__' in data:
            cls = _CLASSES[data['__dc__']]
            kwargs = {}
            if cls is scoring_config.ScoringModel and 'version' not in data:
                # 119.11: written before versions were always kept, i.e. under the tea-2026.1 default, whose
                # threat intelligence method was 'legacy' (reproduced exactly).
                data = dict(data, version=LEGACY_MODEL_VERSION)
                data.setdefault('intel_method', 'legacy')
            elif cls is scoring_config.ScoringModel and data.get('version') == LEGACY_MODEL_VERSION:
                data = dict(data)
                data.setdefault('intel_method', 'legacy')
            elif cls is scoring_config.ScoringModel and data.get('version') == WEIGHTED_MODEL_VERSION:
                # tea-2026.2 left out intel_method while it equalled that default ('weighted').
                data = dict(data)
                data.setdefault('intel_method', 'weighted')
            for f in dataclasses.fields(cls):
                if f.name not in data:
                    continue
                v = decode(data[f.name])
                if cls in _READ_ONLY_MAPPINGS and isinstance(v, dict):
                    v = MappingProxyType(v)
                kwargs[f.name] = v
            return cls(**kwargs)
        return {k: decode(v) for k, v in data.items()}
    if isinstance(data, list):
        return tuple(decode(v) for v in data)
    return data


def pack(value) -> str:
    """Compressed text form of `encode(value)`."""
    blob = json.dumps(encode(value), sort_keys=True, separators=(',', ':')).encode('utf-8')
    return base64.b64encode(zlib.compress(blob, 9)).decode('ascii')


def unpack(text: str):
    return decode(json.loads(zlib.decompress(base64.b64decode(text.encode('ascii'))).decode('utf-8')))


def engine_payload(result):
    """The reproducible part of a snapshot payload from an engine result
    (which keeps its inputs, including any AI adjustment, and its model)."""
    return {'format': FORMAT, 'inputs': pack(result.inputs), 'model': pack(result.model),
            'inputs_hash': scoring.inputs_fingerprint(result.inputs)}


def reproduce(engine):
    """compute() the stored inputs under the stored model again."""
    if not engine or engine.get('format') != FORMAT:
        raise ValueError('This snapshot has no reproducible engine payload.')
    inputs = unpack(engine['inputs'])
    model = unpack(engine['model'])
    return scoring.compute(inputs, model, explain=False)

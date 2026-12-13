"""Generic connectors and the import builder (Phase 119; spec section 5).

* 119.20 (import builder): `files`, `mapping`, `transforms` - file imports,
  the mapping wizard and the fixed list of safe transforms.
* 119.21 (REST pull and webhook receivers): `rest` - administrator-defined
  read-only REST pulls (URL, authentication, pagination, JSON path
  extraction) through the 119.4 safe client; `webhook` - signed inbound
  deliveries (HMAC, timestamp and replay window, size cap, rate limit, audit
  trail); `schedule` - the run lifecycle, scheduled synchronization and the
  delivery of mapped records to the inventory writer (119.5).

Every connector is read-only and off by default (`ConnectorDefinition.enabled`
plus the "Integration adapters" switch under "Threat intelligence").
"""

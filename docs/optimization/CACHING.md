# Cache review: tenant and permission boundaries (153.80, 117.146)

Workstream W5 of the Platform optimization program (roadmap Phase 153). Review date 2026-12-18, base commit
`69be7e26d` (branch `dev/opt-runtime`). Every cache in production code was found by
`core/tests/cache_scan.py` (AST of every git-tracked production `.py` file: Django cache call sites, module-level
cache stores, `functools.lru_cache`) and read by hand. Findings use the `CACHE-NN` series.

## How the caches are built

- `default` is `LocMemCache` (`config/settings.py`): **one store per worker process**, 300 s default TTL,
  10,000 entries. A `cache.delete()` in one worker does not reach the others; their copy lives until its TTL.
- `ratelimit` is a `FileBasedCache` in a private 0700 directory shared by every worker (falls back to the
  default store under `manage.py test` or when the directory is unusable). `core.proxy_headers.shared_counter_cache()`
  returns it. Counters and anything that must be seen by the next request on another worker belong there.
- In-process memos (`core.nav_cache`, `accounts.access_groups`, `integrations.presence`, `core.menu_links`) key on
  `accounts.authz_cache.local_generation()` (bumped in this process by every access change) **and**
  `shared_generation()` (the `accounts.AuthzGeneration` row, read once per request), so an access change in any
  worker is seen by the next request.

## The automated check (117.146)

`core/tests/test_cache_boundaries.py::CacheInventoryTests`:

1. every shared-cache call site (`path::function`), module-level store and `lru_cache` must be classified in the
   test with what it holds (a new or moved cache fails until classified; a stale entry fails);
2. a site classified customer-, user- or user+customer-scoped must build its key from the customer and/or user —
   checked on the key expression's AST, followed through local names, module constants and same-module key
   builders (`_cache_key`, `_key`, …);
3. a site classified install-wide may not read the viewer's customer context (`current_organization`,
   `viewer_client_scope`, `org_ids`, …) in the same function unless it is listed `global-reviewed` with the reason;
4. no `lru_cache` takes a request, user or customer parameter (it would live for the process);
5. the detector itself is tested on a key without and with the organization.

Runtime isolation tests (two customers / two viewers never see each other's cached value):

| Cache | Test |
|---|---|
| Business Overview metrics (`executive.metrics._collect`) | `executive/tests.py::CachePermissionBoundaryTests` (new), `::…test_cache_is_per_scope` (existing) |
| Navigation bell counts (`core.notifications._counts`) | `core/tests/test_cache_boundaries.py::NotificationCountIsolationTests` (new) |
| Integration strip / Connected services (`integrations.status_strip`) | `core/tests/test_dashboard_perf.py::CachedDataIsolationTests` (existing), `core/tests/test_cache_boundaries.py::StatusStripCrossWorkerTests` (new) |
| RMM presence per customer (`integrations.presence`) | `core/tests/test_cache_boundaries.py::PresenceIsolationTests` (new) |
| Threat intelligence dashboard (`threat_exposure.ti_cache`) | `threat_exposure/tests/test_ti_remainders.py` (existing: another viewer scope recomputes) |
| Navigation gate decisions and sidebar HTML (`core.nav_cache`) | `core/tests/test_nav_cache.py::NavCacheTests` (existing) |
| AI request and spend caps (`core.ai_abuse_control`) | `core/tests/test_cache_boundaries.py::AICountersSharedTests` (new), `core/tests/test_ai_gate.py` (existing) |
| Dashboard figure of a large billing queue (`psa.billing.queue.dashboard_figure`, 5 minutes) | `psa/tests/test_billing_queue_complete_102_18.py::DashboardFigureTests` (new) |
| Vault extension nonce (`vault.extension_views`) | `vault/tests_fa_vault.py::ExtensionNonceAcrossWorkersTests` (new) |

## Findings

| ID | Cache | Finding | Severity | Status | Test (fails on the old code) |
|---|---|---|---|---|---|
| CACHE-01 | `executive/metrics.py` `_cache_key`, `providers.CriticalIssues` | **Permission leak.** The "Critical customer issues" card reads open security incidents through a second permission (`scope.other('security_alerts_view')`), but its cache key held only the `tickets_view` scope. A viewer without `security_alerts_view` and with the same ticket scope was served, for up to 300 s, the card cached for a viewer with it: incident titles, customers and count. Fixed: providers declare `related_permissions`; the key holds each one's allowed flag and customer scope; a test fails when a provider calls `scope.other()` for a permission it does not declare | High | fixed | `executive/tests.py::CachePermissionBoundaryTests` (old code: the limited viewer got `cached=True` and 2 instead of 1) |
| CACHE-02 | `core/notifications.py` `_counts` | Key held user, customer, switches and `authz_cache.generation()` — the per-process cache's copy. A role, membership or scope change made in another worker was not seen for up to 60 s (counts of the old access). Key now also holds `shared_generation(request)` (already read once per request by the navigation) | Medium | fixed | `core/tests/test_cache_boundaries.py::NotificationCountIsolationTests::test_a_change_in_another_worker_drops_the_counts` |
| CACHE-03 | `integrations/status_strip.py` `_cache_key` | Same as CACHE-02 with `local_generation()` (20 s TTL): connections of revoked access shown up to 20 s on other workers. Key now holds the shared generation | Low | fixed | `core/tests/test_cache_boundaries.py::StatusStripCrossWorkerTests` |
| CACHE-04 | `core/ai_abuse_control.py` | The daily AI request and spend caps counted in the per-process default cache: each worker counted on its own, so a cap was multiplied by the number of workers. Now in the shared counter cache, keys unchanged (per user, per customer) | Medium | fixed | `core/tests/test_cache_boundaries.py::AICountersSharedTests` |
| CACHE-05 | `vault/extension_views.py` `verify_master_nonce` / `verify_master` | The browser extension's verification nonce was stored in the per-process cache: the POST that redeems it was refused (`nonce_invalid`) whenever it reached another worker than the GET. Now in the shared store | Medium | fixed | `vault/tests_fa_vault.py::ExtensionNonceAcrossWorkersTests` |
| CACHE-06 | `core/ai_abuse_control.py` | Counters are read then written (`get` + `set`), not atomic: two concurrent AI requests can count once. Bounded by the request rate; spend is a Decimal (no `incr`). Now `core.shared_counter.add_amount`: read and write under an exclusive per-key `flock` in the counter cache's private directory (153.84). Six forked processes × 150 updates: 900 of 900 counted (357 without the lock). The check before a request and the count after it are still two steps, so concurrent requests at the cap can each pass | Low | fixed | `core/tests/test_shared_counter.py::SharedFileCounterTests` |
| CACHE-07 | `connect/ratelimit.py`, `api_access/enforce.py` `check_limits`, `office/providers/onlyoffice/callback.py` `rate_limited`, `core/csp_views.py` `_over_limit` | Rate counters in the per-process default cache (documented in their docstrings): an effective limit is the configured one times the worker count. The settings comment for `ratelimit` states counters must be shared. Now in the shared counter store, counted with `core.shared_counter.hit` (atomic between workers, window fixed by its first hit; 153.84): a limit is the configured one, no longer times the worker count | Low | fixed | `core/tests/test_shared_counter.py::SharedFileCounterTests` |
| CACHE-08 | `psa/ticket_filters.py`, `core/app_switcher.py`, `core/security_policy.py`, `assets/templatetags/asset_tags.py`, `office/providers/collabora/discovery.py` | Invalidation by signal + `cache.delete` reaches only the worker that saved; other workers keep the old value until the TTL (60 s, 30 s, 30 s, 60 s, discovery TTL). None of these holds customer-scoped data; the security policy values (password length, lockout) can lag 30 s on other workers | Low | accepted (bounded by TTL) | — |
| CACHE-09 | every compute-on-miss cache | No stampede protection: concurrent misses compute in parallel. Measured cost of the most expensive (executive card, TI overview) is one page's queries; with per-process caches the worst case is one computation per worker per TTL | Low | accepted | — |

No decrypted vault secret is in any shared cache: the vault's caches are the record-key memo on the model
instance (`_envelope_dek_cache`, one request), unwrapped customer keys for 60 s in process memory
(`vault/crypto/keys.py` `_KEK_CACHE`, keyed by key row, root kid and wrapped value) and the root key file per stat
signature (`vault/keystore.py`). The HIBP cache holds the public range response for a five-character SHA-1 prefix,
never a password or full hash.

## Inventory

TTL in seconds; "per process" = LocMem default or module memory. Owner = the module that writes the entry.

### Customer- or user-scoped

| Owner | Key composition | Data | Invalidation | TTL | Stampede |
|---|---|---|---|---|---|
| `executive/metrics.py` `_collect` | sha256(version, kind, provider, permission, customer scope, related permissions' scopes, filters) | metric card result | none (data changes show after TTL); scope read fresh per request | 300 | compute on miss |
| `threat_exposure/ti_cache.py` `cached` | prefix, data generation (DB row), name, hash of the viewer's exact customer set, parts | TI dashboard aggregates | `bump()` after every ingest (all workers through the DB row) | module setting, ≤ 3600, 0 = off | compute on miss |
| `core/notifications.py` `_counts` | user, join time, selected customer, PSA / secure-notes switches, generation, shared generation | bell counts | access generation (local + shared) | 60 | compute on miss |
| `integrations/status_strip.py` `all_items` | user, selected customer, local + shared generation | connections the user may see | `invalidate(request)` after a retry; generations | 20 | compute on miss |
| `integrations/dashboard_more.py` `items` | user, selected customer, local + shared generation (`status_strip._cache_key`, prefix `services-more:`) | configured install-wide service tiles of the Connected services widget (152.80), Global View only | generations; TTL | 20 | compute on miss |
| `core/ai_abuse_control.py` | `ai_requests_user_<id>_today`, `ai_requests_org_<id>_today`, `ai_spend_*` | counters | expiry | 86400 (refreshed on write) | n/a |
| `core/readiness.py` `default_password_in_use` | `readiness:defpw:<user id>` + password-hash fingerprint in the value | boolean | fingerprint mismatch | 3600 | n/a |
| `vault/policy.py` `audit_denial` | user, credential type and id, code | fold flag | expiry | 60 | n/a |
| `core/nav_cache.py` `_store` / `_html_store` (per process) | context fingerprint (user, join time, flags, profile, selected customer, switches) + generations / every template value | gate booleans / sidebar HTML | generations; TTL; LRU | 30 / LRU 512 | n/a |
| `accounts/access_groups.py` `_grants_store` (per process) | user id, local + shared generation | access-group grants | generations | 30 | n/a |
| `integrations/presence.py` `_store` (per process) | local + shared generation, customer id | boolean | generations | 30 | n/a |

### Install-wide, per row or external

| Owner | Key | Data | Invalidation | TTL |
|---|---|---|---|---|
| `accounts/authz_cache.py` | `authz:generation` | counter | — | none |
| `psa/ticket_filters.py` | `psa:tf:owners/teams/agroups` | option names for MSP staff | signals (this worker) | 60 |
| `core/app_switcher.py` | `core.app_switcher.facts.v1` | connection facts, filtered per viewer after read | signals (this worker) | 30 |
| `core/security_policy.py` | `core:security_policy:saved:v1` | password / lockout settings | settings save (this worker) | 30 |
| `assets/templatetags/asset_tags.py` | `asset_custom_type_icons` | icons of install-wide asset types | type save / delete (this worker) | 60 |
| `core/views/pages.py` `about` | `about_page_equipment_stats` | catalogue counts | — | 3600 |
| `core/management/commands/check_updates.py` | `system_update_check` | release check | `force_restart_services` | 3600 |
| `hardware/matching.py` | `hw-match-index-v2-<newest updated_at>` | catalogue match index | key changes with the newest model | 3600 |
| `integrations/providers/autotask.py` | `…ticket_status_labels:<connection>` | vendor picklist | — | 3600 |
| `office/providers/collabora/discovery.py` | `office:collabora:discovery:<hash of server URLs>` | discovery XML | `forget()` | setting |
| `oidc_sso/discovery.py` | `oidc_sso:<provider>:<issuer hash>:meta/jwks` | IdP metadata and public keys | `forget()`, one refetch per 30 s | 3600 |
| `customer360/domain_discovery.py` | `c360:rdap:bootstrap:v1` | IANA RDAP table | — | 86400 |
| `core/geoip_db.py` | `geoip:remote:<ip>` | public GeoIP answer | — | 86400 / 300 |
| `locations/services/{geocoding,municipal_data,property_data}.py` | address or point | public geodata | — | 30 d / 7 d / 7 d |
| `vault/breach_checker.py` | `hibp_check_<5-char prefix>` | public HIBP range | — | 86400 |
| `vault/extension_views.py` | `extension_master_nonce:<token id>` (shared store) | one-time nonce | read once, deleted | 60 |
| cool-downs and locks: `customer360` domain / hostname checks, `integrations/health_overview.py` retry lock, `psa/workflow_runs.py` prune, `security_alerts` auto-ticket cap, `connect` binding / refused flags | per row / per source | flags | expiry | 60-3600 |
| counters: `api_access/enforce.py`, `connect/ratelimit.py`, `connect/denials.py`, `core/csp_views.py`, `office` callback, `core/securenotes_views.py` (shared store) | per IP / surface / session / note | counters or audit row ids | expiry | 60-3600 |
| module memos: `api_access/policy.py`, `core/maintenance.py`, `core/menu_links.py`, `core/guides.py`, `core/dashboard_views.py`, `psa/sla_forecast.py` (install-wide median handling time), `threat_exposure/catalog/resolver.py`, `vault/classification.py`, `vault/policy_state.py`, `accounts/azure_auth.py`, `connect/client.py` (outbound tokens per connection) | config, files, public data | — | their own signals / file times / TTL | — |
| `lru_cache`: source ASTs, schema files, prompt hashes, static integrity, pool classes, upgrade compatibility | — | — | process lifetime | — |

Not counted as caches: per-request memos (`accounts.authz_cache` memo, `tech_access.request_cache`, request
attributes), per-call dicts (`docs/services/link_check.py`, `service_intelligence` `cache` parameters,
`psa/sla_calendar.py` instance memo), `@cached_property` on instances, and the update channel's ETag file
(`core/upgrade/discovery.py`). Module `_state` dicts holding install-wide configuration (`psa/sla_calendar.py`,
`connect/source_policy.py`, `core/client_ip.py`) are not matched by the scanner's name rule; they were read and hold
no customer data.

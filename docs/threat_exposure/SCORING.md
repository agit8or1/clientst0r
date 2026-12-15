# Threat & Exposure Assessment — scoring engine (118.3)

The scoring engine turns a customer's assessment answers into four measures, per-category and per-service scores,
critical overrides and a "Why this score?" explanation. It is the only place a Threat & Exposure number is
calculated. Package: `threat_exposure/scoring/` (pure Python; no Django models, no database, no clock).

**Direction: higher score = higher risk.** 0 is minimal identified risk, 100 is maximum assessed risk. A lower
score is an improvement, a higher score is a deterioration. Nothing in the engine, its outputs or its helpers
inverts this.

Contents: [Measures](#the-four-measures) · [Inputs](#inputs) · [Control credit](#control-credit) ·
[Cell formula](#cell-formula-one-category-on-one-scope) · [Concentration](#concentration-a-critical-system-is-not-diluted) ·
[Overall](#overall-score) · [Findings](#findings-and-de-duplication) · [Unknown and insufficient data](#unknown-insufficient-data-and-provisional-scores) ·
[Overrides](#critical-overrides) · [Provenance](#provenance-ai-suggested-and-customer-reported-answers) ·
[AI score adjustment](#ai-score-adjustment-optional-ai) · [Versioning and compare](#model-versioning-and-compare) ·
[What-if](#what-if-projection) · [Explanation](#why-this-score) · [ACME example](#worked-example-acme-corporation) ·
[API](#public-api) · [Tests](#tests)

## The four measures

| Measure | Meaning | Range | Better is |
|---|---|---|---|
| **Residual risk** (primary) | Risk remaining after applicable, effective safeguards | 0–100 | lower |
| **Inherent risk** | Exposure × business impact × likelihood, before safeguards | 0–100 | lower |
| **Assessment completeness** | Share of the applicable assessment that is answered | 0–100 % | higher |
| **Evidence confidence** | Quality, provenance and freshness of the evidence | 0–100 % | higher |

Risk scores and the two percentages are never combined. Bands for risk scores:

| Score | Band | Colour (UI) |
|---|---|---|
| 0–19 | Minimal | green |
| 20–34 | Low | light green |
| 35–49 | Moderate | yellow |
| 50–69 | Elevated | orange |
| 70–84 | High | red |
| 85–100 | Critical | dark red |
| — | Insufficient data | neutral grey |
| — | Not applicable | muted grey |

Scores are rounded half-up to integers (19.5 → 20 → Low). Thresholds are configurable
(`ScoringModel.band_thresholds`).

## Inputs

All inputs are frozen dataclasses (`threat_exposure/scoring/inputs.py`):

- `CustomerProfile` — industry, template, business impact, data sensitivity, criticality (levels 1–5), the
  exposure used for customer-wide controls, and the provenance of the profile answers.
- `Scope` — an asset, external service, location, network or tenant: criticality, exposure
  (`internet_facing`, `partner`, `remote_access`, `internal`, `isolated`), the purpose of public access
  (`worldwide_public`, `customer_facing`, `employee_only`, `partner_only`, `vendor_access`), data sensitivity and
  dependency count.
- `ControlResult` — one control on one scope (or customer-wide when `scope_id` is None): one of the 12 control
  states, importance, coverage numerator and denominator, enforcement (`enforced` / `enrolled_only` /
  `available_only`), protection-ladder flags, evidence confidence, source, age or `observed_at`, freshness limit,
  `source_connected`, compensating flag, accepted-risk flag (or the `accepted_risk` state with `underlying_state`),
  N/A justification, provenance and an optional critical-override key.
- `Finding` — severity, category, scope, dedup key, status, accepted flag, known-exploited flag, override key.
- `Incident` — scope, severity, status (`active`, `contained`, `resolved`), confirmed compromise.
- `ThreatIntelMatch` — advisory, scope, status (confirmed affected, potentially affected, version unknown, patch
  status unknown, mitigated, remediated, not affected, requires verification), known exploited.
- `CategoryApplicability` — marks a whole category not applicable, with a justification.
- `AssessmentInputs` — all of the above plus the template's expected control count per category, `as_of` (the time
  used for evidence age; the engine never reads the clock) and an optional AI `ScoreAdjustment`.

The model (`ScoringModel`, `threat_exposure/scoring/config.py`) holds every weight, credit, threshold and rule and
has a `version`. `ScoringModel.validate()` refuses configurations that would break an engine guarantee (for example
a compensating credit equal to full credit, or enrollment-only earning full credit).

## Control credit

Each applicable control earns a **credit** between 0 (no protection) and 1 (fully effective). Its **gap** is
`1 − credit`.

| State | Default credit | Notes |
|---|---|---|
| Verified effective | 1.00 | |
| Enabled but unverified | 0.60 | also the cap for unconfirmed provenance |
| Partially implemented | 0.50 | with coverage numbers: `1.00 × coverage` |
| Monitoring only | 0.25 | |
| Misconfigured | 0.10 | confirmed failing |
| Missing | 0.00 | confirmed failing |
| Failed | 0.00 | confirmed failing |
| Stale | 0.20 | never above the credit the original state would have earned |
| Compensating control | 0.50 | `ScoringModel.compensating_credit`, configurable, always below 1 |
| Unknown | mode-dependent | pessimistic 0.00, **conservative 0.15 (default)**, neutral 0.50 |
| Not applicable | excluded | needs a justification, otherwise treated as Unknown and reported |
| Accepted risk | the underlying state | acceptance is a label; Missing when no underlying state is given |

Then, in order:

1. **Coverage.** With a numerator and denominator the credit is multiplied by `numerator / denominator`.
   MFA enforced for 24 of 50 users earns `1.00 × 24/50 = 0.48`.
2. **Enrollment vs enforcement.** `enrolled_only` multiplies by 0.5 and `available_only` by 0.15. Full enrollment
   without enforcement (50/50) therefore earns 0.50, never full credit.
3. **Protection-state ladder** (purchased, licensed, installed, running, reporting, updated, configured, enforced,
   verified effective, alert delivery validated). The ladder credit is the highest rung reached **without a gap**
   from *installed* upward: installed 0.25, running 0.40, reporting 0.50, updated 0.65, configured 0.75, enforced
   0.85, verified effective 1.00. The control earns `min(state credit, ladder credit)`. Installed-only EDR earns
   0.25; installed, running and reporting but with out-of-date definitions earns 0.50; a ladder that claims
   *verified effective* but is not *running* stops at *installed*. With state Unknown, the ladder decides.
4. **Freshness.** Each evidence source has a freshness limit (integration 7 days, scan 30, technician 180,
   document and customer 365; default 90; per-control override). A positive observation older than its limit, or
   one from a disconnected integration (`source_connected=False`), becomes **Stale**: it earns at most 0.20 and no
   confidence, and it is never listed as an effective safeguard. A stale *negative* observation (Missing,
   Failed) stays negative.
5. **Provenance cap.** `ai_suggested` and `customer_self_reported` answers never earn more than the
   *enabled but unverified* credit (0.60) — see [Provenance](#provenance-ai-suggested-and-customer-reported-answers).
6. **Compensating flag.** A weaker control flagged as compensated is lifted to the compensating credit (0.50).

**Context-aware exposure.** Some control kinds do not apply to some public-access purposes
(`ScoringModel.context_not_applicable`): geo restriction, geo allowlisting and source-IP restriction are not
applicable to a `worldwide_public` service, and source-IP restriction is not applicable to a `customer_facing`
one. Such a control is excluded with the note "not applicable for the intended … access", so a public website is
not penalised for being reachable worldwide, while an employee-only application missing geo restriction is.
Worked (engine output): an internet-facing scope with a verified WAF, verified patching (importance 2) and missing
geo restriction has a control gap of 0.25 and a residual of 24 when it is `employee_only`; the same scope as a
`worldwide_public` website has gap 0.00 and residual 7.

**Evidence confidence of a control** = `evidence_confidence × freshness × provenance factor`, where freshness is
`1 − 0.5 × age / limit` (0.5 when the age is unknown) and the provenance factor is 1.0 for
`technician_verified` and `integration_observed`, 0.85 for `manual`, 0.5 for `customer_self_reported` and 0.35
for `ai_suggested`. Unknown and stale evidence has confidence 0.

## Cell formula (one category on one scope)

Controls are grouped into **cells**: one category on one scope. A customer-wide control (no scope) applies to
every cell of its category and also forms a customer-wide cell. A category with no controls at all gets a
customer-wide cell scored with the Unknown credit.

```
impact      = 0.5 × criticality + 0.25 × data sensitivity + 0.25 × business impact     (levels 1..5 → 0.2..1.0)
              × (1 + 0.05 × min(dependency count, 4)), capped at 1
exposure    = internet_facing 1.0 · partner 0.7 · remote_access 0.6 · internal 0.45 · isolated 0.2
likelihood  = category base likelihood × industry multiplier
              + 0.2 per unresolved high/critical incident on the scope (0.1 for lower severity)
              + 0.1 per potentially-affected and 0.15 per confirmed-affected threat-intel match; capped at 1;
              1.0 on a scope with a confirmed active compromise
inherent    = 100 × impact × (0.3 + 0.7 × exposure) × (0.5 + 0.5 × likelihood)
control gap = Σ importance × (1 − credit) / Σ importance            (unknown credit when the cell has no controls)
keep        = Π (1 − severity pressure) over counted findings in the cell
              (critical 0.6, high 0.35, medium 0.15, low 0.05, info 0)
residual    = inherent × (floor + (1 − floor) × (1 − (1 − control gap) × keep))      floor = 0.1
```

Residual never exceeds inherent (before overrides) and never reaches 0: even fully verified safeguards leave
`residual_floor` (10 %) of inherent risk.

**Worked cell (engine output).** Profile business impact 4 and data sensitivity 4; an `employee_only`,
internet-facing employee portal with criticality 4; external-exposure controls: WAF verified effective
(importance 1), security patches failed (importance 2), geo restriction partially implemented (importance 1); one
open high finding.

```
impact     = 0.5×0.8 + 0.25×0.8 + 0.25×0.8          = 0.80
inherent   = 100 × 0.80 × (0.3 + 0.7×1.0) × (0.5 + 0.5×0.85) = 74.0
control gap= (1×0 + 2×1 + 1×0.5) / 4                  = 0.625
keep       = 1 − 0.35                                  = 0.65
residual   = 74.0 × (0.1 + 0.9 × (1 − 0.375×0.65))    = 57.77  → 58, Elevated
```

## Concentration: a critical system is not diluted

```
category score = α × worst cell + (1 − α) × impact-weighted mean of the cells        α = 0.75
```

With α = 0.75 a category is always at least 75 % of its worst cell, however many healthy assets it also holds.
One exposed server at 90 next to 500 workstations at 10 gives a category score of at least 67.5, where a plain
average would give about 10. Each scope also gets its own score (below), which is never affected by other scopes.

## Overall score

```
normalized weight = category weight / Σ weights of applicable categories
overall           = (1 − κ) × Σ normalized weight × category score + κ × worst category       κ = 0.2
residual          = max(overall residual, highest triggered critical-override floor)
inherent          = max(overall inherent, highest triggered critical-override floor)
```

Default category weights: external exposure 18 %, identity 15 %, endpoint 12 %, internal network 10 %, remote
access 10 %, backup 10 %, email 7 %, monitoring 6 %, cloud and SaaS 4 %, data protection 3 %, third-party 2 %,
human 2 %, physical 1 %. They are configurable per model.

**Not applicable.** A category marked not applicable **with a justification** is removed and the remaining weights
are renormalized (physical security N/A → external exposure becomes 18/99). Without a justification the category
stays scored and is listed in `unjustified_not_applicable`; the same applies to a single control. Who may mark
something N/A is a permission enforced by the Django layer.

**Per-scope (per-service) score.** The same formula over the categories that scope has cells in, using category
weights renormalized over those categories, floored by any override triggered on that scope.

## Findings and de-duplication

- Findings count while their status is `open`, `reopened`, `in_progress` or `resolved_unverified`. A ticket closed
  without verified remediation still counts; only `remediated_verified` (or `false_positive`) stops counting.
- Confirmed-affected threat-intel matches count as findings. Their dedup key defaults to `<advisory>:<scope>`.
- **No double counting:** findings (and intel matches) sharing a dedup key count once, as the most severe one
  (ties: category order, then source, then id). The others are listed in `merged_ids`.
- Potentially-affected intel raises likelihood; version-unknown, patch-status-unknown and requires-verification
  never count as vulnerable or patched.

### Threat intelligence (models `tea-2026.2` and `tea-2026.3`, 119.11)

- **One contribution per threat and scope.** A CVE's matches share the key `intel:<CVE>:<scope>` whatever feed,
  advisory or inventory item produced them (a finding raised from a match shares it too); the engine bumps the
  scope's likelihood once, with the strongest status: confirmed 0.15, potentially affected 0.10.
- **Signal weight** (`threat_exposure.ti_scoring.signal_weight`, behind the "Risk score contribution" switch; 1.0
  otherwise): severity (medium ×0.6, low ×0.3), known or active exploitation ×1.5 (proof of concept ×1.15),
  ransomware ×1.2, EPSS ≥ 50 % ×1.3 (≥ 10 % ×1.1), network attack without authentication ×1.15, high privileges
  ×0.85, fix available for more than 30 days ×1.1; capped at 2.0. The reasons are kept with the contribution.
- **Uncertain matches are never zero risk.** Version unknown, patch status unknown and requires verification add
  0.03 (none in the optimistic bound, the potentially-affected bump in the pessimistic bound, so they widen the
  uncertainty range), lower evidence confidence by up to 15 % in proportion to their share, and keep the result
  provisional while **threat intelligence coverage** (matched threats whose status is known) is below 60 %.
- Results carry `intel_coverage`, `intel_uncertain` and `intel_contributions`; Why this score? lists them under
  `threat_intelligence`. Not affected, withdrawn, mitigated and remediated matches carry no bump; documented
  safeguards reduce risk only through the controls they are.
- **Context (model `tea-2026.3`, `intel_method='contextual'`; only while "Risk score contribution" is on).** The
  weight of a match also includes: an unresolved security incident of the customer (incident records and unlinked
  open security incidents, the engine's incident inputs) on its scope or customer-wide ×1.25 (high / critical or a
  confirmed compromise) or ×1.1 (lower severity); the data sensitivity of the scope (the business profile's when the
  scope has none) ×0.9 / 0.95 / 1.0 / 1.1 / 1.2 for levels 1-5; each affected item of the threat on the scope beyond
  the first +5 % (at most six steps; the threat is still counted once). The combined weight is capped at 2.5 and
  every factor is a reason line of the contribution.
- Snapshots stored before `tea-2026.2` decode with `intel_method='legacy'` (a bump per match, uncertain statuses
  ignored) and those stored as `tea-2026.2` with `intel_method='weighted'` (no context factors); both reproduce
  exactly.

**Accepted risk keeps its technical contribution.** An accepted control or finding scores exactly as before; it is
listed in `accepted_risks` and labelled in the explanation.

## Unknown, insufficient data and provisional scores

- Unknown is **not secure** (its credit is always below an unverified control, at most 0.5 in the most favourable
  mode) and **not a confirmed failure** (it is labelled Unknown, never listed as a missing safeguard, and never
  triggers a control-based override).
- **Uncertainty range:** the engine also scores the assessment with every Unknown and Stale value turned
  effective (low) and turned missing (high). `uncertainty = high − low`.
- **Completeness** per category = answered controls / max(template's expected count, assessed controls); justified
  N/A counts as answered. Overall completeness and confidence are weighted by normalized category weight.
- **Insufficient data** when there is no applicable control, completeness is below 25 % or confidence below 15 %.
  `residual` is then `None`, the band is *Insufficient data*, and `residual_estimate` still holds the
  conservative estimate (never 0). An empty assessment is never shown as zero risk. A triggered critical override
  is never hidden behind *Insufficient data*.
- **Provisional** when completeness is below 70 %, confidence below 50 %, the uncertainty range exceeds 20 points,
  any answer is unconfirmed (AI-suggested or customer-reported), or an AI adjustment is applied.
  `provisional_reasons` lists why.

## Critical overrides

Configurable minimum overall residual risk for confirmed critical conditions. Defaults (product defaults requiring
calibration, not industry ratings):

| Key | Condition | Floor |
|---|---|---|
| `active_compromise` | Active unresolved system compromise | 100 |
| `kev_internet_facing` | Applicable unmitigated known exploited vulnerability on an internet-facing system | 95 |
| `public_rdp_without_mfa` | Unrestricted public RDP without MFA | 95 |
| `unauthenticated_public_admin` | Unauthenticated public administrative interface | 95 |
| `no_recoverable_backups_critical` | No recoverable backups for critical systems | 85 |
| `privileged_cloud_without_mfa` | Privileged cloud accounts without MFA | 80 |
| `unsupported_internet_server` | Unsupported internet-facing server without effective compensating protections | 80 |

Triggers: an unresolved incident with a confirmed compromise; a counted known-exploited finding or confirmed intel
match on an internet-facing scope; a counted finding with an `override_key`; a control with an `override_key` in a
**confirmed failing** state (Missing, Misconfigured, Failed — never Unknown or Stale). The unsupported-server rule
is suppressed by an effective, current, confirmed compensating control on the same scope.

Each trigger records condition, asset, evidence, reason, remediation and source. **Risk acceptance never
suppresses an override**; it is labelled `accepted_risk` on the trigger. Rules can be re-floored or disabled per
model. The overall residual and inherent are floored, and so is the triggering scope's score.

## Provenance: AI-suggested and customer-reported answers

Every control result and the profile carry a provenance: `ai_suggested`, `manual`, `customer_self_reported`,
`integration_observed` or `technician_verified`. AI drafts **answers**; the engine computes the number. The
engine never takes a number from AI.

Unconfirmed values (`ai_suggested`, `customer_self_reported`):

- count in the score, labelled per contribution in the explanation (`provenance`, `unconfirmed`);
- lower evidence confidence by the per-provenance factor (`ScoringModel.provenance_confidence`);
- make the result provisional and are listed in `unconfirmed_values` (`profile` for the profile);
- never earn *verified effective* credit: they are capped at the *enabled but unverified* credit (0.60), even if the
  state says verified effective;
- an unconfirmed compensating control never suppresses an override.

Confirming a value (provenance → `technician_verified`) raises both credit and confidence. Engine output: an
AI-suggested *verified effective* control earns credit 0.60 and confidence 0.24; the same control confirmed by a
technician earns 1.00 and 0.70.

## AI score adjustment (OPTIONAL AI)

An administrator-selectable, bounded adjustment of the engine score (`ScoringModel.ai_adjustment_mode`: `off`
(default), `suggest`, `auto`; the Django layer derives it from the module setting, `psa_ai_enabled` and the
per-customer override). The adjustment input is `ScoreAdjustment(points, reason, source, decision, model_version,
prompt_version, decided_by, decided_at, cited_records, based_on)`.

Bounds are enforced in the engine, not trusted from AI:

```
bounded  = clamp(points, −max, +max)                    max = ai_adjustment_max, default 10, allowed 0..25
final    = clamp(max(engine score + bounded, override floor), 0, 100)
applied  = final − engine score                         clamped = (applied ≠ requested points)
```

- `off`: never applied (`adjustment_status = setting_off`).
- `suggest`: applied only with `decision = accepted`; otherwise `final_score = engine_score` and the bounded
  proposal is returned in `proposed_adjustment` (`adjustment_status = proposed`). Rejected is never applied.
- `auto`: applied unless `decision = reverted`.
- **Stale:** `based_on` is `inputs_fingerprint(inputs)` of the answers it was made for; when the answers change the
  adjustment is dropped (`stale`) and must be requested again. It never blocks a recalculation.
- Never applied to an *Insufficient data* result: answers, not an adjustment, fill that gap.
- `residual`, `band` and `band_label` use `final_score`; `engine_score` is kept alongside, with
  `applied_adjustment` and `clamped`. Positive points mean more risk; the direction rule is unchanged.
- "Why this score?" shows the adjustment as its own line (`explain(result)['adjustment']`).
- `compare()` treats the adjustment as methodology, never posture (below).

## Model versioning and compare

Every result carries `model_version`, its `model` and its `inputs`, so it can be reproduced.
`compare(old_result, new_result)` splits a change:

```
model part   = engine(old inputs, new model) − old engine score
adjustment   = new applied AI adjustment − old applied AI adjustment
methodology  = model part + adjustment
posture      = new engine score − engine(old inputs, new model)
total        = new final score − old final score = methodology + posture
```

So a weight recalibration with unchanged answers is entirely methodology, an answer change under the same model is
entirely posture, and turning the AI adjustment on or off is methodology. Per-category methodology and posture
deltas are included. `direction(old, new)` labels any change: a decrease is an `improvement`, an increase a
`deterioration`.

## What-if projection

`project(inputs, proposed_changes, model)` applies `ProposedChange`s (update or remove a control, finding,
incident, intel match or scope; update the profile; add a record) to a copy of the inputs and runs the **full
engine** on it. Overlapping improvements are therefore never simply added together. It returns `current`,
`projected`, `reduction`, `direction`, the applied and unmatched changes and the overrides that would remain. The
inputs and the actual result are never changed (all dataclasses are frozen); nothing is stored.

## Why this score?

`explain(result)` returns a JSON-serialisable tree: model version, the four measures, the adjustment line,
uncertainty range, overrides with evidence, and per category: configured and normalized weight, inherent and
residual, completeness and confidence, every control (state, effective state, status, provenance, credit, gap,
importance, coverage, confidence, accepted, compensating, notes and its contribution), findings with merged
duplicates, effective safeguards, missing safeguards, unknown controls and affected scopes.

**Contribution** of a control is its marginal reduction: how much the overall and category residual would drop if
it were verified effective with full coverage, fresh evidence and technician confirmation. Only the cells
containing the control are recalculated, which is exactly equal to a full recalculation (tested) and keeps a
500-asset customer under a second. A finding's contribution is a full recalculation with it remediated and
verified. **Recommendations** are these improvements ranked: first those that clear a critical override, then by
overall reduction, then category reduction. A finding recommendation references its dedup key, so remediating it
covers every duplicate.

## Worked example: ACME Corporation

`threat_exposure/scoring/examples.py` models the spec's ACME overview with fictional data: a public website, a
customer portal (IIS) with failed patching and a critical "missing critical updates" finding reported by two
sources (one dedup key), an RD gateway, a domain controller whose EDR is installed, running and reporting only,
48 workstations with EDR on 46, administrative MFA enforced for 4 of 5 admins, Microsoft 365 MFA for 48 of 50
users, missing outbound IP reputation filtering and missing immutable backups. The block below is the output of
`python3 -m threat_exposure.scoring.examples`; `DocumentationTests` fails if it no longer matches the engine.
The spec's own ACME figures (78/94) are illustrative and were not used as targets.

```
Model version         tea-2026.3
Residual risk         41/100 MODERATE
Inherent risk         63/100 ELEVATED
Assessment complete   93%
Evidence confidence   81%
Uncertainty range     40-41
Provisional           no
Critical overrides    none

Category                          weight  residual
External exposure                  18.0%   71.3 High
Identity and authentication        15.0%   29.3 Low
Endpoint and server security       12.0%   16.8 Minimal
Internal network                   10.0%   27.8 Low
Remote access                      10.0%   14.5 Minimal
Backup and recovery                10.0%   45.1 Moderate
Email security                      7.0%   14.9 Minimal
Monitoring and response             6.0%   33.6 Low
Cloud and SaaS                      4.0%    4.9 Minimal
Data protection                     3.0%   25.3 Low
Third-party risk                    2.0%   37.4 Moderate
Human risk                          2.0%   18.1 Minimal
Physical security                   1.0%    3.7 Minimal

Per service / scope                residual
Customer-wide                        31  Low
Domain controller                    19  Minimal
Workstations (48)                    10  Minimal
Head office network                  28  Low
Customer portal (IIS)                82  High
RD Gateway                            7  Minimal
Public website                        4  Minimal

Top recommended improvements (overall points, full recalculation)
1. Remediate and verify: Internet-facing application missing critical updates -4.7
2. Make Current security patches (portal) verified effective    -4.0
3. Make Immutable backups verified effective                    -3.2
4. Make Web application firewall (portal) verified effective    -2.0
5. Remediate and verify: Incomplete administrative MFA enforcement -1.6

What-if (full recalculation)
Remediate portal finding only          41 -> 36
Verify portal patching only            41 -> 37
Both together                          41 -> 29  (-11.4, sum of separate reductions -8.7)
```

Reading it: the portal scores 82 (High) on its own and keeps external exposure High, but this customer's other
categories are in good shape, so the overall residual is Moderate. The portal patch finding is counted once
although two sources reported it. The top recommendation is to remediate and verify that finding; making portal
patching verified effective is second. Together they are worth more than the sum of their separate reductions,
because a finding's pressure and the control gap compound in the cell formula; overlapping safeguards can do the
opposite. That is why the planner always recalculates the combination through `project` instead of adding.

## Public API

```python
from threat_exposure.scoring import (
    compute, project, compare, explain, direction, band_for, round_score, apply_changes,
    inputs_fingerprint, apply_adjustment, DEFAULT_MODEL, ScoringModel, OverrideRule,
    AssessmentInputs, CustomerProfile, Scope, CategoryApplicability, ControlResult, Finding, Incident,
    ThreatIntelMatch, ScoreAdjustment, ProposedChange, constants,
)

compute(inputs: AssessmentInputs, model: ScoringModel = DEFAULT_MODEL, *, explain=True) -> AssessmentResult
project(inputs, proposed_changes, model=DEFAULT_MODEL, *, explain=False) -> Projection
compare(old: AssessmentResult, new: AssessmentResult) -> Comparison
explain(result: AssessmentResult) -> dict
direction(old, new, tolerance=0.0) -> ChangeDirection
band_for(score, model=DEFAULT_MODEL) -> str
inputs_fingerprint(inputs) -> str
ProposedChange.make(target, ref='', scope_id='*', label='', **updates)
```

`AssessmentResult` fields: `model_version`, `as_of`, `inherent`, `residual` (None when insufficient),
`residual_estimate`, `residual_exact`, `inherent_exact`, `completeness`, `confidence`, `band`, `band_label`,
`technical_band`, `provisional`, `provisional_reasons`, `insufficient`, `uncertainty_low`, `uncertainty_high`,
`uncertainty`, `categories` (`CategoryScore`), `scopes` (`ScopeScore`), `overrides` (`OverrideTrigger`),
`override_floor`, `findings`, `accepted_risks`, `unjustified_not_applicable`, `unconfirmed_values`,
`recommendations`, `warnings`, `engine_score`, `applied_adjustment`, `final_score`, `clamped`,
`adjustment_status`, `adjustment`, `proposed_adjustment`, `inputs`, `model`. Helpers `result.category(key)` and
`result.scope(scope_id)`.

Pass `explain=False` for bulk or background recalculation when contributions and recommendations are not needed.

## Tests

`threat_exposure/tests/test_scoring.py` (rules) and `threat_exposure/tests/test_scoring_scenarios.py` (spec
section 29, scenarios 1–11, 13 and 14; scenario 12, customer isolation, belongs to the permission and view tests).
They are plain `unittest.TestCase` classes and need no database:

```
python manage.py test threat_exposure.tests.test_scoring threat_exposure.tests.test_scoring_scenarios
python -m unittest threat_exposure.tests.test_scoring threat_exposure.tests.test_scoring_scenarios
```

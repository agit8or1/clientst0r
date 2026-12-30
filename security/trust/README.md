# Trust evidence

`security/trust-v1.json` is the public, machine-readable statement of what Clientst0r's security claims rest on.
It is generated. Edit the reviewed inputs here and run `python3 scripts/security/trust.py build`.

| File | Content |
|---|---|
| `inputs/claims-*.json` | Reviewed claims, one file per area |
| `inputs/connections.json` | Every outbound connection the product can make |
| `inputs/checks.json` | The checks and the workflow, event and scope each result comes from |
| `inputs/artifacts.json` | Every distributed format and what verifies it |
| `inputs/watch.json` | Paths whose change needs a new review |

## An input item

```json
{
  "id": "vault-reveal-permission",
  "title": "Revealing a password needs its own permission",
  "summary": "One or two plain sentences: what is protected and from whom.",
  "defaultState": "on",
  "setup": "What an operator must do, or \"None\".",
  "method": "source review; integration test run 2026-12-29 (OK, 14 tests)",
  "limitations": "What remains exposed, admin exceptions, what was not observed.",
  "status": "verified",
  "version": "3.17.930",
  "reviewedCommit": "dd80a263d807504819afb73bc53eea4bc4e93ebe",
  "reviewedAt": "2026-12-29T23:00:00Z",
  "ownerRole": "maintainer",
  "retest": "Any change to vault/disclosure.py or vault/permissions.py",
  "evidence": [
    {"path": "vault/disclosure.py", "lines": "120-164"},
    {"path": "vault/tests_reveal_permissions.py", "test": "RevealPermissionTests.test_read_only_is_refused"},
    {"url": "https://github.com/agit8or1/clientst0r/actions/runs/52582605864"}
  ],
  "publishedIn": ["README.md: \"exact current sentence\""],
  "correction": "Empty, or what the old sentence said and why it changed."
}
```

* `evidence.path` becomes a link to that file at `reviewedCommit`, a commit that is public on GitHub. The generator
  refuses a path, line range or test that does not exist there.
* When a cited file differs between `reviewedCommit` and the current code, the item is published as `stale` until
  someone reviews it again. Nothing carries over on its own.
* `verified` needs evidence, a full commit and a review date, **and** an observed result for a behaviour claim: a test
  that ran, named with its date. Source reading alone is at most `partial`. A test on a branch that is not public yet
  is named in `method` and is not evidence.
* Statuses: `verified`, `partial`, `failed`, `unknown`, `stale`, `not_applicable`.
* No customer names, environment data, private advisory ids, unfixed weaknesses or secrets in any of these files.

A connection has `id`, `component`, `destination`, `purpose`, `trigger`, `data`, `disable`, `offlineImpact`,
`enabledByDefault` (`true`, `false` or `null`), and the same `version`, `reviewedCommit`, `reviewedAt`, `status`,
`limitations` and `evidence`. Port and protocol go in `destination`; required or optional goes in `purpose`.

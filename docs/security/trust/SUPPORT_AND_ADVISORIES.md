# Supported versions, fixes and advisories

## Which version gets fixes

Only the newest 3.17 release. A fix comes as a new version, not as a patch for an older one. There is no long-term support
version and no published end date for the 3.17 line.

- **Update in the application:** Administration → System → System Updates. It takes a backup first.
  [Upgrade and recovery](../../UPGRADE_AND_RECOVERY.md) covers problems and going back.
- **Follow new versions:** on [GitHub](https://github.com/agit8or1/clientst0r), press Watch → Custom → Releases and Security
  alerts. The application also shows new versions.

## Report a problem privately

[Open a private report](https://github.com/agit8or1/clientst0r/security/advisories/new). Private reporting was switched on
when checked on 2026-12-29. If you can't use GitHub, write to [agit8or@agit8or.net](mailto:agit8or@agit8or.net).

1. The report stays private between you and the maintainer.
2. The maintainer checks it against the code and tells you whether it is valid.
3. A fix is released with a test that fails without it.
4. The advisory is published after users had time to update, with credit if you want it.

The answer times are in [SECURITY.md](../../../SECURITY.md#response-timeline).

## Published advisories

Checked on 2026-12-29. The [advisory list](https://github.com/agit8or1/clientst0r/security/advisories) is always current.

| Advisory | Severity | Problem | Affected | Fixed in | Fix released | Advisory published |
|---|---|---|---|---|---|---|
| [GHSA-m4vq-m69h-fr4x](https://github.com/agit8or1/clientst0r/security/advisories/GHSA-m4vq-m69h-fr4x) | Medium | Read-only members could change network configuration baselines and collection settings | 3.17.544 to 3.17.668 | 3.17.669 | 2026-11-13 | 2026-12-27 |
| [GHSA-v3ww-fx42-8wm2](https://github.com/agit8or1/clientst0r/security/advisories/GHSA-v3ww-fx42-8wm2) | High | Network discovery pages did not check access to the customer in the address | 3.17.556 to 3.17.668 | 3.17.669 | 2026-11-13 | 2026-12-27 |
| [GHSA-5272-7wjp-rxvf](https://github.com/agit8or1/clientst0r/security/advisories/GHSA-5272-7wjp-rxvf) | Medium | Portal password reveal skipped approval, access rules and rate limit | 3.17.107 to 3.17.659 | 3.17.660 | 2026-11-10 | 2026-12-27 |
| [GHSA-v2wj-rvw3-4r93](https://github.com/agit8or1/clientst0r/security/advisories/GHSA-v2wj-rvw3-4r93) | High | Stored script through attachments from e-mail | 3.17.490 to 3.17.599 | 3.17.600 | 2026-10-15 | 2026-12-27 |
| [GHSA-6m44-69xq-wwjv](https://github.com/agit8or1/clientst0r/security/advisories/GHSA-6m44-69xq-wwjv) | High | Broad sudo rules of the native installer allowed root access | Before 3.17.597 | 3.17.597 | 2026-10-13 | 2026-10-13 |
| [GHSA-5fwq-72gf-w5jw](https://github.com/agit8or1/clientst0r/security/advisories/GHSA-5fwq-72gf-w5jw) | High | GraphQL asset operations did not check access to the asset's customer | 2.65.0 to 3.17.592 | 3.17.593 | 2026-10-10 | 2026-12-27 |
| [GHSA-j7jj-4w36-pp4v](https://github.com/agit8or1/clientst0r/security/advisories/GHSA-j7jj-4w36-pp4v) | High | Server requests to internal addresses through property import and webhooks | 2.13.0 to 3.17.592 | 3.17.593 | 2026-10-10 | 2026-12-27 |

**No average fix time is shown.** The table has the date of the fix and of the advisory, not the date each problem was
discovered or reported. Further fixes are in the release notes. An advisory can follow a fix by some weeks.

## Dependencies

Packages are locked with hashes. pip-audit, OSV-Scanner, Trivy and Dependabot look for known problems. An accepted finding
needs a reason, an owner and an end date in `.github/security-exceptions.toml`; an expired one fails the check.

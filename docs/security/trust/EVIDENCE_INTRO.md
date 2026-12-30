# Security evidence

What was checked, on which version, when, and what the check does not cover. The same data for programs:
[`security/trust-v1.json`](../../../security/trust-v1.json). How it is made:
[`security/trust/README.md`](../../../security/trust/README.md).

- **A pass is not a promise.** It means the check finished on that commit and found nothing it is set to block.
- **Results belong to one version.** When a new release changes the code behind a statement, the statement shows as
  stale until someone reviews it again.
- **Missing is not zero.** A check that was skipped, cancelled, unavailable or never run is shown that way.
- **These are the project's own checks.** There has been no independent audit or penetration test.
- **The checks run after a push to main.** GitHub does not require them to pass first.
- The [Actions page](https://github.com/agit8or1/clientst0r/actions) has the latest runs. This page changes with each
  release; a daily workflow keeps a dated copy of the results in between.

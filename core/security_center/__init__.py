"""Security Center: this installation's security posture on one page.

A read-only orchestrator over services that already exist (core.readiness,
vault.security_summary, core.offhost_backup, audit.chain / health / shipping,
api.legacy_keys, the package scanners, ...). It measures nothing twice and
changes nothing.

* ``base``      result and check definitions
* ``checks_*``  the check functions, by area
* ``catalog``   every check with its guidance
* ``engine``    running, storing (core.ReadinessResult) and exceptions
* ``report``    the redacted report and JSON export

A check that raises is ``unknown``, never ``ok``. No check makes an outbound
request and nothing here sends results anywhere. See docs/SECURITY_CENTER.md.
"""

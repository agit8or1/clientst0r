# Vault incident controls

Stage on a disposable clone first. Run migrations before admitting traffic to the new build. Upgrade every worker together. Old workers do not enforce this policy. Check the security page and test console recovery first.

## Optional security key

Enforcement is off when VAULT_APPROVED_KEY_HASHES is absent or blank. Enroll two physical keys per operator in the existing passkey settings. Verify ownership and hardware in person. Run `python manage.py vault_guard keys` on a trusted console to see account ID, credential ID and credential hash. Set VAULT_APPROVED_KEY_HASHES to the comma-separated approved hashes on all servers and restart. This is a deployment-wide allowlist. A non-syncable credential alone does not prove hardware provenance. No attestation chain is verified here.

Use Confirm with security key in the vault. Password plus a user-verified passkey grants 60 seconds in the current session. Existing approvals still apply. Non-web disclosures and users without staff step-up access will be denied when enabled. Test this impact before enabling. Remove a hash on every server to withdraw approval or remove the enrolled credential. This changes access policy only. The server still holds decryption keys.

## Detection

The default policy alerts at 10 accesses or five distinct customers within five minutes. The 25th access within 15 minutes triggers a 15-minute suspension of further disclosures for that account. Includes OTP reads, personal detail/edit and manual breach checks. Test for automated refresh and legitimate high-volume workflows. Alerts are persisted, logged to vault.security and mailed through Django mail_admins when ADMINS and outgoing mail are configured. Verify delivery. Account 0 denotes the console. Limit access to event data and set a retention policy.

## Containment and recovery

A freshly authenticated superuser can open Password Vault → Vault security and confirm LOCK. Alternatively run `python manage.py vault_guard lock`. Check with `python manage.py vault_guard status`. This applies to all customers. It gates shared disclosure audit paths, personal detail/edit and manual breach checks. It does not stop background decryption, metadata access, every write, previously returned copies or general application sessions. Isolate a compromised host independently.

Preserve audit evidence. Run `python manage.py vault_guard rotation-review` to list customer and credential IDs observed by the shared guard over the prior 24 hours. Extend the review using historical audit logs. Rotate affected credentials at their sources, verify dependencies and revoke suspect accounts. No automatic password changes. From a trusted console run `python manage.py vault_guard recover --confirm-recovery` only after containment. Sign in again, re-pair extensions and replace tokens. Tokens without a verifiable creation time remain denied. Check API and mobile integrations in staging. Recovery does not restore approvals or tokens.

Before release test real YubiKeys, configuration rollback, concurrent disclosures versus lockdown on the production database engine, all API clients, alert delivery and recovery. The singleton row serializes disclosures. Load-test before rollout. Do not roll back to an unguarded build during containment.

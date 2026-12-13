# Vault security hardening: owner's specification (verbatim, 2026-12-12)

PROJECT: Clientst0r
REPOSITORY: agit8or1/clientst0r

TASK: Enterprise Vault Security Hardening and Host-Proof Encryption

Implement a comprehensive enterprise-grade security upgrade to
Clientst0r's existing password and secrets vault.

The objective is to match or exceed the documented security
capabilities of IT Glue's Vault while maintaining a completely
self-hosted, open-source deployment.

Everything must operate without external key management services,
paid subscriptions or mandatory third-party infrastructure.

Do not require OpenBao, HashiCorp Vault, Azure Key Vault, AWS KMS,
external HSMs or similar services.

IMPORTANT EXISTING WORK

There is an existing GitHub implementation branch:

codex/vault-incident-controls-20261212

Commit:
07221b643d96587506e73c247581dacd46f0899c

Review the branch, compare it against the CURRENT main branch,
and integrate the applicable functionality.

Do not blindly merge it. Review all changes, resolve conflicts,
correct deficiencies and extend the implementation.

Existing branch includes:

- Optional approved hardware security keys
- Vault disclosure monitoring
- Suspicious access detection
- Temporary account vault suspension
- Emergency vault lockdown
- Extension token revocation
- Cancellation of unused approvals
- Console recovery
- Credential rotation review
- Security event reporting

The previous implementation received isolated testing only.
Complete full application integration and regression testing.

GENERAL REQUIREMENTS

- Preserve all existing functionality wherever security permits.
- Preserve all existing credentials and encrypted data.
- Maintain backward compatibility during migration.
- Follow existing Clientst0r architecture and coding standards.
- Use existing UI components, navigation, colors and layouts.
- Support light and dark modes.
- Support desktop and mobile layouts.
- Maintain existing role-based permissions.
- Maintain existing multi-tenant architecture.
- Do not introduce mandatory paid dependencies.
- Do not implement custom cryptographic algorithms.
- Use maintained, independently reviewed cryptographic libraries.
- Do not use security through obscurity.
- Fail closed when security controls cannot be verified.
- Do not expose plaintext credentials during migration or debugging.
- Never silently downgrade encryption.
- Do not remove existing security controls.
- Do not provide mock functionality or placeholder buttons.
- Implement actual working functionality.
- Do not make production changes or activate irreversible migrations
  without verified backups and recovery testing.

============================================================
PHASE 1 — COMPLETE VAULT SECURITY AND AUTHORIZATION REVIEW
============================================================

Inventory every application component capable of accessing,
revealing, decrypting, copying, exporting or modifying credentials.

Include:

- Standard web interface
- Global View
- Customer-specific views
- Personal vault
- REST API
- Mobile API
- Browser extensions
- Customer portal
- Search
- Reports
- Exports
- Bulk actions
- Background workers
- Scheduled tasks
- Django administration
- Integrations
- AI features
- Customer 360
- Documentation
- Password breach checks
- TOTP generation
- TOTP setup QR codes
- Secure notes
- License keys
- Backup and restore
- Password history
- Deleted and archived records

Create a centralized security policy and disclosure service.

Every credential access path must enforce the applicable:

- Authentication
- Account status
- Organization membership
- Customer permissions
- Object-level permissions
- Security classification
- Vault lock status
- Approval requirements
- MFA requirements
- Hardware key requirements
- Session freshness
- Rate limits
- Suspicious activity restrictions
- Audit requirements

Prevent Global View from bypassing customer-level restrictions.

Never rely exclusively on hiding UI buttons for authorization.

Eliminate duplicated authorization logic where practical.

Ensure revoked or expired permissions are honored immediately.

Add comprehensive automated tenant isolation tests using synthetic
organizations, accounts and credentials.

============================================================
PHASE 2 — AUTOMATIC PER-CUSTOMER ENCRYPTION
============================================================

Implement envelope encryption using locally managed encryption keys.

Requirements:

- Independent randomly generated encryption keys per customer.
- Independent randomly generated data encryption keys per credential.
- Separate encryption purposes for passwords, TOTP seeds, secure
  notes, license keys and other sensitive fields.
- AES-256-GCM authenticated encryption or an equivalent established
  authenticated encryption implementation.
- Cryptographically secure random key and nonce generation.
- Never reuse an encryption nonce with the same key.
- Versioned encryption formats.
- Versioned encryption keys.
- Authenticated encryption context that binds ciphertext to the
  correct organization, immutable record identifier, field purpose
  and encryption format.
- Generate immutable identifiers before encrypting new records.
- Prevent encrypted data from being silently moved between customers,
  credentials or field types.
- Independent customer key rotation.
- Individual credential key rotation.
- Application master key rotation.
- Key rotation without requiring application reinstall.
- Key rotation progress indicators.
- Resumable key rotation.
- Recovery from interrupted rotation.
- Validation before retiring previous keys.

Use a protected local root encryption key stored separately from
the application database.

Preserve compatibility with the current APP_MASTER_KEY mechanism
during migration.

Do not store plaintext root encryption keys in:

- Database tables
- Source code
- GitHub
- Application logs
- Browser storage
- Ordinary application backups
- Diagnostic bundles

Implement secure local key generation, documented filesystem
permissions and encrypted offline recovery procedures.

Do not claim that independent customer keys alone protect against
complete application server compromise.

============================================================
PHASE 3 — HOST-PROOF HIGH SECURITY VAULT
============================================================

Implement a second encryption layer for selected sensitive secrets,
similar in capability to IT Glue Vault.

This is a PRIORITY FEATURE.

The high security vault must support client-side encryption and
decryption.

Users must be able to designate individual credentials as protected.

Protected credential encryption must occur locally using a
user-controlled encryption mechanism.

The application server must not possess sufficient key material
to independently decrypt protected credentials.

Requirements:

- Independent user vault passphrase.
- Separate from the application login password.
- Strong passphrase requirements.
- Established memory-hard password-based key derivation using
  Argon2id through an audited implementation.
- Unique cryptographically random salts.
- Versioned and upgradeable derivation parameters.
- Client-side generation and protection of user encryption keys.
- Encryption of private keys before server storage.
- Individually wrapped credential keys for authorized recipients.
- Authenticated recipient key distribution.
- Public-key fingerprint verification and key-change warnings.
- Cryptographically controlled sharing between authorized users.
- Explicit removal of access.
- Re-encryption and key rotation when membership changes require it.
- Protection against substitution of recipient public keys.
- No server-side plaintext fallback.
- No administrative backdoor.
- No ability for a superuser to independently decrypt protected
  credentials solely through administrative privileges.

Never transmit the vault passphrase, unwrapped private keys or
unwrapped protected credential keys to the application server.

Keep decrypted material in memory only for the shortest practical
period.

Never store decrypted credentials or encryption keys in:

- LocalStorage
- SessionStorage
- IndexedDB
- Browser cache
- URLs
- Cookies
- Analytics
- Error tracking
- Server logs
- Application audit descriptions

Use locally hosted, pinned cryptographic dependencies.
Do not load third-party JavaScript into protected vault pages.

Implement a restrictive Content Security Policy for protected vault
interfaces.

Document the remaining risk of malicious code delivered by a
compromised application server.

Do not claim absolute zero-knowledge security against a compromised
web client or maliciously modified frontend.

Protected secrets must be excluded from server-side processing
that requires their plaintext.

If an integration requires server-side access, provide a separate,
clearly documented service credential classification.

Never silently convert protected secrets into server-readable ones.

============================================================
PHASE 4 — SECURITY CLASSIFICATIONS
============================================================

Introduce four configurable credential classifications:

1. Standard
2. Sensitive
3. Privileged
4. Critical

DEFAULT POLICY:

STANDARD

- Existing authorized vault access
- Encrypted storage
- Complete auditing
- Automatic locking after 15 minutes

SENSITIVE

- MFA required
- Fresh authentication
- Bulk exports disabled by default
- Automatic locking after 5 minutes

PRIVILEGED

- Host-proof encryption by default for newly created human-use
  privileged credentials
- Fresh authentication
- Optional hardware security key enforcement
- API access disabled by default
- Exports disabled by default
- Immediate access notifications
- Automatic locking after 60 seconds

CRITICAL

- Host-proof encryption for human-use credentials
- Fresh authentication for each disclosure
- Single-use access authorization
- Two-person approval by default
- Optional hardware security key enforcement
- Mandatory access reason
- Optional required ticket association
- No bulk exports
- No ordinary API access
- Immediate administrator notifications

Make policies configurable globally and by customer.

Allow stricter policies at the individual credential level.

Ensure weaker local policies cannot override mandatory security
requirements established at a higher level.

Provide configurable behavior for single-administrator installations
with explicit recovery safeguards and clear warnings.

Do not automatically reclassify existing credentials in a manner
that could prevent legitimate access.

Provide a classification review and migration wizard.

============================================================
PHASE 5 — OPTIONAL HARDWARE SECURITY KEY SUPPORT
============================================================

Integrate and improve the existing WebAuthn/passkey implementation.

Hardware security keys MUST REMAIN OPTIONAL.

Support:

- YubiKey
- FIDO2 security keys
- USB security keys
- NFC security keys where supported
- Compatible platform authenticators
- Multiple registered security keys per user
- Backup security keys

Provide administrative configuration through the application UI.

Avoid requiring manual environment variable editing for ordinary
security key administration.

Allow enforcement:

- Disabled
- Optional
- Per user
- Per role
- Per customer
- Per credential classification
- Per credential

Allow administrators to require approved physical hardware security
keys separately from ordinary synchronized passkeys.

Use verified authenticator properties and attestation where required.
Do not incorrectly identify every non-synchronized passkey as a
verified hardware security key.

Require fresh WebAuthn challenges and user verification.

Prevent challenge replay.

Implement key revocation, enrollment auditing and replacement
procedures.

Provide an emergency recovery procedure that cannot bypass the
cryptographic protection of host-proof credentials.

Do not enable mandatory hardware key enforcement automatically.

Ensure ordinary authentication remains functional when optional
hardware key support is disabled.

============================================================
PHASE 6 — AUTOMATED SUSPICIOUS ACCESS DETECTION
============================================================

Implement an integrated vault threat detection system.

Monitor:

- Excessive password reveals
- Rapid credential copying where observable
- Rapid customer switching
- Multiple customer vault access
- Access outside configured business hours
- Unrecognized devices
- New source locations
- Repeated failed vault unlocks
- Repeated failed MFA challenges
- Unusual API credential activity
- Browser extension activity
- Unusual TOTP retrieval
- Bulk export attempts
- Unauthorized access attempts
- Unexpected privilege changes
- Emergency access usage
- Security policy modifications
- Encryption key changes

Default configurable rules:

- 10 credential accesses in 5 minutes:
  Generate administrator alert.

- 25 credential accesses in 15 minutes:
  Temporarily suspend further vault disclosures for that account
  for 15 minutes.

- 5 distinct customers accessed in 5 minutes:
  Generate security incident.

- 5 failed vault unlocks in 10 minutes:
  Require additional authentication and apply temporary throttling.

- Critical credential access outside business hours:
  Generate immediate notification and optionally require approval.

- New or unrecognized device:
  Require additional authentication according to policy.

- Emergency access:
  Immediately notify authorized security administrators.

Allow all thresholds to be configured from the UI.

Provide monitoring-only and enforcement modes.

Distinguish automated legitimate activity from human disclosure.

Prevent repeated alerts from creating notification storms.

Protect against denial of service caused by malicious attempts to
trigger another user's suspension.

Ensure counters work correctly across multiple application workers
and simultaneous requests.

Avoid unnecessary global database locking.

Implement alert severity levels, incident acknowledgement,
investigation notes and incident resolution.

Integrate with existing:

- Clientst0r ticketing
- Email notifications
- In-application notifications
- Webhooks
- Existing security dashboards
- Customer 360 where appropriate

Never include credential plaintext in an alert or ticket.

============================================================
PHASE 7 — EMERGENCY VAULT LOCKDOWN
============================================================

Implement a prominent Emergency Vault Lockdown feature.

Provide lockdown scope options:

- Entire installation
- Individual customer
- Individual user
- Selected credentials
- Selected credential classifications
- API access only
- Browser extension access only

Require appropriate administrative permission, fresh authentication
and explicit confirmation.

When activated:

- Prevent new protected credential disclosures.
- Terminate applicable vault unlock sessions.
- Invalidate relevant authorization grants.
- Revoke applicable vault extension tokens.
- Block applicable API and mobile credential access.
- Cancel outstanding approval requests.
- Prevent new approval bypasses.
- Stop affected background secret operations where appropriate.
- Disable applicable exports and credential sharing.
- Notify authorized administrators.
- Generate a security incident.
- Preserve all relevant audit evidence.
- Generate an affected credential review list.
- Create a credential rotation workflow.

Lockdown must survive application restarts and server reboots.

Lockdown must be honored by every application worker and every
supported disclosure channel.

Handle simultaneous access and lockdown requests safely.

Provide a protected emergency recovery process using a trusted
server console and separately secured recovery mechanisms.

Provide explicit recovery instructions before enabling lockdown
features.

Recovery must not automatically restore revoked tokens, previously
approved requests or old sessions.

Require fresh authentication after recovery.

Do not introduce a universal master password.

Do not allow emergency recovery to independently decrypt host-proof
credentials without legitimate recovery key material.

Document limitations regarding credentials already copied,
decrypted or accessed before lockdown.

============================================================
PHASE 8 — ENCRYPT SENSITIVE METADATA
============================================================

Protect sensitive credential-related information including:

- Regular password notes
- Secure notes
- Usernames
- License keys
- TOTP seeds
- Database usernames
- Connection details
- Recovery codes
- Sensitive custom fields
- Credential history

Encrypt all ordinary password notes by default.

Provide configurable protection for metadata needed for searching,
sorting and integration functionality.

Review existing plaintext TOTP compatibility code.

Create a secure migration and verification process for legacy
plaintext secrets.

Provide a security report showing the number of remaining
unencrypted sensitive fields.

Never display the underlying sensitive values in this report.

Maintain useful search functionality without creating an
unprotected plaintext search index.

============================================================
PHASE 9 — SECURE CREDENTIAL SHARING AND APPROVALS
============================================================

Implement:

- Time-limited credential permissions
- Single-use reveal permissions
- Two-person approval
- Configurable approval expiration
- Required justification
- Ticket-linked access
- Temporary credential checkout
- Access expiration
- Automatic removal of expired permissions
- Emergency access reporting
- Credential access review
- Offboarding workflows

Prevent users from approving their own restricted access requests.

Ensure approvals are consumed atomically.

Ensure approval cannot be reused across different credentials,
customers, users or unauthorized disclosure channels.

Ensure host-proof sharing remains cryptographically protected.

Revocation must remove future authorized retrieval and initiate
appropriate key and underlying credential rotation.

Clearly document that previously disclosed plaintext cannot be
remotely recalled.

Provide a secure offboarding checklist identifying credentials
accessed by departing employees.

============================================================
PHASE 10 — AUDITING AND TAMPER DETECTION
============================================================

Improve existing security auditing.

Record:

- Credential creation
- Credential modification
- Credential disclosure
- Credential copying where observable
- Credential deletion
- Credential sharing
- Permission modifications
- Failed access attempts
- Approval requests
- Approval decisions
- Emergency access
- Lockdown activation and recovery
- Security key enrollment and removal
- Encryption key rotation
- Security setting modifications
- Backup and recovery operations

Include:

- Timestamp
- User
- Organization
- Credential identifier
- Source IP
- Device information
- Authentication method
- Access channel
- Associated ticket
- Access reason
- Result
- Correlation identifier

Never record secret values.

Implement tamper-evident audit logging with established cryptographic
integrity mechanisms.

Provide audit integrity verification and administrative warnings.

Support optional remote syslog or SIEM forwarding without requiring
external infrastructure.

Do not claim fully immutable audit logging when an attacker controls
the entire local server and its keys.

Implement configurable retention policies.

Ensure high-risk disclosures fail closed if mandatory audit recording
fails.

============================================================
PHASE 11 — AI AND INTEGRATION SECURITY
============================================================

Prevent AI functionality from accessing vault secret material.

Review every AI integration and automated processing feature.

Exclude protected credential information from:

- AI prompts
- AI summaries
- Ticket analysis
- Documentation generation
- Customer 360 summaries
- RMM analysis
- Embeddings
- Vector databases
- Search indexing
- Debugging
- Application telemetry
- Support bundles

Use explicit data allowlists and structured data boundaries.

Do not rely exclusively on regex redaction or matching stored
password values.

Do not decrypt vault entries solely to scrub AI requests.

Apply the same security policy to queued background jobs.

Review integration credentials separately from human-use vault
credentials.

Require least-privilege access for service credentials.

============================================================
PHASE 12 — VAULT SECURITY DASHBOARD
============================================================

Add an integrated Vault Security dashboard.

Navigation:

Security > Vault Security

Also provide appropriate links from:

- Password Vault
- Administration
- Security settings
- Customer 360
- Customer security reports

Display:

- Overall vault security score
- Encryption coverage
- Host-proof encryption coverage
- Total credentials
- Credential classification breakdown
- Weak passwords
- Reused passwords
- Compromised passwords
- Expired passwords
- Stale credentials
- Unencrypted legacy credentials
- Privileged credentials lacking required protection
- Users without MFA
- Hardware key enrollment status
- Recent suspicious activity
- Active vault suspensions
- Active lockdowns
- Pending approvals
- Last encryption key rotation
- Last successful recovery verification
- Audit integrity status
- Credential rotation recommendations

For host-proof credentials, perform applicable password health
analysis locally and avoid disclosing plaintext or sensitive
password-derived data to the server.

Show unavailable metrics as unknown rather than passing them.

Provide filters by customer, technician, classification, date and
security status.

Include drill-down views and safe remediation actions.

Provide actionable explanations for every score deduction.

SCORING:

Vault Security Score:
0 = Worst security
100 = Best security

Keep this separate from the existing Client 360 threat assessment,
where higher scores represent higher risk.

Do not artificially inflate scores or hardcode security grades.

Maintain existing Clientst0r styling.

Use compact, professional layouts.

Avoid excessive cards, oversized headings, unnecessary whitespace
and excessive desktop scrolling.

============================================================
PHASE 13 — SECURITY SETUP WIZARD
============================================================

Create a simple guided security configuration wizard.

Include:

1. Review existing encryption configuration.
2. Verify backup and recovery readiness.
3. Configure customer encryption.
4. Configure security classifications.
5. Enable host-proof vault protection.
6. Configure MFA.
7. Optionally configure hardware security keys.
8. Configure suspicious access detection.
9. Configure incident notifications.
10. Configure emergency lockdown.
11. Verify recovery capability.
12. Run security validation.
13. Display final security status.

Provide three recommended configuration profiles:

- Standard
- Enhanced
- Maximum Security

Provide a custom mode.

Explain the security and usability implications of each selection.

Display compatibility warnings before changes that could affect
existing users, integrations or automated operations.

Require verification of recovery procedures before enabling
settings that could cause permanent credential loss.

============================================================
PHASE 14 — BACKUP, RECOVERY AND MIGRATION
============================================================

Create secure migration tooling for existing installations.

Requirements:

- Preflight assessment.
- Dry-run mode.
- Encrypted backup verification.
- Migration progress.
- Batch processing.
- Resumable operations.
- Transaction safety.
- Idempotent migrations.
- Encryption validation.
- Record count verification.
- Recovery testing.
- Rollback procedures.
- Mixed encryption version compatibility during migration.
- Detailed error reporting without sensitive information.

Never automatically delete previous encryption keys.

Never remove original encrypted data until replacement encryption
has been successfully verified and recovery requirements are met.

Host-proof migration must require authorized client participation.

Do not attempt to automatically create client-only encryption
using server-controlled key material.

Provide encrypted offline recovery kits.

Support optional organizational recovery using independently held
recovery keys and established multi-party recovery mechanisms.

Explain recovery capabilities and limitations before enrollment.

Ensure an administrator cannot silently enable recovery access to
previously protected credentials.

============================================================
PHASE 15 — AUTOMATED SECURITY TESTING
============================================================

Implement comprehensive automated regression tests using synthetic
credentials and isolated test environments.

Test:

- Customer isolation
- Object authorization
- Global View restrictions
- Revoked access
- Disabled users
- Expired permissions
- Role changes
- API permissions
- Browser extension permissions
- Mobile permissions
- Portal permissions
- MFA enforcement
- Optional hardware key behavior
- Hardware key revocation
- Session expiration
- Approval expiration
- Concurrent approval consumption
- Encryption round trips
- Authentication tag validation
- Incorrect encryption context rejection
- Customer key rotation
- Credential key rotation
- Interrupted migrations
- Backup restoration
- Lost vault passphrase recovery
- Host-proof sharing
- Unauthorized recipient rejection
- Security event generation
- Suspicious access thresholds
- Multiple application workers
- Concurrent lockdown
- Lockdown persistence
- Lockdown recovery
- Audit integrity
- Missing encryption keys
- Failed audit writes
- AI data exclusion
- Sensitive response cache prevention
- Existing integration compatibility

Verify that protected credential plaintext and user-controlled
private keys never appear in server-side requests, logs, database
records or background jobs.

Use the actual application framework and supported database engine
for integration tests.

Do not substitute mocked unit tests for complete integration tests.

Run existing application test suites, dependency checks, linting,
static analysis and migration checks.

Correct regressions introduced by these changes.

============================================================
PHASE 16 — DOCUMENTATION AND RELEASE
============================================================

Update:

- README.md
- SECURITY.md
- CHANGELOG
- ROADMAP
- Installation documentation
- Upgrade documentation
- Administrator documentation
- User documentation
- API documentation
- Browser extension documentation
- Backup and recovery documentation
- Emergency incident response documentation

Create dedicated documentation covering:

- Vault security architecture
- Encryption architecture
- Key lifecycle
- Host-proof encryption
- Hardware security key setup
- Security classifications
- Suspicious access monitoring
- Emergency lockdown
- Recovery procedures
- Migration procedures
- Security limitations
- Threat model
- Security testing results

Reconcile outdated security documentation with actual implementation.

Document any remaining security limitations honestly.

Do not advertise independent security certification, verified
zero-knowledge security, or superiority to competing products
without supporting evidence.

============================================================
EXECUTION AND PROGRESS REQUIREMENTS
============================================================

Begin by reviewing the current repository, existing roadmap,
security documentation and existing implementation branch.

Create a dedicated development branch.

Organize this work into logical, independently testable phases.

Maintain a persistent progress document so work can resume after
context resets.

Display concise progress updates in this format:

VAULT SECURITY HARDENING
Overall progress: XX%
Current phase: X of 16
Completed:
In progress:
Tests passed:
Tests failed:
Outstanding issues:
Next action:

Avoid unnecessary verbose explanations between implementation
steps.

Continue through all phases without requiring confirmation for
routine development decisions.

Do not stop after creating a plan.

Do not stop after implementing only backend changes.

Complete frontend, backend, migrations, tests and documentation.

Do not mark a phase complete until its implementation and applicable
tests are complete.

If physical security keys or functionality requiring an unavailable
environment cannot be tested, explicitly identify those tests as
pending and continue independent work.

Commit completed changes in logical increments.

Do not overwrite unrelated changes or concurrent development.

Do not merge into production or automatically migrate live secrets.

At completion provide:

1. Implementation summary.
2. Files changed.
3. Features implemented.
4. Tests performed and actual results.
5. Outstanding security issues.
6. Remaining manual verification.
7. Migration instructions.
8. Recovery instructions.
9. Configuration instructions.
10. Security capability comparison against IT Glue Vault.
11. Deployment readiness assessment.
12. Recommended independent security review scope.

The final result should be an enterprise-quality self-hosted
credential management platform suitable for MSP environments.

Prioritize cryptographic correctness, customer isolation,
recoverability and ease of administration over feature count.

BEGIN IMPLEMENTATION NOW.

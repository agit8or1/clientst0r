"""Shared vocabularies of Cryptographic Security (158). Plain data, no Django."""

# What an evidence record says about an algorithm. "Supported" is never usage.
EVIDENCE_STATES = (
    ('supported', 'Supported'), ('installed', 'Installed'), ('configured', 'Configured'), ('enabled', 'Enabled'),
    ('preferred', 'Preferred'), ('observed', 'Observed in authorized telemetry'),
    ('required', 'Required by a dependency'), ('disabled', 'Disabled'), ('deprecated', 'Deprecated'),
    ('removed', 'Removed'), ('unknown', 'Unknown'), ('unverified', 'Unverified'),
    ('manual_attested', 'Manually attested'), ('vendor_attested', 'Vendor attested'),
)
# States that show the algorithm is in force on the asset. Everything else is
# capability, history or an unproven statement and can't make a record compliant.
IN_FORCE_STATES = frozenset({'configured', 'enabled', 'preferred', 'observed', 'required'})
INACTIVE_STATES = frozenset({'disabled', 'removed'})

CONFIDENCE = (('confirmed', 'Confirmed'), ('high', 'High'), ('medium', 'Medium'), ('low', 'Low'),
              ('unknown', 'Unknown'))
CONFIDENCE_RANK = {'unknown': 0, 'low': 1, 'medium': 2, 'high': 3, 'confirmed': 4}

PURPOSES = (
    ('key_establishment', 'Key establishment'), ('signature', 'Digital signature'),
    ('bulk_encryption', 'Data encryption in transit'), ('storage_encryption', 'Data encryption at rest'),
    ('hash', 'Hashing'), ('mac', 'Message authentication'), ('kdf', 'Key derivation'),
    ('password_storage', 'Password storage'), ('certificate', 'Certificate'), ('unknown', 'Unknown'),
)

COLLECTION_CATEGORIES = (
    ('web_hosting', 'Web hosting'), ('endpoints', 'Servers and endpoints'), ('virtualization', 'Virtualization'),
    ('remote_access', 'Remote access'), ('vpn', 'VPN'), ('email', 'E-mail'), ('database', 'Databases'),
    ('backup', 'Backups'), ('identity', 'Identity'), ('software', 'Software'), ('network', 'Network equipment'),
)
CATEGORY_KEYS = frozenset(k for k, _l in COLLECTION_CATEGORIES)

DATA_CLASSES = (('public', 'Public'), ('internal', 'Internal'), ('confidential', 'Confidential'),
                ('restricted', 'Restricted'), ('highly_restricted', 'Highly restricted'),
                ('regulated', 'Regulated'), ('long_term', 'Long-term sensitive'))
DATA_CLASS_KEYS = frozenset(k for k, _l in DATA_CLASSES)

# Where evidence may come from. There is deliberately no "scan" source.
SOURCES = (
    ('clientst0r', 'Records in Clientst0r'), ('connect', 'Agit8or Connect'), ('rmm', 'RMM integration'),
    ('mdm', 'Device management'), ('import', 'File import'), ('cbom', 'CBOM import'),
    ('vendor', 'Vendor attestation'), ('manual', 'Manual entry'),
)
SOURCE_KEYS = frozenset(k for k, _l in SOURCES)

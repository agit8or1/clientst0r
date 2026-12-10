"""Backup sources, one configuration screen each (owner request 2026-12-09).

Framework: integrations/provider_screens.py. Credentials follow
backup_monitoring.providers.CREDENTIAL_FIELDS.
"""
from integrations.provider_screens import ProviderCategory, ProviderSpec

COMMON = ('name', 'provider', 'organization', 'customer', 'active')
_API = ('base_url', 'console_url', 'verify_tls', 'allow_private_address')

_PUSH_STEPS = (
    'Save the connection: a report URL and a signing secret are shown once.',
    'On the backup host, sign each JSON report with the secret (HMAC-SHA256) and POST it to the report URL '
    '(see docs/BACKUP_MONITORING.md for the scheme and shell examples).',
    'Use Test on the connection list to see the last accepted report.',
)

BACKUP = ProviderCategory(
    key='backup',
    label='Backup',
    provider_attr='provider',
    icon='fa-database',
    list_url='backup_monitoring:connection_list',
    new_url='backup_monitoring:connection_provider_new',
    edit_url='backup_monitoring:connection_edit',
    intro='Backup sources are either polled over their API (read-only accounts) or push signed reports here. '
          'Each source has its own setup screen.',
    providers=(
        ProviderSpec(
            key='pbs', label='Proxmox Backup Server', icon='fa-server',
            auth='api_token',
            fields=_API + ('api_token',),
            required=('base_url', 'api_token'),
            secrets=('api_token',),
            labels={'base_url': 'Server URL'},
            help={'base_url': 'https:// address of the server including the port, for example '
                              'https://pbs.example.com:8007.',
                  'api_token': 'user@realm!tokenname:secret. Stored encrypted; never shown again.'},
            placeholders={'base_url': 'https://pbs.example.com:8007'},
            summary='Jobs, snapshots and datastore capacity polled from a Proxmox Backup Server.',
            key_location='Proxmox Backup Server → Configuration → Access Control → API Token (give it the '
                         'Audit role on /).',
            steps=('Create an API token for a user with the Audit role (read-only).',
                   'Enter the server URL and the token as user@realm!tokenname:secret.',
                   'Tick "private network" only for a LAN address (MSP-wide managers only), then save and Test.'),
            docs_url='https://pbs.proxmox.com/docs/user-management.html#api-tokens',
            test_connection=True,
        ),
        ProviderSpec(
            key='comet', label='Comet Backup', icon='fa-server',
            auth='basic',
            fields=_API + ('username', 'password'),
            required=('base_url', 'username', 'password'),
            secrets=('password',),
            labels={'base_url': 'Management Server URL'},
            help={'username': 'An administrator restricted to read-only.'},
            summary='Accounts, devices and job results polled from a Comet Management Server.',
            key_location='Comet Server → Settings → Admin accounts (a read-only administrator).',
            steps=('Create an administrator account restricted to read-only on the Management Server.',
                   'Enter the server URL and that account, then save and Test.',
                   'Map Comet accounts to customers from Accounts on the connection list.'),
            docs_url='https://docs.cometbackup.com/latest/api/overview/',
            test_connection=True,
        ),
        ProviderSpec(
            key='veeam', label='Veeam Backup & Replication', icon='fa-server',
            auth='basic',
            fields=_API + ('username', 'password'),
            required=('base_url', 'username', 'password'),
            secrets=('password',),
            labels={'base_url': 'REST API URL'},
            help={'base_url': 'https:// address of the backup server\'s REST API (v12 or later, port 9419), '
                              'for example https://vbr.example.com:9419.',
                  'username': 'An account with the Backup Viewer role.'},
            placeholders={'base_url': 'https://vbr.example.com:9419'},
            summary='Job sessions polled from the Veeam Backup & Replication REST API (job level).',
            key_location='Veeam console → Users and Roles (an account with the Backup Viewer role).',
            steps=('Give a dedicated account the Backup Viewer role.',
                   'Enter the REST API URL (port 9419) and the account, then save and Test.'),
            docs_url='https://helpcenter.veeam.com/docs/backup/vbr_rest/overview.html',
            test_connection=True,
        ),
        ProviderSpec(
            key='restic', label='restic', icon='fa-cloud-arrow-up', auth='webhook',
            summary='The backup host pushes a signed JSON report after each restic run.',
            steps=_PUSH_STEPS, webhook='Signed reports (HMAC-SHA256) to a per-connection report URL.',
            test_connection=True,
        ),
        ProviderSpec(
            key='borg', label='BorgBackup', icon='fa-cloud-arrow-up', auth='webhook',
            summary='The backup host pushes a signed JSON report after each borg run.',
            steps=_PUSH_STEPS, webhook='Signed reports (HMAC-SHA256) to a per-connection report URL.',
            test_connection=True,
        ),
        ProviderSpec(
            key='kopia', label='Kopia', icon='fa-cloud-arrow-up', auth='webhook',
            summary='The backup host pushes a signed JSON report after each Kopia snapshot.',
            steps=_PUSH_STEPS, webhook='Signed reports (HMAC-SHA256) to a per-connection report URL.',
            test_connection=True,
        ),
    ),
)

"""Office editors, one configuration screen each (owner request 2026-12-09).

Framework: integrations/provider_screens.py. Only manually connected
instances use these screens; the managed local container is configured on
its own page.
"""
from integrations.provider_screens import ProviderCategory, ProviderSpec

COMMON = ('provider', 'name', 'mode', 'browser_url', 'internal_url', 'callback_base_url', 'ca_bundle',
          'max_file_mb', 'connect_timeout_s', 'request_timeout_s', 'conversion_timeout_s', 'enabled',
          'shared', 'organizations')

OFFICE = ProviderCategory(
    key='office',
    label='Office editor',
    provider_attr='provider',
    icon='fa-file-word',
    list_url='office:settings',
    new_url='office:instance_provider_new',
    edit_url='office:instance_edit',
    intro='Connect a browser editor for Word, Excel and PowerPoint files. Each editor has its own setup screen.',
    providers=(
        ProviderSpec(
            key='onlyoffice', label='ONLYOFFICE Docs', icon='fa-file-word',
            auth='jwt',
            fields=('shared_secret',),
            required=('shared_secret',),
            secrets=('shared_secret',),
            labels={'shared_secret': 'JWT secret'},
            help={'shared_secret': 'The JWT secret configured on the Document Server (services.CoAuthoring.'
                                   'secret). Published default secrets are refused. Leave blank to keep the '
                                   'stored one.'},
            summary='ONLYOFFICE Document Server; every request and callback is signed with a shared JWT secret.',
            key_location='On the Document Server: local.json → services.CoAuthoring.secret (or the JWT_SECRET '
                         'environment variable of the container).',
            steps=('Install ONLYOFFICE Docs (see Install guidance) with JWT enabled and a random secret.',
                   'Enter the browser URL, the callback URL the editor uses to reach this server, and the JWT '
                   'secret.',
                   'Save, then run the health check before enabling the instance.'),
            docs_url='https://helpcenter.onlyoffice.com/docs/installation/docs-configure-jwt.aspx',
            webhook='Save callbacks from the editor are verified with the JWT secret.',
            test_connection=True,
        ),
        ProviderSpec(
            key='collabora', label='Collabora Online', icon='fa-file-lines',
            auth='wopi',
            fields=(),
            summary='Collabora Online over WOPI; requests are verified with the server\'s proof key from '
                    'discovery, so no secret is shared.',
            key_location='No credentials: allow this server\'s host in Collabora\'s WOPI host allow-list '
                         '(storage.wopi.host in coolwsd.xml).',
            steps=('Install Collabora Online (see Install guidance) and allow this server as a WOPI host.',
                   'Enter the browser URL and the callback URL the editor uses to reach this server.',
                   'Save, then run the health check before enabling the instance. Proof-key and print/export '
                   'options are set with manage.py office_collabora.'),
            docs_url='https://sdk.collaboraonline.com/docs/installation/Configuration.html',
            test_connection=True,
        ),
    ),
)

"""Provider screens for the one-provider settings pages (113.15).

SMS (Settings → SMS Provider) and AI & LLM (Settings → AI & LLM) each used one
form with every provider's inputs. Each provider now has its own screen with
only its fields and help (framework: integrations/provider_screens.py); the
overview page shows a tile per provider and the settings shared by all of
them.

Storage is unchanged: SMS keeps one credential set on SystemSetting
(``sms_account_sid``, ``sms_auth_token``, ``sms_from_number``); AI keys and
models stay in .env. A provider screen saves only its own fields, so values a
provider does not use (Telnyx has no account SID, another LLM provider's key)
keep what is stored.
"""
from integrations.provider_screens import ProviderCategory, ProviderSpec

# --- SMS -------------------------------------------------------------------------------

SMS = ProviderCategory(
    key='sms',
    label='SMS',
    icon='fa-sms',
    list_url='core:settings_sms',
    new_url='core:settings_sms_provider',
    intro='Clientst0r sends through one SMS provider at a time. Saving a provider\'s screen makes it the '
          'sending provider.',
    labels={'sms_account_sid': 'Account SID', 'sms_auth_token': 'Auth token',
            'sms_from_number': 'From phone number'},
    providers=(
        ProviderSpec(
            key='twilio', label='Twilio', icon='fa-comment-sms', auth='api_key_secret',
            fields=('sms_account_sid', 'sms_auth_token', 'sms_from_number'),
            required=('sms_account_sid', 'sms_auth_token', 'sms_from_number'),
            secrets=('sms_auth_token',),
            labels={'sms_account_sid': 'Account SID', 'sms_auth_token': 'Auth token'},
            help={'sms_account_sid': 'Starts with AC.',
                  'sms_auth_token': 'Stored encrypted and never shown again. Leave blank to keep the stored '
                                    'token.'},
            placeholders={'sms_account_sid': 'ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'},
            summary='Twilio Programmable Messaging, signed in with the account SID and auth token.',
            key_location='Twilio Console → Account → API keys & tokens (Account SID and Auth Token).',
            steps=('Buy or port an SMS-capable number in the Twilio Console.',
                   'Copy the Account SID and Auth Token from the Console dashboard.',
                   'Enter them with the number in E.164 format, test, then save.'),
            docs_url='https://www.twilio.com/docs/messaging',
            test_connection=True,
        ),
        ProviderSpec(
            key='plivo', label='Plivo', icon='fa-comment-dots', auth='api_key_secret',
            fields=('sms_account_sid', 'sms_auth_token', 'sms_from_number'),
            required=('sms_account_sid', 'sms_auth_token', 'sms_from_number'),
            secrets=('sms_auth_token',),
            labels={'sms_account_sid': 'Auth ID', 'sms_auth_token': 'Auth token'},
            help={'sms_account_sid': 'Starts with MA or SA.',
                  'sms_auth_token': 'Stored encrypted and never shown again. Leave blank to keep the stored '
                                    'token.'},
            summary='Plivo SMS API, signed in with the auth ID and auth token.',
            key_location='Plivo console → Overview (Auth ID and Auth Token).',
            steps=('Rent an SMS-enabled number in the Plivo console.',
                   'Copy the Auth ID and Auth Token from the console overview.',
                   'Enter them with the number in E.164 format and save; send a test message to check.'),
            docs_url='https://www.plivo.com/docs/messaging/',
        ),
        ProviderSpec(
            key='vonage', label='Vonage (Nexmo)', icon='fa-message', auth='api_key_secret',
            fields=('sms_account_sid', 'sms_auth_token', 'sms_from_number'),
            required=('sms_account_sid', 'sms_auth_token', 'sms_from_number'),
            secrets=('sms_auth_token',),
            labels={'sms_account_sid': 'API key', 'sms_auth_token': 'API secret'},
            help={'sms_account_sid': 'The 8-character API key.',
                  'sms_auth_token': 'Stored encrypted and never shown again. Leave blank to keep the stored '
                                    'secret.'},
            summary='Vonage SMS API, signed in with the API key and API secret.',
            key_location='Vonage API Dashboard → API settings (API key and API secret).',
            steps=('Buy a virtual number in the Vonage API Dashboard.',
                   'Copy the API key and API secret from the dashboard.',
                   'Enter them with the number in E.164 format, test, then save.'),
            docs_url='https://developer.vonage.com/en/messaging/sms/overview',
            test_connection=True,
        ),
        ProviderSpec(
            key='telnyx', label='Telnyx', icon='fa-tower-cell', auth='api_key',
            fields=('sms_auth_token', 'sms_from_number'),
            required=('sms_auth_token', 'sms_from_number'),
            secrets=('sms_auth_token',),
            labels={'sms_auth_token': 'API key'},
            help={'sms_auth_token': 'A Telnyx V2 API key. Stored encrypted and never shown again. Leave blank '
                                    'to keep the stored key.'},
            placeholders={'sms_auth_token': 'KEYxxxxxxxx'},
            summary='Telnyx Messaging, signed in with an API key (no account SID).',
            key_location='Telnyx Mission Control Portal → Auth → API Keys.',
            steps=('Buy a number and assign it to a messaging profile in Mission Control.',
                   'Create an API key under Auth → API Keys.',
                   'Enter the key with the number in E.164 format and save; send a test message to check.'),
            docs_url='https://developers.telnyx.com/docs/messaging',
        ),
    ),
)

# --- AI & LLM ----------------------------------------------------------------------------

# Form field -> (.env name, default). Secrets are listed in AI_SECRET_FIELDS
# (core.settings_views); the shared fields are on the overview page.
AI_ENV_FIELDS = {
    'llm_provider': ('LLM_PROVIDER', 'anthropic'),
    'anthropic_api_key': ('ANTHROPIC_API_KEY', ''),
    'claude_model': ('CLAUDE_MODEL', 'claude-sonnet-4-5-20250929'),
    'moonshot_api_key': ('MOONSHOT_API_KEY', ''),
    'moonshot_model': ('MOONSHOT_MODEL', 'moonshot-v1-8k'),
    'minimax_api_key': ('MINIMAX_API_KEY', ''),
    'minimax_group_id': ('MINIMAX_GROUP_ID', ''),
    'minimax_model': ('MINIMAX_MODEL', 'abab6.5-chat'),
    'minimax_coding_api_key': ('MINIMAX_CODING_API_KEY', ''),
    'minimax_coding_model': ('MINIMAX_CODING_MODEL', 'MiniMax-M2.5'),
    'openai_api_key': ('OPENAI_API_KEY', ''),
    'openai_model': ('OPENAI_MODEL', 'gpt-4o'),
    'ollama_base_url': ('OLLAMA_BASE_URL', 'http://localhost:11434'),
    'ollama_model': ('OLLAMA_MODEL', 'llama3.2'),
    'google_maps_api_key': ('GOOGLE_MAPS_API_KEY', ''),
    'regrid_api_key': ('REGRID_API_KEY', ''),
    'attom_api_key': ('ATTOM_API_KEY', ''),
    'mapbox_access_token': ('MAPBOX_ACCESS_TOKEN', ''),
    'bing_maps_api_key': ('BING_MAPS_API_KEY', ''),
}

# Fields on the overview page (shared by every LLM provider).
AI_OVERVIEW_FIELDS = ('llm_provider', 'google_maps_api_key', 'mapbox_access_token', 'bing_maps_api_key',
                      'regrid_api_key', 'attom_api_key')

AI = ProviderCategory(
    key='ai',
    label='LLM',
    icon='fa-robot',
    list_url='core:settings_ai',
    new_url='core:settings_ai_provider',
    intro='Each LLM provider has its own screen with its key and model. The active provider is chosen below.',
    providers=(
        ProviderSpec(
            key='anthropic', label='Anthropic Claude', icon='fa-robot', auth='api_key',
            fields=('anthropic_api_key', 'claude_model'),
            required=('anthropic_api_key',), secrets=('anthropic_api_key',),
            labels={'anthropic_api_key': 'Anthropic API key', 'claude_model': 'Claude model'},
            summary='Claude models for documentation, floor plans and content enhancement.',
            key_location='console.anthropic.com → API Keys.',
            steps=('Create an API key in the Anthropic Console.',
                   'Paste it here, choose a model, test, then save.'),
            docs_url='https://docs.anthropic.com/',
            test_connection=True,
        ),
        ProviderSpec(
            key='moonshot', label='Moonshot AI (Kimi)', icon='fa-moon', auth='api_key',
            fields=('moonshot_api_key', 'moonshot_model'),
            required=('moonshot_api_key',), secrets=('moonshot_api_key',),
            labels={'moonshot_api_key': 'Moonshot API key', 'moonshot_model': 'Kimi model'},
            summary='Kimi models; strong Chinese and English support.',
            key_location='platform.moonshot.cn → API keys.',
            steps=('Create an API key on the Moonshot platform.', 'Paste it here, choose a model, test, then save.'),
            docs_url='https://platform.moonshot.cn/docs',
            test_connection=True,
        ),
        ProviderSpec(
            key='minimax', label='MiniMax Chat API', icon='fa-dragon', auth='api_key',
            fields=('minimax_api_key', 'minimax_group_id', 'minimax_model'),
            required=('minimax_api_key', 'minimax_group_id'), secrets=('minimax_api_key',),
            labels={'minimax_api_key': 'MiniMax API key', 'minimax_group_id': 'MiniMax group ID',
                    'minimax_model': 'MiniMax model'},
            summary='MiniMax chat models; needs the API key and the group ID.',
            key_location='MiniMax console → account information (group ID) and interface keys (API key).',
            steps=('Create an API key and note the group ID in the MiniMax console.',
                   'Enter both, choose a model, test, then save.'),
            docs_url='https://platform.minimax.io/docs',
            test_connection=True,
        ),
        ProviderSpec(
            key='minimax_coding', label='MiniMax Coding Plan (M2.5)', icon='fa-code', auth='api_key',
            fields=('minimax_coding_api_key', 'minimax_coding_model'),
            required=('minimax_coding_api_key',), secrets=('minimax_coding_api_key',),
            labels={'minimax_coding_api_key': 'MiniMax Coding API key', 'minimax_coding_model': 'Model'},
            summary='The MiniMax Coding Plan API (M2.5); its key differs from the Chat API key.',
            key_location='platform.minimax.io → User center → Interface key.',
            steps=('Create a Coding Plan key on platform.minimax.io.', 'Paste it here, test, then save.'),
            docs_url='https://platform.minimax.io/docs',
            test_connection=True,
        ),
        ProviderSpec(
            key='openai', label='OpenAI GPT', icon='fa-brain', auth='api_key',
            fields=('openai_api_key', 'openai_model'),
            required=('openai_api_key',), secrets=('openai_api_key',),
            labels={'openai_api_key': 'OpenAI API key', 'openai_model': 'OpenAI model'},
            summary='OpenAI GPT models.',
            key_location='platform.openai.com → API keys.',
            steps=('Create an API key on the OpenAI platform.', 'Paste it here, choose a model, test, then save.'),
            docs_url='https://platform.openai.com/docs',
            test_connection=True,
        ),
        ProviderSpec(
            key='ollama', label='Ollama (on-premises)', icon='fa-server', auth='none',
            fields=('ollama_base_url', 'ollama_model'),
            required=('ollama_base_url', 'ollama_model'),
            labels={'ollama_base_url': 'Ollama base URL', 'ollama_model': 'Model name'},
            summary='A self-hosted Ollama server; no data leaves your network and no key is needed.',
            key_location='No credentials: the URL where Ollama listens (default port 11434).',
            steps=('Install Ollama from ollama.com and pull a model (for example ollama pull llama3.2).',
                   'Enter the server URL and the model name, test, then save.'),
            docs_url='https://github.com/ollama/ollama/blob/main/docs/api.md',
            test_connection=True,
        ),
    ),
)

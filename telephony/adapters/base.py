"""The provider-neutral adapter interface (roadmap 99.1).

An adapter turns one verified provider request into ``NormalizedEvent``s and,
when the provider supports it, places a click-to-call request. Verification
failures raise ``api_access.webhook_guard.Refused`` (status + message, no
payload echoed back).
"""
from dataclasses import dataclass, field

TARGET_ENDED = 'ended'          # the call is over; ingest decides completed / missed / failed

MAX_EVENTS_PER_REQUEST = 100
PAYLOAD_KEYS_LIMIT = 30
PAYLOAD_VALUE_LIMIT = 200


class ProviderError(Exception):
    """The provider refused or failed a request. ``message`` is safe to store (no secrets)."""


class ProviderTimeout(ProviderError):
    """No answer within the timeout: the provider may or may not have acted."""


@dataclass
class NormalizedEvent:
    event_key: str                 # unique per connection; duplicates are ignored
    call_id: str                   # the provider's id for the whole call (root leg)
    status: str                    # the provider's own status word, for the timeline
    target: str                    # a telephony.models STATE_* or TARGET_ENDED or '' (no change)
    leg: str = 'primary'
    direction: str = ''            # inbound / outbound / '' (unknown from this event)
    from_raw: str = ''
    to_raw: str = ''
    remote_raw: str = ''           # the external party, when this event tells
    agent_address: str = ''        # the extension / address that rang
    occurred_at: object | None = None
    seq: int | None = None
    duration_s: int | None = None
    outcome: str = ''
    correlation: str = ''          # our click-to-call correlation id, when the provider echoes it
    recording_url: str = ''
    payload: dict = field(default_factory=dict)


def clip_payload(data, keys):
    """Allow-listed, size-capped copy of provider fields for the timeline."""
    out = {}
    for key in keys[:PAYLOAD_KEYS_LIMIT]:
        value = data.get(key)
        if value not in (None, ''):
            out[key] = str(value)[:PAYLOAD_VALUE_LIMIT]
    return out


class Adapter:
    key = ''
    label = ''
    capabilities = frozenset()     # {'click_to_call'}

    def parse(self, request, connection, body):
        """Verify the request and return a list of NormalizedEvent."""
        raise NotImplementedError

    def originate(self, connection, agent_address, target_e164, callback_url):
        """Ring ``agent_address`` and then connect ``target_e164``. Returns the provider call id."""
        raise ProviderError('This provider does not support click-to-call.')

    def credential_fields(self):
        """[(name, label, secret)] the settings form asks for."""
        return []

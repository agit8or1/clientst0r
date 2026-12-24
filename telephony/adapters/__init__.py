"""Adapter registry: provider key -> adapter instance."""
from .signed import SignedContractAdapter
from .twilio import TwilioAdapter

ADAPTERS = {a.key: a for a in (TwilioAdapter(), SignedContractAdapter())}


def adapter_for(connection):
    return ADAPTERS.get(connection.provider)

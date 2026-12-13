"""Re-export: the shared helper lives in core.credential_destination (51.149)."""
from core.credential_destination import (  # noqa: F401
    REENTER_MESSAGE, DestinationBoundSecretsMixin, audit_destination_change, describe_destination,
    destination_changes, secrets_to_reenter)

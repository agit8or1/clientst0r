"""Module switches for the security operations layer (roadmap 82.6).

Ingestion has always had its own switch (EventSettings.ingestion_enabled,
checked by the projection run). These cover the other modules that exist
today:

* correlation — grouping new security alerts into incidents
  (security_alerts.models._correlate_alert_to_incident) and the related-
  events grouping in the event layer;
* automation — alert ticket rules (adapters.base._maybe_auto_ticket) and
  remediation playbooks marked to run automatically; with automation off a
  matching playbook is only suggested and waits for approval as usual;
* ai_analysis — OPTIONAL AI incident analysis; needs psa_ai_enabled as well.

Switches default to on so an upgrade changes nothing. A failure to read the
settings keeps the default rather than breaking ingestion.
"""
import logging

logger = logging.getLogger(__name__)

CORRELATION = 'correlation_enabled'
AUTOMATION = 'automation_enabled'
AI_ANALYSIS = 'ai_analysis_enabled'
SWITCHES = (CORRELATION, AUTOMATION, AI_ANALYSIS)


def enabled(name):
    if name not in SWITCHES:
        raise ValueError(name)
    try:
        from .models import EventSettings
        return bool(getattr(EventSettings.get(), name))
    except Exception:  # noqa: BLE001 — see module docstring
        logger.warning('events: could not read module switch %s', name, exc_info=True)
        return True

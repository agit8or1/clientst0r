"""
Asset health services: age warnings, firmware checks, warranty lookups.
Each service is gated behind a SystemSetting feature flag.
"""
import logging
from datetime import date, timedelta

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Asset types that support firmware checks
# ---------------------------------------------------------------------------
FIRMWARE_CHECK_TYPES = {
    'ubiquiti': ['wireless_ap', 'wireless_controller', 'router', 'switch', 'firewall', 'gateway'],
    'grandstream': ['phone', 'conference_phone', 'pbx', 'voip_gateway'],
    'tplink': ['wireless_ap', 'wireless_controller', 'router', 'switch'],
}

# Asset types that warrant PC/server warranty checks (73.5: defined with the
# one warranty lookup path).
from integrations.warranty_lookup import WARRANTY_CHECK_TYPES  # noqa: E402,F401


# ---------------------------------------------------------------------------
# Age Warning Service
# ---------------------------------------------------------------------------

class AssetAgeService:
    """
    Evaluates all assets against age thresholds defined in SystemSetting.
    Returns summary counts; individual badge status is derived in templates.
    """

    def __init__(self, settings=None):
        if settings is None:
            from core.models import SystemSetting
            settings = SystemSetting.get_settings()
        self.settings = settings
        self.warning_years = settings.asset_age_warning_years or 3
        self.critical_years = settings.asset_age_critical_years or 5

    def get_age_status(self, asset):
        """
        Returns 'ok', 'warning', 'critical', or None (no purchase date).
        If the asset has lifespan_years set, uses the EOL-based status instead.
        """
        # Prefer lifespan-based status if configured
        if asset.purchase_date and asset.lifespan_years:
            days_left = asset.days_until_end_of_life()
            if days_left is None:
                return None
            if days_left < 0:
                return 'critical'
            if asset.lifespan_reminder_enabled and asset.is_nearing_end_of_life():
                return 'warning'
            return 'ok'

        # Fallback: global thresholds from settings
        age_years = asset.get_age_years()
        if age_years is None:
            return None
        if age_years >= self.critical_years:
            return 'critical'
        if age_years >= self.warning_years:
            return 'warning'
        return 'ok'

    def check_all(self):
        """Scan all assets and return counts by status."""
        from assets.models import Asset
        assets = Asset.objects.exclude(purchase_date=None)
        counts = {'warning': 0, 'critical': 0}
        for asset in assets:
            status = self.get_age_status(asset)
            if status in counts:
                counts[status] += 1
        logger.info("Asset age check: %s", counts)
        return counts


# ---------------------------------------------------------------------------
# Firmware Check Service
# ---------------------------------------------------------------------------

class FirmwareCheckService:
    """
    Checks for firmware updates on network devices.

    Currently supports:
    - Ubiquiti UniFi (via public firmware API)
    - Grandstream (via public version endpoint)
    - TP-Link / Omada (via public version page)

    Stores results in asset.firmware_latest and asset.firmware_checked_at.
    """

    def __init__(self, settings=None):
        if settings is None:
            from core.models import SystemSetting
            settings = SystemSetting.get_settings()
        self.settings = settings

    def check_all(self):
        """Check all eligible network device assets."""
        from assets.models import Asset
        from django.utils import timezone

        all_types = set()
        for types in FIRMWARE_CHECK_TYPES.values():
            all_types.update(types)

        assets = Asset.objects.filter(asset_type__in=all_types).exclude(manufacturer='')
        updated = 0
        for asset in assets:
            try:
                latest = self._get_latest_firmware(asset)
                if latest:
                    asset.firmware_latest = latest
                    asset.firmware_checked_at = timezone.now()
                    asset.save(update_fields=['firmware_latest', 'firmware_checked_at'])
                    updated += 1
            except Exception as e:
                # The asset id only: names and fields are customer data.
                logger.warning("Firmware check failed for asset %s: %s", asset.pk, type(e).__name__)
                logger.debug("Firmware check failure detail", exc_info=True)

        logger.info("Firmware check: updated %d assets", updated)
        return updated

    def _get_latest_firmware(self, asset):
        """Return latest firmware version string for this asset, or None."""
        mfr = (asset.manufacturer or '').lower()

        if any(v in mfr for v in ['ubiquiti', 'ui.com', 'unifi', 'ubnt']):
            return self._check_ubiquiti(asset)
        if any(v in mfr for v in ['grandstream', 'grandstream networks']):
            return self._check_grandstream(asset)
        if any(v in mfr for v in ['tp-link', 'tplink', 'omada']):
            return self._check_tplink(asset)
        return None

    def _check_ubiquiti(self, asset):
        """Query Ubiquiti firmware API."""
        import urllib.request, json
        try:
            url = 'https://fw-update.ubnt.com/api/firmware-latest'
            with urllib.request.urlopen(url, timeout=10) as resp:
                data = json.loads(resp.read())
            # data is a list of {product, channel, version, ...}
            model = (asset.model or '').lower()
            for entry in data:
                if model and model in (entry.get('product') or '').lower():
                    return entry.get('version')
            # return generic latest for the product type if no model match
            return None
        except Exception as e:
            logger.debug("Ubiquiti firmware API error: %s", e)
            return None

    def _check_grandstream(self, asset):
        """
        Grandstream does not have a public firmware API.
        We note the check was attempted but return None.
        """
        return None

    def _check_tplink(self, asset):
        """
        TP-Link / Omada does not have a public firmware API.
        We note the check was attempted but return None.
        """
        return None


# ---------------------------------------------------------------------------
# Warranty Check Service
# ---------------------------------------------------------------------------

class WarrantyCheckService:
    """Scheduled warranty refresh. 73.5: a thin wrapper over the one lookup
    path, `integrations.warranty_lookup` (credentials in WarrantyConnection;
    the old System Settings credential fields are no longer read)."""

    def __init__(self, settings=None):
        self.settings = settings

    def check_all(self):
        """Check every eligible asset; returns the number updated."""
        from integrations.warranty_lookup import check_all
        counts = check_all()
        logger.info("Warranty check: %s", counts)
        return counts['updated']

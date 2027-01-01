"""Administration → Modules → "Location maps" switches every address lookup:
with it off no address or position is sent to a map, property or picture
service (157.10)."""

OFF_MESSAGE = 'Address lookups are off. An administrator can switch on "Location maps" under Administration → Modules.'


def lookups_on() -> bool:
    from core.models import SystemSetting
    return bool(SystemSetting.get_settings_for_request().locations_map_enabled)


def lookup_error(text: str) -> str:
    """What to say when a lookup gave nothing: `text`, or that lookups are off."""
    return text if lookups_on() else OFF_MESSAGE


def google_maps_key() -> str:
    """The key for the map on a location page; '' while lookups are off."""
    from core import ai_config
    return ai_config.get('GOOGLE_MAPS_API_KEY') if lookups_on() else ''


def require_lookups():
    if not lookups_on():
        from django.core.management.base import CommandError
        raise CommandError(OFF_MESSAGE)

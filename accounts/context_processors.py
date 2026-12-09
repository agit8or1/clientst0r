"""
Context processors for accounts app
"""

from django.db.utils import OperationalError, ProgrammingError

from core.backgrounds import DEFAULT_COLOR, DEFAULT_PRESET, preset_url, random_url
from core.models import SystemSetting

# Palettes in static/css/themes.css that are dark, so the page also gets
# Bootstrap's dark mode (data-bs-theme="dark"). Nord is a light palette (pale
# grey page, dark text) despite its reputation; it was listed as dark here and
# in two stylesheets until v3.17.677, which put light Bootstrap components on
# it with white text.
DARK_THEMES = frozenset({'professional', 'dark', 'dracula', 'monokai'})
# The two ends of the navbar theme toggle.
TOGGLE_DARK_THEME = 'professional'
TOGGLE_LIGHT_THEME = 'default'
# What a page renders with when there is no profile to ask (signed out).
ANONYMOUS_THEME = 'default'
# 113.5: the System choice follows the device's prefers-color-scheme. The page
# is rendered with the light palette and static/js/theme_system.js (loaded in
# <head>, before first paint) switches <html> to the dark one when the device
# prefers dark, and back again when the setting changes.
SYSTEM_THEME = 'system'
SYSTEM_LIGHT_THEME = 'default'
SYSTEM_DARK_THEME = 'professional'
DENSITIES = frozenset({'compact', 'comfortable'})
DEFAULT_DENSITY = 'compact'


def is_dark_theme(theme) -> bool:
    return theme in DARK_THEMES


def design_token_theme(theme) -> str:
    """data-cs-theme for <html> (static/css/tokens.css): 'light', 'dark' or 'system'."""
    if theme == SYSTEM_THEME:
        return 'system'
    return 'dark' if is_dark_theme(theme) else 'light'


LOCALE_LABELS = {
    'en-us': 'English (US)',
    'es':    'Spanish',
    'fr':    'French',
    'de':    'German',
    'pt-br': 'Portuguese (Brazil)',
}


def user_theme(request):
    """
    Add user theme, background, and UI preferences to template context.

    v3.17.527: the background is a two-step decision. The system-wide policy in
    SystemSetting decides *who* chooses; only when it is 'user' do we look at
    the profile at all. Everything else is enforced for every user, which is the
    point of a master setting.
    """
    theme = ANONYMOUS_THEME
    density = DEFAULT_DENSITY
    background_mode = 'none'
    background_url = None
    background_color = None
    background_locked = False
    background_locked_label = ''
    tooltips_enabled = True  # Default to enabled for non-authenticated users
    time_format = '24'
    workspace_level = 'standard'

    policy, policy_settings = _background_policy()

    if request.user.is_authenticated and hasattr(request.user, 'profile'):
        profile = request.user.profile
        theme = profile.theme
        density = getattr(profile, 'ui_density', DEFAULT_DENSITY)
        if density not in DENSITIES:
            density = DEFAULT_DENSITY
        tooltips_enabled = getattr(profile, 'tooltips_enabled', True)
        time_format = getattr(profile, 'time_format', '24')
        workspace_level = getattr(profile, 'workspace_level', 'standard')
        if workspace_level not in ('essentials', 'standard', 'advanced'):
            workspace_level = 'standard'

        if policy == 'user':
            background_mode = profile.background_mode
            if background_mode == 'custom' and profile.background_image:
                background_url = profile.background_image.url
            elif background_mode == 'preset':
                background_url = preset_url(
                    getattr(profile, 'preset_background', DEFAULT_PRESET))
            elif background_mode == 'solid_color':
                background_color = getattr(profile, 'background_color', DEFAULT_COLOR)
            elif background_mode == 'random':
                background_url = random_url()

    if policy != 'user':
        background_mode, background_url, background_color = _enforced_background(
            policy, policy_settings)
        background_locked = True
        background_locked_label = dict(
            SystemSetting.BACKGROUND_POLICIES).get(policy, policy)

    # Language / locale
    user_locale_code = getattr(request, 'LANGUAGE_CODE', 'en-us') or 'en-us'
    user_locale_label = LOCALE_LABELS.get(user_locale_code, 'English (US)')

    theme_mode = design_token_theme(theme)
    if theme == SYSTEM_THEME:
        # Server-side first paint is the light palette; theme_system.js moves it.
        theme = SYSTEM_LIGHT_THEME

    return {
        'user_theme': theme,
        # base.html: data-bs-theme on <html>, and the toggle's sun/moon icon.
        'user_theme_is_dark': is_dark_theme(theme),
        # base.html: data-cs-theme on <html> ('system' also adds
        # data-theme-mode="system" for theme_system.js).
        'user_theme_mode': theme_mode,
        'user_theme_system_light': SYSTEM_LIGHT_THEME,
        'user_theme_system_dark': SYSTEM_DARK_THEME,
        # base.html: data-density on <html> (ui.css density tokens).
        'user_density': density,
        'user_background_mode': background_mode,
        'user_background_url': background_url,
        'user_background_color': background_color,
        # Set when an admin policy is in force; the profile page uses these to
        # grey out its own controls and say why.
        'background_locked': background_locked,
        'background_locked_label': background_locked_label,
        'tooltips_enabled': tooltips_enabled,
        'user_time_format': time_format,
        # 113.9: base.html data-workspace; static/js/workspace_layout.js.
        'workspace_level': workspace_level,
        'user_locale_code': user_locale_code,
        'user_locale_label': user_locale_label,
    }


def background_is_locked() -> bool:
    """True when an administrator policy overrides per-user backgrounds.

    Public because the profile view needs it too: the controls render inside a
    disabled <fieldset>, which submits nothing, so the view has to preserve the
    stored values rather than let a save blank them.
    """
    policy, _ = _background_policy()
    return policy != 'user'


def _background_policy():
    """Return (policy, settings). Falls back to 'user' if settings are absent.

    Deliberately narrow except: a missing settings row (fresh install, or a
    migration that has not run yet) must not take down every page render, but a
    real error should still surface.
    """
    try:
        settings_obj = SystemSetting.get_settings_for_request()
    except (OperationalError, ProgrammingError, SystemSetting.DoesNotExist):
        return 'user', None
    return getattr(settings_obj, 'background_policy', 'user') or 'user', settings_obj


def _enforced_background(policy, settings_obj):
    """(mode, url, color) for an admin-enforced policy.

    An 'image' policy with no image uploaded yet falls back to no background
    rather than a broken one — the admin has chosen the mode but not finished.
    """
    if settings_obj is None:
        return 'none', None, None
    if policy == 'image':
        image = getattr(settings_obj, 'background_image', None)
        return ('custom', image.url, None) if image else ('none', None, None)
    if policy == 'random':
        return 'random', random_url(), None
    if policy == 'color':
        if getattr(settings_obj, 'background_color_style', 'solid') == 'preset':
            return 'preset', preset_url(settings_obj.background_preset), None
        return 'solid_color', None, settings_obj.background_color or DEFAULT_COLOR
    return 'none', None, None


def report_export(request):
    """`can_export_reports` for the report pages (64.8): whether the export
    buttons (CSV / PDF / spreadsheet, generated report downloads) are shown.
    Same rule as the server-side refusal in SectionPermissionMiddleware
    (accounts.permission_utils.can_export_reports). Evaluated lazily and at
    most once per request: the template calls it only where a button is."""
    cache = {}

    def can_export_reports():
        if 'v' not in cache:
            from accounts.permission_utils import can_export_reports as rule
            user = getattr(request, 'user', None)
            try:
                cache['v'] = bool(user is not None and user.is_authenticated
                                  and rule(user, getattr(request, 'current_organization', None)))
            except Exception:
                cache['v'] = False
        return cache['v']
    return {'can_export_reports': can_export_reports}

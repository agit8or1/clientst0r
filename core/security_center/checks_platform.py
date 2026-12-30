"""Exposure, encryption and keys, certificate, updates, backup and restore."""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.utils import timezone

from .base import attention, critical, day, n, names, not_applicable, ok, unknown

SCAN_FRESH_DAYS = 14
RESTORE_FRESH_DAYS = 90
MONITOR_FRESH = timedelta(days=2)


# --- exposure ----------------------------------------------------------------

def _setting_problems():
    """[(critical?, text)] for each server setting weaker than its shipped production value."""
    checks = (
        (settings.DEBUG, True, 'debug pages are on and show internals'),
        ('*' in settings.ALLOWED_HOSTS, False, 'any host name is accepted'),
        (not settings.SECURE_SSL_REDIRECT, False, 'plain HTTP is not redirected to HTTPS'),
        (not settings.SESSION_COOKIE_SECURE, False, 'the session cookie may travel over plain HTTP'),
        (not settings.CSRF_COOKIE_SECURE, False, 'the request-forgery cookie may travel over plain HTTP'),
        (not settings.SECURE_HSTS_SECONDS, False, 'browsers are not told to stay on HTTPS'),
        (settings.CSP_REPORT_ONLY, False, 'the content security policy only reports'),
        (not settings.STRICT_PROXY_HEADERS, False, 'forwarding headers are accepted from any peer'),
        (getattr(settings, 'ALLOW_PRIVATE_IP_INTEGRATIONS', False), False,
         'integrations may connect to private network addresses'),
    )
    return [(severe, text) for bad, severe, text in checks if bad]


def server_settings():
    problems = _setting_problems()
    from api_mobile.token_ttl import active_ttl_days
    if active_ttl_days() == 0:
        problems.append((False, 'mobile app sign-ins never expire'))
    if not problems:
        return ok('All checked server settings have their secure value.')
    build = critical if any(severe for severe, _t in problems) else attention
    return build(f'{n(len(problems), "server setting")} weaker than shipped: '
                 + '; '.join(text for _s, text in problems) + '.',
                 'Each one removes a layer that is on by default in production.')


def network_restriction():
    from core.models import FirewallSettings
    fw = FirewallSettings.objects.first()
    parts = [label for label, on in (('address rules', getattr(fw, 'ip_firewall_enabled', False)),
                                     ('country rules', getattr(fw, 'geoip_firewall_enabled', False))) if on]
    if parts:
        return ok(f'Restricted by {" and ".join(parts)} in Clientst0r.')
    return unknown('No address or country rules in Clientst0r.',
                   'A VPN, proxy or network firewall may still restrict access; Clientst0r cannot see that.')


def proxy_tls():
    from core.models import SystemSetting
    url = (SystemSetting.get_settings().site_url or '').strip()
    if url and urlsplit(url).scheme != 'https':
        return attention('The site address does not use HTTPS.',
                         'Links in e-mails and the portal send people to an unencrypted address.')
    return unknown('Protocol versions, ciphers and limits of the web server or proxy are not visible here.',
                   'They are set outside Clientst0r.')


def root_helper():
    from core import root_helper as helper
    if helper.needs_bootstrap():
        return attention('The restricted system helper is not installed.',
                         'Older passwordless system rules on this server can be used to gain full control of it.')
    if helper.is_installed():
        return ok('The restricted system helper is installed.')
    return not_applicable('This installation is not a native service, so it needs no system helper.')


def _own_certificate():
    """The newest-checked website monitor of this installation's own address, or None."""
    from core.models import SystemSetting
    from monitoring.models import WebsiteMonitor
    host = urlsplit((SystemSetting.get_settings().site_url or '').strip()).hostname
    if not host:
        return None
    rows = WebsiteMonitor._base_manager.filter(is_enabled=True, ssl_enabled=True, url__icontains=host)
    same = [m for m in rows.order_by('-last_checked_at')[:50] if urlsplit(m.url).hostname == host]
    return same[0] if same else None


def certificate():
    monitor = _own_certificate()
    if monitor is None:
        return unknown('No website monitor watches the certificate of this site.',
                       'The certificate belongs to the web server or proxy. Add a website monitor for the site address.')
    now = timezone.now()
    if not monitor.ssl_expires_at or not monitor.last_checked_at or now - monitor.last_checked_at > MONITOR_FRESH:
        return unknown(f'The monitor of this site has no recent result (last check {day(monitor.last_checked_at)}).',
                       'An old result says nothing about the certificate in use today.')
    observed = f'The certificate of this site ends on {day(monitor.ssl_expires_at)}.'
    if monitor.ssl_expires_at <= now:
        return critical(observed, 'It has expired: browsers warn or refuse.')
    if monitor.is_ssl_expiring_soon:
        return attention(observed, f'Less than {monitor.ssl_warning_days} days left.')
    return ok(observed)


# --- encryption and keys -----------------------------------------------------

def required_keys():
    from core.upgrade.preflight import check_keys
    result = check_keys()
    if result.status == 'fail':
        return critical('A required key is missing or not valid.',
                        'Without valid keys stored secrets cannot be read or are not protected.',
                        details=names([result.detail]))
    if result.status != 'ok':
        return attention('The required keys are set, but the file that holds them can be read by other accounts.',
                         'Anyone with an account on the server could copy the keys.', details=names([result.detail]))
    return ok('All required keys are set and valid.', 'Key values are never shown.')


def vault_encryption():
    from vault.security_summary import _encryption, _keystore
    keys, entries = _keystore(), _encryption(None)
    total = entries['entries_total'] + entries['personal_total']
    current = entries['entries_v3'] + entries['personal_v3']
    if keys['mode'] == 'unknown':
        return unknown('The state of the vault keys could not be read.', 'This is not a pass.')
    observed = f'{current} of {n(total, "vault entry", "vault entries")} use a key of their own under the root key.'
    if keys['mode'] == 'error':
        return critical('The vault root key cannot be used. ' + observed,
                        'Vault entries under it cannot be opened until it is restored.', details=names(keys['problems']))
    if keys['mode'] == 'legacy':
        return attention('No separate vault root key. ' + observed,
                         'Entries are encrypted, but all of them depend on the one application key.')
    if current < total:
        return attention(observed, 'The remaining entries still depend on the application key.')
    return ok(observed, 'The root key is kept outside the database.')


def vault_recovery():
    from vault.security_summary import _keystore, _lockdowns
    keys = _keystore()
    code = 'yes' if _lockdowns(None)['recovery_code_configured'] else 'no'
    tail = f' Lockdown recovery code set: {code}.'
    if keys['kit_state'] == 'current':
        return ok(f'The recovery kit was verified on {day(keys["kit_verified_at"])} and covers the current keys.' + tail)
    if keys['kit_state'] == 'not_applicable':
        return unknown('The vault depends on the application key; there is no recovery kit.' + tail,
                       'Clientst0r cannot see whether a copy of that key is kept off this server. Without one, a '
                       'lost server means lost vault entries.')
    if keys['kit_state'] == 'unknown':
        return unknown('The state of the recovery kit could not be read.' + tail, 'This is not a pass.')
    return attention('No verified recovery kit covers the current vault keys.' + tail,
                     'If the server is lost, the vault could not be opened from a backup.')


def storage_encryption():
    return unknown('Encryption of the disk, the database files and the database connection is not visible here.',
                   'Clientst0r encrypts vault entries and stored credentials itself. Tickets, documents and other '
                   'records rely on the server.')


# --- updates and scans -------------------------------------------------------

def app_version():
    from config.version import VERSION
    from core.updater import UpdateService
    info = UpdateService().check_for_updates(fetch=False)
    observed = f'Installed version {VERSION}.'
    if info['channels'].get('never_checked'):
        return unknown(observed, 'No update check has completed yet.')
    if info['update_available']:
        newer = info['target'].get('version') or 'a newer build'
        return attention(f'{observed} Available: {newer}.', 'Fixes in the newer release are not installed.')
    if info['stale']:
        return unknown(observed, 'The last update check is too old to say whether a newer release exists.')
    return ok(observed, 'No newer release was known at the last update check.')


def _scan_age(scan):
    """'' while the scan is recent enough to rely on, else why not."""
    if scan is None:
        return 'No scan has been recorded.'
    if timezone.now() - scan.scan_date > timedelta(days=SCAN_FRESH_DAYS):
        return f'The last scan is older than {SCAN_FRESH_DAYS} days.'
    return ''


def python_packages():
    from core.models import PythonPackageScan
    scan = PythonPackageScan.objects.defer('scan_data').first()
    stale = _scan_age(scan)
    if scan is None:
        return unknown(stale, 'Known vulnerabilities in installed packages have not been looked for.')
    if not scan.scan_succeeded:
        return unknown(f'The scan of {day(scan.scan_date)} did not finish.', 'A failed scan is not a pass.')
    observed = (f'Scan of {day(scan.scan_date)}: {n(scan.total_vulnerabilities, "known vulnerability", "known vulnerabilities")} '
                f'in {scan.vulnerable_packages} of {n(scan.total_packages, "package")} ({scan.critical_count} critical, '
                f'{scan.high_count} high, {scan.unknown_count} unrated).')
    if scan.critical_count:
        return critical(observed, 'A critical vulnerability is known in an installed package.')
    if scan.total_vulnerabilities:
        return attention(observed, 'Vulnerabilities are known in installed packages.')
    if stale:
        return unknown(observed, stale)
    return ok(observed, 'Only published vulnerabilities can be found.')


def system_packages():
    from core.models import SystemPackageScan
    scan = SystemPackageScan.objects.defer('scan_data').first()
    stale = _scan_age(scan)
    if scan is None:
        return unknown(stale, 'Pending security updates of the operating system are not known.')
    observed = (f'Scan of {day(scan.scan_date)}: {n(scan.security_updates, "security update")} pending among '
                f'{n(scan.total_packages, "package")}.')
    if scan.security_updates:
        return attention(observed, 'The operating system lacks published security fixes.')
    if stale:
        return unknown(observed, stale)
    return ok(observed)


# --- backup and restore ------------------------------------------------------

def offsite_backup():
    from core.offhost_backup.service import health
    from core.readiness import _external_backup_statement
    h = health()
    state, details = h['state'], names([h['detail']])
    if state == 'ok':
        return ok('Encrypted backups reach another host on schedule.', details=details)
    if state in ('not_configured', 'disabled'):
        if _external_backup_statement(state):
            return unknown('An administrator recorded that backups are made outside Clientst0r.',
                           'Clientst0r does not check those backups.')
        return attention('Backups to another host are not set up.' if state == 'not_configured'
                         else 'Backups to another host are switched off.',
                         'Losing this server would lose the data and the keys together.')
    if state == 'unverified':
        return attention('Backups reach another host, but none has passed a restore check recently.',
                         'A backup that was never opened may not be usable.', details=details)
    text = {'verify_failed': 'The newest backup failed its restore check.',
            'stale': 'No backup has reached the other host recently.',
            'not_ready': 'Backups to another host are switched on but cannot run.'}.get(state)
    if text is None:
        return unknown('The backup state is not recognised.', 'This is not a pass.')
    return critical(text, 'There may be no usable recent copy off this server.', details=details)


def restore_evidence():
    from core.models import OffhostBackupConfig
    from vault.models_rotation import VaultMigrationRun
    archive = OffhostBackupConfig.objects.filter(pk=1).values_list('last_verified_ok_at', flat=True).first()
    vault = (VaultMigrationRun.objects.filter(stage='restore_test', ok=True).order_by('-at')
             .values_list('at', flat=True).first())
    observed = f'Last backup that passed a restore check: {day(archive)}. Last vault restore test passed: {day(vault)}.'
    newest = max((d for d in (archive, vault) if d), default=None)
    if newest is None:
        return attention(observed, 'Nothing shows that this installation can be brought back from a backup.')
    if timezone.now() - newest > timedelta(days=RESTORE_FRESH_DAYS):
        return attention(observed, f'The last proof is older than {RESTORE_FRESH_DAYS} days.')
    return ok(observed, 'These checks open a backup; they are not a full recovery exercise.')

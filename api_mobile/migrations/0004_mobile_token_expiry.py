# 8.22: mobile tokens now expire (MOBILE_TOKEN_TTL_DAYS, default 90 days).
# Unrevoked tokens issued without an expiry get one here instead of expiring
# at once: last use (or issue) + the lifetime, never sooner than 7 days after
# this migration (api_mobile.token_ttl.legacy_expiry), so an upgrade signs
# nobody out mid-shift. With MOBILE_TOKEN_TTL_DAYS=0 nothing changes.
from django.db import migrations
from django.utils import timezone


def stamp_legacy_expiry(apps, schema_editor):
    from api_mobile.token_ttl import active_ttl_days, legacy_expiry
    ttl = active_ttl_days()
    if not ttl:
        return
    Token = apps.get_model('api_mobile', 'MobileAuthToken')
    now = timezone.now()
    rows = Token.objects.filter(expires_at__isnull=True, revoked_at__isnull=True)
    for row in rows.only('pk', 'created_at', 'last_used_at').iterator():
        Token.objects.filter(pk=row.pk, expires_at__isnull=True).update(
            expires_at=legacy_expiry(row.created_at, row.last_used_at, ttl, now))


class Migration(migrations.Migration):

    dependencies = [
        ('api_mobile', '0003_mobileauthtoken_mfa_verified'),
    ]

    operations = [
        migrations.RunPython(stamp_legacy_expiry, migrations.RunPython.noop),
    ]

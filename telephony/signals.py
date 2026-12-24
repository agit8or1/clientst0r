"""Keep the phone index current while telephony is on (roadmap 99.3).

When telephony is off nothing is indexed (and nothing is read); turning it
on rebuilds the index (telephony.views.settings_page)."""
import logging

from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

logger = logging.getLogger(__name__)


def _enabled():
    from django.db import DatabaseError

    from .models import TelephonySettings
    try:
        return TelephonySettings.is_enabled()
    except DatabaseError:  # table missing during migrate
        return False


@receiver(post_save, sender='assets.Contact', dispatch_uid='telephony_contact_saved')
def contact_saved(sender, instance, raw=False, **kwargs):
    if raw or not _enabled():
        return
    from .matching import refresh_contact
    refresh_contact(instance)


@receiver(post_delete, sender='assets.Contact', dispatch_uid='telephony_contact_deleted')
def contact_deleted(sender, instance, **kwargs):
    from .matching import forget
    from .models import PhoneIndex
    forget(PhoneIndex.KIND_CONTACT, instance.pk)


@receiver(post_save, sender='core.Organization', dispatch_uid='telephony_org_saved')
def organization_saved(sender, instance, raw=False, **kwargs):
    if raw or not _enabled():
        return
    from .matching import refresh_organization
    refresh_organization(instance)

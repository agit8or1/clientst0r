"""Tells chosen people that a report is ready (158.17). The message carries the
title and an address that needs a sign-in, never the content of the report.

Who may open the report is checked when people are chosen and again when the
message goes out, so nobody who lost access in between hears about it.
"""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from accounts.models import Membership
from psa.visibility import msp_staff_q

from . import access, portal, reports, switches
from .models import CryptoReport, ReportDelivery

KIND = 'crypto_report'
MOST = 50


def _open_to_customer(report):
    return bool(report.organization_id and switches.feature_enabled('portal_enabled')
                and switches.scope_enabled(report.organization_id)
                and reports.published(report.organization).filter(pk=report.pk).exists())


def _in_use(report):
    on = switches.scope_enabled(report.organization_id) if report.organization_id else True
    return on and switches.feature_enabled('reports_enabled') and report.status != CryptoReport.WITHDRAWN


def path_for(user, report):
    """Where this person can open the report; '' when they can't."""
    if not user.is_active or not _in_use(report):
        return ''
    if access.is_staff(user):
        return reverse('crypto_security:report_detail', args=[report.organization_id or 0, report.pk]) if reports.can_read(
            user, report) else ''
    member = _open_to_customer(report) and Membership.objects.filter(
        user=user, organization=report.organization, is_active=True).exists()
    return reverse('portal:crypto_report', args=[report.pk]) if member and access.has_perm(
        user, report.organization, portal.VIEW) else ''


def candidates(report):
    """People with an e-mail address who can open this report now."""
    who = Q(is_superuser=True) | msp_staff_q()
    if _open_to_customer(report):
        who |= Q(memberships__organization=report.organization)
    users = get_user_model().objects.filter(who, is_active=True).exclude(email='').distinct()
    return sorted((user for user in users if path_for(user, report)), key=lambda u: (u.get_full_name() or u.username).lower())


def send(report, users, by):
    """Queue one message per person. Refuses the whole list when one of them can't open the report."""
    if not switches.feature_enabled('notifications_enabled'):
        raise ValidationError('Messages are switched off in the settings.')
    users = list(users)
    if not 0 < len(users) <= MOST:
        raise ValidationError(f'Choose between 1 and {MOST} people.')
    if any(not user.email or not path_for(user, report) for user in users):
        raise ValidationError('Someone in this list has no e-mail address or can\'t open this report.')
    from core import delivery_outbox
    with transaction.atomic():
        rows = [ReportDelivery.objects.create(report=report, user=user, requested_by=by) for user in users]
        delivery_outbox.enqueue_many(KIND, [{'delivery': row.pk} for row in rows])
    return rows


def after_schedule(row, report):
    """The recipients of a schedule who can open what was just made. Returns a note for its page."""
    people = list(row.recipients.all())
    if not people:
        return ''
    able = [user for user in people if user.email and path_for(user, report)]
    try:
        if able:
            send(report, able, row.owner)
    except ValidationError as exc:
        return f', nobody told: {exc.messages[0]}'
    left = len(people) - len(able)
    return f', told: {len(able)}' + (f', without access now: {left}' if left else '')


def _refuse(row, reason):
    from core.delivery_outbox import Cancel
    row.status, row.note = ReportDelivery.REFUSED, reason
    row.save(update_fields=['status', 'note'])
    raise Cancel(reason)


def deliver_outbox_row(outbox):
    from core import mailer
    from core.delivery_outbox import Cancel, Retry
    from core.models import SystemSetting
    row = ReportDelivery.objects.select_related('user', 'report__organization').filter(pk=outbox.payload['delivery']).first()
    if row is None or row.status == ReportDelivery.SENT:
        raise Cancel('Nothing to send.')
    conf, path = SystemSetting.get_settings(), path_for(row.user, row.report)
    if not switches.feature_enabled('notifications_enabled') or not conf.smtp_enabled:
        _refuse(row, 'Messages or e-mail are switched off.')
    switches.hold_messages()
    if not path or not row.user.email:
        _refuse(row, 'This person can\'t open the report any more, or has no e-mail address.')
    connection = mailer.get_smtp_connection(conf)
    if connection is None:
        raise Retry('No connection to the e-mail server.')
    body = '\n'.join(['A report is ready:', row.report.title, '', f'Sign in to open it: {mailer.site_url(conf)}{path}', '',
                      'The report is confidential. This message does not contain any of it.'])
    if not mailer.send_to_recipients(connection, mailer.default_from_email(conf), [row.user.email],
                                     f'[{mailer.brand_name(conf)}] Report ready: {row.report.title}'.replace('\n', ' '), body):
        raise Retry('The e-mail was not accepted.')
    row.status, row.sent_at = ReportDelivery.SENT, timezone.now()
    row.save(update_fields=['status', 'sent_at'])

"""Stored reports, saved report templates and report schedules (158)."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from core.models import Organization


class ReportTemplate(models.Model):
    """A report someone put together from the fixed datasets. No customer: usable for every customer."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    name = models.CharField(max_length=200)
    blocks = models.JSONField(default=list, help_text='[{"dataset", "title", "columns", "limit"}]')
    intro = models.TextField('introduction', max_length=4000, blank=True)
    disclaimer = models.TextField('closing text', max_length=4000, blank=True)
    version = models.PositiveIntegerField(default=1, editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+',
                                   editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crypto_security_report_template'
        ordering = ['name', 'pk']

    def __str__(self):
        return self.name

    @property
    def key(self):
        return f't{self.pk}'


class CryptoReport(models.Model):
    """A report as it was made. The content never changes; `sha256` proves it."""
    DRAFT, PUBLISHED, WITHDRAWN = 'draft', 'published', 'withdrawn'
    STATUSES = ((DRAFT, 'Internal'), (PUBLISHED, 'Published to the customer'), (WITHDRAWN, 'Withdrawn'))
    AUDIENCES = (('internal', 'Our team'), ('customer', 'The customer'))
    BRANDS = (('msp', 'Our logo first'), ('customer', 'Customer logo first'), ('white_label', 'Without our name'))

    # No customer: a report across customers, listed in `organizations`.
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, related_name='+')
    organizations = models.JSONField(default=list)
    source_key = models.CharField(max_length=20)
    title = models.CharField(max_length=300)
    audience = models.CharField(max_length=10, choices=AUDIENCES, default='internal')
    branding = models.CharField(max_length=12, choices=BRANDS, default='msp')
    needs = models.JSONField(default=list, help_text='Permission groups a reader needs.')
    content = models.JSONField()
    sha256 = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    published_at = models.DateTimeField(null=True, blank=True)
    # The customer can open it until then.
    available_until = models.DateField(null=True, blank=True)

    class Meta:
        db_table = 'crypto_security_report'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['organization', 'status', 'created_at'], name='crypto_report_list')]

    def __str__(self):
        return self.title


class ReportSchedule(models.Model):
    EVERY = (('daily', 'Every day'), ('weekly', 'Every week'), ('monthly', 'Every month'), ('quarterly', 'Every quarter'),
             ('yearly', 'Every year'))
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, related_name='+')
    source_key = models.CharField('report', max_length=20)
    every = models.CharField('how often', max_length=10, choices=EVERY, default='monthly')
    next_on = models.DateField('next on')
    audience = models.CharField('for', max_length=10, choices=CryptoReport.AUDIENCES, default='internal')
    publish = models.BooleanField('publish without review', default=False, help_text=(
        'Only for the customer\'s reports. Otherwise each report waits until someone publishes it.'))
    active = models.BooleanField(default=True)
    recipients = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='+', verbose_name='tell these people')
    # The report is made with this person's permissions, checked again every time.
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+', editable=False)
    last_result = models.CharField(max_length=300, blank=True, editable=False)
    last_run_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        db_table = 'crypto_security_report_schedule'
        ordering = ['next_on', 'pk']
        indexes = [models.Index(fields=['active', 'next_on'], name='crypto_schedule_due')]


class ReportDelivery(models.Model):
    """Who was told about a report, and whether the message went out."""
    WAITING, SENT, REFUSED = 'waiting', 'sent', 'refused'
    STATUSES = ((WAITING, 'Waiting'), (SENT, 'Sent'), (REFUSED, 'Not sent'))

    report = models.ForeignKey(CryptoReport, on_delete=models.CASCADE, related_name='deliveries')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    status = models.CharField(max_length=8, choices=STATUSES, default=WAITING)
    note = models.CharField(max_length=200, blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'crypto_security_report_delivery'
        ordering = ['-created_at', '-pk']
        verbose_name = 'message about a report'
        verbose_name_plural = 'messages about reports'

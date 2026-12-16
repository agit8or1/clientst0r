"""Watchlists and briefings (Phase 119; tables by 119.2, behaviour by
119.19, spec section 21). Personal or team lists of manufacturers, products,
CVEs, threats, keywords or customers; a customer entry is only ever shown to
users who reach that customer."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from core.deletion import CASCADE_CHECKED

WATCH_VISIBILITY = (('private', 'Only me'), ('team', 'My team'), ('everyone', 'Every technician'))
WATCH_ENTRY_KINDS = (('manufacturer', 'Manufacturer'), ('product', 'Product'), ('cve', 'CVE'),
                     ('threat', 'Threat'), ('keyword', 'Keyword'), ('customer', 'Customer'),
                     ('category', 'Threat category'),
                     # 119.19: value-matched kinds (spec section 21).
                     ('os', 'Operating system'), ('hardware', 'Hardware model'), ('industry', 'Industry'),
                     ('service', 'Critical business service'), ('stack', 'Technology stack'),
                     ('customer_group', 'Customer group (a customer and its child customers)'))
BRIEFING_FREQUENCIES = (('immediate', 'Immediate (next hourly run)'), ('daily', 'Daily'), ('weekly', 'Weekly'))
BRIEFING_CHANNELS = (('email', 'E-mail'), ('bell', 'Notification bell'))


class Watchlist(models.Model):
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=CASCADE_CHECKED, null=True, blank=True,
                              related_name='+')
    team = models.ForeignKey('tech_access.TechnicianGroup', on_delete=CASCADE_CHECKED, null=True, blank=True,
                             related_name='+')
    visibility = models.CharField(max_length=8, choices=WATCH_VISIBILITY, default='private')
    is_suggested = models.BooleanField(default=False, help_text='Suggested by the system, not yet adopted.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [models.CheckConstraint(condition=Q(owner__isnull=False) | Q(team__isnull=False)
                                              | Q(is_suggested=True), name='te_watch_has_owner')]

    def __str__(self):
        return self.name


class WatchlistEntry(models.Model):
    watchlist = models.ForeignKey(Watchlist, on_delete=models.CASCADE, related_name='entries')
    kind = models.CharField(max_length=16, choices=WATCH_ENTRY_KINDS)
    manufacturer = models.ForeignKey('threat_exposure.Manufacturer', on_delete=models.CASCADE, null=True,
                                     blank=True, related_name='+')
    product = models.ForeignKey('threat_exposure.Product', on_delete=models.CASCADE, null=True, blank=True,
                                related_name='+')
    threat = models.ForeignKey('threat_exposure.Threat', on_delete=models.CASCADE, null=True, blank=True,
                               related_name='+')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+')
    value = models.CharField(max_length=200, blank=True, help_text='CVE id, keyword or category key.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['watchlist', 'kind', 'pk']
        indexes = [models.Index(fields=['kind', 'product'], name='te_wentry_product'),
                   models.Index(fields=['kind', 'value'], name='te_wentry_value')]

    def __str__(self):
        return f'{self.kind}: {self.value or self.product_id or self.manufacturer_id or self.threat_id}'

    REQUIRED = {'manufacturer': 'manufacturer', 'product': 'product', 'threat': 'threat',
                'customer': 'organization', 'customer_group': 'organization'}

    def clean(self):
        field = self.REQUIRED.get(self.kind)
        if field and not getattr(self, f'{field}_id'):
            raise ValidationError({field: 'Choose the record to watch.'})
        if not field and not (self.value or '').strip():
            raise ValidationError({'value': 'Enter the value to watch.'})


class BriefingSubscription(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    watchlist = models.ForeignKey(Watchlist, on_delete=models.CASCADE, null=True, blank=True,
                                  related_name='subscriptions', help_text='Empty = the general briefing.')
    frequency = models.CharField(max_length=10, choices=BRIEFING_FREQUENCIES, default='daily')
    channel = models.CharField(max_length=8, choices=BRIEFING_CHANNELS, default='email')
    enabled = models.BooleanField(default=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['user', 'frequency']
        constraints = [models.UniqueConstraint(fields=['user', 'watchlist', 'frequency', 'channel'],
                                               name='te_briefing_unique')]

    def __str__(self):
        return f'{self.user_id} {self.frequency}'


class ThreatBriefing(models.Model):
    """One delivered briefing (119.19): kept for the notification bell channel
    and the "My briefings" page. `items` holds public threat data and counts
    limited to the recipient's customers when it was built; never another
    customer's name or asset."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    subscription = models.ForeignKey(BriefingSubscription, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='briefings')
    frequency = models.CharField(max_length=10, choices=BRIEFING_FREQUENCIES)
    channel = models.CharField(max_length=8, choices=BRIEFING_CHANNELS)
    title = models.CharField(max_length=200)
    items = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['user', 'read_at'], name='te_briefing_user_read')]

    def __str__(self):
        return self.title

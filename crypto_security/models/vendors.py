"""What vendors say about post-quantum support of their products (158). Install-wide, no customer data."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from .. import vocab


class VendorProduct(models.Model):
    STATUSES = (
        ('supported', 'Supported'), ('partial', 'Partially supported'), ('upgrade', 'Available with an upgrade'),
        ('replacement', 'Available with a replacement'), ('preview', 'Preview only'), ('announced', 'Announced'),
        ('no_roadmap', 'No published roadmap'), ('contacted', 'Vendor contacted'), ('waiting', 'Waiting for an answer'),
        ('unsupported', 'Not supported'), ('unknown', 'Unknown'),
    )
    # Something a customer can use today. A preview or an announcement is not.
    AVAILABLE = frozenset({'supported', 'partial', 'upgrade', 'replacement'})
    # Statements about the product need a document to point to.
    NEEDS_SOURCE = AVAILABLE | {'preview', 'announced', 'unsupported'}
    CAPABILITIES = (('unknown', 'Unknown'), ('yes', 'Yes, released'), ('preview', 'Preview only'), ('no', 'No'))

    vendor = models.CharField(max_length=200)
    product = models.CharField(max_length=200)
    family = models.CharField('product family', max_length=200, blank=True)
    status = models.CharField(max_length=12, choices=STATUSES, default='unknown')
    post_quantum = models.CharField('post-quantum algorithms', max_length=8, choices=CAPABILITIES, default='unknown')
    hybrid = models.CharField('hybrid key exchange', max_length=8, choices=CAPABILITIES, default='unknown')
    supported_versions = models.CharField('versions with support', max_length=200, blank=True)
    available_on = models.DateField('released on', null=True, blank=True)
    roadmap = models.TextField('published roadmap', max_length=2000, blank=True)
    end_of_support = models.DateField(null=True, blank=True)
    end_of_life = models.DateField(null=True, blank=True)
    required_firmware = models.CharField(max_length=200, blank=True)
    required_software = models.CharField(max_length=200, blank=True)
    required_licensing = models.CharField(max_length=200, blank=True)
    required_hardware = models.CharField(max_length=200, blank=True)
    limitations = models.TextField(max_length=2000, blank=True)
    documentation_url = models.URLField('vendor document (https)', max_length=500, blank=True)
    source = models.CharField('where this comes from', max_length=300, blank=True,
                              help_text='For example the document title, or the answer of the vendor with its date.')
    confidence = models.CharField(max_length=10, choices=vocab.CONFIDENCE, default='unknown')
    verified_on = models.DateField('last checked on', null=True, blank=True)
    open_questions = models.TextField('questions for the vendor', max_length=2000, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+', verbose_name='responsible person')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+',
                                   editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crypto_security_vendor_product'
        ordering = ['vendor', 'product', 'pk']
        constraints = [models.UniqueConstraint(fields=['vendor', 'product'], name='crypto_vendor_product')]

    def __str__(self):
        return f'{self.vendor} {self.product}'

    @property
    def available(self):
        return self.status in self.AVAILABLE

    def clean(self):
        if self.documentation_url and not self.documentation_url.startswith('https://'):
            raise ValidationError({'documentation_url': 'Use an https address.'})
        if self.status in self.NEEDS_SOURCE and not (self.documentation_url or self.source):
            raise ValidationError({'source': 'Say where this comes from, or choose Unknown.'})
        if self.status in self.NEEDS_SOURCE and self.verified_on is None:
            raise ValidationError({'verified_on': 'Say when this was checked.'})

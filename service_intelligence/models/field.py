"""Field Service Intelligence (roadmap 115.9): onsite visit preparation.

A ``VisitPreparation`` ties a dispatch appointment (``psa.TicketAppointment``,
Phase 114) to what the technician needs for the visit: the site contact,
access requirements, tools, replacement parts, documents to review and the
vault entries that authorise access. The visit's steps themselves are the
ticket's checklist steps (``psa.TicketChecklistItem``), applied from an
onsite checklist template and grouped by their ``phase`` (before the visit,
on site, after the visit) on the visit sheet.

Credentials are never stored here: access is described in words and the
vault entries are linked (``access_entries``), shown to a viewer only when
the vault lets that viewer see the entry, and only as a link to the vault.
Nothing here uses AI.
"""
from django.conf import settings as django_settings
from django.db import models

PHASE_CHOICES = [
    ('', 'Any time'),
    ('pre', 'Before the visit'),
    ('onsite', 'On site'),
    ('post', 'After the visit'),
]


class VisitPreparation(models.Model):
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='visit_preparations')
    appointment = models.OneToOneField(
        'psa.TicketAppointment', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='visit_preparation', help_text='The onsite appointment this visit prepares.')
    template = models.ForeignKey('service_intelligence.ChecklistTemplate', on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name='+')
    template_version = models.PositiveIntegerField(null=True, blank=True)
    site_contact = models.ForeignKey('assets.Contact', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+', help_text="The customer's contact on site.")
    access_requirements = models.TextField(
        blank=True, max_length=5000,
        help_text='Badges, keys, parking, escort, opening hours. Never passwords or codes: link the vault entry.')
    tools = models.TextField(blank=True, max_length=5000, help_text='Tools and equipment to bring, one per line.')
    notes = models.TextField(blank=True, max_length=5000, help_text='Anything else the technician should know.')
    documents = models.ManyToManyField('docs.Document', blank=True, related_name='+',
                                       help_text='Documentation and knowledge base articles to review.')
    access_entries = models.ManyToManyField(
        'vault.Password', blank=True, related_name='+',
        help_text="Vault entries for authorised access methods (linked, never copied).")
    version = models.PositiveIntegerField(default=1)
    prepared_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'si_visit_preparations'
        ordering = ['-created_at']

    def __str__(self):
        return f'Visit preparation {self.pk} for ticket {self.ticket_id}'

    @property
    def tool_lines(self):
        return [line.strip() for line in (self.tools or '').splitlines() if line.strip()]


class VisitPart(models.Model):
    """A replacement part (or other material) to bring. May name an
    inventory item and the customer asset it replaces."""
    preparation = models.ForeignKey(VisitPreparation, on_delete=models.CASCADE, related_name='parts')
    description = models.CharField(max_length=300)
    quantity = models.PositiveIntegerField(default=1)
    inventory_item = models.ForeignKey('inventory.InventoryItem', on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name='+')
    replaces_asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='+')
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'si_visit_parts'
        ordering = ['sort_order', 'pk']

    def __str__(self):
        return f'{self.quantity} × {self.description}'

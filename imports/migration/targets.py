"""Canonical kind -> Clientst0r model.

Every query here is scoped to ONE organization. ``get`` and ``matches``
never look outside it, so a record of another customer can neither be
matched, updated nor linked to.

Values are compared in a "stored" form (``dump``): what the database holds,
JSON-safe. Secret columns are compared as stored ciphertext; source secrets
as keyed fingerprints.
"""
from __future__ import annotations

import datetime
import decimal

from django.db import models

# kind -> Relationship.source_type/target_type string
RELATIONSHIP_TYPES = {'asset': 'asset', 'contact': 'contact', 'document': 'document',
                      'password': 'password', 'location': 'location'}
PASSWORD_RELATION_TYPES = {'asset', 'document', 'contact'}
ATTACHMENT_ENTITY_TYPES = {'asset', 'document', 'password', 'contact'}

SECRET_COLUMNS = {
    # canonical secret -> (stored column, setter)
    'password': ('encrypted_password', 'set_password'),
    'otp_secret': ('otp_secret', 'set_otp_secret'),
}


def dump(value):
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): dump(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [dump(v) for v in value]
    return str(value)


def _field(model, name):
    for f in model._meta.concrete_fields:
        if f.attname == name or f.name == name:
            return f
    raise KeyError(f'{model.__name__} has no field {name}')


def norm(model, name, value):
    """Source value -> the form it would be stored (and read back) in."""
    f = _field(model, name)
    if isinstance(f, models.GenericIPAddressField):
        return value or None
    if isinstance(f, (models.CharField, models.TextField)) and not isinstance(f, models.GenericIPAddressField):
        value = '' if value is None else str(value)
        if getattr(f, 'max_length', None):
            value = value[:f.max_length]
        return value
    if isinstance(f, models.BooleanField):
        return bool(value)
    if isinstance(f, models.JSONField):
        return dump(value)
    if value in ('', None):
        return None
    try:
        return dump(f.to_python(value))
    except Exception:
        return None


def current(obj, name):
    return dump(getattr(obj, _field(type(obj), name).attname))


class Spec:
    kind = ''
    app_label = ''
    model_name = ''
    fields = ()           # plain fields written from the source
    editable = ()         # fields an operator may override
    fk_roles = {}         # link role -> FK attname
    required_roles = ()   # link roles without which the record cannot exist
    role_kinds = {}       # link role -> allowed target kinds (None = any relatable)
    org_lookup = 'organization'

    @property
    def model(self):
        from django.apps import apps
        return apps.get_model(self.app_label, self.model_name)

    @property
    def target_model(self):
        return self.model_name

    def scoped(self, org):
        return self.model._base_manager.filter(**{self.org_lookup: org})

    def get(self, org, pk):
        if pk is None:
            return None
        return self.scoped(org).filter(pk=pk).first()

    def prepare(self, org, fields, target_pk=None):
        """Canonical fields -> proposed stored values (plus notes).
        ``target_pk``: the record this source record is already mapped to."""
        out = {}
        for name in self.fields:
            if name in fields:
                out[name] = norm(self.model, name, fields[name])
        return out, []

    def matches(self, org, proposed):
        return []

    def new(self, org, user):
        return self.model(organization=org)

    def label(self, obj):
        for attr in ('title', 'name', 'original_filename', 'ip_address', 'network'):
            v = getattr(obj, attr, None)
            if v:
                return str(v)
        return f'#{obj.pk}'

    def save_new(self, obj, staged, user):
        obj.save()

    def url(self, obj):
        """Where a spot-check link for an imported record goes ('' if none)."""
        from django.urls import NoReverseMatch, reverse
        routes = {'Contact': ('assets:contact_detail', 'pk'), 'Asset': ('assets:asset_detail', 'pk'),
                  'Location': ('locations:location_detail', 'pk'), 'Password': ('vault:password_detail', 'pk'),
                  'Document': ('docs:document_detail', 'slug')}
        route = routes.get(self.model_name)
        if not route:
            return ''
        try:
            return reverse(route[0], args=[getattr(obj, route[1])])
        except NoReverseMatch:
            return ''


class LocationSpec(Spec):
    kind, app_label, model_name = 'location', 'locations', 'Location'
    fields = ('name', 'street_address', 'street_address_2', 'city', 'state', 'postal_code',
              'country', 'phone', 'notes', 'is_primary')
    editable = ('name', 'street_address', 'street_address_2', 'city', 'state', 'postal_code',
                'country', 'phone', 'notes')

    def prepare(self, org, fields, target_pk=None):
        out, notes = super().prepare(org, fields)
        if out.get('is_primary') and self.scoped(org).filter(is_primary=True).exclude(pk=target_pk).exists():
            # Location.save() would silently demote the existing primary
            # location - a change to a record the import does not own.
            out['is_primary'] = False
            notes.append('primary flag (customer already has a primary location)')
        return out, notes

    def matches(self, org, p):
        return list(self.scoped(org).filter(name__iexact=p.get('name', ''))[:5])


class ContactSpec(Spec):
    kind, app_label, model_name = 'contact', 'assets', 'Contact'
    fields = ('first_name', 'last_name', 'email', 'phone', 'title', 'notes')
    editable = fields
    role_kinds = {'location': {'location'}}

    def matches(self, org, p):
        qs = self.scoped(org)
        if p.get('email'):
            return list(qs.filter(email__iexact=p['email'])[:5])
        return list(qs.filter(first_name__iexact=p.get('first_name', ''),
                              last_name__iexact=p.get('last_name', ''))[:5])


class AssetSpec(Spec):
    kind, app_label, model_name = 'asset', 'assets', 'Asset'
    fields = ('name', 'asset_type', 'serial_number', 'asset_tag', 'manufacturer', 'model', 'hostname',
              'ip_address', 'mac_address', 'os_name', 'notes', 'custom_fields')
    editable = ('name', 'asset_type', 'serial_number', 'asset_tag', 'manufacturer', 'model',
                'hostname', 'ip_address', 'mac_address', 'os_name', 'notes')
    fk_roles = {'primary_contact': 'primary_contact_id'}
    role_kinds = {'primary_contact': {'contact'}, 'location': {'location'}}

    def matches(self, org, p):
        qs = self.scoped(org)
        if p.get('serial_number'):
            found = list(qs.filter(serial_number=p['serial_number'])[:5])
            if found:
                return found
        return list(qs.filter(name__iexact=p.get('name', ''))[:5])


class NetworkSpec(Spec):
    kind, app_label, model_name = 'network', 'monitoring', 'Subnet'
    fields = ('name', 'network', 'description', 'gateway', 'dns_servers', 'location', 'vlan_id')
    editable = ('name', 'description', 'gateway')
    role_kinds = {'location': {'location'}}

    def prepare(self, org, fields, target_pk=None):
        out, notes = super().prepare(org, fields)
        number = fields.get('_vlan_number')
        if number not in (None, ''):
            from monitoring.models import VLAN
            try:
                vlan = VLAN.objects.filter(organization=org, vlan_id=int(number),
                                           vlan_group__isnull=True).first()
            except (TypeError, ValueError):
                vlan = None
            if vlan:
                out['vlan_id'] = vlan.pk
            else:
                out['_vlan_missing'] = str(number)
        return out, notes

    def matches(self, org, p):
        return list(self.scoped(org).filter(network=p.get('network', ''))[:5])

    def new(self, org, user):
        obj = super().new(org, user)
        obj.dns_servers = []
        return obj


class IPAddressSpec(Spec):
    kind, app_label, model_name = 'ip_address', 'monitoring', 'IPAddress'
    fields = ('ip_address', 'status', 'hostname', 'description', 'notes')
    editable = ('status', 'hostname', 'description', 'notes')
    fk_roles = {'subnet': 'subnet_id', 'asset': 'asset_id'}
    required_roles = ('subnet',)
    role_kinds = {'subnet': {'network'}, 'asset': {'asset'}}
    org_lookup = 'subnet__organization'

    def matches(self, org, p, subnet_id=None):
        if not subnet_id:
            return []
        return list(self.scoped(org).filter(subnet_id=subnet_id, ip_address=p.get('ip_address'))[:5])

    def new(self, org, user):
        return self.model()


class PasswordSpec(Spec):
    kind, app_label, model_name = 'password', 'vault', 'Password'
    fields = ('title', 'username', 'url', 'notes')
    editable = ('title', 'username', 'url')
    role_kinds = {'resource': {'asset', 'document', 'contact', 'location'}}
    secret_fields = ('password', 'otp_secret')

    def scoped(self, org):
        return super().scoped(org).filter(is_personal=False)

    def matches(self, org, p):
        return list(self.scoped(org).filter(title__iexact=p.get('title', ''),
                                            username__iexact=p.get('username', ''))[:5])

    def new(self, org, user):
        return self.model(organization=org, created_by=user)


class DocumentSpec(Spec):
    kind, app_label, model_name = 'document', 'docs', 'Document'
    fields = ('title', 'body', 'content_type')
    editable = ('title',)

    def matches(self, org, p):
        return list(self.scoped(org).filter(title__iexact=p.get('title', ''))[:5])

    def new(self, org, user):
        return self.model(organization=org, created_by=user)

    def save_new(self, obj, staged, user):
        from imports.services.base import BaseImportService
        obj.slug = BaseImportService.unique_document_slug(obj.organization, obj.title)
        obj.save()


class WebsiteSpec(Spec):
    """Hudu websites and IT Glue domains. WebsiteMonitor is also the domain
    expiry tracking model (domain_registrar / domain_expires_at)."""
    kind, app_label, model_name = 'website', 'monitoring', 'WebsiteMonitor'
    fields = ('name', 'url', 'domain_registrar', 'domain_expires_at')
    editable = ('name', 'domain_registrar')

    def matches(self, org, p):
        url = p.get('url', '')
        variants = {url}
        if url:
            bare = url.split('://', 1)[-1].rstrip('/')
            variants |= {f'{scheme}://{bare}{slash}' for scheme in ('http', 'https') for slash in ('', '/')}
        return list(self.scoped(org).filter(url__in=variants)[:5])

    def new(self, org, user):
        # Imported monitors start disabled: the operator decides when
        # Clientst0r starts polling a customer's site.
        return self.model(organization=org, is_enabled=False)


class ProcessSpec(Spec):
    """Hudu procedures -> runbooks. The steps (``_steps`` on the canonical
    record) are written as ProcessStage rows when the process is created;
    the applier records each one so rollback can remove them."""
    kind, app_label, model_name = 'process', 'processes', 'Process'
    fields = ('title', 'description', 'category')
    editable = ('title', 'description')

    def matches(self, org, p):
        return list(self.scoped(org).filter(title__iexact=p.get('title', ''), is_global=False)[:5])

    def new(self, org, user):
        return self.model(organization=org, created_by=user, last_modified_by=user, is_published=True)

    def save_new(self, obj, staged, user):
        from django.utils.text import slugify
        base = (slugify(obj.title) or 'imported-procedure')[:240]
        slug, n = base, 2
        while self.model._base_manager.filter(organization=obj.organization, slug=slug).exists():
            slug = f'{base}-{n}'
            n += 1
        obj.slug = slug
        obj.save()


class RelationSpec(Spec):
    kind, app_label, model_name = 'relation', 'assets', 'Relationship'
    fields = ('relation_type', 'notes')
    editable = ('notes',)
    required_roles = ('from', 'to')
    role_kinds = {'from': set(RELATIONSHIP_TYPES), 'to': set(RELATIONSHIP_TYPES)}

    def matches(self, org, p, ends=None):
        if not ends:
            return []
        (fk, fid), (tk, tid) = ends
        return list(self.scoped(org).filter(
            source_type=RELATIONSHIP_TYPES[fk], source_id=fid,
            target_type=RELATIONSHIP_TYPES[tk], target_id=tid,
            relation_type=p.get('relation_type', 'related'))[:5])


class AttachmentSpec(Spec):
    kind, app_label, model_name = 'attachment', 'files', 'Attachment'
    fields = ('original_filename', 'description')
    editable = ('description',)
    required_roles = ('parent',)
    role_kinds = {'parent': ATTACHMENT_ENTITY_TYPES}

    def matches(self, org, p, parent=None, size=None):
        if not parent:
            return []
        kind, pk = parent
        return list(self.scoped(org).filter(entity_type=kind, entity_id=pk,
                                            original_filename=p.get('original_filename', ''),
                                            file_size=size or 0)[:5])

    def new(self, org, user):
        return self.model(organization=org, uploaded_by=user)


# ---------------------------------------------------------------------------
# PSA records (Phase 95). Historical records: written with bulk_create so the
# ticket workflows, notifications, routing, SLA clocks, pricing snapshots and
# prepaid-hour ledger never run for work that already happened elsewhere.
# ---------------------------------------------------------------------------

def _bulk_save(obj):
    type(obj).objects.bulk_create([obj])
    if obj.pk is None:  # backends that do not return ids from bulk inserts
        obj.pk = type(obj).objects.order_by('-pk').values_list('pk', flat=True).first()


def _backdate(obj, field, iso):
    """Keep the source's creation time (auto_now_add fields ignore a value on insert)."""
    if not iso:
        return
    from django.utils.dateparse import parse_datetime
    value = parse_datetime(iso)
    if value is not None:
        type(obj).objects.filter(pk=obj.pk).update(**{field: value})
        setattr(obj, field, value)


class _LookupMixin:
    @staticmethod
    def lookup(model, field, value, fallback_q=None):
        obj = model.objects.filter(**{field: value}).first()
        if obj is None and fallback_q is not None:
            obj = model.objects.filter(fallback_q).order_by('sort_order', 'pk').first() \
                if hasattr(model, 'sort_order') else model.objects.filter(fallback_q).first()
        return obj


def _technician_by_email(email):
    """95.2: the one active MSP technician with this e-mail address, else None
    (no match, or more than one: never guessed)."""
    email = (email or '').strip()
    if not email:
        return None
    from psa.visibility import msp_technicians
    found = list(msp_technicians().filter(email__iexact=email)[:2])
    return found[0] if len(found) == 1 else None


def _assign_technician(out, notes, fields, key, attname, what, target_pk):
    """Set `attname` to the technician matched by e-mail on a new record; a
    record already mapped keeps its own assignment."""
    email = fields.get(key)
    if not email or target_pk is not None:
        return
    user = _technician_by_email(email)
    if user is None:
        notes.append(f'{what}: no single active technician with the e-mail {email}')
    else:
        out[attname] = user.pk


class TicketSpec(Spec, _LookupMixin):
    kind, app_label, model_name = 'ticket', 'psa', 'Ticket'
    fields = ('subject', 'description', 'source', 'vendor_ticket_number', 'custom_fields',
              'resolved_at', 'closed_at', 'first_response_at')
    editable = ('subject',)
    fk_roles = {'contact': 'contact_id', 'asset': 'related_asset_id', 'site': 'site_id'}
    role_kinds = {'contact': {'contact'}, 'asset': {'asset'}, 'site': {'location'}}

    def prepare(self, org, fields, target_pk=None):
        from django.db.models import Q
        from psa.models import Queue, TicketPriority, TicketStatus, TicketType
        out, notes = super().prepare(org, fields)
        status = self.lookup(TicketStatus, 'slug', fields.get('_status'))
        priority = self.lookup(TicketPriority, 'code', fields.get('_priority'))
        ttype = self.lookup(TicketType, 'slug', fields.get('_type'), Q(is_active=True))
        queue = self.lookup(Queue, 'slug', fields.get('_queue'), Q(is_active=True))
        missing = [label for label, obj in (('status', status), ('priority', priority),
                                            ('ticket type', ttype), ('queue', queue)) if obj is None]
        if missing:
            out['_unavailable'] = ('no matching ' + ', '.join(missing) + ' in Clientst0r (set it on the '
                                   'mapping page, or create the PSA defaults first)')
            return out, notes
        if ttype.slug != fields.get('_type'):
            notes.append(f'ticket type "{fields.get("_type")}" (used {ttype.slug})')
        if queue.slug != fields.get('_queue'):
            notes.append(f'queue "{fields.get("_queue")}" (used {queue.slug})')
        out.update(status_id=status.pk, priority_id=priority.pk, ticket_type_id=ttype.pk, queue_id=queue.pk)
        _assign_technician(out, notes, fields, '_assignee_email', 'assigned_to_id', 'assigned technician',
                           target_pk)
        return out, notes

    def matches(self, org, p):
        cf = p.get('custom_fields') or {}
        ref = cf.get('source_reference')
        if not ref:
            return []
        # Same source system and reference: another source's ticket numbers never match.
        return list(self.scoped(org).filter(custom_fields__imported_from=cf.get('imported_from') or 'itflow',
                                            custom_fields__source_reference=ref)[:5])

    def label(self, obj):
        return f'{obj.ticket_number} {obj.subject}'

    def save_new(self, obj, staged, user):
        from psa.models import Ticket
        obj.ticket_number = Ticket._generate_ticket_number()
        _bulk_save(obj)

    def after_create(self, obj, item, canon, plan, user):
        _backdate(obj, 'created_at', canon.fields.get('_created_at'))

    def url(self, obj):
        from django.urls import reverse
        return reverse('psa:ticket_detail', args=[obj.ticket_number])


class _TicketChildSpec(Spec):
    required_roles = ('ticket',)
    org_lookup = 'ticket__organization'
    late_match = True

    def new(self, org, user):
        return self.model()

    def save_new(self, obj, staged, user):
        _bulk_save(obj)

    def url(self, obj):
        from django.urls import reverse
        return reverse('psa:ticket_detail', args=[obj.ticket.ticket_number])


class TicketCommentSpec(_TicketChildSpec):
    kind, app_label, model_name = 'ticket_comment', 'psa', 'TicketComment'
    fields = ('body', 'is_internal', 'author_name', 'author_email', 'source')
    editable = ('is_internal',)
    fk_roles = {'ticket': 'ticket_id'}
    role_kinds = {'ticket': {'ticket'}}

    def late_matches(self, org, p, resolved, item):
        _, ticket_id, _ = resolved['ticket']
        if not ticket_id:
            return []
        return list(self.scoped(org).filter(ticket_id=ticket_id, body=p.get('body', ''),
                                            author_name=p.get('author_name', ''))[:5])

    def label(self, obj):
        return f'comment #{obj.pk} on {obj.ticket.ticket_number}'

    def after_create(self, obj, item, canon, plan, user):
        _backdate(obj, 'created_at', canon.fields.get('_created_at'))


class TimeEntrySpec(_TicketChildSpec):
    kind, app_label, model_name = 'time_entry', 'psa', 'TicketTimeEntry'
    fields = ('started_at', 'ended_at', 'duration_minutes', 'is_billable', 'notes')
    editable = ('is_billable', 'notes')
    fk_roles = {'ticket': 'ticket_id'}
    role_kinds = {'ticket': {'ticket'}}

    def prepare(self, org, fields, target_pk=None):
        out, notes = super().prepare(org, fields)
        _assign_technician(out, notes, fields, '_user_email', 'user_id', 'technician', target_pk)
        return out, notes

    def late_matches(self, org, p, resolved, item):
        _, ticket_id, _ = resolved['ticket']
        if not ticket_id or not p.get('started_at'):
            return []
        return list(self.scoped(org).filter(ticket_id=ticket_id, started_at=p['started_at'],
                                            duration_minutes=p.get('duration_minutes') or 0)[:5])

    def label(self, obj):
        return f'{obj.duration_minutes} min on {obj.ticket.ticket_number}'

    def after_create(self, obj, item, canon, plan, user):
        """Historical time was billed (or not) in the source. It is excluded
        from billing here so it can never be invoiced a second time; someone
        with the billing permission can include it again in the Ready for
        Billing queue. The exclusion is recorded as part of the import, so a
        rollback removes it with the entry."""
        from imports.models import PlanChange
        from psa.models import BillingQueueDecision, Contract
        if obj.is_billable:
            d = BillingQueueDecision.objects.create(
                client_org=plan.organization, ticket_id=obj.ticket_id, source='time', source_id=str(obj.pk),
                state='excluded', decided_by=user,
                reason='Imported history: billed (or not) in the source system before the migration.')
            PlanChange.objects.create(plan=plan, item=item, op='create', target_model='BillingQueueDecision',
                                      target_id=d.pk, after={'state': 'excluded'})
        try:
            Contract.recompute_for_time_entry_scopes([(obj.ticket_id, obj.started_at)])
        except Exception:  # noqa: BLE001 - derived counter; `psa_recompute_contract_hours` repairs it
            pass

    def measure(self, proposed):
        return {'minutes': int(proposed.get('duration_minutes') or 0)}


class TicketAttachmentSpec(_TicketChildSpec):
    kind, app_label, model_name = 'ticket_attachment', 'psa', 'TicketAttachment'
    fields = ('filename', 'content_type', 'is_internal')
    editable = ('is_internal',)
    fk_roles = {'ticket': 'ticket_id', 'comment': 'comment_id'}
    role_kinds = {'ticket': {'ticket'}, 'comment': {'ticket_comment'}}

    def late_matches(self, org, p, resolved, item):
        _, ticket_id, _ = resolved['ticket']
        size = ((item.staged.raw.get('_file') or {}).get('size')) if item.staged_id else 0
        if not ticket_id:
            return []
        return list(self.scoped(org).filter(ticket_id=ticket_id, filename=p.get('filename', ''),
                                            size_bytes=size or 0)[:5])

    def fill_new(self, obj, item):
        from django.core.files.base import ContentFile
        meta = item.staged.raw.get('_file') or {}
        if not item.staged.blob:
            raise ValueError('staged file is missing')
        with item.staged.blob.open('rb') as fh:
            content = fh.read()
        obj.size_bytes = len(content)
        obj.content_type = meta.get('content_type') or 'application/octet-stream'
        obj.file.save(obj.filename or 'attachment', ContentFile(content), save=False)
        return ['size_bytes', 'content_type']

    def label(self, obj):
        return obj.filename


class ContractSpec(Spec):
    kind, app_label, model_name = 'contract', 'psa', 'Contract'
    fields = ('name', 'contract_type', 'status', 'start_date', 'end_date', 'hourly_rate', 'overage_rate',
              'total_hours', 'auto_renew', 'notice_period_days', 'payment_terms_days', 'notes')
    editable = ('name', 'contract_type', 'status')
    org_lookup = 'client_org'

    def matches(self, org, p):
        return list(self.scoped(org).filter(name__iexact=p.get('name', ''))[:5])

    def new(self, org, user):
        # Never active: activation needs an e-signature and starts billing.
        return self.model(organization=org, client_org=org, billing_frequency='none')

    def save_new(self, obj, staged, user):
        if obj.status == 'active':
            raise ValueError('an imported contract cannot start active')
        _bulk_save(obj)  # no prepaid ledger until someone activates it

    def url(self, obj):
        from django.urls import reverse
        return reverse('psa:contract_detail', args=[obj.pk])

    def measure(self, proposed):
        from decimal import Decimal
        return {'hourly_rate': Decimal(str(proposed.get('hourly_rate') or '0'))}


class InvoiceSpec(Spec):
    """Roadmap 95.8: past invoices as read-only history (psa.billing.imported).

    Written as ``origin='imported'`` / ``status='imported'`` with a bulk
    insert (no save(), signals, numbering, accounting, reminders or
    notifications), a Clientst0r number of their own (``IMP-...``) and the
    source's number kept separately. Matched only to imported invoices of
    the same customer, source system and source id - never to an invoice
    created in Clientst0r."""
    kind, app_label, model_name = 'invoice', 'psa', 'Invoice'
    fields = ('title', 'invoice_date', 'due_date', 'subtotal', 'tax_amount', 'total', 'amount_paid',
              'currency', 'import_source', 'import_source_id', 'import_source_number',
              'import_source_status', 'import_detail')
    editable = ()
    org_lookup = 'client_org'

    def scoped(self, org):
        return self.model.history.filter(client_org=org)

    def matches(self, org, p):
        from psa.billing.imported import import_key
        key = import_key(org.pk, p.get('import_source', ''), p.get('import_source_id', ''))
        return list(self.scoped(org).filter(import_key=key)[:5])

    def new(self, org, user):
        from django.utils import timezone

        from psa.billing.imported import IMPORTED_STATUS, ORIGIN_IMPORTED
        return self.model(organization=org, client_org=org, origin=ORIGIN_IMPORTED, status=IMPORTED_STATUS,
                          imported_at=timezone.now(), created_by=user if getattr(user, 'pk', None) else None)

    def save_new(self, obj, staged, user):
        from psa.billing.imported import history_writes, import_key, number_for
        obj.import_key = import_key(obj.client_org_id, obj.import_source, obj.import_source_id)
        obj.invoice_number = number_for(obj.import_key)
        with history_writes():
            type(obj).all_objects.bulk_create([obj])
        if obj.pk is None:  # backends that do not return ids from bulk inserts
            obj.pk = type(obj).all_objects.get(import_key=obj.import_key).pk

    def label(self, obj):
        return f'{obj.import_source_number or obj.invoice_number} (imported history)'

    def url(self, obj):
        from django.urls import reverse
        return reverse('psa:invoice_detail', args=[obj.pk])

    def measure(self, proposed):
        from decimal import Decimal
        return {'invoice_amount': Decimal(str(proposed.get('total') or '0'))}


SPECS = {s.kind: s for s in (LocationSpec(), ContactSpec(), AssetSpec(), NetworkSpec(), IPAddressSpec(),
                             PasswordSpec(), DocumentSpec(), ProcessSpec(), WebsiteSpec(), RelationSpec(),
                             AttachmentSpec(), ContractSpec(), TicketSpec(), TicketCommentSpec(),
                             TimeEntrySpec(), TicketAttachmentSpec(), InvoiceSpec())}
MODEL_TO_KIND = {s.model_name: s.kind for s in SPECS.values()}

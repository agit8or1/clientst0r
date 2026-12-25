"""Quote revisions, templates and multi-party signing (roadmap 103.3, 103.5).

Revisions
---------
`revise(quote, user)` copies a quote that was sent, accepted, declined or
expired into a new draft revision (`previous_revision`, `revision` + 1,
number "<root>-R<n>"). The original is frozen (`frozen_content_hash`: its
content can no longer change); one that was not accepted is marked
superseded, so its sign links stop working. An accepted revision stays
accepted and frozen - its contracts and invoices are untouched. A revision
of a signed quote needs a renewed internal approval before it is sent
(psa.quote_options.send_reasons) and a new customer signature.

Templates (103.3)
-----------------
QuoteTemplate with immutable QuoteTemplateVersion rows (the pattern of
contracts.ContractTemplateVersion). `save_as_template` stores a quote's lines,
options and terms (customer prices, never costs) as a new version;
`create_from_template` makes a draft quote from a version, re-pricing lines
linked to the price book for the chosen customer (pricing.catalog), so costs
and price snapshots are current.

Multi-party signing (103.5)
---------------------------
`prepare_signing_document` creates a contracts.ContractDocument from the
quote's selected lines (customer prices only) with the client signers in
order and the MSP countersigner. Sending, sequential invitations, reminders,
decline and expiry then run in the contracts app. The quote records the
content hash it was sent with; it is accepted once the document is signed by
every party and the quote is unchanged (Quote.esign_status), and its content
is locked from the first signature on (Quote.signed_content_hash).
"""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.money import money


class RevisionError(ValueError):
    """The action is not possible; the message is for the user."""


REVISABLE = ('sent', 'accepted', 'rejected', 'expired')


def root_number(number: str) -> str:
    return re.sub(r'-R\d+$', '', number or '')


def _copy_lines(src, dst):
    from .models import QuoteLineItem
    mapping = {}
    for li in src.line_items.order_by('sort_order', 'pk'):
        new = QuoteLineItem(
            quote=dst, sort_order=li.sort_order, description=li.description, quantity=li.quantity,
            unit_price=li.unit_price, is_taxable=li.is_taxable, price_book_item_id=li.price_book_item_id,
            unit_cost=li.unit_cost, list_price_snapshot=li.list_price_snapshot, price_source=li.price_source,
            price_resolved_at=li.price_resolved_at, group_name=li.group_name, group_kind=li.group_kind,
            is_optional=li.is_optional, is_selected=li.is_selected)
        new.save()
        mapping[li.pk] = (li, new)
    for li, new in mapping.values():
        if li.requires_id in mapping:
            QuoteLineItem.objects.filter(pk=new.pk).update(requires=mapping[li.requires_id][1])


@transaction.atomic
def revise(quote, user):
    """Returns the new draft revision."""
    from audit.models import AuditLog

    from .models import Quote
    quote = Quote.objects.select_for_update().get(pk=quote.pk)
    if quote.status not in REVISABLE:
        raise RevisionError('Only a quote that was sent, accepted, declined or expired can be revised; '
                            'edit a draft directly.')
    if Quote.objects.filter(previous_revision=quote).exists():
        raise RevisionError(f'Quote {quote.quote_number} already has a revision; revise the latest one.')
    new = Quote(
        organization=quote.organization, client_org=quote.client_org, title=quote.title,
        description=quote.description, status='draft', valid_until=None, tax_rate=quote.tax_rate,
        service_plan_id=quote.service_plan_id, contract_terms=quote.contract_terms,
        template_version_id=quote.template_version_id, revision=quote.revision + 1, previous_revision=quote,
        quote_number=f'{root_number(quote.quote_number)}-R{quote.revision + 1}',
        created_by=user if getattr(user, 'pk', None) else None)
    new.save()
    _copy_lines(quote, new)
    new.recompute_totals()
    frozen = quote.content_hash()
    fields = {'frozen_content_hash': frozen, 'superseded_at': timezone.now()}
    if quote.status != 'accepted':
        fields['status'] = 'superseded'
    Quote.objects.filter(pk=quote.pk).update(**fields)
    from .models import QuoteRecipientLink
    if quote.status != 'accepted':
        QuoteRecipientLink.objects.filter(quote=quote, revoked_at__isnull=True).update(revoked_at=timezone.now())
    AuditLog.log(user=user if getattr(user, 'pk', None) else None, action='create',
                 organization=quote.organization, object_type='psa.Quote', object_id=new.pk,
                 object_repr=new.quote_number,
                 description=f'Revision {new.revision} of quote {quote.quote_number} created; '
                             f'{quote.quote_number} is frozen' + (' and superseded' if 'status' in fields else ''),
                 extra_data={'previous_quote_id': quote.pk, 'frozen_content_hash': frozen})
    return new


def revision_chain(quote) -> list:
    """Every revision of this quote, oldest first."""
    from .models import Quote
    first = quote
    seen = set()
    while first.previous_revision_id and first.pk not in seen:
        seen.add(first.pk)
        first = first.previous_revision
    chain, node = [], first
    while node is not None and len(chain) < 100:
        chain.append(node)
        node = Quote.objects.filter(previous_revision=node).first()
    return chain


# --- templates (103.3) -----------------------------------------------------------

def _template_data(quote) -> dict:
    rows = list(quote.line_items.order_by('sort_order', 'pk'))
    index = {li.pk: i for i, li in enumerate(rows)}
    return {
        'title': quote.title, 'description': quote.description, 'tax_rate': f'{quote.tax_rate}',
        'contract_terms': quote.normalized_contract_terms(), 'service_plan_id': quote.service_plan_id,
        'valid_days': (quote.valid_until - quote.created_at.date()).days
        if quote.valid_until and quote.created_at else None,
        'lines': [{'description': li.description, 'quantity': f'{li.quantity}',
                   'unit_price': f'{money(li.unit_price)}', 'is_taxable': li.is_taxable,
                   'price_book_item_id': li.price_book_item_id, 'group_name': li.group_name,
                   'group_kind': li.group_kind, 'is_optional': li.is_optional, 'is_selected': li.is_selected,
                   'requires': index.get(li.requires_id)} for li in rows],
    }


@transaction.atomic
def save_as_template(quote, user, *, template=None, name='', note='', organization=None):
    """A new immutable version of `template` (or of a new template) from the
    quote. Returns the version."""
    from .models_quote_cash import QuoteTemplate, QuoteTemplateVersion
    if template is None:
        name = (name or quote.title).strip()[:200]
        if not name:
            raise RevisionError('Name the template.')
        template = QuoteTemplate.objects.create(organization=organization, name=name,
                                                created_by=user if getattr(user, 'pk', None) else None)
    template = QuoteTemplate.objects.select_for_update().get(pk=template.pk)
    last = template.versions.order_by('-version_number').values_list('version_number', flat=True).first() or 0
    return QuoteTemplateVersion.objects.create(
        template=template, version_number=last + 1, data=_template_data(quote), note=(note or '')[:255],
        created_by=user if getattr(user, 'pk', None) else None)


def _template_line(quote, i, row, client):
    from pricing import catalog
    from pricing.services import apply_price_to_line

    from .models import QuoteLineItem
    li = QuoteLineItem(quote=quote, sort_order=i, description=str(row.get('description') or '')[:300],
                       quantity=Decimal(str(row.get('quantity') or '1')),
                       unit_price=money(row.get('unit_price') or '0'), is_taxable=bool(row.get('is_taxable', True)),
                       group_name=str(row.get('group_name') or '')[:80],
                       group_kind=row.get('group_kind') if row.get('group_kind') in ('package', 'exclusive', 'bundle')
                       else '', is_optional=bool(row.get('is_optional')),
                       is_selected=bool(row.get('is_selected', True)))
    item = catalog.item_for_client(row['price_book_item_id'], client) if row.get('price_book_item_id') else None
    if item is not None:
        # A template is a starting point: today's price and cost for this customer.
        apply_price_to_line(li, item, client=client, set_unit_price=True)
    li.save()
    return li


def _actor(user):
    return user if getattr(user, 'pk', None) else None


def _quote_from_data(version, data, organization, client_org, user):
    from pricing.catalog import plans_for_client

    from .models import Quote
    tpl = version.template
    q = Quote(organization=organization, client_org=client_org, title=str(data.get('title') or tpl.name)[:300],
              description=data.get('description') or '', status='draft', template_version=version,
              tax_rate=Decimal(str(data.get('tax_rate') or '0')), contract_terms=data.get('contract_terms') or {},
              created_by=_actor(user))
    if str(data.get('valid_days') or '').isdigit():
        q.valid_until = timezone.localdate() + timedelta(days=int(data['valid_days']))
    if data.get('service_plan_id'):
        q.service_plan = plans_for_client(client_org).filter(pk=data['service_plan_id']).first()
    q.save()
    return q


def _link_requires(rows, made):
    from .models import QuoteLineItem
    for row, li in zip(rows, made):
        ref = row.get('requires')
        if isinstance(ref, int) and 0 <= ref < len(made) and made[ref].pk != li.pk:
            QuoteLineItem.objects.filter(pk=li.pk).update(requires=made[ref])


@transaction.atomic
def create_from_template(version, *, organization, client_org, user):
    """A new draft quote from a template version. Returns the quote."""
    from audit.models import AuditLog
    if version.template.organization_id not in (None, client_org.pk):
        raise RevisionError('That template belongs to another customer.')
    data = version.data or {}
    q = _quote_from_data(version, data, organization, client_org, user)
    rows = data.get('lines') or []
    _link_requires(rows, [_template_line(q, i, row, client_org) for i, row in enumerate(rows)])
    q.recompute_totals()
    AuditLog.log(user=_actor(user), action='create', organization=organization,
                 object_type='psa.Quote', object_id=q.pk, object_repr=q.quote_number,
                 description=f'Quote {q.quote_number} created from template {version}',
                 extra_data={'template_version_id': version.pk})
    return q


# --- multi-party signing (103.5) ---------------------------------------------------

def _document_lines(quote):
    from .quote_options import _frequency
    out = []
    for li in quote.line_items.filter(is_selected=True).select_related('price_book_item').order_by('sort_order'):
        freq, _label = _frequency(li)
        out.append({'description': li.description, 'kind': 'recurring' if freq else 'one_time',
                    'quantity': f'{li.quantity}', 'unit_price': f'{money(li.unit_price)}',
                    'discount_percent': '0', 'taxable': bool(li.is_taxable)})
    return out


def _client_signer(i, s):
    name, email = (s.get('name') or '').strip()[:200], (s.get('email') or '').strip()[:254]
    if not (name and email and '@' in email):
        return None
    return {'role': 'client', 'name': name, 'email': email, 'title': (s.get('title') or '')[:200], 'order': i}


def _clean_signers(signers, countersigner):
    out = [row for row in (_client_signer(i, s) for i, s in enumerate(signers or [], start=1)) if row]
    if not out:
        raise RevisionError('Add at least one customer signer with a name and an e-mail address.')
    if countersigner is not None:
        if not countersigner.email:
            raise RevisionError('The countersigner needs an e-mail address.')
        out.append({'role': 'internal', 'name': countersigner.get_full_name() or countersigner.username,
                    'email': countersigner.email, 'order': 1, 'user': countersigner})
    return out


@transaction.atomic
def prepare_signing_document(quote, user, *, signers, countersigner=None, sequential=True):
    """Create the contract document for multi-party signing. Returns it."""
    from audit.models import AuditLog
    from contracts import services as contract_services
    from contracts.content import normalize_sections

    from .models import Quote
    from .quote_options import send_refusal
    quote = Quote.objects.select_for_update().select_related('client_org', 'organization').get(pk=quote.pk)
    if quote.status not in ('draft', 'sent'):
        raise RevisionError('Only an open quote can be sent for signing.')
    if quote.signing_document_id or quote.is_signature_locked:
        raise RevisionError('This quote already has a signature or a signing document.')
    why = send_refusal(quote)
    if why:
        raise RevisionError(why)
    clean = _clean_signers(signers, countersigner)
    doc = contract_services.create_contract(quote.client_org, user, title=f'{quote.quote_number}: {quote.title}',
                                            kind='sow')
    body = (quote.description or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    contract_services.save_draft(doc, {
        'sections': normalize_sections([
            {'title': f'Quote {quote.quote_number}', 'type': 'text', 'body': f'<p>{body}</p>'},
            {'title': 'Signatures', 'type': 'signatures', 'body': ''}]),
        'line_items': _document_lines(quote), 'tax_rate': (Decimal(str(quote.tax_rate)) * 100).quantize(
            Decimal('0.001')),
        'signing_order': 'sequential' if sequential else 'parallel',
        'require_countersignature': countersigner is not None, 'signers': clean}, user)
    Quote.objects.filter(pk=quote.pk).update(signing_document=doc, signing_content_hash=quote.content_hash())
    AuditLog.log(user=user, action='create', organization=quote.organization, object_type='psa.Quote',
                 object_id=quote.pk, object_repr=quote.quote_number,
                 description=f'Contract document {doc.reference} prepared for signing quote {quote.quote_number} '
                             f'({len(clean)} signer(s), {"sequential" if sequential else "parallel"})',
                 extra_data={'contract_document_id': doc.pk})
    return doc

"""Technology standards: effective standards and conflict checks (116.6 / 116.7).

``check_product(organization, *, category=None, manufacturer=None, model=None,
price_book_item=None, text=None)`` compares one proposed product with the
customer's effective standards and returns a list of ``Finding``:

* ``prohibited`` — matches a prohibited manufacturer or product.
* ``not_approved`` — the category has preferred / approved entries and this
  identified product (catalog row or known manufacturer) is none of them.
* ``below_minimum`` — the product carries comparable spec numbers
  (assets.EquipmentModel.specifications cpu_cores / ram_gb / storage_gb) and
  one is below the standard's structured minimum. Never guessed from text.
* ``missing_warranty`` — the standard requires a warranty and the product's
  stated warranty (spec ``warranty_years`` or "3 yr" in the text) is shorter,
  or no warranty is stated at all.
* ``unknown`` — the product could not be recognised against the standards.
  Unknown products warn and never block.

Effective standard: the customer's own standard for a category when one
exists, otherwise the install default (organization NULL). Whole-row
override, never a field-by-field merge.

Pages (quotes, requisitions, purchase orders, ticket job kits) call
``document_context`` / ``check_document``: a constant number of queries per
page (the standards and their entries, then the overrides for the document),
none at all when the document has no lines.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from django.db.models import Prefetch, Q
from django.urls import reverse

logger = logging.getLogger(__name__)

PROHIBITED = 'prohibited'
NOT_APPROVED = 'not_approved'
BELOW_MINIMUM = 'below_minimum'
MISSING_WARRANTY = 'missing_warranty'
UNKNOWN = 'unknown'
KIND_ORDER = (PROHIBITED, NOT_APPROVED, BELOW_MINIMUM, MISSING_WARRANTY, UNKNOWN)
KIND_LABELS = {
    PROHIBITED: 'Prohibited',
    NOT_APPROVED: 'Not approved',
    BELOW_MINIMUM: 'Below minimum',
    MISSING_WARRANTY: 'Missing warranty',
    UNKNOWN: 'Unknown product',
}
SEVERITY = {PROHIBITED: 'danger', NOT_APPROVED: 'warning', BELOW_MINIMUM: 'warning',
            MISSING_WARRANTY: 'warning', UNKNOWN: 'info'}
# Kinds that need the category's approval (when it asks for one) before the
# document moves on. Unknown never does.
APPROVABLE = (PROHIBITED, NOT_APPROVED, BELOW_MINIMUM, MISSING_WARRANTY)

SPEC_KEYS = (('min_cpu_cores', 'cpu_cores', 'CPU cores', ''),
             ('min_ram_gb', 'ram_gb', 'RAM', ' GB'),
             ('min_storage_gb', 'storage_gb', 'storage', ' GB'))

_NON_ALNUM = re.compile(r'[^a-z0-9]+')
# Bounded gaps: unbounded \s*-?\s* backtracks polynomially on long runs of spaces.
_WARRANTY_TEXT = re.compile(r'(\d{1,2})[ \t]{0,3}-?[ \t]{0,3}(?:yr|yrs|year|years)\b', re.I)
_LEADING_NUMBER = re.compile(r'^\s*(\d+(?:\.\d+)?)')


def norm(value) -> str:
    return _NON_ALNUM.sub(' ', str(value or '').lower()).strip()


def _contains(hay: str, needle: str) -> bool:
    return bool(needle) and len(needle) >= 2 and f' {needle} ' in f' {hay} '


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = _LEADING_NUMBER.match(str(value))
    return float(m.group(1)) if m else None


# -- effective standards ------------------------------------------------------------

@dataclass
class EffectiveStandard:
    standard: object
    source: str            # 'default' | 'customer'
    default: object = None  # the install default when the customer overrides it

    @property
    def category(self):
        return self.standard.category


class EffectiveStandards:
    """The standards that apply to one customer, by category id."""

    def __init__(self, organization, by_category):
        self.organization = organization
        self.by_category = by_category

    def __iter__(self):
        return iter(self.by_category.values())

    def __len__(self):
        return len(self.by_category)

    def get(self, category_id):
        return self.by_category.get(category_id)


def _entry_queryset():
    from .models import StandardEntry
    return StandardEntry.objects.select_related(
        'manufacturer', 'hardware_model', 'hardware_model__manufacturer',
        'equipment_model', 'equipment_model__vendor', 'price_book_item')


def load_effective(organization) -> EffectiveStandards:
    """Two queries: the default and customer standards, and their entries."""
    from .models import TechnologyStandard
    org_id = getattr(organization, 'pk', organization)
    scope = Q(organization__isnull=True)
    if org_id is not None:
        scope |= Q(organization_id=org_id)
    rows = list(TechnologyStandard.objects.filter(scope, category__is_active=True)
                .select_related('category', 'standard_configuration')
                .prefetch_related(Prefetch('entries', queryset=_entry_queryset())))
    defaults = {s.category_id: s for s in rows if s.organization_id is None}
    by_category = {}
    for s in rows:
        if s.organization_id is None:
            by_category.setdefault(s.category_id, EffectiveStandard(s, 'default'))
    for s in rows:
        if s.organization_id is not None:
            by_category[s.category_id] = EffectiveStandard(s, 'customer', defaults.get(s.category_id))
    ordered = dict(sorted(by_category.items(),
                          key=lambda kv: (kv[1].category.sort_order, kv[1].category.name)))
    return EffectiveStandards(organization, ordered)


# -- the proposed product -----------------------------------------------------------

@dataclass
class ProductRef:
    label: str = ''
    text: str = ''                       # normalized searchable text
    manufacturer_ids: set = field(default_factory=set)
    vendor_ids: set = field(default_factory=set)
    manufacturer_names: set = field(default_factory=set)   # normalized
    hardware_model_id: int | None = None
    equipment_model_id: int | None = None
    price_book_item_id: int | None = None
    type_hints: set = field(default_factory=set)          # catalog type keys
    category_text: str = ''              # normalized catalog category text
    specs: dict = field(default_factory=dict)
    warranty_years: float | None = None
    category_id: int | None = None       # explicit category

    @property
    def identified(self):
        """True when the product is known beyond free text."""
        return bool(self.manufacturer_ids or self.vendor_ids or self.manufacturer_names
                    or self.hardware_model_id or self.equipment_model_id or self.price_book_item_id)

    @property
    def key(self):
        return norm(self.label)[:300] or 'unnamed'


def product_ref(*, category=None, manufacturer=None, model=None, price_book_item=None, text=None,
                vendor_ids=None) -> ProductRef:
    from assets.models import EquipmentModel, Vendor
    from hardware.models import HardwareModel, Manufacturer
    ref = ProductRef()
    labels = []
    if category is not None:
        ref.category_id = getattr(category, 'pk', category)
    if vendor_ids:
        ref.vendor_ids.update(v for v in vendor_ids if v)

    if isinstance(manufacturer, Manufacturer):
        ref.manufacturer_ids.add(manufacturer.pk)
        if manufacturer.vendor_id:
            ref.vendor_ids.add(manufacturer.vendor_id)
        ref.manufacturer_names.add(norm(manufacturer.name))
        labels.append(manufacturer.name)
    elif isinstance(manufacturer, Vendor):
        ref.vendor_ids.add(manufacturer.pk)
        ref.manufacturer_names.add(norm(manufacturer.name))
        labels.append(manufacturer.name)
    elif isinstance(manufacturer, str) and manufacturer.strip():
        ref.manufacturer_names.add(norm(manufacturer))
        labels.append(manufacturer.strip())

    equipment = None
    if isinstance(model, HardwareModel):
        ref.hardware_model_id = model.pk
        ref.manufacturer_ids.add(model.manufacturer_id)
        ref.manufacturer_names.add(norm(model.manufacturer.name))
        if model.manufacturer.vendor_id:
            ref.vendor_ids.add(model.manufacturer.vendor_id)
        ref.type_hints.add(model.category)
        labels.append(str(model))
        if model.equipment_model_id:
            ref.equipment_model_id = model.equipment_model_id
            equipment = model.equipment_model
    elif isinstance(model, EquipmentModel):
        equipment = model
        labels.append(str(model))
    elif isinstance(model, str) and model.strip():
        labels.append(model.strip())
    if equipment is not None:
        ref.equipment_model_id = equipment.pk
        ref.vendor_ids.add(equipment.vendor_id)
        ref.manufacturer_names.add(norm(equipment.vendor.name))
        ref.type_hints.add(equipment.equipment_type)
        specs = {}
        for source in (equipment.custom_fields, equipment.specifications):
            if isinstance(source, dict):
                specs.update(source)
        ref.specs = specs

    if price_book_item is not None:
        ref.price_book_item_id = price_book_item.pk
        if price_book_item.vendor_id:
            ref.vendor_ids.add(price_book_item.vendor_id)
        ref.category_text = norm(price_book_item.category)
        labels.append(price_book_item.name)
        labels.append(' '.join(p for p in (price_book_item.sku, price_book_item.vendor_sku) if p))

    if text:
        labels.append(str(text))
    label_parts = []
    for part in labels:
        part = (part or '').strip()
        if part and norm(part) not in norm(' '.join(label_parts)):
            label_parts.append(part)
    ref.label = ((str(text).strip() if text else '') or ' '.join(label_parts))[:300]
    ref.text = norm(' '.join(labels))

    years = _number(ref.specs.get('warranty_years')) if ref.specs else None
    if years is None and ref.text:
        m = _WARRANTY_TEXT.search(' '.join(str(p) for p in labels))
        if m:
            years = float(m.group(1))
    ref.warranty_years = years
    return ref


# -- matching -----------------------------------------------------------------------

def _entry_product_names(entry):
    names = []
    if entry.product_name:
        names.append(entry.product_name)
    if entry.hardware_model_id and entry.hardware_model:
        names.append(entry.hardware_model.model)
        if entry.hardware_model.part_number:
            names.append(entry.hardware_model.part_number)
    if entry.equipment_model_id and entry.equipment_model:
        names.append(entry.equipment_model.model_name)
        if entry.equipment_model.model_number:
            names.append(entry.equipment_model.model_number)
    if entry.price_book_item_id and entry.price_book_item:
        names.append(entry.price_book_item.name)
        if entry.price_book_item.sku:
            names.append(entry.price_book_item.sku)
    return [n for n in (norm(x) for x in names) if n]


def _entry_manufacturer_names(entry):
    names = [entry.manufacturer_name]
    if entry.manufacturer_id and entry.manufacturer:
        names.append(entry.manufacturer.name)
    return [n for n in (norm(x) for x in names) if n]


def _matches_product(entry, ref):
    if entry.price_book_item_id and entry.price_book_item_id == ref.price_book_item_id:
        return True
    if entry.equipment_model_id and entry.equipment_model_id == ref.equipment_model_id:
        return True
    if entry.hardware_model_id and entry.hardware_model_id == ref.hardware_model_id:
        return True
    if (entry.hardware_model_id and entry.hardware_model and entry.hardware_model.equipment_model_id
            and entry.hardware_model.equipment_model_id == ref.equipment_model_id):
        return True
    return any(_contains(ref.text, n) for n in _entry_product_names(entry))


def _matches_manufacturer(entry, ref):
    if entry.manufacturer_id and entry.manufacturer_id in ref.manufacturer_ids:
        return True
    if (entry.manufacturer_id and entry.manufacturer and entry.manufacturer.vendor_id
            and entry.manufacturer.vendor_id in ref.vendor_ids):
        return True
    for n in _entry_manufacturer_names(entry):
        if n in ref.manufacturer_names or _contains(ref.text, n):
            return True
    return False


def _matches(entry, ref):
    """'product', 'manufacturer' or None. A product-level entry only matches
    the product; a manufacturer-only entry matches anything by that maker."""
    if entry.is_product_level:
        return 'product' if _matches_product(entry, ref) else None
    return 'manufacturer' if _matches_manufacturer(entry, ref) else None


def _exception_active(entry):
    from django.utils import timezone
    return entry.expires_on is None or entry.expires_on >= timezone.localdate()


def _categories_for(ref, effective, matched_by_category):
    if ref.category_id is not None:
        return [ref.category_id] if effective.get(ref.category_id) else []
    found = []
    for eff in effective:
        cat = eff.category
        types = set(cat.equipment_type_list)
        if ref.type_hints & types or eff.category.pk in matched_by_category:
            found.append(cat.pk)
    if found:
        return found
    hay = ' '.join(p for p in (ref.category_text, ref.text) if p)
    for eff in effective:
        if any(_contains(hay, norm(k)) for k in eff.category.keyword_list):
            found.append(eff.category.pk)
    return found


# -- findings -----------------------------------------------------------------------

@dataclass
class Finding:
    kind: str
    message: str
    product_label: str = ''
    product_key: str = ''
    category_id: int | None = None
    category_name: str = ''
    standard_id: int | None = None
    source: str = ''
    approval_requirement: str = 'none'
    entry_label: str = ''
    override: object = None

    @property
    def severity(self):
        return SEVERITY[self.kind]

    @property
    def label(self):
        return KIND_LABELS[self.kind]

    @property
    def requires_approval(self):
        return self.kind in APPROVABLE and self.approval_requirement not in ('', 'none')

    @property
    def needs_customer_approval(self):
        return self.kind in APPROVABLE and self.approval_requirement == 'customer'

    @property
    def is_open(self):
        return self.override is None

    @property
    def blocking(self):
        return self.is_open and self.requires_approval

    def to_dict(self):
        return {
            'kind': self.kind, 'label': self.label, 'severity': self.severity, 'message': self.message,
            'product': self.product_label, 'product_key': self.product_key,
            'category': self.category_name or None, 'category_id': self.category_id,
            'standard_id': self.standard_id, 'source': self.source or None,
            'approval_requirement': self.approval_requirement,
            'requires_approval': self.requires_approval,
            'overridden': self.override is not None,
        }


def _finding(kind, message, ref, eff=None, entry=None):
    std = eff.standard if eff else None
    return Finding(
        kind=kind, message=message, product_label=ref.label, product_key=ref.key,
        category_id=std.category_id if std else None,
        category_name=std.category.name if std else '',
        standard_id=std.pk if std else None,
        source=eff.source if eff else '',
        approval_requirement=std.approval_requirement if std else 'none',
        entry_label=entry.label if entry else '')


def evaluate(ref: ProductRef, effective: EffectiveStandards) -> list:
    """Findings for one product against already-loaded standards. No queries."""
    if not len(effective):
        return []
    matches = {}   # category_id -> [(entry, level)]
    for eff in effective:
        for entry in eff.standard.entries.all():
            level = _matches(entry, ref)
            if level:
                matches.setdefault(eff.category.pk, []).append((entry, level))

    categories = _categories_for(ref, effective, matches)
    if not categories:
        if ref.category_id is not None:
            return []     # the named category has no standard for this customer
        return [_finding(UNKNOWN, 'Not recognised against any technology standard for this customer; '
                                  'check it before ordering.', ref)]

    findings = []
    for cat_id in categories:
        eff = effective.get(cat_id)
        std = eff.standard
        hits = matches.get(cat_id, [])
        if any(e.kind == e.KIND_EXCEPTION and _exception_active(e) for e, _l in hits):
            continue   # a documented exception covers this product
        decisive = [(e, lvl) for e, lvl in hits if e.kind != e.KIND_EXCEPTION]
        product_hits = [e for e, lvl in decisive if lvl == 'product']
        decisive_entries = product_hits or [e for e, _lvl in decisive]
        prohibited = [e for e in decisive_entries if e.kind == e.KIND_PROHIBITED]
        allowed = [e for e in decisive_entries if e.kind in e.ALLOW_KINDS]
        if prohibited and not allowed:
            findings.append(_finding(
                PROHIBITED, f'{prohibited[0].label} is prohibited by the {std.category.name} standard.',
                ref, eff, prohibited[0]))
            continue
        has_allow_list = any(e.kind in e.ALLOW_KINDS for e in std.entries.all())
        preferred = ', '.join(e.label for e in std.entries.all() if e.kind == e.KIND_PREFERRED)[:200]
        hint = f' Preferred: {preferred}.' if preferred else ''
        if not hits and not ref.identified:
            # Free text that names nothing in the standard: unknown. It warns
            # (with what the standard asks for) and never blocks, so no
            # warranty or approval finding is raised for it.
            if has_allow_list or std.warranty_years or std.has_minimums():
                needs = []
                if std.warranty_years:
                    needs.append(f'a {std.warranty_years}-year warranty')
                if std.has_minimums():
                    needs.append('the minimum specifications')
                extra = f' The standard requires {" and ".join(needs)}.' if needs else ''
                findings.append(_finding(
                    UNKNOWN, f'Not recognised against the {std.category.name} standard; check it is an '
                             f'approved product.{hint}{extra}', ref, eff))
            continue
        if not allowed and has_allow_list:
            findings.append(_finding(
                NOT_APPROVED, f'Not an approved {std.category.name} product.{hint}', ref, eff))
        for std_field, spec_key, spec_label, unit in SPEC_KEYS:
            minimum = getattr(std, std_field)
            have = _number(ref.specs.get(spec_key)) if ref.specs else None
            if minimum is not None and have is not None and have < minimum:
                findings.append(_finding(
                    BELOW_MINIMUM, f'{spec_label} {have:g}{unit} is below the minimum of {minimum}{unit}.',
                    ref, eff))
        if std.warranty_years:
            wtype = f' {std.get_warranty_type_display().lower()}' if std.warranty_type else ''
            if ref.warranty_years is None:
                findings.append(_finding(
                    MISSING_WARRANTY, f'The standard requires a {std.warranty_years}-year{wtype} warranty; '
                                      'none is stated.', ref, eff))
            elif ref.warranty_years < std.warranty_years:
                findings.append(_finding(
                    MISSING_WARRANTY, f'{ref.warranty_years:g}-year warranty is shorter than the required '
                                      f'{std.warranty_years}-year{wtype} warranty.', ref, eff))
    findings.sort(key=lambda f: KIND_ORDER.index(f.kind))
    return findings


# Kinds that describe an installed asset (a deviation from the standard). An
# unknown product or an unstated warranty says nothing about a device already
# in service, so the ticket context (116.24) leaves them out.
ASSET_DEVIATION_KINDS = (PROHIBITED, NOT_APPROVED, BELOW_MINIMUM)


def asset_ref(asset) -> ProductRef:
    """A ProductRef for an installed assets.Asset (its catalog model when it
    has one, otherwise its manufacturer / model text). Reads
    asset.equipment_model.vendor: select_related it."""
    ref = product_ref(manufacturer=asset.manufacturer or None,
                      model=asset.equipment_model or (asset.model or None))
    if asset.asset_type:
        ref.type_hints.add(asset.asset_type)
    if getattr(asset, 'ram_gb', None) and 'ram_gb' not in ref.specs:
        ref.specs = dict(ref.specs, ram_gb=asset.ram_gb)
    if not ref.label:
        ref.label = asset.name[:300]
    return ref


def assess_asset(asset, effective: EffectiveStandards):
    """(standards that apply to `asset`, its deviations) against already
    loaded standards. No queries beyond asset_ref's related rows."""
    if not len(effective):
        return [], []
    ref = asset_ref(asset)
    matches = {}
    for eff in effective:
        for entry in eff.standard.entries.all():
            if _matches(entry, ref):
                matches.setdefault(eff.category.pk, []).append(entry)
    applies = [effective.get(c) for c in _categories_for(ref, effective, matches) if effective.get(c)]
    deviations = []
    if ref.identified:
        deviations = [f for f in evaluate(ref, effective) if f.kind in ASSET_DEVIATION_KINDS]
    return applies, deviations


def check_product(organization, *, category=None, manufacturer=None, model=None,
                  price_book_item=None, text=None, effective=None) -> list:
    """Findings for one proposed product for `organization` (a customer).

    Pass `effective` (from ``load_effective``) to check many products with
    the same two queries."""
    if effective is None:
        effective = load_effective(organization)
    if isinstance(category, str):
        if category.isdigit():
            category = int(category)
        else:
            from .models import TechnologyCategory
            category = TechnologyCategory.objects.filter(slug=category).first() or -1
    ref = product_ref(category=category, manufacturer=manufacturer, model=model,
                      price_book_item=price_book_item, text=text)
    return evaluate(ref, effective)


# -- documents (quotes, requisitions, purchase orders, job kits) ----------------------

SUBJECT_LABELS = {'quote': 'quote', 'requisition': 'requisition', 'purchase_order': 'purchase order',
                  'ticket_kit': 'job kit'}


@dataclass
class LineResult:
    label: str
    findings: list


@dataclass
class DocumentCheck:
    organization: object
    subject_type: str
    subject_id: int
    rows: list

    @property
    def findings(self):
        return [f for r in self.rows for f in r.findings]

    @property
    def has_findings(self):
        return bool(self.rows)

    @property
    def open_count(self):
        return sum(1 for f in self.findings if f.is_open)

    @property
    def blocking(self):
        return [f for f in self.findings if f.blocking]

    @property
    def subject_label(self):
        return SUBJECT_LABELS.get(self.subject_type, self.subject_type)

    def to_dict(self):
        return {'subject_type': self.subject_type, 'subject_id': self.subject_id,
                'open': self.open_count, 'blocking': len(self.blocking),
                'lines': [{'label': r.label, 'findings': [f.to_dict() for f in r.findings]}
                          for r in self.rows]}


def check_document(organization, subject_type, subject_id, refs, *, effective=None):
    """Check prepared ProductRefs for one document.

    Unknown findings without a category (a labour line, a shipping charge)
    are dropped here: on a document they are noise. Queries: none without
    refs; otherwise the two standards queries and, when something was found,
    one for the overrides."""
    from .models import StandardOverride
    rows = []
    if refs:
        if effective is None:
            effective = load_effective(organization)
        for ref in refs:
            found = [f for f in evaluate(ref, effective) if not (f.kind == UNKNOWN and f.category_id is None)]
            if found:
                rows.append(LineResult(ref.label, found))
    if rows and subject_id:
        overrides = {}
        for o in StandardOverride.objects.filter(subject_type=subject_type, subject_id=subject_id,
                                                 organization=organization).order_by('created_at'):
            overrides[(o.product_key, o.finding_kind, o.category_id)] = o
        for r in rows:
            for f in r.findings:
                f.override = overrides.get((f.product_key, f.kind, f.category_id))
    return DocumentCheck(organization, subject_type, subject_id, rows)


# Adapters: which customer a document belongs to and its product lines.

def customer_of(obj):
    """The customer (core.Organization) a quote / requisition / PO / ticket is for."""
    client = getattr(obj, 'client_org', None) if getattr(obj, 'client_org_id', None) else None
    return client or obj.organization


def refs_for_quote_lines(lines):
    return [product_ref(price_book_item=li.price_book_item if li.price_book_item_id else None,
                        text=li.description) for li in lines]


def refs_for_purchase_lines(lines):
    return [product_ref(text=' '.join(p for p in (li.description, li.sku) if p)) for li in lines]


def refs_for_kit(items):
    refs = []
    for item in items:
        if item.kind == item.KIND_TOOL:
            continue      # the technician's own tools are not proposed to the customer
        inv = item.inventory_item if item.inventory_item_id else None
        parts = [item.description]
        vendor_ids = None
        if inv is not None:
            parts += [inv.name, inv.manufacturer_part_number]
            vendor_ids = [inv.preferred_vendor_id]
        text = ' '.join(dict.fromkeys(p for p in parts if p))
        if text:
            refs.append(product_ref(text=text, vendor_ids=vendor_ids))
    return refs


SUBJECT_ADAPTERS = {
    'quote': lambda obj: refs_for_quote_lines(obj.line_items.select_related('price_book_item')),
    'requisition': lambda obj: refs_for_purchase_lines(obj.line_items.all()),
    'purchase_order': lambda obj: refs_for_purchase_lines(obj.line_items.all()),
    'ticket_kit': lambda obj: refs_for_kit(obj.kit_items.select_related('inventory_item')),
}


def check_subject(subject_type, obj, lines=None):
    """DocumentCheck for a quote / requisition / purchase_order / ticket_kit.
    `lines` (already-loaded line rows or kit items) avoids reading them again."""
    if lines is not None:
        refs = {
            'quote': refs_for_quote_lines, 'requisition': refs_for_purchase_lines,
            'purchase_order': refs_for_purchase_lines, 'ticket_kit': refs_for_kit,
        }[subject_type](lines)
    else:
        refs = SUBJECT_ADAPTERS[subject_type](obj)
    return check_document(customer_of(obj), subject_type, obj.pk, refs)


def can_override(user, organization):
    """Accepting a standards conflict is a purchasing approval: MSP staff
    holding procurement_approve_pr at that customer."""
    from accounts.permission_utils import has_perm_for_org
    from psa.visibility import is_msp_staff
    return bool(is_msp_staff(user) and has_perm_for_org(user, organization, 'procurement_approve_pr'))


def document_context(request, subject_type, obj, lines=None):
    """Template context for customer360/_standards_warnings.html. MSP staff
    only; never raises (a standards problem must not break the page)."""
    empty = {'standards_check': None}
    try:
        from psa.visibility import is_msp_staff
        if obj is None or not is_msp_staff(request.user):
            return empty
        check = check_subject(subject_type, obj, lines)
        if not check.has_findings:
            return {'standards_check': check}
        org = check.organization
        return {
            'standards_check': check,
            'standards_can_override': can_override(request.user, org),
            'standards_override_url': reverse('customer360:standards_override', args=[org.pk]),
            'standards_page_url': reverse('customer360:customer_standards', args=[org.pk]),
            'standards_next': request.get_full_path(),
        }
    except Exception:
        logger.exception('technology standards check failed for %s %s', subject_type,
                         getattr(obj, 'pk', None))
        return empty


def blocking_findings(subject_type, obj):
    """Open findings whose category requires approval before the document
    moves on (quote sent, requisition submitted). Saving is never blocked."""
    try:
        return check_subject(subject_type, obj).blocking
    except Exception:
        logger.exception('technology standards check failed for %s %s', subject_type, getattr(obj, 'pk', None))
        return []


def blocking_message(findings):
    names = ', '.join(sorted({f.product_label[:60] for f in findings}))
    return (f'Technology standards: {len(findings)} conflict(s) need a recorded approval first ({names}). '
            'Someone who approves purchases can accept them with a justification on this page.')

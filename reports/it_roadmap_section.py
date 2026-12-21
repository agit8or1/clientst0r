"""116.43: the customer's IT roadmap and budget as a business review section.

Registered with the quarterly business review report (threat_exposure.
report_builder, optional section ``it_roadmap``) from reports.apps. It reads
the stored initiatives only (customer360.TechnologyRoadmapItem, through
customer360.it_budget): the yearly one-time and recurring totals per
currency with how many lines have no estimate, and the initiatives in the
years shown. Suggestions are not included: they are not on the plan until a
technician accepts them. The customer audience gets the plan without the
initiative's source or owner; the internal audience adds both.

Returns None (the section then shows "Not available") when the customer has
no initiative counted in the budget.
"""
from __future__ import annotations

SECTION_KEY = 'it_roadmap'
ROW_LIMIT = 40


def _cost(value, currency):
    from customer360 import finance
    return finance.money(value, currency) if value is not None else 'No estimate'


def _total_kv(plans):
    kv = []
    for p in plans:
        for t in p['totals']:
            text = f'{t["one_time_display"]} one-time, {t["recurring_display"]} recurring'
            if t['missing']:
                text += f' ({t["missing"]} without an estimate)'
            kv.append([f'{t["year"]} ({p["currency"]})', text])
    return kv


def _item_row(i, internal):
    recurring = (f'{_cost(i.recurring_cost, i.currency)} {i.get_recurring_period_display().lower()}'
                 if i.recurring_cost is not None else '-')
    row = [i.title, i.target_label or 'Not scheduled', i.get_status_display(),
           _cost(i.estimated_cost, i.currency), recurring]
    if internal:
        row += [i.get_source_kind_display() if i.source_kind else 'Entered by hand',
                (i.owner.get_full_name() or i.owner.get_username()) if i.owner_id else '-']
    return row


def section(org, *, audience):
    from customer360 import it_budget
    years = it_budget.horizon()
    plans, counted, _apart = it_budget.plan_for(org, years)
    if not counted:
        return None
    internal = audience == 'internal'
    kv = _total_kv(plans)
    header = ['Initiative', 'Target', 'Status', 'One-time', 'Recurring']
    if internal:
        header += ['Source', 'Owner']
    rows = [_item_row(i, internal) for i in counted[:ROW_LIMIT]]
    paragraphs = ['Costs are planning estimates, not quotes. Recurring costs count from their target quarter on; '
                  'a line without an estimate adds nothing to the totals.']
    if len(counted) > ROW_LIMIT:
        paragraphs.append(f'The first {ROW_LIMIT} of {len(counted)} initiatives are listed.')
    return {'intro': f'The technology roadmap and budget for {years[0]}-{years[-1]}.',
            'paragraphs': paragraphs, 'kv': kv, 'header': header, 'rows': rows}

def register():
    """Add the section to the business review report when that module is
    installed (it is part of this codebase, but fail soft)."""
    try:
        from threat_exposure import report_builder as rb
    except ImportError:  # pragma: no cover
        return
    if SECTION_KEY in rb.OPTIONAL_SECTIONS:
        rb.register_provider(SECTION_KEY, section)

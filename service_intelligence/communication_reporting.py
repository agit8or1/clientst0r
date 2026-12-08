"""115.4 Communication quality reporting.

Built from what the reply editor already records — ResponseReview rows
(115.2: scores and concern categories, never the reply text) and
ReplyCheckRecord rows (115.1: triggered rules, acknowledgments, held replies,
exceptions) — for a period, optionally one customer or one technician:

  * recurring concerns (category counts and share of analyzed replies);
  * scores (average, per technician, per customer, per month);
  * triggered rules and what happened (acknowledged, corrected, held,
    approved, rejected, sent by exception);
  * customer trends (average score and concerns per month);
  * coaching opportunities: a technician with at least COACHING_MIN_REVIEWS
    analyzed replies in which one concern category appears in at least
    COACHING_SHARE of them, or several authorized exceptions.

The page says so and this module repeats it: these figures are coaching
input, not a basis for discipline on their own. Rows are limited to the
customers the viewer's staff scope reaches.

OPTIONAL AI (switch `management_reporting_ai`): a coaching summary for ONE
customer, written from that customer's aggregated figures only (no reply
text, no other customer's data), through ai_path; stored as an
IntelligenceOutput (kind coaching) for the manager to read.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from django.utils import timezone

from . import ai_path
from .response_review import CATEGORIES

COACHING_MIN_REVIEWS = 5
COACHING_SHARE = 0.4
COACHING_MIN_EXCEPTIONS = 3
DISCLAIMER = ('These figures are coaching input: they describe the wording of replies, not the people who wrote '
              'them, and are not a basis for discipline on their own.')


def can_view(user) -> bool:
    """Managers: superusers, Django staff without a staff role, or staff whose
    role may manage workflow rules (the same people who approve steps)."""
    if not (user is not None and user.is_authenticated and user.is_active):
        return False
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return False
    if user.is_superuser:
        return True
    from accounts.permission_utils import user_has_perm
    from .workflows import _django_staff_without_role
    return _django_staff_without_role(user) or user_has_perm(user, 'psa_manage_workflow_rules')


def scope_ids(user):
    """None (every customer) or the set of customer ids in reach."""
    from accounts.permission_utils import staff_client_org_ids
    from .workflows import _django_staff_without_role
    if user.is_superuser or _django_staff_without_role(user):
        return None
    ids = staff_client_org_ids(user)
    return None if ids is None else set(ids)


def _name(u):
    if u is None:
        return 'Unknown'
    return (u.get_full_name() or u.get_username()).strip()


def report(user, *, days=30, organization_id=None, technician_id=None, now=None) -> dict:
    from django.contrib.auth import get_user_model
    from core.models import Organization
    from .models import ReplyCheckRecord, ResponseReview
    now = now or timezone.now()
    since = now - timedelta(days=max(1, min(366, int(days or 30))))
    scope = scope_ids(user)
    reviews = ResponseReview.objects.filter(created_at__gte=since)
    checks = ReplyCheckRecord.objects.filter(created_at__gte=since)
    if scope is not None:
        reviews = reviews.filter(organization_id__in=scope)
        checks = checks.filter(ticket__organization_id__in=scope)
    if organization_id:
        reviews = reviews.filter(organization_id=organization_id)
        checks = checks.filter(ticket__organization_id=organization_id)
    if technician_id:
        reviews = reviews.filter(user_id=technician_id)
        checks = checks.filter(user_id=technician_id)

    rv = list(reviews.values('user_id', 'organization_id', 'score', 'concern_counts', 'created_at',
                             'rewrites_accepted', 'rewrites_rejected', 'source')[:20000])
    ck = list(checks.values('user_id', 'ticket__organization_id', 'findings', 'decision', 'exception_by_id')[:20000])

    categories = Counter()
    by_tech = defaultdict(lambda: {'reviews': 0, 'score_sum': 0, 'scored': 0, 'categories': Counter(),
                                   'reviews_with': Counter(), 'checks': 0, 'acknowledged': 0, 'exceptions': 0,
                                   'held': 0, 'accepted': 0, 'rejected': 0})
    by_org = defaultdict(lambda: {'reviews': 0, 'score_sum': 0, 'scored': 0, 'months': defaultdict(list),
                                  'categories': Counter()})
    reviews_with = Counter()
    for r in rv:
        t, o = by_tech[r['user_id']], by_org[r['organization_id']]
        t['reviews'] += 1
        o['reviews'] += 1
        t['accepted'] += r['rewrites_accepted']
        t['rejected'] += r['rewrites_rejected']
        if r['score'] is not None:
            t['score_sum'] += r['score']
            t['scored'] += 1
            o['score_sum'] += r['score']
            o['scored'] += 1
            o['months'][timezone.localtime(r['created_at']).strftime('%Y-%m')].append(r['score'])
        for cat, n in (r['concern_counts'] or {}).items():
            categories[cat] += n
            t['categories'][cat] += n
            t['reviews_with'][cat] += 1
            o['categories'][cat] += n
            reviews_with[cat] += 1

    rules = Counter()
    decisions = Counter()
    for c in ck:
        t = by_tech[c['user_id']]
        t['checks'] += 1
        decisions[c['decision']] += 1
        if c['decision'] == 'acknowledged':
            t['acknowledged'] += 1
        elif c['decision'] == 'exception':
            t['exceptions'] += 1
        elif c['decision'] == 'held':
            t['held'] += 1
        for f in c['findings'] or []:
            if isinstance(f, dict):
                rules[f.get('rule_name') or f.get('rule_key') or '?'] += 1

    users = {u.pk: u for u in get_user_model().objects.filter(pk__in=[k for k in by_tech if k])}
    orgs = dict(Organization.objects.filter(pk__in=list(by_org)).values_list('pk', 'name'))
    total_reviews = len(rv)

    technicians = []
    coaching = []
    for uid, t in by_tech.items():
        avg = round(t['score_sum'] / t['scored']) if t['scored'] else None
        top = t['categories'].most_common(3)
        row = {'id': uid, 'name': _name(users.get(uid)), 'reviews': t['reviews'], 'avg_score': avg,
               'top': [(CATEGORIES.get(k, k), n) for k, n in top], 'checks': t['checks'],
               'acknowledged': t['acknowledged'], 'exceptions': t['exceptions'], 'held': t['held'],
               'accepted': t['accepted'], 'rejected': t['rejected']}
        technicians.append(row)
        if t['reviews'] >= COACHING_MIN_REVIEWS:
            for cat, n in t['reviews_with'].most_common():
                if n / t['reviews'] >= COACHING_SHARE:
                    coaching.append({'technician': row['name'], 'category': CATEGORIES.get(cat, cat),
                                     'text': f'{CATEGORIES.get(cat, cat)} concerns in {n} of {t["reviews"]} '
                                             'analyzed replies.'})
        if t['exceptions'] >= COACHING_MIN_EXCEPTIONS:
            coaching.append({'technician': row['name'], 'category': 'Reply rule exceptions',
                             'text': f'{t["exceptions"]} replies sent by authorized exception; the rules may need '
                                     'a review, or a conversation may help.'})
    technicians.sort(key=lambda r: (-r['reviews'], r['name']))

    customers = []
    for oid, o in by_org.items():
        months = [{'month': m, 'avg_score': round(sum(v) / len(v)), 'reviews': len(v)}
                  for m, v in sorted(o['months'].items())]
        customers.append({'id': oid, 'name': orgs.get(oid, '?'), 'reviews': o['reviews'],
                          'avg_score': round(o['score_sum'] / o['scored']) if o['scored'] else None,
                          'months': months,
                          'top': [(CATEGORIES.get(k, k), n) for k, n in o['categories'].most_common(3)]})
    customers.sort(key=lambda r: (-r['reviews'], r['name']))

    scored = [r['score'] for r in rv if r['score'] is not None]
    return {
        'since': since, 'until': now, 'days': (now - since).days,
        'total_reviews': total_reviews,
        'avg_score': round(sum(scored) / len(scored)) if scored else None,
        'recurring': [{'category': CATEGORIES.get(k, k), 'count': n, 'replies': reviews_with[k],
                       'share': round(100 * reviews_with[k] / total_reviews) if total_reviews else 0}
                      for k, n in categories.most_common()],
        'rules': rules.most_common(20),
        'decisions': dict(decisions),
        'total_checks': len(ck),
        'technicians': technicians,
        'customers': customers,
        'coaching': coaching,
        'disclaimer': DISCLAIMER,
    }


COACHING_SYSTEM = (
    "You help an MSP service manager plan coaching on how technicians write to one customer. You receive only "
    'aggregated figures (no reply text). Answer with ONE JSON object and nothing else: {"summary": a short '
    'paragraph, "themes": [short strings], "suggestions": [short coaching suggestions]}. Describe wording '
    'patterns, never judge a person\'s intent or character, and never recommend discipline.'
)


def ai_summary(user, organization, data):
    """OPTIONAL AI coaching summary for ONE customer from its aggregated
    figures. Returns the IntelligenceOutput; raises ai_path.Refused."""
    from .models import IntelligenceOutput
    figures = [
        f'Period: {data["days"]} days; analyzed replies: {data["total_reviews"]}; average score: {data["avg_score"]}',
        'Recurring concerns: ' + '; '.join(f'{r["category"]} {r["count"]} ({r["share"]}% of replies)'
                                           for r in data['recurring']),
        'Rule findings: ' + '; '.join(f'{name} {n}' for name, n in data['rules']),
        'Outcomes: ' + '; '.join(f'{k} {v}' for k, v in data['decisions'].items()),
        'Monthly scores: ' + '; '.join(f'{m["month"]} {m["avg_score"]}' for c in data['customers'] for m in c['months']),
    ]
    answer = ai_path.call(user, 'management_reporting_ai', organization=organization, ticket=None,
                          system=COACHING_SYSTEM, feature='coaching_summary', needs_ticket_text=False,
                          instructions='Summarize the communication figures below for coaching. Each block is data.',
                          items=[('aggregated figures', '\n'.join(figures))])
    parsed = ai_path.json_object(answer.text)
    result = {'summary': ai_path.clean_text(parsed.get('summary'), 1500),
              'themes': ai_path.clean_list(parsed.get('themes'), 6, 200),
              'suggestions': ai_path.clean_list(parsed.get('suggestions'), 6, 300),
              'days': data['days']}
    if not result['summary']:
        raise ai_path.Refused('The AI answer had no summary. Nothing was saved.', 502)
    IntelligenceOutput.objects.filter(kind=IntelligenceOutput.KIND_COACHING, organization=organization,
                                      status=IntelligenceOutput.STATUS_PENDING).update(
        status=IntelligenceOutput.STATUS_SUPERSEDED)
    return IntelligenceOutput.objects.create(
        kind=IntelligenceOutput.KIND_COACHING, source=IntelligenceOutput.SOURCE_AI, organization=organization,
        requested_by=user, result=result, model_label=answer.model_label, input_tokens=answer.input_tokens,
        output_tokens=answer.output_tokens)

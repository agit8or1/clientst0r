"""The filters of the dashboard and of the findings across customers (158)."""
from __future__ import annotations

from datetime import timedelta

from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone

from . import policies, vocab
from .engine import risk
from .models import CryptoRecord, Finding, FindingImpact

DUE = (('late', 'Policy date passed'), ('90', 'Within 90 days'), ('365', 'In 91 to 365 days'), ('later', 'Later'), ('none', 'No date'))
STATES = (('open', 'Open'), ('accepted', 'Exception approved'), ('closed', 'Closed'), ('all', 'All'))
PARAMS = ('customer', 'level', 'state', 'due', 'purpose', 'policy', 'source', 'category', 'owner', 'q')


def due_q(due, today):
    """One period. The periods don't overlap, so together they hold every finding once."""
    near, year = today + timedelta(days=90), today + timedelta(days=365)
    return {'late': Q(deadline__lt=today), '90': Q(deadline__gte=today, deadline__lte=near), '365': Q(deadline__gt=near, deadline__lte=year),
            'later': Q(deadline__gt=year), 'none': Q(deadline=None)}[due]


class Filters:
    """What the address asks for. A value that isn't on the list is left out, never passed on."""

    def __init__(self, params, organizations, today=None):
        self.organizations, self.today = list(organizations), today or timezone.localdate()
        staff = User.objects.filter(pk__in=Finding.objects.filter(organization__in=self.organizations).exclude(
            assignee=None).values('assignee')).order_by('username')
        self.choices = {
            'customer': [(str(org.pk), org.name) for org in self.organizations], 'level': risk.CLASSES, 'state': STATES, 'due': DUE,
            'purpose': vocab.PURPOSES, 'policy': policies.usable(), 'source': vocab.SOURCES, 'category': vocab.COLLECTION_CATEGORIES,
            'owner': [('none', 'Nobody'), *((str(user.pk), user.get_full_name() or user.username) for user in staff)]}
        self.values = {name: params.get(name, '') if params.get(name, '') in dict(rows) else '' for name, rows in self.choices.items()}
        self.values['q'] = params.get('q', '').strip()[:100]

    def __getitem__(self, name):
        return self.values[name]

    @property
    def fields(self):
        """[(name, label, choices, chosen)] for the form."""
        labels = {'customer': 'Customer', 'level': 'Class', 'state': 'State', 'due': 'Policy date', 'purpose': 'Used for',
                  'policy': 'Policy', 'source': 'Source', 'category': 'Kind of system', 'owner': 'Assigned to'}
        return [(name, labels[name], rows, self.values[name]) for name, rows in self.choices.items()]

    @property
    def chosen(self):
        """The organizations left after the customer filter."""
        wanted = self.values['customer']
        return [org for org in self.organizations if not wanted or str(org.pk) == wanted]

    @property
    def narrowed(self):
        """True when more than the customer is filtered: totals of whole assessments don't fit then."""
        return any(self.values[name] for name in PARAMS if name not in ('customer', 'state'))

    # --- records and findings ---

    def records(self):
        rows = CryptoRecord.objects.filter(organization__in=self.chosen, retired_at=None)
        for name, path in (('purpose', 'purpose'), ('source', 'current__source'), ('category', 'category')):
            if self.values[name]:
                rows = rows.filter(**{path: self.values[name]})
        return rows

    def _state(self, rows):
        state = self.values['state'] or 'open'
        if state == 'closed':
            return rows.filter(status__in=Finding.CLOSED)
        if state == 'accepted':
            return rows.filter(status='accepted_risk')
        return rows if state == 'all' else rows.exclude(status__in=Finding.CLOSED)

    def _due(self, rows):
        due = self.values['due']
        return rows.filter(due_q(due, self.today)) if due else rows

    def _owner(self, rows):
        owner = self.values['owner']
        if not owner:
            return rows
        return rows.filter(assignee=None) if owner == 'none' else rows.filter(assignee_id=int(owner))

    def findings(self):
        rows = self._owner(self._due(self._state(Finding.objects.filter(organization__in=self.chosen))))
        for name, path in (('level', 'level'), ('purpose', 'purpose'), ('policy', 'profile_key')):
            if self.values[name]:
                rows = rows.filter(**{path: self.values[name]})
        if self.values['source'] or self.values['category']:
            rows = rows.filter(pk__in=FindingImpact.objects.filter(cleared_at=None, record__in=self.records()).values('finding_id'))
        query = self.values['q']
        return rows.filter(Q(title__icontains=query) | Q(algorithm_name__icontains=query)) if query else rows

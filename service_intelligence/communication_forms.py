"""Forms for communication rules and preferences (115.1 / 115.3)."""
from django import forms
from django.contrib.auth import get_user_model

from .communication import CHECKERS, checker_choices
from .models.communication import CommunicationPreference, CommunicationRule


def contact_label(c):
    name = f'{c.first_name} {c.last_name}'.strip()
    return name or c.email or f'Contact {c.pk}'


class RuleForm(forms.ModelForm):
    rule_key = forms.ChoiceField(label='Check', choices=())
    words = forms.IntegerField(label='Word limit', required=False, min_value=0, max_value=20000,
                               help_text='Used by: reply too long / too short, no next step.')
    values = forms.CharField(label='Values (one per line)', required=False,
                             widget=forms.Textarea(attrs={'rows': 5}),
                             help_text='Used by: wording to avoid, unexplained acronyms, and extra terms or '
                                       'patterns for the credential and secret checks.')

    class Meta:
        model = CommunicationRule
        fields = ['name', 'rule_key', 'level', 'scope', 'queue', 'ticket_type', 'priority', 'role',
                  'technician', 'organization', 'contact', 'mandatory', 'is_active', 'guidance']
        labels = {'organization': 'Customer', 'ticket_type': 'Ticket category', 'queue': 'Service team / queue',
                  'role': 'Technician role', 'level': 'Enforcement level', 'is_active': 'Active'}
        widgets = {'guidance': forms.Textarea(attrs={'rows': 2})}

    # 115.1: the contact list shows one customer's contacts, not every contact
    # of every customer. Not stored: a contact rule names only the contact.
    contact_customer = forms.ModelChoiceField(
        label="Contact's customer", required=False, queryset=None,
        help_text='For a contact rule: choose the customer, then one of its contacts.')

    field_order = ['name', 'rule_key', 'level', 'scope', 'queue', 'ticket_type', 'priority', 'role',
                   'technician', 'organization', 'contact_customer', 'contact']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Contact
        from core.models import Organization
        from psa.visibility import msp_staff_q
        self.fields['rule_key'].choices = checker_choices()
        self.fields['contact_customer'].queryset = Organization.objects.filter(is_active=True).order_by('name')
        customer_id = None
        if self.is_bound:
            raw = (self.data.get(self.add_prefix('contact_customer')) or '').strip()
            customer_id = int(raw) if raw.isdigit() else None
            if customer_id is None:
                # A contact posted without its customer (scripts off): take the contact's own customer.
                c_raw = (self.data.get(self.add_prefix('contact')) or '').strip()
                if c_raw.isdigit():
                    customer_id = Contact.objects.filter(pk=int(c_raw)).values_list(
                        'organization_id', flat=True).first()
        elif self.instance.pk and self.instance.contact_id:
            customer_id = self.instance.contact.organization_id
            self.initial.setdefault('contact_customer', customer_id)
        self.fields['technician'].queryset = (get_user_model().objects.filter(msp_staff_q(), is_active=True)
                                              .order_by('username'))
        self.fields['technician'].label_from_instance = lambda u: u.get_full_name() or u.username
        self.fields['contact'].queryset = (
            Contact.objects.filter(organization_id=customer_id).order_by('last_name', 'first_name')
            if customer_id else Contact.objects.none())
        self.fields['contact'].label_from_instance = contact_label
        self.fields['contact'].widget.attrs['data-contacts-for'] = 'id_' + self.add_prefix('contact_customer')
        params = (self.instance.parameters or {}) if self.instance.pk else {}
        if 'words' in params:
            self.initial.setdefault('words', params['words'])
        if params.get('values'):
            self.initial.setdefault('values', '\n'.join(params['values']))
        for name, f in self.fields.items():
            css = 'form-check-input' if isinstance(f.widget, forms.CheckboxInput) else (
                'form-select' if isinstance(f.widget, forms.Select) else 'form-control')
            f.widget.attrs.setdefault('class', css)

    def clean(self):
        data = super().clean()
        checker = CHECKERS.get(data.get('rule_key'))
        params = {}
        if checker is not None:
            if 'words' in checker.uses and data.get('words') is not None:
                params['words'] = data['words']
            if 'values' in checker.uses:
                params['values'] = data.get('values') or ''
        self.instance.parameters = params
        if data.get('scope') == 'contact' and not data.get('contact') and not data.get('contact_customer') \
                and 'contact' not in self.errors:
            self.add_error('contact_customer', "Choose the contact's customer, then the contact.")
        return data


class PreferenceForm(forms.ModelForm):
    class Meta:
        model = CommunicationPreference
        fields = ['technical_level', 'preferred_length', 'format', 'notes']
        labels = {'technical_level': 'Technical level', 'preferred_length': 'Preferred length',
                  'format': 'Format', 'notes': 'Language notes'}
        widgets = {'notes': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-select' if isinstance(f.widget, forms.Select)
                                      else 'form-control')

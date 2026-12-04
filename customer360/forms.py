from django import forms

from .models import ContactPreference, ContactRole, CustomerProfile, CustomerTerm, RecordVerification


class CustomerProfileForm(forms.ModelForm):
    class Meta:
        model = CustomerProfile
        fields = ['dba', 'industry', 'business_type', 'account_manager', 'employee_count', 'special_instructions']
        widgets = {'special_instructions': forms.Textarea(attrs={'rows': 4})}
        labels = {'employee_count': 'Employees'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from psa.visibility import msp_technicians
        current = getattr(self.instance, 'account_manager_id', None)
        qs = msp_technicians()
        if current:
            from django.contrib.auth import get_user_model
            qs = (get_user_model().objects.filter(pk__in=list(qs.values_list('pk', flat=True)) + [current])
                  .order_by('username'))
        self.fields['account_manager'].queryset = qs
        self.fields['account_manager'].label_from_instance = lambda u: u.get_full_name() or u.username
        self.fields['account_manager'].required = False
        for f in self.fields.values():
            css = 'form-select' if isinstance(f.widget, forms.Select) else 'form-control'
            f.widget.attrs.setdefault('class', css)


class CustomerTermForm(forms.ModelForm):
    class Meta:
        model = CustomerTerm
        fields = ['term', 'meaning']

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-control form-control-sm')

    def clean_term(self):
        term = (self.cleaned_data.get('term') or '').strip()
        if self.organization is not None and CustomerTerm.objects.filter(
                organization=self.organization, term__iexact=term).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('This term is already in the glossary.')
        return term


class ContactRolesForm(forms.Form):
    roles = forms.MultipleChoiceField(choices=ContactRole.ROLE_CHOICES, required=False,
                                      widget=forms.CheckboxSelectMultiple, label='Roles')
    preferred_channel = forms.ChoiceField(choices=ContactPreference.CHANNEL_CHOICES, required=False,
                                          label='Preferred channel',
                                          widget=forms.Select(attrs={'class': 'form-select'}))
    preference_note = forms.CharField(max_length=255, required=False, label='Contact note',
                                      widget=forms.TextInput(attrs={'class': 'form-control'}))


class VerifyForm(forms.Form):
    ACTION_VERIFY, ACTION_MARK = 'verify', 'mark'
    action = forms.ChoiceField(choices=[(ACTION_VERIFY, 'Verify'), (ACTION_MARK, 'Set status')])
    status = forms.ChoiceField(choices=RecordVerification.STATUS_CHOICES, required=False)
    source = forms.ChoiceField(choices=RecordVerification.SOURCE_CHOICES, required=False)
    confidence = forms.ChoiceField(choices=[('', '')] + RecordVerification.CONFIDENCE_CHOICES, required=False)
    note = forms.CharField(max_length=500, required=False)
    next = forms.CharField(max_length=500, required=False)

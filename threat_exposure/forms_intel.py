"""Forms of threat intelligence correlation (118.25)."""
from django import forms
from django.core.exceptions import ValidationError

from . import intel
from .models import Advisory
from .models.intel import INTEL_STATUS_CHOICES, MANUAL_STATUSES


class AdvisoryForm(forms.ModelForm):
    references_text = forms.CharField(
        label='References', required=False, widget=forms.Textarea(attrs={'rows': 2}),
        help_text='http(s) links, one per line.')

    class Meta:
        model = Advisory
        fields = ('key', 'title', 'vendor', 'product', 'affected_versions', 'fixed_version', 'severity', 'exploited',
                  'published_on', 'patch_available_on', 'description', 'remediation', 'organization', 'is_active')
        widgets = {
            'published_on': forms.DateInput(attrs={'type': 'date'}),
            'patch_available_on': forms.DateInput(attrs={'type': 'date'}),
            'description': forms.Textarea(attrs={'rows': 3}),
            'remediation': forms.Textarea(attrs={'rows': 2}),
        }
        labels = {'exploited': 'Exploited in the wild', 'organization': 'Only for this customer'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.initial['references_text'] = '\n'.join(self.instance.references or [])
        for name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', 'form-check-input')
            elif isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault('class', 'form-select form-select-sm')
            else:
                field.widget.attrs.setdefault('class', 'form-control form-control-sm')

    def clean_key(self):
        # 119.2: the key is unique among local advisories (feed rows have their own per-source ids).
        key = (self.cleaned_data.get('key') or '').strip()
        clash = Advisory.objects.filter(key=key, intel_source__isnull=True)
        if self.instance and self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if key and clash.exists():
            raise ValidationError('An advisory with this key already exists.')
        return key

    def clean_affected_versions(self):
        value = (self.cleaned_data.get('affected_versions') or '').strip()
        intel.validate_ranges(value)
        return value

    def clean_references_text(self):
        raw = self.cleaned_data.get('references_text') or ''
        refs = intel.clean_references(raw)
        bad = [x for x in raw.split() if x and x not in refs]
        if bad:
            raise ValidationError('Only http(s) links are accepted.')
        return refs

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.references = self.cleaned_data.get('references_text') or []
        if commit:
            obj.save()
        return obj


class ImportForm(forms.Form):
    file = forms.FileField(help_text='CSV or JSON, at most 2 MB (format in the page help).')

    def clean_file(self):
        f = self.cleaned_data['file']
        name = (f.name or '').lower()
        if not (name.endswith('.csv') or name.endswith('.json')):
            raise ValidationError('Upload a .csv or .json file.')
        if f.size > intel.MAX_IMPORT_BYTES:
            raise ValidationError('The file is larger than 2 MB.')
        return f


class MatchStatusForm(forms.Form):
    status = forms.ChoiceField(choices=[(k, l) for k, l in INTEL_STATUS_CHOICES if k in MANUAL_STATUSES])
    note = forms.CharField(required=False, max_length=2000, widget=forms.TextInput(),
                           help_text='Required for mitigated, remediated and not affected.')

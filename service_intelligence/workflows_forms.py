"""Forms for Workflow Intelligence templates (115.7 / 115.8)."""
from django import forms

from .models import ChecklistTemplate, ChecklistTemplateStep


class TemplateForm(forms.ModelForm):
    class Meta:
        model = ChecklistTemplate
        fields = ['name', 'category', 'description', 'recommend_ticket_types', 'recommend_queues',
                  'recommend_priorities', 'recommend_keywords']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 200}),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'recommend_ticket_types': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 5}),
            'recommend_queues': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 5}),
            'recommend_priorities': forms.SelectMultiple(attrs={'class': 'form-select', 'size': 4}),
            'recommend_keywords': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 500}),
        }
        labels = {
            'recommend_ticket_types': 'Recommend for ticket types (115.7)',
            'recommend_queues': 'Recommend for queues',
            'recommend_priorities': 'Recommend for priorities',
            'recommend_keywords': 'Recommend when the subject contains (comma-separated)',
        }


class TemplateStepForm(forms.ModelForm):
    """One template step. `depends_on` is limited to the other steps of the
    same template; the KB link to published global articles (templates are
    installation wide)."""

    class Meta:
        model = ChecklistTemplateStep
        fields = ['title', 'description', 'instructions', 'rollback_instructions', 'procedure_reference',
                  'required', 'estimated_minutes', 'requires_evidence', 'requires_customer_ack',
                  'requires_approval', 'depends_on', 'branch_on', 'kb_article', 'phase']
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 300}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'instructions': forms.Textarea(attrs={'class': 'form-control', 'rows': 4}),
            'rollback_instructions': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'procedure_reference': forms.TextInput(attrs={'class': 'form-control'}),
            'estimated_minutes': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'max': 100000}),
            'depends_on': forms.Select(attrs={'class': 'form-select'}),
            'branch_on': forms.Select(attrs={'class': 'form-select'}),
            'kb_article': forms.Select(attrs={'class': 'form-select'}),
            'phase': forms.Select(attrs={'class': 'form-select'}),
        }
        labels = {
            'required': 'Required before closing',
            'requires_evidence': 'Needs evidence (note or attachment)',
            'requires_customer_ack': "Needs the customer's acknowledgment",
            'requires_approval': 'Needs an approval before completing',
            'depends_on': 'Depends on step',
            'branch_on': 'Branch condition',
            'kb_article': 'Knowledge base article',
            'procedure_reference': 'Script or procedure (reference only)',
            'phase': 'Visit phase (onsite visits)',
        }

    subtasks_text = forms.CharField(
        label='Subtasks (one per line)', required=False,
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        help_text='Copied to the ticket step; the step cannot be completed until each one is done.')

    def __init__(self, *args, template=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['subtasks_text'].initial = '\n'.join(self.instance.subtasks or [])
        from docs.models import Document
        self.template = template
        steps = template.steps.all()
        if self.instance.pk:
            steps = steps.exclude(pk=self.instance.pk)
        self.fields['depends_on'].queryset = steps
        self.fields['depends_on'].required = False
        self.fields['kb_article'].queryset = (Document.objects.published().filter(is_global=True)
                                              .exclude(content_type='file').order_by('title'))
        self.fields['kb_article'].required = False
        for name in ('required', 'requires_evidence', 'requires_customer_ack', 'requires_approval'):
            self.fields[name].widget.attrs['class'] = 'form-check-input'

    def clean(self):
        from .workflows import WorkflowRuleError, validate_template_step
        data = super().clean()
        try:
            validate_template_step(self.template, self.instance if self.instance.pk else None,
                                   data.get('depends_on'), data.get('branch_on') or '')
        except WorkflowRuleError as exc:
            raise forms.ValidationError(str(exc))
        from .workflows import clean_subtask_titles
        self.instance.subtasks = clean_subtask_titles((data.get('subtasks_text') or '').splitlines())
        return data

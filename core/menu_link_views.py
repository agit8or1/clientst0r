"""Settings → General → Menu Links (roadmap 113.37): the links an
administrator adds to the left sidebar (core.menu_links draws them).

Superusers only, like the other General settings pages. Every create,
change and delete writes an audit row (object type core.CustomMenuLink).
"""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe

from .menu_links import is_external
from .models import CustomMenuLink

AUDIT_FIELDS = ('name', 'url', 'icon', 'visibility', 'open_in_new_tab', 'sort_order', 'enabled')


def _is_superuser(user):
    return user.is_superuser


class CustomMenuLinkForm(forms.ModelForm):
    class Meta:
        model = CustomMenuLink
        fields = AUDIT_FIELDS
        labels = {
            'name': 'Name',
            'url': 'URL',
            'icon': 'Icon',
            'visibility': 'Who sees it',
            'open_in_new_tab': 'Open in a new tab',
            'sort_order': 'Order',
            'enabled': 'Shown in the sidebar',
        }
        help_texts = {
            'name': 'The text in the sidebar (up to 60 characters).',
            'url': 'An https:// or http:// address, or a page on this site starting with "/" '
                   '(for example /core/guides/).',
            'icon': 'A Font Awesome icon name, for example fa-link, fa-book or fa-chart-line.',
            'visibility': 'Customer users only see links set to "Everyone signed in". '
                          'The customer portal never shows these links.',
            'sort_order': 'Lower numbers come first.',
        }
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 60, 'autocomplete': 'off'}),
            'url': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 2000, 'autocomplete': 'off',
                                          'spellcheck': 'false', 'inputmode': 'url'}),
            'icon': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 60, 'autocomplete': 'off',
                                           'spellcheck': 'false'}),
            'visibility': forms.Select(attrs={'class': 'form-select'}),
            'open_in_new_tab': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'sort_order': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
            'enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_name(self):
        name = (self.cleaned_data.get('name') or '').strip()
        if not name:
            raise forms.ValidationError('Enter a name.')
        return name


def _snapshot(link):
    return {f: getattr(link, f) for f in AUDIT_FIELDS}


def _audit(request, link, action, description, extra):
    from audit.models import AuditLog
    from .client_ip import get_client_ip
    AuditLog.log(
        user=request.user, action=action,
        object_type='core.CustomMenuLink', object_id=link.pk,
        object_repr=f'Menu link: {link.name}'[:255],
        description=description,
        ip_address=get_client_ip(request), path=request.path,
        user_agent=(request.META.get('HTTP_USER_AGENT') or '')[:255],
        extra_data=extra,
    )


@login_required
@user_passes_test(_is_superuser)
@require_safe
def menu_link_list(request):
    links = list(CustomMenuLink.objects.select_related('created_by').order_by('sort_order', 'name', 'pk'))
    for link in links:
        link.external = is_external(link.url)
    return render(request, 'core/menu_link_list.html', {
        'links': links,
        'visibility_labels': dict(CustomMenuLink.VISIBILITY_CHOICES),
    })


@login_required
@user_passes_test(_is_superuser)
@require_http_methods(['GET', 'POST'])
def menu_link_create(request):
    form = CustomMenuLinkForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        link = form.save(commit=False)
        link.created_by = request.user
        link.save()
        _audit(request, link, 'create', f'Added menu link "{link.name}"', {'values': _snapshot(link)})
        messages.success(request, f'Menu link "{link.name}" added.')
        return redirect('core:menu_link_list')
    return render(request, 'core/menu_link_form.html', {'form': form, 'link': None})


@login_required
@user_passes_test(_is_superuser)
@require_http_methods(['GET', 'POST'])
def menu_link_edit(request, pk):
    link = get_object_or_404(CustomMenuLink, pk=pk)
    before = _snapshot(link)
    form = CustomMenuLinkForm(request.POST or None, instance=link)
    if request.method == 'POST' and form.is_valid():
        link = form.save()
        after = _snapshot(link)
        changed = {f: {'from': before[f], 'to': after[f]} for f in AUDIT_FIELDS if before[f] != after[f]}
        if changed:
            _audit(request, link, 'update',
                   f'Changed menu link "{link.name}": ' + ', '.join(sorted(changed)),
                   {'changed_fields': changed})
        messages.success(request, f'Menu link "{link.name}" saved.')
        return redirect('core:menu_link_list')
    return render(request, 'core/menu_link_form.html', {'form': form, 'link': link})


@login_required
@user_passes_test(_is_superuser)
@require_http_methods(['GET', 'POST'])
def menu_link_delete(request, pk):
    link = get_object_or_404(CustomMenuLink, pk=pk)
    if request.method == 'POST':
        values = _snapshot(link)
        name = link.name
        link_id = link.pk
        link.delete()
        link.pk = link_id  # the audit row names the removed link
        _audit(request, link, 'delete', f'Removed menu link "{name}"', {'values': values})
        messages.success(request, f'Menu link "{name}" removed.')
        return redirect('core:menu_link_list')
    return render(request, 'core/menu_link_confirm_delete.html', {'link': link})

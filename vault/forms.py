"""
Vault forms
"""
import copy

from django import forms
from django.conf import settings
from .models import Password, PasswordBreachCheck
from .breach_checker import PasswordBreachChecker


class PasswordForm(forms.ModelForm):
    # Separate field for plaintext password input
    plaintext_password = forms.CharField(
        widget=forms.PasswordInput(attrs={'class': 'form-control'}),
        required=False,
        help_text="Password will be encrypted before storage"
    )

    # TOTP secret input
    plaintext_otp_secret = forms.CharField(
        label='TOTP Secret',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Base32 encoded secret'}),
        required=False,
        help_text="TOTP/2FA secret key (will be encrypted). Leave blank to generate new secret."
    )

    generate_new_secret = forms.BooleanField(
        label='Generate New TOTP Secret',
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        help_text="Check to automatically generate a new TOTP secret"
    )

    # Secure notes (v3.17.659): sealed like the password, never echoed back.
    plaintext_secure_notes = forms.CharField(
        label='Secure notes (encrypted, shown on reveal)',
        widget=forms.Textarea(attrs={'class': 'form-control font-monospace', 'rows': 3,
                                     'autocomplete': 'off'}),
        required=False,
        max_length=20000,
        help_text='Recovery codes, PINs, security answers. Encrypted like the password and only '
                  'shown through Reveal.',
    )
    clear_secure_notes = forms.BooleanField(
        label='Remove the stored secure notes',
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )

    # License key (151.6): written through set_license_key() and never echoed
    # back into the form. Before, the edit page rendered the stored key in
    # clear (an unaudited reveal) and a v3 record's ciphertext; reading it is
    # the audited Reveal on the entry page (get_license_key()).
    license_key = forms.CharField(
        label='License key',
        widget=forms.Textarea(attrs={'class': 'form-control font-monospace', 'rows': 3, 'autocomplete': 'off'}),
        required=False,
        max_length=20000,
        help_text='Encrypted like the password and only shown through Reveal.',
    )
    clear_license_key = forms.BooleanField(
        label='Remove the stored license key',
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )

    # Breach scanning frequency
    hibp_scan_frequency = forms.ChoiceField(
        label='Breach Scan Frequency',
        choices=[],  # Will be set in __init__
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        help_text="How often to check this password for data breaches"
    )

    class Meta:
        model = Password
        fields = [
            'title', 'password_type', 'username', 'url', 'otp_issuer', 'notes', 'expires_at', 'tags',
            'email_server', 'email_port', 'domain', 'database_type', 'database_host', 'database_port',
            'database_name', 'ssh_host', 'ssh_port',
            # Client portal access (RBAC — see vault.models for semantics)
            'client_visible', 'client_access_mode', 'client_allowed_users',
            # Security classification (151.7): raise here, lower on the classification page.
            'classification',
        ]
        widgets = {
            'classification': forms.Select(attrs={'class': 'form-select'}),
            'client_visible': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'client_access_mode': forms.Select(attrs={'class': 'form-select'}),
            'client_allowed_users': forms.SelectMultiple(attrs={'class': 'form-select', 'size': '6'}),
            'title': forms.TextInput(attrs={'class': 'form-control'}),
            'password_type': forms.Select(attrs={'class': 'form-control', 'id': 'id_password_type'}),
            'username': forms.TextInput(attrs={'class': 'form-control'}),
            'url': forms.URLInput(attrs={'class': 'form-control'}),
            'otp_issuer': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., Google, GitHub'}),
            'notes': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'expires_at': forms.DateTimeInput(attrs={'class': 'form-control', 'type': 'datetime-local'}),
            'tags': forms.SelectMultiple(attrs={'class': 'form-select', 'size': '5'}),
            # Email fields
            'email_server': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'mail.example.com'}),
            'email_port': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '993/587'}),
            # Windows/AD fields
            'domain': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'DOMAIN or domain.local'}),
            # Database fields
            'database_type': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'MySQL, PostgreSQL, etc.'}),
            'database_host': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'localhost or IP'}),
            'database_port': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '3306, 5432, etc.'}),
            'database_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Database name'}),
            # SSH fields
            'ssh_host': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'hostname or IP'}),
            'ssh_port': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '22'}),
        }

    def __init__(self, *args, **kwargs):
        self.organization = kwargs.pop('organization', None)
        self.breach_warning = None  # Will hold breach warning message
        super().__init__(*args, **kwargs)

        # Set scan frequency choices
        frequencies = getattr(settings, 'HIBP_SCAN_FREQUENCIES', [2, 4, 8, 16, 24])
        self.fields['hibp_scan_frequency'].choices = [(h, f'Every {h} hours') for h in frequencies]

        # Set default or current value for scan frequency
        default_freq = getattr(settings, 'HIBP_DEFAULT_SCAN_FREQUENCY', 24)
        if self.instance and self.instance.pk and self.instance.custom_fields:
            current_freq = self.instance.custom_fields.get('hibp_scan_frequency', default_freq)
            self.fields['hibp_scan_frequency'].initial = current_freq
        else:
            self.fields['hibp_scan_frequency'].initial = default_freq

        # Filter tags by organization
        if self.organization:
            self.fields['tags'].queryset = self.organization.tags.all()

        # Limit `client_allowed_users` to active members of this org so an
        # MSP admin can't accidentally grant access to a user who has no
        # business being in the picker.
        if self.organization:
            from accounts.models import Membership
            self.fields['client_allowed_users'].queryset = (
                self.organization.memberships
                .filter(is_active=True)
                .select_related('user')
                .values_list('user', flat=True)
            )
            # Convert to a real User queryset
            from django.contrib.auth.models import User
            member_ids = list(
                Membership.objects.filter(organization=self.organization, is_active=True)
                .values_list('user_id', flat=True)
            )
            self.fields['client_allowed_users'].queryset = User.objects.filter(pk__in=member_ids).order_by('username')
        self.fields['client_allowed_users'].required = False
        # 151.7: optional; when not submitted the entry keeps its classification.
        self.fields['classification'].required = False
        self.fields['client_visible'].required = False

        # If editing existing password, populate OTP secret if it exists
        if self.instance and self.instance.pk:
            self.fields['plaintext_password'].help_text = "Leave blank to keep existing password"
            if self.instance.otp_secret:
                # Don't show the actual secret for security
                self.fields['plaintext_otp_secret'].widget.attrs['placeholder'] = '(Secret configured)'
            if self.instance.license_key:
                self.fields['license_key'].widget.attrs['placeholder'] = (
                    'License key stored encrypted — leave blank to keep it, or type to replace it')
                self.fields['license_key'].help_text = (
                    'Leave blank to keep the current license key. Typing here replaces it.')
            if self.instance.encrypted_notes:
                self.fields['plaintext_secure_notes'].widget.attrs['placeholder'] = (
                    'Secure notes stored encrypted — leave blank to keep them, or type to replace them')
                self.fields['plaintext_secure_notes'].help_text = (
                    'Leave blank to keep the current secure notes. Typing here replaces them.')

    def clean_classification(self):
        """151.7: this form may keep or raise the classification, never lower it
        (lowering needs vault security administration and a confirmed identity,
        on the entry's classification page). A classification nobody could
        satisfy is refused."""
        from . import classification as vc
        current = (self.instance.classification or vc.STANDARD) if self.instance.pk else vc.STANDARD
        if 'classification' not in self.data or not self.cleaned_data.get('classification'):
            # Forms, imports and clients that don't send the field keep the entry's value.
            return current
        value = self.cleaned_data['classification']
        if value == current:
            return value
        if vc.is_lowering(current, value):
            raise forms.ValidationError(
                'Lowering the classification is done on the entry\'s Classification page by a vault '
                'security administrator.')
        org_id = self.instance.organization_id or getattr(self.organization, 'pk', None)
        probe = copy.copy(self.instance)
        probe.organization_id = org_id
        problems = vc.assignable(value, probe, org_id)
        if problems:
            raise forms.ValidationError(
                f'{vc.classification_label(value)} cannot be used for this entry yet: ' + ' '.join(problems))
        return value

    def clean(self):
        cleaned_data = super().clean()
        password_type = cleaned_data.get('password_type')
        plaintext_password = cleaned_data.get('plaintext_password')
        plaintext_otp_secret = cleaned_data.get('plaintext_otp_secret')
        generate_new_secret = cleaned_data.get('generate_new_secret')

        # Validate based on password type
        if password_type == 'otp':
            # OTP type must have either a secret or generate new one
            if not self.instance.pk:  # Creating new OTP entry
                if not plaintext_otp_secret and not generate_new_secret:
                    self.add_error('plaintext_otp_secret', 'TOTP secret is required for OTP entries, or check "Generate New TOTP Secret"')
        else:
            # Non-OTP types need a password
            if not self.instance.pk:  # Creating new entry
                if not plaintext_password:
                    self.add_error('plaintext_password', 'Password is required')

        # Validate TOTP secret format if provided (for any password type)
        if plaintext_otp_secret:
            # Clean the secret (remove spaces, convert to uppercase)
            import re
            clean_secret = plaintext_otp_secret.replace(' ', '').upper()

            # Check if it's a full otpauth:// URI
            if clean_secret.startswith('OTPAUTH://'):
                self.add_error(
                    'plaintext_otp_secret',
                    'Please enter only the secret key, not the full otpauth:// URI. '
                    'Look for "secret=" in the URI and copy only that value (e.g., JBSWY3DPEHPK3PXP)'
                )
            # Verify it's valid base32 (A-Z, 2-7, with optional padding =)
            elif not re.match(r'^[A-Z2-7]+=*$', clean_secret):
                self.add_error(
                    'plaintext_otp_secret',
                    'TOTP secret must be in Base32 format (letters A-Z and numbers 2-7). '
                    'Example: JBSWY3DPEHPK3PXP. If you have a QR code, look for "Can\'t scan?" '
                    'link to reveal the secret key.'
                )
            # Check minimum length (TOTP secrets are typically 16-32 characters)
            elif len(clean_secret) < 16:
                self.add_error(
                    'plaintext_otp_secret',
                    'TOTP secret seems too short. It should be at least 16 characters long. '
                    'Make sure you copied the complete secret key.'
                )

        # Check password against breach database
        if plaintext_password and getattr(settings, 'HIBP_CHECK_ON_SAVE', True):
            try:
                checker = PasswordBreachChecker()
                is_breached, count = checker.check_password(plaintext_password)

                if is_breached:
                    block_breached = getattr(settings, 'HIBP_BLOCK_BREACHED', False)
                    if block_breached:
                        # Block breached passwords
                        self.add_error(
                            'plaintext_password',
                            f"This password has been found in {count:,} data breaches. "
                            f"Please choose a different password."
                        )
                    else:
                        # Just warn, don't block
                        self.breach_warning = (
                            f"⚠️ WARNING: This password has been found in {count:,} "
                            f"data breaches. Consider using a different password."
                        )
            except Exception as e:
                # Log error but don't block on breach check failure
                import logging
                logger = logging.getLogger('vault')
                logger.warning("Breach check failed (%s)", type(e).__name__)

        return cleaned_data

    def save(self, commit=True):
        password_obj = super().save(commit=False)

        # Store scan frequency in custom_fields
        freq = self.cleaned_data.get('hibp_scan_frequency')
        if freq:
            if not password_obj.custom_fields:
                password_obj.custom_fields = {}
            password_obj.custom_fields['hibp_scan_frequency'] = int(freq)

        # Ensure organization is set before encrypting so AAD matches on decrypt.
        # On create, the view sets password.organization AFTER form.save(), so
        # organization_id would be None during set_password — causing decryption
        # to fail because the AAD context doesn't match.
        if not password_obj.organization_id and self.organization:
            password_obj.organization = self.organization

        # Set encrypted password if plaintext provided
        plaintext = self.cleaned_data.get('plaintext_password')
        if plaintext:
            password_obj.set_password(plaintext)
        elif not self.instance.pk:
            # New entry with no password - set empty password for OTP type
            if password_obj.password_type == 'otp':
                password_obj.set_password('')

        # Secure notes: sealed with the organization set above (AAD).
        if self.cleaned_data.get('clear_secure_notes'):
            password_obj.set_secure_notes('')
        elif self.cleaned_data.get('plaintext_secure_notes'):
            password_obj.set_secure_notes(self.cleaned_data['plaintext_secure_notes'])

        # License key: sealed with the organization set above (envelope-v3 aware).
        if self.cleaned_data.get('clear_license_key'):
            password_obj.set_license_key('')
        elif self.cleaned_data.get('license_key'):
            password_obj.set_license_key(self.cleaned_data['license_key'])

        # Handle TOTP secret (for ANY password type, not just 'otp')
        generate_new = self.cleaned_data.get('generate_new_secret')
        plaintext_secret = self.cleaned_data.get('plaintext_otp_secret')

        if generate_new:
            # Generate new TOTP secret
            import pyotp
            new_secret = pyotp.random_base32()
            password_obj.set_otp_secret(new_secret)
        elif plaintext_secret:
            # Use provided secret (remove spaces for user convenience)
            clean_secret = plaintext_secret.replace(' ', '').upper()
            password_obj.set_otp_secret(clean_secret)

        if commit:
            password_obj.save()
            self.save_m2m()

            # Create initial breach check record if password was provided
            if plaintext and getattr(settings, 'HIBP_CHECK_ON_SAVE', True):
                try:
                    checker = PasswordBreachChecker()
                    is_breached, count = checker.check_password(plaintext)
                    PasswordBreachCheck.objects.create(
                        password=password_obj,
                        is_breached=is_breached,
                        breach_count=count
                    )
                except Exception as e:
                    # Log error but don't fail save
                    import logging
                    logger = logging.getLogger('vault')
                    logger.warning("Could not create breach check record (%s)", type(e).__name__)

        return password_obj

class BitwardenImportForm(forms.Form):
    """Form for importing Bitwarden/Vaultwarden JSON export."""
    
    json_file = forms.FileField(
        label='Bitwarden Export File',
        help_text='Upload your Bitwarden/Vaultwarden JSON export file',
        widget=forms.FileInput(attrs={
            'class': 'form-control',
            'accept': '.json'
        })
    )
    
    folder_prefix = forms.CharField(
        label='Folder Prefix',
        required=False,
        max_length=50,
        help_text='Optional prefix for imported folder names (e.g., "BW-")',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'e.g., BW-'
        })
    )
    
    update_existing = forms.BooleanField(
        label='Update Existing Passwords',
        required=False,
        initial=False,
        help_text='If checked, passwords with matching title and username will be updated',
        widget=forms.CheckboxInput(attrs={
            'class': 'form-check-input'
        })
    )
    
    def clean_json_file(self):
        """Validate JSON file."""
        json_file = self.cleaned_data.get('json_file')
        
        if not json_file:
            return json_file
        
        # Check file size (max 10MB)
        if json_file.size > 10 * 1024 * 1024:
            raise forms.ValidationError('File size must be less than 10MB')
        
        # Check file extension
        if not json_file.name.endswith('.json'):
            raise forms.ValidationError('File must be a JSON file (.json)')
        
        return json_file

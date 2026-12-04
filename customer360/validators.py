"""Validators shared by Customer 360 records."""
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

WEB_SCHEMES = ('http', 'https')

# Model-field validator: only http:// and https:// links are stored, so a
# portal or support link can never become javascript:, data: or file: when it
# is rendered as an <a href>.
web_url_validator = URLValidator(schemes=list(WEB_SCHEMES),
                                 message='Enter a web address starting with http:// or https://.')


def validate_web_url(value):
    """Form clean helper: '' stays '', anything else must be an http(s) URL."""
    value = (value or '').strip()
    if not value:
        return ''
    try:
        web_url_validator(value)
    except ValidationError:
        raise ValidationError('Enter a web address starting with http:// or https://.')
    return value

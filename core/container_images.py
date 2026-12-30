"""Names of container images (roadmap 157.15)."""
import re

from django.core.exceptions import ValidationError

# [registry[:port]/]path[:tag][@sha256:digest]. It starts with a letter or digit, so a value can never be read as an
# option by a command-line tool, and it holds no user name, password or web address.
_PART = r'[a-z0-9]+(?:(?:\.|_{1,2}|-+)[a-z0-9]+)*'
_REFERENCE = re.compile(
    r'(?:[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?/)?'
    + _PART + r'(?:/' + _PART + r')*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[0-9a-f]{64})?')


# Tools read these as a file on this server instead of an image in a registry.
_LOCAL_FILE = re.compile(r'(?:docker|oci)-archive:|.*\.tar$')


def is_image_reference(value) -> bool:
    return (isinstance(value, str) and len(value) <= 255 and _REFERENCE.fullmatch(value) is not None
            and _LOCAL_FILE.match(value) is None)


def validate_image_reference(value):
    if not is_image_reference(value):
        raise ValidationError('Enter an image name such as registry.example.com/team/app:1.2.')

"""What operating systems and libraries can do, by version (158).

Only what a vendor's own publication states, with the page and the day it was
read. A version that isn't listed says nothing: older software may have got
the same support from its distributor. Capability never counts as use.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

READ_ON = '2026-12-31'
KEX, SIG = 'key_establishment', 'signature'


@dataclass(frozen=True)
class Capability:
    product: str
    since: str                  # as shown to people
    uses: tuple                 # (algorithm, purpose)
    source: str
    url: str
    note: str


WINDOWS = Capability(
    'Windows', 'Windows 11 24H2 and Windows Server 2025', (('ML-KEM', KEX), ('ML-DSA', SIG)), 'Microsoft, 18 December 2026',
    'https://blogs.windows.com/windowsexperience/2026/12/18/moving-to-post-quantum-cryptography-with-windows/',
    'In the Windows cryptography interface, with current updates. The page does not say that it is on by default for TLS.')
APPLE = Capability(
    'Apple', 'iOS, iPadOS and macOS 26', (('X25519MLKEM768', KEX),), 'Apple Support, 18 June 2026', 'https://support.apple.com/en-us/122756',
    'Devices offer it in TLS 1.3 by themselves. A connection uses it only when the server supports it too.')
OPENSSL = Capability(
    'OpenSSL', '3.5.0', (('ML-KEM', KEX), ('ML-DSA', SIG), ('SLH-DSA', SIG)), 'OpenSSL 3.5 release notes, 8 April 2025',
    'https://openssl-library.org/news/openssl-3.5-notes', 'A program uses it only when it is built on this library and allows it.')
OPENSSH = Capability(
    'OpenSSH', '9.9', (('mlkem768x25519-sha256', KEX),), 'OpenSSH 9.9 release notes, 19 September 2024',
    'https://www.openssh.org/releasenotes.html', 'On by default since 9.9 and preferred since 10.0.')
ALL = (WINDOWS, APPLE, OPENSSL, OPENSSH)


def _version(text):
    """The first version number in a text as a tuple, or ()."""
    found = re.search(r'\d+(?:\.\d+)*', text or '')
    return tuple(int(part) for part in found.group().split('.')) if found else ()


def _windows(text):
    """24H2 is build 26100, which Windows Server 2025 shares. A bare name without a build says too little for Windows 11."""
    if 'server' in text:
        return '2025' in text
    build = re.search(r'\b(2\d{4})\b', text)
    release = re.search(r'\b(2\d)h([12])\b', text)
    if 'windows 10' in text:
        return False
    return bool((build and int(build.group(1)) >= 26100) or (release and (int(release.group(1)), int(release.group(2))) >= (24, 2)))


def of_system(kind, version):
    """Capability of an operating system: `kind` windows, macos, ios or ipados. None when nothing is known."""
    text = (version or '').lower()
    if kind == 'windows':
        return WINDOWS if _windows(text) else None
    if kind in ('macos', 'ios', 'ipados'):
        return APPLE if _version(text) >= (26,) else None
    return None


# Whole names only: "OpenSSL Viewer" or "Win32 port of ..." is something else.
_LIBRARY = re.compile(r'^(?:lib)?(openssl|openssh)(?:[ -](?:light|server|client|libs|\(64-bit\)|\d[\w.()-]*))*$', re.IGNORECASE)


def of_software(name, version):
    found = _LIBRARY.match((name or '').strip())
    if not found:
        return None
    number = _version(version) or _version(name)
    if found.group(1).lower() == 'openssl':
        return OPENSSL if number >= (3, 5) else None
    return OPENSSH if number >= (9, 9) else None

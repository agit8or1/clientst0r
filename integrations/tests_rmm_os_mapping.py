"""Operating-system mapping of the RMM providers (153.51).

ConnectWise Automate and Datto RMM used two identical copies of the mapping;
both now call integrations.providers.rmm_base.standard_os_type. The table was
recorded from the copies before they were merged.
"""
from django.test import SimpleTestCase

from integrations.providers.rmm.connectwise_automate import ConnectWiseAutomateProvider
from integrations.providers.rmm.datto import DattoRMMProvider
from integrations.providers.rmm_base import standard_os_type

TABLE = (
    ('Microsoft Windows 11 Pro', 'windows'),
    ('Windows Server 2022', 'windows'),
    ('macOS 14.4 Sonoma', 'macos'),
    ('Mac OS X 10.15', 'macos'),
    ('Darwin 23.1', 'macos'),
    ('OS X Yosemite', 'macos'),
    ('Ubuntu 22.04 LTS', 'linux'),
    ('CentOS 7', 'linux'),
    ('Debian GNU/Linux 12', 'linux'),
    ('Linux 6.8', 'linux'),
    ('iOS 17.2', 'ios'),
    # Recorded quirk, kept: "ios xe" contains "os x", which is checked first.
    ('Cisco IOS XE', 'macos'),
    ('Cisco IOS 15', 'ios'),
    ('Android 14', 'android'),
    ('Red Hat Enterprise 9', 'other'),
    ('FreeBSD 14', 'other'),
    ('', 'other'),
    ('WINDOWS 10', 'windows'),
)


class StandardOsTypeTests(SimpleTestCase):
    def test_table(self):
        for name, expected in TABLE:
            self.assertEqual(standard_os_type(name), expected, name)

    def test_providers_use_the_shared_mapping(self):
        for cls in (ConnectWiseAutomateProvider, DattoRMMProvider):
            provider = object.__new__(cls)
            for name, expected in TABLE:
                self.assertEqual(provider._map_os_type(name), expected, (cls.__name__, name))

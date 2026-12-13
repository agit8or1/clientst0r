"""119.3 Curated seed of common MSP products (no bulk download).

A small, hand-checked starting catalog: manufacturers with their usual
aliases, products with their family, kind, version scheme, aliases, CPE /
package URL identifiers, editions and, where the vendor publishes them,
lifecycle dates (Microsoft Lifecycle Policy dates as published; other
products leave lifecycle empty, which reads "unknown", never "supported").
Feeds (119.7 endoflife.date, NVD CPE) and administrators extend it.

``apply(apps)`` is idempotent and never overwrites an administrator's edit:
rows are created when missing; existing products keep their values.
"""
from __future__ import annotations

from datetime import date

from .normalize import manufacturer_key, norm

MS_LIFECYCLE = 'Microsoft Lifecycle Policy (curated seed, 2026-12)'

MANUFACTURERS = (
    # name, website, aliases
    ('Microsoft', 'https://www.microsoft.com', ('MSFT', 'Microsoft Corporation')),
    ('Google', 'https://www.google.com', ()),
    ('Mozilla', 'https://www.mozilla.org', ('Mozilla Foundation',)),
    ('Adobe', 'https://www.adobe.com', ('Adobe Systems',)),
    ('Igor Pavlov', 'https://www.7-zip.org', ('7-Zip',)),
    ('Notepad++ Team', 'https://notepad-plus-plus.org', ('Don Ho',)),
    ('Oracle', 'https://www.oracle.com', ('Oracle America',)),
    ('Apache Software Foundation', 'https://www.apache.org', ('Apache',)),
    ('OpenSSL Project', 'https://www.openssl.org', ('OpenSSL',)),
    ('OpenBSD', 'https://www.openssh.com', ('OpenSSH',)),
    ('F5', 'https://nginx.org', ('F5 Networks', 'nginx')),
    ('VMware', 'https://www.vmware.com', ('Broadcom VMware', 'VMware by Broadcom')),
    ('Fortinet', 'https://www.fortinet.com', ('Fortinet Technologies',)),
    ('Cisco', 'https://www.cisco.com', ('Cisco Systems',)),
    ('Juniper Networks', 'https://www.juniper.net', ('Juniper',)),
    ('Palo Alto Networks', 'https://www.paloaltonetworks.com', ('paloaltonetworks', 'Palo Alto')),
    ('SonicWall', 'https://www.sonicwall.com', ()),
    ('Ubiquiti', 'https://www.ui.com', ('Ubiquiti Networks', 'Ubiquiti Inc')),
    ('Veeam', 'https://www.veeam.com', ('Veeam Software',)),
    ('ConnectWise', 'https://www.connectwise.com', ()),
    ('TeamViewer', 'https://www.teamviewer.com', ('TeamViewer Germany',)),
    ('AnyDesk Software', 'https://anydesk.com', ('AnyDesk', 'philandro Software')),
    ('Zoom', 'https://zoom.us', ('Zoom Video Communications',)),
    ('Citrix', 'https://www.citrix.com', ('Citrix Systems', 'Cloud Software Group')),
    ('Ivanti', 'https://www.ivanti.com', ('Pulse Secure',)),
    ('win.rar', 'https://www.win-rar.com', ('RARLAB', 'Alexander Roshal')),
    ('Simon Tatham', 'https://www.chiark.greenend.org.uk/~sgtatham/putty/', ('PuTTY',)),
    ('Red Hat', 'https://www.redhat.com', ()),
    ('Canonical', 'https://ubuntu.com', ('Canonical Group',)),
    ('Debian', 'https://www.debian.org', ('Debian Project',)),
    ('Python Software Foundation', 'https://www.python.org', ()),
    ('OpenJS Foundation', 'https://nodejs.org', ('Node.js Foundation',)),
)

_WS_EDITIONS = ('Standard', 'Datacenter', 'Essentials')
_WIN_EDITIONS = ('Home', 'Pro', 'Enterprise', 'Education', 'LTSC')


def _p(mfr, name, kind='application', scheme='generic', *, family='', vendor_scheme='', aliases=(), ids=(),
       editions=(), eom=None, eos=None, eol=None, backports=False, source='', note=''):
    return dict(mfr=mfr, name=name, kind=kind, scheme=scheme, family=family, vendor_scheme=vendor_scheme,
                aliases=aliases, ids=ids, editions=editions, eom=eom, eos=eos, eol=eol or eos, backports=backports,
                source=source, note=note)


PRODUCTS = (
    # Microsoft operating systems (families first: a child names its family).
    _p('Microsoft', 'Windows Server', 'os', 'windows_build'),
    _p('Microsoft', 'Windows Server 2008 R2', 'os', 'windows_build', family='Windows Server',
       aliases=('windows server 2008 r2', 'windows 2008 r2'),
       ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_server_2008'),),
       editions=_WS_EDITIONS + ('Web',), eom=date(2015, 1, 13), eos=date(2020, 1, 14), source=MS_LIFECYCLE),
    _p('Microsoft', 'Windows Server 2012 R2', 'os', 'windows_build', family='Windows Server',
       aliases=('windows server 2012 r2', 'windows 2012 r2'),
       ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_server_2012'),),
       editions=_WS_EDITIONS, eom=date(2018, 10, 9), eos=date(2023, 10, 10), source=MS_LIFECYCLE),
    _p('Microsoft', 'Windows Server 2016', 'os', 'windows_build', family='Windows Server',
       aliases=('windows server 2016', 'windows 2016 server', 'windows nt 10 0 14393'),
       ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_server_2016'),), editions=_WS_EDITIONS,
       eom=date(2022, 1, 11), eos=date(2027, 1, 12), source=MS_LIFECYCLE,
       note='Kernel build 14393 (NT 10.0.14393) is shared with Windows 10 version 1607; the alias follows the '
            'spec example and a technician can correct a mapping.'),
    _p('Microsoft', 'Windows Server 2019', 'os', 'windows_build', family='Windows Server',
       aliases=('windows server 2019', 'windows 2019 server'),
       ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_server_2019'),),
       editions=_WS_EDITIONS, eom=date(2024, 1, 9), eos=date(2029, 1, 9), source=MS_LIFECYCLE),
    _p('Microsoft', 'Windows Server 2022', 'os', 'windows_build', family='Windows Server',
       aliases=('windows server 2022', 'windows 2022 server', 'windows nt 10 0 20348'),
       ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_server_2022'),),
       editions=_WS_EDITIONS + ('Datacenter Azure Edition',),
       eom=date(2026, 10, 13), eos=date(2031, 10, 14), source=MS_LIFECYCLE),
    _p('Microsoft', 'Windows Server 2025', 'os', 'windows_build', family='Windows Server',
       aliases=('windows server 2025',), ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_server_2025'),),
       editions=_WS_EDITIONS),
    _p('Microsoft', 'Windows', 'os', 'windows_build'),
    _p('Microsoft', 'Windows 7', 'os', 'windows_build', family='Windows', aliases=('windows 7',),
       ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_7'),), editions=_WIN_EDITIONS + ('Ultimate', 'Professional'),
       eom=date(2015, 1, 13), eos=date(2020, 1, 14), source=MS_LIFECYCLE),
    _p('Microsoft', 'Windows 10', 'os', 'windows_build', family='Windows', aliases=('windows 10', 'win10'),
       ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_10'),), editions=_WIN_EDITIONS + ('IoT Enterprise',),
       eos=date(2025, 10, 14), source=MS_LIFECYCLE,
       note='End of support date of Home, Pro, Enterprise and Education 22H2; LTSC releases have their own dates.'),
    _p('Microsoft', 'Windows 11', 'os', 'windows_build', family='Windows', aliases=('windows 11', 'win11'),
       ids=(('cpe23', 'cpe:2.3:o:microsoft:windows_11'),), editions=_WIN_EDITIONS + ('IoT Enterprise',),
       note='Lifecycle dates are per feature update (23H2, 24H2 ...).'),
    # Microsoft server applications
    _p('Microsoft', 'Exchange Server', 'application', 'dotted', ids=(('cpe23',
       'cpe:2.3:a:microsoft:exchange_server'),)),
    _p('Microsoft', 'Exchange Server 2016', 'application', 'dotted', family='Exchange Server',
       aliases=('exchange server 2016', 'exchange 2016'), editions=('Standard', 'Enterprise'),
       eom=date(2020, 10, 13), eos=date(2025, 10, 14), source=MS_LIFECYCLE),
    _p('Microsoft', 'Exchange Server 2019', 'application', 'dotted', family='Exchange Server',
       aliases=('exchange server 2019', 'exchange 2019'), editions=('Standard', 'Enterprise'),
       eom=date(2024, 1, 9), eos=date(2025, 10, 14), source=MS_LIFECYCLE),
    _p('Microsoft', 'SQL Server', 'application', 'dotted', ids=(('cpe23', 'cpe:2.3:a:microsoft:sql_server'),)),
    _p('Microsoft', 'SQL Server 2016', 'application', 'dotted', family='SQL Server', aliases=('sql server 2016',),
       editions=('Express', 'Standard', 'Enterprise', 'Developer', 'Web'), eom=date(2021, 7, 13),
       eos=date(2026, 7, 14), source=MS_LIFECYCLE),
    _p('Microsoft', 'SQL Server 2017', 'application', 'dotted', family='SQL Server', aliases=('sql server 2017',),
       editions=('Express', 'Standard', 'Enterprise', 'Developer', 'Web'), eom=date(2022, 10, 11),
       eos=date(2027, 10, 12), source=MS_LIFECYCLE),
    _p('Microsoft', 'SQL Server 2019', 'application', 'dotted', family='SQL Server', aliases=('sql server 2019',),
       editions=('Express', 'Standard', 'Enterprise', 'Developer', 'Web'), eom=date(2025, 2, 28),
       eos=date(2030, 1, 8), source=MS_LIFECYCLE),
    _p('Microsoft', 'SQL Server 2022', 'application', 'dotted', family='SQL Server', aliases=('sql server 2022',),
       editions=('Express', 'Standard', 'Enterprise', 'Developer', 'Web'), eom=date(2028, 1, 11),
       eos=date(2033, 1, 11), source=MS_LIFECYCLE),
    _p('Microsoft', 'Internet Information Services', 'service', 'dotted',
       aliases=('iis', 'microsoft iis', 'internet information server'),
       ids=(('cpe23', 'cpe:2.3:a:microsoft:internet_information_services'),)),
    _p('Microsoft', 'Office 2016', 'application', 'dotted', aliases=('office 2016', 'office professional plus 2016'),
       eos=date(2025, 10, 14), source=MS_LIFECYCLE),
    _p('Microsoft', 'Office 2019', 'application', 'dotted', aliases=('office 2019', 'office professional plus 2019'),
       eos=date(2025, 10, 14), source=MS_LIFECYCLE),
    _p('Microsoft', 'Microsoft 365 Apps', 'application', 'dotted',
       aliases=('microsoft 365 apps for enterprise', 'microsoft 365 apps for business', 'office 365 proplus')),
    _p('Microsoft', 'Microsoft Edge', 'application', 'dotted', ids=(('cpe23', 'cpe:2.3:a:microsoft:edge_chromium'),)),
    _p('Microsoft', 'Microsoft Teams', 'application', 'generic', aliases=('teams machine wide installer',)),
    # Browsers and desktop applications
    _p('Google', 'Google Chrome', 'application', 'dotted', ids=(('cpe23', 'cpe:2.3:a:google:chrome'),)),
    _p('Mozilla', 'Mozilla Firefox', 'application', 'generic', ids=(('cpe23', 'cpe:2.3:a:mozilla:firefox'),)),
    _p('Mozilla', 'Mozilla Firefox ESR', 'application', 'generic', aliases=('firefox esr',),
       ids=(('cpe23', 'cpe:2.3:a:mozilla:firefox_esr'),)),
    _p('Mozilla', 'Mozilla Thunderbird', 'application', 'generic', ids=(('cpe23', 'cpe:2.3:a:mozilla:thunderbird'),)),
    _p('Adobe', 'Adobe Acrobat Reader', 'application', 'dotted',
       aliases=('adobe acrobat reader dc', 'acrobat reader dc', 'adobe reader', 'adobe acrobat reader mui'),
       ids=(('cpe23', 'cpe:2.3:a:adobe:acrobat_reader_dc'),)),
    _p('Igor Pavlov', '7-Zip', 'application', 'dotted', ids=(('cpe23', 'cpe:2.3:a:7-zip:7-zip'),)),
    _p('Notepad++ Team', 'Notepad++', 'application', 'dotted', aliases=('notepad plus plus',)),
    _p('Oracle', 'Java SE Runtime Environment', 'application', 'generic',
       aliases=('java runtime environment', 'jre', 'java 8 update', 'java se development kit'),
       ids=(('cpe23', 'cpe:2.3:a:oracle:jre'),)),
    _p('win.rar', 'WinRAR', 'application', 'dotted', ids=(('cpe23', 'cpe:2.3:a:rarlab:winrar'),)),
    _p('Simon Tatham', 'PuTTY', 'application', 'dotted', aliases=('putty release',),
       ids=(('cpe23', 'cpe:2.3:a:putty:putty'),)),
    _p('Zoom', 'Zoom Workplace', 'application', 'generic', aliases=('zoom', 'zoom client', 'zoom meetings')),
    # Remote access
    _p('ConnectWise', 'ConnectWise ScreenConnect', 'application', 'dotted',
       aliases=('screenconnect', 'screenconnect client', 'connectwise control'),
       ids=(('cpe23', 'cpe:2.3:a:connectwise:screenconnect'),)),
    _p('TeamViewer', 'TeamViewer', 'application', 'dotted', aliases=('teamviewer host',),
       ids=(('cpe23', 'cpe:2.3:a:teamviewer:teamviewer'),)),
    _p('AnyDesk Software', 'AnyDesk', 'application', 'dotted', ids=(('cpe23', 'cpe:2.3:a:anydesk:anydesk'),)),
    # Servers, libraries and packages
    _p('Apache Software Foundation', 'Apache HTTP Server', 'service', 'dotted', aliases=('apache httpd',
       'httpd', 'apache2'),
       ids=(('cpe23', 'cpe:2.3:a:apache:http_server'),)),
    _p('Apache Software Foundation', 'Apache Tomcat', 'service', 'dotted', aliases=('tomcat',),
       ids=(('cpe23', 'cpe:2.3:a:apache:tomcat'),)),
    _p('Apache Software Foundation', 'Apache Log4j', 'package', 'generic', aliases=('log4j', 'log4j core', 'log4j2'),
       ids=(('cpe23', 'cpe:2.3:a:apache:log4j'), ('purl', 'pkg:maven/org.apache.logging.log4j/log4j-core'))),
    _p('OpenSSL Project', 'OpenSSL', 'package', 'rpm', ids=(('cpe23', 'cpe:2.3:a:openssl:openssl'),),
       note='Letter releases (1.1.1w) sort after their base release, so the rpm-like scheme is used.'),
    _p('OpenBSD', 'OpenSSH', 'package', 'rpm', aliases=('openssh server', 'openssh client'),
       ids=(('cpe23', 'cpe:2.3:a:openbsd:openssh'),),
       note='Portable releases (9.6p1) sort after their base release, so the rpm-like scheme is used.'),
    _p('F5', 'nginx', 'service', 'dotted', aliases=('nginx web server',), ids=(('cpe23', 'cpe:2.3:a:f5:nginx'),)),
    _p('Python Software Foundation', 'Python', 'application', 'pep440', aliases=('python 3', 'cpython'),
       ids=(('cpe23', 'cpe:2.3:a:python:python'),)),
    _p('OpenJS Foundation', 'Node.js', 'application', 'semver', aliases=('nodejs', 'node js'),
       ids=(('cpe23', 'cpe:2.3:a:nodejs:node.js'),)),
    # Virtualization and backup
    _p('VMware', 'VMware ESXi', 'os', 'dotted', aliases=('esxi', 'vmware vsphere hypervisor'),
       ids=(('cpe23', 'cpe:2.3:o:vmware:esxi'),)),
    _p('VMware', 'VMware vCenter Server', 'application', 'dotted', aliases=('vcenter server', 'vcenter', 'vcsa'),
       ids=(('cpe23', 'cpe:2.3:a:vmware:vcenter_server'),)),
    _p('Veeam', 'Veeam Backup & Replication', 'application', 'dotted',
       aliases=('veeam backup and replication', 'veeam backup replication', 'veeam b r')),
    # Network operating systems and appliances (firmware)
    _p('Fortinet', 'FortiOS', 'firmware', 'vendor', vendor_scheme='fortios', aliases=('fortigate',
       'fortigate firmware'),
       ids=(('cpe23', 'cpe:2.3:o:fortinet:fortios'),)),
    _p('Cisco', 'Cisco IOS', 'firmware', 'vendor', vendor_scheme='cisco_ios', aliases=('ios', 'ios software'),
       ids=(('cpe23', 'cpe:2.3:o:cisco:ios'),)),
    _p('Cisco', 'Cisco IOS XE', 'firmware', 'vendor', vendor_scheme='cisco_ios', aliases=('ios xe', 'ios xe software'),
       ids=(('cpe23', 'cpe:2.3:o:cisco:ios_xe'),)),
    _p('Juniper Networks', 'Junos OS', 'firmware', 'vendor', vendor_scheme='junos', aliases=('junos',),
       ids=(('cpe23', 'cpe:2.3:o:juniper:junos'),)),
    _p('Palo Alto Networks', 'PAN-OS', 'firmware', 'vendor', vendor_scheme='panos', aliases=('panos', 'pan os'),
       ids=(('cpe23', 'cpe:2.3:o:paloaltonetworks:pan-os'),)),
    _p('SonicWall', 'SonicOS', 'firmware', 'generic', aliases=('sonicwall firmware',),
       ids=(('cpe23', 'cpe:2.3:o:sonicwall:sonicos'),)),
    _p('Ubiquiti', 'UniFi Network Application', 'application', 'dotted',
       aliases=('unifi network', 'unifi controller', 'unifi network server')),
    _p('Citrix', 'NetScaler ADC', 'firmware', 'generic', aliases=('citrix adc', 'netscaler', 'citrix netscaler adc'),
       ids=(('cpe23', 'cpe:2.3:a:citrix:netscaler_application_delivery_controller'),)),
    _p('Ivanti', 'Ivanti Connect Secure', 'firmware', 'generic', aliases=('pulse connect secure', 'connect secure'),
       ids=(('cpe23', 'cpe:2.3:a:ivanti:connect_secure'),)),
    # Linux distributions (vendors backport fixes into older package versions)
    _p('Red Hat', 'Red Hat Enterprise Linux', 'os', 'rpm', aliases=('rhel',), backports=True,
       ids=(('cpe23', 'cpe:2.3:o:redhat:enterprise_linux'),)),
    _p('Canonical', 'Ubuntu', 'os', 'debian', aliases=('ubuntu linux', 'ubuntu server'), backports=True,
       ids=(('cpe23', 'cpe:2.3:o:canonical:ubuntu_linux'),), editions=('LTS',)),
    _p('Debian', 'Debian GNU/Linux', 'os', 'debian', aliases=('debian', 'debian linux'), backports=True,
       ids=(('cpe23', 'cpe:2.3:o:debian:debian_linux'),)),
)


def _auto_aliases(product_name, mfr_keys):
    """The product name without its manufacturer prefix ("Google Chrome" ->
    "chrome"); (pattern, limited to the manufacturer?)."""
    toks = norm(product_name).split()
    for key in sorted(mfr_keys, key=lambda k: -len(k.split())):
        kt = key.split()
        if len(toks) > len(kt) and toks[:len(kt)] == kt:
            rest = toks[len(kt):]
            return [(' '.join(rest), len(rest) == 1)]
    return []


def apply(apps=None):
    """Create the missing seed rows (idempotent). `apps` is the migration
    registry (historical models) or None for the live models."""
    if apps is None:
        from django.apps import apps as live
        apps = live
    get = apps.get_model
    Manufacturer = get('threat_exposure', 'Manufacturer')
    ManufacturerAlias = get('threat_exposure', 'ManufacturerAlias')
    Product = get('threat_exposure', 'Product')
    ProductAlias = get('threat_exposure', 'ProductAlias')
    ProductIdentifier = get('threat_exposure', 'ProductIdentifier')
    ProductEdition = get('threat_exposure', 'ProductEdition')
    mfrs, mfr_keys = {}, {}
    for name, site, aliases in MANUFACTURERS:
        key = manufacturer_key(name)
        m, _ = Manufacturer.objects.get_or_create(normalized_name=key,
                                                  defaults={'name': name, 'website': site, 'origin': 'builtin'})
        mfrs[name] = m
        keys = {key, norm(name)}
        for a in aliases:
            akey = manufacturer_key(a)
            keys.add(akey)
            if akey and akey != key and not Manufacturer.objects.filter(normalized_name=akey).exists():
                ManufacturerAlias.objects.get_or_create(normalized_alias=akey,
                                                        defaults={'manufacturer': m, 'alias': a, 'origin': 'builtin'})
        mfr_keys[name] = keys
    products = {}
    for spec in PRODUCTS:
        m = mfrs[spec['mfr']]
        p, created = Product.objects.get_or_create(
            manufacturer=m, normalized_name=norm(spec['name']),
            defaults={'name': spec['name'], 'kind': spec['kind'], 'version_scheme': spec['scheme'],
                      'vendor_scheme': spec['vendor_scheme'], 'family': spec['family'],
                      'end_of_mainstream_support': spec['eom'], 'end_of_security_support': spec['eos'],
                      'end_of_life': spec['eol'], 'lifecycle_source': spec['source'],
                      'backports_fixes': spec['backports'], 'origin': 'builtin', 'note': spec['note']})
        products[spec['name']] = p
        if spec['family'] and p.parent_id is None and spec['family'] in products:
            p.parent = products[spec['family']]
            p.save(update_fields=['parent'])
        patterns = [(norm(a), False) for a in spec['aliases']] + _auto_aliases(spec['name'], mfr_keys[spec['mfr']])
        for pattern, limited in patterns:
            if not pattern or pattern == p.normalized_name:
                continue
            # A one-word alias ("ios", "zoom") applies only when the reported vendor is this manufacturer.
            limited = limited or len(pattern.split()) == 1
            ProductAlias.objects.get_or_create(
                pattern_kind='normalized', normalized_pattern=pattern, product=p,
                defaults={'pattern': pattern, 'origin': 'builtin', 'manufacturer_hint': m if limited else None})
        for kind, value in spec['ids']:
            if not ProductIdentifier.objects.filter(kind=kind, value=value).exists():
                ProductIdentifier.objects.create(product=p, kind=kind, value=value, origin='builtin')
        for ed in spec['editions']:
            ProductEdition.objects.get_or_create(product=p, normalized_name=norm(ed), defaults={'name': ed})
    return len(products)

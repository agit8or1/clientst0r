"""A synthetic ITFlow export bundle for tests and demos.

Every table uses ITFlow's own column names (from the ITFlow database schema,
db.sql) and the bundle layout the importer documents (tables/*.json|csv|tsv,
uploads/...). All names, addresses and secrets are invented. Two clients are
included so tests can prove one client's records never reach another
customer. This is a structured stand-in for a real export, not a substitute
for a run against a real ITFlow instance.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import zipfile

PDF = b'%PDF-1.4\n% synthetic ITFlow attachment\n'
PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4'
       b'\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82')
CRED_SECRET = 'Itfl0w-Vault-S3cret!'
OTP_SECRET = 'JBSWY3DPEHPK3PXP'

ROWS = {
    'clients': [
        {'client_id': 1, 'client_name': 'Bluebird Dental', 'client_type': 'Medical', 'client_website':
         'bluebird.example', 'client_currency_code': 'USD', 'client_created_at': '2023-01-05 09:00:00',
         'client_archived_at': None},
        {'client_id': 2, 'client_name': 'Harbor Freight Lines', 'client_currency_code': 'USD',
         'client_created_at': '2023-02-01 09:00:00', 'client_archived_at': None},
    ],
    'locations': [
        {'location_id': 11, 'location_name': 'Main office', 'location_address': '12 Elm St',
         'location_city': 'Springfield', 'location_state': 'IL', 'location_zip': '62701',
         'location_country': 'United States', 'location_phone': '5550100', 'location_primary': 1,
         'location_notes': 'Alarm code is with the office manager', 'location_archived_at': None,
         'location_client_id': 1},
        {'location_id': 21, 'location_name': 'Dock 4', 'location_address': '1 Pier Rd', 'location_city': 'Duluth',
         'location_primary': 1, 'location_archived_at': None, 'location_client_id': 2},
    ],
    'contacts': [
        {'contact_id': 101, 'contact_name': 'Maria Lopez', 'contact_title': 'Office Manager',
         'contact_email': 'maria@bluebird.example', 'contact_phone': '5550101', 'contact_mobile': '',
         'contact_notes': 'Prefers email', 'contact_primary': 1, 'contact_pin': '4411',
         'contact_location_id': 11, 'contact_archived_at': None, 'contact_client_id': 1},
        {'contact_id': 102, 'contact_name': 'Tom Reed', 'contact_email': 'tom@bluebird.example',
         'contact_location_id': 0, 'contact_archived_at': None, 'contact_client_id': 1},
        {'contact_id': 103, 'contact_name': 'Old Contractor', 'contact_email': 'old@bluebird.example',
         'contact_location_id': 0, 'contact_archived_at': '2024-06-01 10:00:00', 'contact_client_id': 1},
        {'contact_id': 201, 'contact_name': 'Maria Lopez', 'contact_email': 'maria@harbor.example',
         'contact_archived_at': None, 'contact_client_id': 2},
    ],
    'assets': [
        {'asset_id': 301, 'asset_type': 'Server', 'asset_name': 'BB-DC01', 'asset_make': 'Dell',
         'asset_model': 'PowerEdge R250', 'asset_serial': 'SVC-1001', 'asset_os': 'Windows Server 2022',
         'asset_status': 'Deployed', 'asset_purchase_date': '2023-03-01', 'asset_warranty_expire': '2026-03-01',
         'asset_notes': 'Primary domain controller', 'asset_contact_id': 101, 'asset_location_id': 11,
         'asset_archived_at': None, 'asset_client_id': 1},
        {'asset_id': 302, 'asset_type': 'Laptop', 'asset_name': 'BB-LT-07', 'asset_make': 'Lenovo',
         'asset_model': 'T14', 'asset_serial': 'PF-77', 'asset_contact_id': 102, 'asset_location_id': 0,
         'asset_archived_at': None, 'asset_client_id': 1},
        {'asset_id': 401, 'asset_type': 'Firewall', 'asset_name': 'HF-FW', 'asset_make': 'Fortinet',
         'asset_serial': 'SVC-1001', 'asset_archived_at': None, 'asset_client_id': 2},
    ],
    'credentials': [
        {'credential_id': 501, 'credential_name': 'Domain admin', 'credential_username': 'BB\\admin',
         'credential_password': CRED_SECRET, 'credential_otp_secret': OTP_SECRET,
         'credential_uri': 'https://bb-dc01.bluebird.example', 'credential_note': 'Rotate quarterly',
         'credential_asset_id': 301, 'credential_contact_id': 0, 'credential_archived_at': None,
         'credential_client_id': 1},
        {'credential_id': 601, 'credential_name': 'Harbor firewall', 'credential_username': 'admin',
         'credential_password': 'Harbor-Only-Secret', 'credential_archived_at': None, 'credential_client_id': 2},
    ],
    'documents': [
        {'document_id': 701, 'document_name': 'Backup procedure', 'document_content':
         '<h2>Nightly backup</h2><p>Check the job at 07:00.</p>', 'document_archived_at': None,
         'document_client_id': 1},
    ],
    'contracts': [
        {'contract_id': 801, 'contract_name': 'Managed services 2025', 'contract_status': 'Active',
         'contract_type': 'Managed', 'contract_details': '<p>All workstations and servers</p>',
         'contract_client_id': 1, 'contract_rate_standard': '125.00', 'contract_rate_after_hours': '187.50',
         'contract_net_terms': 30, 'contract_support_hours': '8x5', 'contract_start_date': '2025-01-01',
         'contract_end_date': '2099-12-31', 'contract_term_months': 12, 'contract_auto_renew': 1,
         'contract_notice_days': 60, 'contract_monthly_hours': '10.00', 'contract_archived_at': None},
    ],
    'ticket_statuses': [
        {'ticket_status_id': 1, 'ticket_status_name': 'New', 'ticket_status_active': 1},
        {'ticket_status_id': 2, 'ticket_status_name': 'Open', 'ticket_status_active': 1},
        {'ticket_status_id': 3, 'ticket_status_name': 'On Hold', 'ticket_status_active': 1},
        {'ticket_status_id': 4, 'ticket_status_name': 'Resolved', 'ticket_status_active': 1},
        {'ticket_status_id': 5, 'ticket_status_name': 'Closed', 'ticket_status_active': 1},
        {'ticket_status_id': 6, 'ticket_status_name': 'Waiting for parts', 'ticket_status_active': 1},
    ],
    'users': [
        {'user_id': 1, 'user_name': 'Alex Tech', 'user_email': 'alex@msp.example'},
    ],
    'tickets': [
        {'ticket_id': 901, 'ticket_prefix': 'TCK-', 'ticket_number': 1042, 'ticket_source': 'Email',
         'ticket_category': 'Hardware', 'ticket_subject': 'Server fan alarm',
         'ticket_details': '<p>The <b>DC01</b> fan is loud.</p><p>Please check.</p>', 'ticket_priority': 'High',
         'ticket_status': 5, 'ticket_billable': 1, 'ticket_created_at': '2025-02-03 08:15:00',
         'ticket_resolved_at': '2025-02-04 16:00:00', 'ticket_closed_at': '2025-02-05 09:00:00',
         'ticket_created_by': 1, 'ticket_assigned_to': 1, 'ticket_contact_id': 101, 'ticket_location_id': 11,
         'ticket_asset_id': 301, 'ticket_vendor_ticket_number': 'DELL-555', 'ticket_archived_at': None,
         'ticket_client_id': 1},
        {'ticket_id': 902, 'ticket_prefix': 'TCK-', 'ticket_number': 1043, 'ticket_category': '',
         'ticket_subject': 'New hire laptop', 'ticket_details': 'Set up a laptop for Tom', 'ticket_priority':
         'Low', 'ticket_status': 6, 'ticket_billable': 0, 'ticket_created_at': '2025-03-10 11:00:00',
         'ticket_closed_at': None, 'ticket_created_by': 1, 'ticket_contact_id': 102, 'ticket_asset_id': 0,
         'ticket_location_id': 0, 'ticket_archived_at': None, 'ticket_client_id': 1},
        {'ticket_id': 999, 'ticket_prefix': 'TCK-', 'ticket_number': 2001, 'ticket_subject': 'Harbor printer',
         'ticket_details': 'x', 'ticket_priority': 'Medium', 'ticket_status': 2, 'ticket_billable': 1,
         'ticket_created_at': '2025-02-03 08:15:00', 'ticket_archived_at': None, 'ticket_client_id': 2},
    ],
    'ticket_replies': [
        {'ticket_reply_id': 1001, 'ticket_reply': '<p>Replaced the fan.</p>', 'ticket_reply_type': 'Public',
         'ticket_reply_time_worked': '01:30:00', 'ticket_reply_work_start': '2025-02-04 14:00:00',
         'ticket_reply_work_end': '2025-02-04 15:30:00', 'ticket_reply_created_at': '2025-02-04 15:31:00',
         'ticket_reply_by': 1, 'ticket_reply_ticket_id': 901, 'ticket_reply_archived_at': None},
        {'ticket_reply_id': 1002, 'ticket_reply': 'Parts ordered from Dell, case DELL-555',
         'ticket_reply_type': 'Internal', 'ticket_reply_time_worked': '00:10:20',
         'ticket_reply_created_at': '2025-02-03 09:00:00', 'ticket_reply_by': 1, 'ticket_reply_ticket_id': 901,
         'ticket_reply_archived_at': None},
        {'ticket_reply_id': 1003, 'ticket_reply': 'Thanks, all quiet now!', 'ticket_reply_type': 'Client',
         'ticket_reply_time_worked': None, 'ticket_reply_from_name': 'Maria Lopez',
         'ticket_reply_from_email': 'maria@bluebird.example', 'ticket_reply_created_at': '2025-02-05 08:00:00',
         'ticket_reply_by': 101, 'ticket_reply_ticket_id': 901, 'ticket_reply_archived_at': None},
        {'ticket_reply_id': 1004, 'ticket_reply': 'Imaging the laptop', 'ticket_reply_type': 'Internal',
         'ticket_reply_time_worked': '00:45:00', 'ticket_reply_created_at': '2025-03-11 10:00:00',
         'ticket_reply_by': 1, 'ticket_reply_ticket_id': 902, 'ticket_reply_archived_at': None},
        {'ticket_reply_id': 1999, 'ticket_reply': 'Harbor only', 'ticket_reply_type': 'Public',
         'ticket_reply_time_worked': '02:00:00', 'ticket_reply_created_at': '2025-02-04 15:31:00',
         'ticket_reply_by': 1, 'ticket_reply_ticket_id': 999, 'ticket_reply_archived_at': None},
    ],
    'ticket_attachments': [
        {'ticket_attachment_id': 1101, 'ticket_attachment_name': 'fan-photo.png',
         'ticket_attachment_reference_name': 'a1b2c3d4.png', 'ticket_attachment_ticket_id': 901,
         'ticket_attachment_reply_id': 1001},
        {'ticket_attachment_id': 1102, 'ticket_attachment_name': 'dell-quote.pdf',
         'ticket_attachment_reference_name': 'e5f6a7b8.pdf', 'ticket_attachment_ticket_id': 901,
         'ticket_attachment_reply_id': 1002},
        {'ticket_attachment_id': 1103, 'ticket_attachment_name': 'missing.pdf',
         'ticket_attachment_reference_name': 'notinbundle.pdf', 'ticket_attachment_ticket_id': 902,
         'ticket_attachment_reply_id': None},
        {'ticket_attachment_id': 1199, 'ticket_attachment_name': 'harbor.pdf',
         'ticket_attachment_reference_name': 'harbor0001.pdf', 'ticket_attachment_ticket_id': 999,
         'ticket_attachment_reply_id': None},
    ],
    'files': [
        {'file_id': 1201, 'file_reference_name': 'f00dfeed.pdf', 'file_name': 'network-diagram.pdf',
         'file_ext': 'pdf', 'file_client_id': 1, 'file_ticket_id': 0, 'file_archived_at': None},
    ],
    'invoices': [
        {'invoice_id': 1301, 'invoice_prefix': 'INV-', 'invoice_number': 77, 'invoice_status': 'Paid',
         'invoice_date': '2025-02-28', 'invoice_due': '2025-03-30', 'invoice_amount': '312.50',
         'invoice_currency_code': 'USD', 'invoice_client_id': 1, 'invoice_archived_at': None},
        {'invoice_id': 1302, 'invoice_prefix': 'INV-', 'invoice_number': 78, 'invoice_status': 'Sent',
         'invoice_date': '2025-03-31', 'invoice_amount': '1250.00', 'invoice_currency_code': 'USD',
         'invoice_client_id': 1, 'invoice_archived_at': None},
        {'invoice_id': 1399, 'invoice_prefix': 'INV-', 'invoice_number': 99, 'invoice_amount': '9999.00',
         'invoice_client_id': 2, 'invoice_archived_at': None},
    ],
    'payments': [
        {'payment_id': 1401, 'payment_date': '2025-03-15', 'payment_amount': '312.50',
         'payment_currency_code': 'USD', 'payment_method': 'Check', 'payment_invoice_id': 1301},
    ],
}

UPLOADS = {
    'uploads/tickets/901/a1b2c3d4.png': PNG,
    'uploads/tickets/901/e5f6a7b8.pdf': PDF,
    'uploads/tickets/999/harbor0001.pdf': PDF,
    'uploads/clients/1/f00dfeed.pdf': PDF,
}


def rows(**changes):
    """A deep copy of the fixture tables; ``changes`` replace whole tables."""
    out = copy.deepcopy(ROWS)
    out.update(changes)
    return out


def _tsv(table_rows):
    cols = list(dict.fromkeys(k for r in table_rows for k in r))

    def cell(v):
        if v is None:
            return 'NULL'
        return str(v).replace('\\', '\\\\').replace('\t', '\\t').replace('\n', '\\n')
    lines = ['\t'.join(cols)] + ['\t'.join(cell(r.get(c)) for c in cols) for r in table_rows]
    return ('\n'.join(lines) + '\n').encode()


def _csv(table_rows):
    cols = list(dict.fromkeys(k for r in table_rows for k in r))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for r in table_rows:
        w.writerow({c: '' if r.get(c) is None else r.get(c) for c in cols})
    return buf.getvalue().encode()


def build_bundle(tables=None, uploads=None, manifest=None, formats=None):
    """ZIP bytes. ``formats``: table -> 'json' | 'api' | 'csv' | 'tsv' (default json)."""
    tables = ROWS if tables is None else tables
    uploads = UPLOADS if uploads is None else uploads
    manifest = {'format': 'itflow', 'credentials': 'plaintext'} if manifest is None else manifest
    formats = formats or {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        if manifest:
            zf.writestr('manifest.json', json.dumps(manifest))
        for name, table_rows in tables.items():
            fmt = formats.get(name, 'json')
            if fmt == 'tsv':
                zf.writestr(f'tables/{name}.tsv', _tsv(table_rows))
            elif fmt == 'csv':
                zf.writestr(f'tables/{name}.csv', _csv(table_rows))
            elif fmt == 'api':
                zf.writestr(f'tables/{name}.json', json.dumps(
                    {'success': 'True', 'count': len(table_rows), 'data': table_rows}))
            else:
                zf.writestr(f'tables/{name}.json', json.dumps(table_rows))
        for path, data in uploads.items():
            zf.writestr(path, data)
    return buf.getvalue()

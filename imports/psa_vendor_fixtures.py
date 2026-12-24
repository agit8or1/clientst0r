"""SYNTHETIC vendor payloads for the 95.3 sources (ConnectWise PSA, Autotask,
HaloPSA, Syncro), shaped after each vendor's published API documentation.
Every payload is invented: no real customer, tenant or export was used, and
none of this proves a source against a real or sandbox account.

Each ``*_routes()`` returns {path: payload or callable(params)} for
``imports.tests_rehearsal.FakeTransport``. Company 501 (Bluebird Dental) is
the customer under migration; 502 (Harbor Freight Lines) is another customer
of the same MSP, and 777 a foreign company whose records are mixed into list
answers to prove the client-side ownership check.
"""
from __future__ import annotations

import json


def _sub(**kw):
    return kw


# ---------------------------------------------------------------------------
# ConnectWise PSA (Manage)
# ---------------------------------------------------------------------------

def _cw_by_company(rows_by_company):
    """Answers the ``conditions`` filter of the documented API (company/id=N)."""
    def route(params):
        wanted = (params.get('conditions') or '').split('company/id=')[-1].split(' ')[0]
        page = params.get('page', 1)
        rows = rows_by_company.get(wanted, []) + rows_by_company.get('777', []) if wanted else []
        return rows if page == 1 else []
    return route


def cw_routes(subject='Printer offline'):
    comm = lambda email, phone: [
        {'type': {'name': 'Email'}, 'communicationType': 'Email', 'value': email, 'defaultFlag': True},
        {'type': {'name': 'Direct'}, 'communicationType': 'Phone', 'value': phone, 'defaultFlag': True}]
    foreign = {'company': {'id': 777}}
    return {
        '/company/companies': [
            {'id': 501, 'name': 'Bluebird Dental', 'website': 'https://www.bluebird.test/'},
            {'id': 502, 'name': 'Harbor Freight Lines', 'website': 'harbor.test'}],
        '/company/companies/501': {
            'id': 501, 'name': 'Bluebird Dental', 'addressLine1': '1 Main St', 'city': 'Springfield',
            'state': 'IL', 'zip': '62701', 'country': {'name': 'United States'}, 'phoneNumber': '555-0000'},
        '/company/companies/502': {'id': 502, 'name': 'Harbor Freight Lines', 'addressLine1': '9 Dock Rd',
                                   'city': 'Portland', 'state': 'OR', 'zip': '97201'},
        '/company/companies/501/sites': [
            {'id': 1, 'name': 'Bluebird HQ', 'addressLine1': '1 Main St', 'city': 'Springfield',
             'stateReference': {'name': 'Illinois'}, 'zip': '62701', 'company': {'id': 501}}],
        '/company/companies/502/sites': [],
        '/company/contacts': _cw_by_company({
            '501': [{'id': 11, 'firstName': 'Jane', 'lastName': 'Doe', 'company': {'id': 501}, 'site': {'id': 1},
                     'title': 'Office Manager', 'communicationItems': comm('jane@bluebird.test', '555-0100')}],
            '502': [{'id': 21, 'firstName': 'Ana', 'lastName': 'Reyes', 'company': {'id': 502},
                     'communicationItems': comm('ana@harbor.test', '555-0200')}],
            '777': [dict({'id': 99, 'firstName': 'Not', 'lastName': 'Ours'}, **foreign)]}),
        '/company/configurations': _cw_by_company({
            '501': [{'id': 301, 'name': 'BB-FRONTDESK', 'type': {'name': 'Workstation'}, 'company': {'id': 501},
                     'site': {'id': 1}, 'contact': {'id': 11}, 'serialNumber': 'SN-301',
                     'manufacturer': {'name': 'Dell'}, 'modelNumber': 'OptiPlex 7010', 'ipAddress': '10.1.0.21',
                     'macAddress': '00:11:22:33:44:55', 'osType': 'Windows 11'}],
            '777': [dict({'id': 302, 'name': 'OTHER-PC'}, **foreign)]}),
        '/finance/agreements': _cw_by_company({
            '501': [{'id': 41, 'name': 'Managed Services 2026', 'type': {'name': 'Managed Services'},
                     'company': {'id': 501}, 'startDate': '2026-01-01T00:00:00Z',
                     'endDate': '2026-12-31T00:00:00Z', 'agreementStatus': 'Active'},
                    {'id': 42, 'name': 'Old block of hours', 'type': {'name': 'Block Hours'},
                     'company': {'id': 501}, 'startDate': '2024-01-01T00:00:00Z', 'agreementStatus': 'Cancelled'}],
            '777': [dict({'id': 49, 'name': 'Other agreement', 'startDate': '2026-01-01T00:00:00Z'}, **foreign)]}),
        '/service/tickets': _cw_by_company({
            '501': [{'id': 9001, 'summary': subject, 'status': {'name': 'In Progress'},
                     'priority': {'name': 'High'}, 'type': {'name': 'Incident'}, 'company': {'id': 501},
                     'contact': {'id': 11}, 'site': {'id': 1}, 'closedFlag': False,
                     '_info': {'dateEntered': '2026-11-02T09:15:00Z'}},
                    {'id': 9002, 'summary': 'Old request', 'status': {'name': 'Closed'},
                     'priority': {'name': 'Low'}, 'company': {'id': 501}, 'closedFlag': True,
                     'closedDate': '2026-10-02T08:00:00Z', '_info': {'dateEntered': '2026-10-01T08:00:00Z'}}],
            '777': [dict({'id': 9100, 'summary': 'Other customer ticket'}, **foreign)]}),
        '/service/tickets/9001/notes': [
            {'id': 1, 'ticketId': 9001, 'text': 'The front desk printer is offline.', 'detailDescriptionFlag': True,
             'contact': {'name': 'Jane Doe'}, 'dateCreated': '2026-11-02T09:15:00Z'},
            {'id': 2, 'ticketId': 9001, 'text': 'Spooler restarted.', 'internalAnalysisFlag': True,
             'member': {'name': 'Tess Tech'}, 'dateCreated': '2026-11-02T09:40:00Z'}],
        '/service/tickets/9002/notes': [],
        '/time/entries': _cw_by_company({
            '501': [{'id': 71, 'chargeToId': 9001, 'chargeToType': 'ServiceTicket', 'company': {'id': 501},
                     'timeStart': '2026-11-02T09:30:00Z', 'timeEnd': '2026-11-02T10:15:00Z',
                     'actualHours': 0.75, 'billableOption': 'Billable',
                     'member': {'identifier': 'tess', 'name': 'Tess Tech'}}],
            '777': [dict({'id': 72, 'chargeToId': 9100, 'actualHours': 1}, **foreign)]}),
        # 95.8: invoice history (one paid with a payment, one open by balance).
        '/finance/invoices': _cw_by_company({
            '501': [{'id': 1301, 'invoiceNumber': 'CW-1001', 'status': {'name': 'Paid'}, 'company': {'id': 501},
                     'date': '2026-09-30T00:00:00Z', 'dueDate': '2026-10-30T00:00:00Z', 'subtotal': 300.00,
                     'salesTax': 12.50, 'total': 312.50, 'balance': 0, 'currency': {'isoCode': 'USD'}},
                    {'id': 1302, 'invoiceNumber': 'CW-1002', 'status': {'name': 'Sent'}, 'company': {'id': 501},
                     'date': '2026-10-31T00:00:00Z', 'dueDate': '2026-11-30T00:00:00Z', 'subtotal': 1250.00,
                     'total': 1250.00, 'balance': 1250.00, 'currency': {'isoCode': 'USD'}}],
            '777': [dict({'id': 1399, 'invoiceNumber': 'OTHER-1', 'date': '2026-10-01', 'total': 9999}, **foreign)]}),
        '/finance/invoices/1301/payments': [{'id': 81, 'invoice': {'id': 1301}, 'amount': 312.50,
                                             'paymentDate': '2026-10-15T00:00:00Z', 'type': {'name': 'Check'}}],
        '/finance/invoices/1302/payments': [],
    }


# ---------------------------------------------------------------------------
# Autotask PSA
# ---------------------------------------------------------------------------

AT_BASE = 'https://webservices1.autotask.net/ATServicesRest/V1.0'


def _at_query(rows, next_pages=None, entity='X'):
    """The documented ``/<Entity>/query?search=<json>`` answer: items filtered like the API would,
    plus foreign rows when the filter is on companyID (to prove the client-side check)."""
    def route(params):
        flt = json.loads(params['search'])['filter'][0]
        field, op, value = flt['field'], flt['op'], flt['value']
        keep = []
        for r in rows:
            got = r.get(field)
            if (op == 'eq' and got == value) or (op == 'in' and got in value) or (op == 'gte' and got >= value):
                keep.append(r)
            elif field == 'companyID' and r.get('companyID') == 777:
                keep.append(r)  # an API that ignored the filter
        if next_pages and 'page' not in params and len(keep) > 1:
            return {'items': keep[:1], 'pageDetails': {'count': 1, 'nextPageUrl':
                    f"{AT_BASE}/{entity}/query?search={params['search']}&page=2"}}
        if next_pages and params.get('page') == '2':
            return {'items': keep[1:], 'pageDetails': {'nextPageUrl': None}}
        return {'items': keep, 'pageDetails': {'count': len(keep), 'nextPageUrl': None}}
    return route


def at_routes(subject='Printer offline'):
    pick = lambda name, vals: {'fields': [{'name': name, 'isPickList': True, 'picklistValues': [
        {'value': str(k), 'label': v} for k, v in vals.items()]}]}
    fields = {'name': 'x', 'picklistValues': []}
    return {
        '/Companies/501': {'item': {'id': 501, 'companyName': 'Bluebird Dental', 'address1': '1 Main St',
                                    'city': 'Springfield', 'state': 'IL', 'postalCode': '62701',
                                    'phone': '555-0000', 'webAddress': 'bluebird.test', 'taxID': '12-3456789'}},
        '/Tickets/entityInformation/fields': {'fields': [
            {'name': 'status', 'picklistValues': [{'value': '1', 'label': 'New'},
                                                  {'value': '8', 'label': 'In Progress'},
                                                  {'value': '5', 'label': 'Complete'}]},
            {'name': 'priority', 'picklistValues': [{'value': '1', 'label': 'High'}, {'value': '3', 'label': 'Low'}]},
            {'name': 'ticketType', 'picklistValues': [{'value': '2', 'label': 'Incident'},
                                                      {'value': '1', 'label': 'Service Request'}]}, fields]},
        '/ConfigurationItems/entityInformation/fields': pick('configurationItemType', {4: 'Workstation'}),
        '/Contracts/entityInformation/fields': {'fields': [
            {'name': 'contractType', 'picklistValues': [{'value': '7', 'label': 'Recurring Service'},
                                                        {'value': '6', 'label': 'Block Hours'}]},
            {'name': 'status', 'picklistValues': [{'value': '1', 'label': 'Active'},
                                                  {'value': '0', 'label': 'Inactive'}]}]},
        '/Resources/query': _at_query([{'id': 5, 'email': 'tech@msp.test', 'firstName': 'Tess',
                                        'lastName': 'Tech'}]),
        '/CompanyLocations/query': _at_query([
            {'id': 1, 'companyID': 501, 'name': 'Bluebird HQ', 'address1': '1 Main St', 'city': 'Springfield',
             'state': 'IL', 'postalCode': '62701'},
            {'id': 8, 'companyID': 777, 'name': 'Foreign site'}]),
        '/Contacts/query': _at_query([
            {'id': 11, 'companyID': 501, 'firstName': 'Jane', 'lastName': 'Doe', 'emailAddress': 'jane@bluebird.test',
             'phone': '555-0100', 'title': 'Office Manager', 'companyLocationID': 1},
            {'id': 12, 'companyID': 501, 'firstName': 'Bob', 'lastName': 'Stone', 'emailAddress': 'bob@bluebird.test'},
            {'id': 99, 'companyID': 777, 'firstName': 'Not', 'lastName': 'Ours'}], next_pages=True, entity='Contacts'),
        '/ConfigurationItems/query': _at_query([
            {'id': 301, 'companyID': 501, 'referenceTitle': 'BB-FRONTDESK', 'configurationItemType': 4,
             'serialNumber': 'SN-301', 'referenceNumber': 'TAG-1', 'contactID': 11, 'companyLocationID': 1,
             'rmmDeviceAuditHostname': 'bb-frontdesk', 'rmmDeviceAuditIPAddress': '10.1.0.21'},
            {'id': 302, 'companyID': 777, 'referenceTitle': 'OTHER-PC'}]),
        '/Contracts/query': _at_query([
            {'id': 41, 'companyID': 501, 'contractName': 'Managed Services 2026', 'contractType': 7, 'status': 1,
             'startDate': '2026-01-01T00:00:00Z', 'endDate': '2026-12-31T00:00:00Z'},
            {'id': 42, 'companyID': 501, 'contractName': 'Old block of hours', 'contractType': 6, 'status': 0,
             'startDate': '2024-01-01T00:00:00Z', 'endDate': '2025-01-01T00:00:00Z'},
            {'id': 49, 'companyID': 777, 'contractName': 'Other agreement', 'startDate': '2026-01-01T00:00:00Z'}]),
        '/Tickets/query': _at_query([
            {'id': 9001, 'companyID': 501, 'ticketNumber': 'T20261102.0001', 'title': subject,
             'description': 'The front desk printer is offline.', 'status': 8, 'priority': 1, 'ticketType': 2,
             'contactID': 11, 'configurationItemID': 301, 'companyLocationID': 1,
             'createDate': '2026-11-02T09:15:00Z'},
            {'id': 9002, 'companyID': 501, 'ticketNumber': 'T20261001.0002', 'title': 'Old request', 'status': 5,
             'priority': 3, 'ticketType': 1, 'createDate': '2026-10-01T08:00:00Z',
             'completedDate': '2026-10-02T08:00:00Z'},
            {'id': 9100, 'companyID': 777, 'title': 'Other customer ticket'}]),
        '/Tickets/9001/Notes': {'items': [
            {'id': 1, 'ticketID': 9001, 'title': 'Initial', 'description': 'Printer offline', 'publish': 1,
             'createDateTime': '2026-11-02T09:15:00Z'},
            {'id': 2, 'ticketID': 9001, 'description': 'Restarted the spooler', 'publish': 3,
             'createDateTime': '2026-11-02T09:40:00Z'}]},
        '/Tickets/9002/Notes': {'items': []},
        '/TimeEntries/query': _at_query([
            {'id': 71, 'ticketID': 9001, 'resourceID': 5, 'startDateTime': '2026-11-02T09:30:00Z',
             'endDateTime': '2026-11-02T10:15:00Z', 'hoursWorked': 0.75, 'isNonBillable': False},
            {'id': 72, 'ticketID': 9100, 'resourceID': 5, 'hoursWorked': 1}]),
        '/Invoices/query': _at_query([
            {'id': 1301, 'companyID': 501, 'invoiceNumber': 'AT-1001', 'invoiceDateTime': '2026-09-30T00:00:00Z',
             'dueDate': '2026-10-30T00:00:00Z', 'invoiceTotal': 312.50, 'totalTaxValue': 12.50,
             'paidDate': '2026-10-15T00:00:00Z', 'isVoided': False},
            {'id': 1302, 'companyID': 501, 'invoiceNumber': 'AT-1002', 'invoiceDateTime': '2026-10-31T00:00:00Z',
             'dueDate': '2026-11-30T00:00:00Z', 'invoiceTotal': 1250.00, 'isVoided': False},
            {'id': 1399, 'companyID': 777, 'invoiceNumber': 'OTHER-1', 'invoiceDateTime': '2026-10-01T00:00:00Z',
             'invoiceTotal': 9999}]),
        '/Companies/query': _at_query([{'id': 501, 'isActive': True, 'companyName': 'Bluebird Dental',
                                        'webAddress': 'https://bluebird.test', 'taxID': '12-3456789'}]),
    }


# ---------------------------------------------------------------------------
# HaloPSA
# ---------------------------------------------------------------------------

def halo_routes(subject='Printer offline'):
    def rows(key, items):
        return lambda p: {'record_count': len(items), key: items} if p.get('page_no', 1) == 1 else {key: []}
    return {
        '/api/Client': rows('clients', [{'id': 501, 'name': 'Bluebird Dental', 'website': 'www.bluebird.test',
                                         'tax_number': '12-3456789'}]),
        '/api/Client/501': {'id': 501, 'name': 'Bluebird Dental', 'address': '1 Main St', 'city': 'Springfield',
                            'postcode': '62701'},
        '/api/Status': [{'id': 1, 'name': 'New'}, {'id': 2, 'name': 'In Progress'}, {'id': 9, 'name': 'Closed'}],
        '/api/Priority': [{'id': 1, 'name': 'Critical'}, {'id': 2, 'name': 'High'}, {'id': 4, 'name': 'Low'}],
        '/api/TicketType': [{'id': 1, 'name': 'Incident'}, {'id': 2, 'name': 'Request'}],
        '/api/Agent': {'agents': [{'id': 7, 'name': 'Tess Tech', 'email': 'tech@msp.test'}]},
        '/api/Site': rows('sites', [{'id': 1, 'client_id': 501, 'name': 'Bluebird HQ', 'line1': '1 Main St',
                                     'line3': 'Springfield', 'postcode': '62701'},
                                    {'id': 8, 'client_id': 777, 'name': 'Foreign site'}]),
        '/api/Users': rows('users', [{'id': 11, 'client_id': 501, 'name': 'Jane', 'surname': 'Doe',
                                      'emailaddress': 'jane@bluebird.test', 'site_id': 1},
                                     {'id': 99, 'client_id': 777, 'name': 'Not', 'surname': 'Ours'}]),
        '/api/Asset': rows('assets', [{'id': 301, 'client_id': 501, 'inventory_number': 'TAG-301',
                                       'key_field': 'BB-FRONTDESK', 'assettype_name': 'Workstation',
                                       'serialnumber': 'SN-301', 'site_id': 1, 'user_id': 11},
                                      {'id': 302, 'client_id': 777, 'key_field': 'OTHER-PC'}]),
        '/api/ClientContract': rows('contracts', [
            {'id': 41, 'client_id': 501, 'ref': 'Managed Services 2026', 'start_date': '2026-01-01T00:00:00',
             'end_date': '2026-12-31T00:00:00', 'active': True, 'contract_type_name': 'Managed Services'},
            {'id': 42, 'client_id': 501, 'ref': 'Old block', 'start_date': '2024-01-01T00:00:00',
             'end_date': '2025-01-01T00:00:00', 'active': False, 'contract_type_name': 'Block hours'},
            {'id': 49, 'client_id': 777, 'ref': 'Other agreement', 'start_date': '2026-01-01'}]),
        '/api/Tickets': rows('tickets', [
            {'id': 9001, 'client_id': 501, 'summary': subject, 'details': '<p>Front desk printer offline</p>',
             'status_id': 2, 'priority_id': 2, 'tickettype_id': 1, 'user_id': 11, 'site_id': 1, 'agent_id': 7,
             'dateoccurred': '2026-11-02T09:15:00Z'},
            {'id': 9002, 'client_id': 501, 'summary': 'Old request', 'status_id': 9, 'priority_id': 4,
             'tickettype_id': 2, 'dateoccurred': '2026-10-01T08:00:00Z', 'dateclosed': '2026-10-02T08:00:00Z'},
            {'id': 9100, 'client_id': 777, 'summary': 'Other customer ticket'}]),
        '/api/Invoice': rows('invoices', [
            {'id': 1301, 'client_id': 501, 'invoicenumber': 'HA-1001', 'invoice_date': '2026-09-30T00:00:00',
             'due_date': '2026-10-30T00:00:00', 'total': 312.50, 'total_tax': 12.50, 'amountdue': 0,
             'lines': [{'item_shortdescription': 'Managed services', 'qty_order': 1, 'unit_price': 300.00,
                        'net_amount': 300.00}]},
            {'id': 1302, 'client_id': 501, 'invoicenumber': 'HA-1002', 'invoice_date': '2026-10-31T00:00:00',
             'due_date': '2026-11-30T00:00:00', 'total': 1250.00, 'amountdue': 1250.00},
            {'id': 1399, 'client_id': 777, 'invoicenumber': 'OTHER-1', 'invoice_date': '2026-10-01',
             'total': 9999}]),
        '/api/Actions': lambda p: {'actions': {
            '9001': [{'id': 1, 'ticket_id': 9001, 'note': '<p>Printer is offline</p>', 'who': 'Jane Doe',
                      'hiddenfromuser': False, 'datetime': '2026-11-02T09:15:00Z', 'timetaken': 0},
                     {'id': 2, 'ticket_id': 9001, 'note': 'Restarted the spooler', 'who': 'Tess Tech',
                      'who_agentid': 7, 'hiddenfromuser': True, 'datetime': '2026-11-02T09:40:00Z',
                      'startdate': '2026-11-02T09:30:00Z', 'enddate': '2026-11-02T10:15:00Z', 'timetaken': 0.75,
                      'chargerate': 1}]}.get(str(p.get('ticket_id')), [])},
    }


# ---------------------------------------------------------------------------
# Syncro
# ---------------------------------------------------------------------------

def syncro_routes(subject='Printer offline'):
    def page(key, items):
        return lambda p: {key: items if p.get('page', 1) == 1 else [], 'meta': {'total_pages': 1, 'page': 1}}
    return {
        '/customers': page('customers', [{'id': 501, 'business_name': 'Bluebird Dental',
                                          'website': 'https://bluebird.test'}]),
        '/customers/501': {'customer': {'id': 501, 'business_name': 'Bluebird Dental', 'address': '1 Main St',
                                        'city': 'Springfield', 'state': 'IL', 'zip': '62701', 'phone': '555-0000'}},
        '/contacts': page('contacts', [{'id': 11, 'customer_id': 501, 'name': 'Jane Doe',
                                        'email': 'jane@bluebird.test', 'phone': '555-0100'},
                                       {'id': 99, 'customer_id': 777, 'name': 'Not Ours'}]),
        '/customer_assets': page('assets', [{'id': 301, 'customer_id': 501, 'name': 'BB-FRONTDESK',
                                             'asset_type': 'Syncro Device', 'asset_serial': 'SN-301',
                                             'properties': {'make': 'Dell', 'model': 'OptiPlex',
                                                            'ip_address': '10.1.0.21', 'os': 'Windows 11'}},
                                            {'id': 302, 'customer_id': 777, 'name': 'OTHER-PC'}]),
        '/contracts': page('contracts', [
            {'id': 41, 'customer_id': 501, 'name': 'Managed Services 2026', 'status': 'Active',
             'start_date': '2026-01-01', 'end_date': '2026-12-31', 'contract_type': 'Managed Services'},
            {'id': 42, 'customer_id': 501, 'name': 'Old block', 'status': 'Cancelled', 'start_date': '2024-01-01'},
            {'id': 49, 'customer_id': 777, 'name': 'Other agreement', 'start_date': '2026-01-01'}]),
        '/tickets': page('tickets', [
            {'id': 9001, 'number': 1001, 'customer_id': 501, 'subject': subject, 'status': 'In Progress',
             'priority': 'High', 'problem_type': 'Incident', 'contact_id': 11,
             'created_at': '2026-11-02T09:15:00Z', 'user': {'email': 'tech@msp.test'}},
            {'id': 9002, 'number': 1002, 'customer_id': 501, 'subject': 'Old request', 'status': 'Resolved',
             'priority': 'Low', 'created_at': '2026-10-01T08:00:00Z', 'resolved_at': '2026-10-02T08:00:00Z'},
            {'id': 9100, 'number': 1100, 'customer_id': 777, 'subject': 'Other customer ticket'}]),
        '/tickets/9001': {'ticket': {'id': 9001, 'comments': [
            {'id': 1, 'ticket_id': 9001, 'subject': 'Initial issue', 'body': '<p>Printer is offline</p>',
             'hidden': False, 'tech': 'Jane Doe', 'created_at': '2026-11-02T09:15:00Z'},
            {'id': 2, 'ticket_id': 9001, 'subject': 'Note', 'body': 'Restarted the spooler', 'hidden': True,
             'tech': 'Tess Tech', 'created_at': '2026-11-02T09:40:00Z'}]}},
        '/tickets/9002': {'ticket': {'id': 9002, 'comments': []}},
        '/invoices': page('invoices', [
            {'id': 1301, 'customer_id': 501, 'number': 'SY-1001', 'date': '2026-09-30', 'due_date': '2026-10-30',
             'subtotal': '300.0', 'tax': '12.5', 'total': '312.5', 'is_paid': True,
             'line_items': [{'name': 'Managed services', 'quantity': '1.0', 'price': '300.0'}]},
            {'id': 1302, 'customer_id': 501, 'number': 'SY-1002', 'date': '2026-10-31', 'due_date': '2026-11-30',
             'subtotal': '1250.0', 'total': '1250.0', 'is_paid': False, 'balance_due': '1250.0'},
            {'id': 1399, 'customer_id': 777, 'number': 'OTHER-1', 'date': '2026-10-01', 'total': '9999'}]),
        '/ticket_timers': lambda p: {'ticket_timers': [
            {'id': 71, 'ticket_id': 9001, 'start_at': '2026-11-02T09:30:00Z', 'end_at': '2026-11-02T10:15:00Z',
             'active_duration': 2700, 'billable': True, 'user_email': 'tech@msp.test', 'user_name': 'Tess Tech'}]
            if str(p.get('ticket_id')) == '9001' else [], 'meta': {'total_pages': 1, 'page': 1}},
    }

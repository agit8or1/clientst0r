"""
Xero accounting adapter.

OAuth2 with refresh-token rotation. Production-ready for invoice push.
Customer matching falls back to creating a new Contact when the
client_org isn't already mapped (the response ContactID is then stored
in the AccountingConnection credentials as a per-client lookup table).

Docs:
  https://developer.xero.com/documentation/guides/oauth2/auth-flow/
  Auth:    https://login.xero.com/identity/connect/authorize
  Token:   https://identity.xero.com/connect/token
  API:     https://api.xero.com/api.xro/2.0/...   (header `xero-tenant-id`)
"""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

import requests

from .base import (
    AccountingAmbiguousError,
    AccountingAuthError,
    AccountingPreflightError,
    AccountingProviderError,
    BaseAccountingProvider,
    log_accounting_call,
)
from datetime import UTC


logger = logging.getLogger('integrations.accounting.xero')


class XeroProvider(BaseAccountingProvider):
    provider_type = 'xero'
    provider_name = 'Xero'
    DEFAULT_BASE_URL = 'https://api.xero.com'
    AUTHORIZE_URL = 'https://login.xero.com/identity/connect/authorize'
    TOKEN_URL = 'https://identity.xero.com/connect/token'
    DEFAULT_SCOPES = [
        'offline_access',
        'accounting.transactions',
        'accounting.contacts',
    ]

    # ---- OAuth ------------------------------------------------------------

    def build_authorize_url(self, state: str, redirect_uri: str) -> str:
        creds = self.credentials
        client_id = creds.get('client_id') or ''
        if not client_id:
            raise AccountingAuthError('client_id not configured for this connection')
        params = {
            'response_type': 'code',
            'client_id': client_id,
            'redirect_uri': redirect_uri,
            'scope': ' '.join(self.DEFAULT_SCOPES),
            'state': state,
        }
        return f'{self.AUTHORIZE_URL}?{urlencode(params)}'

    def handle_callback(self, *, code: str, redirect_uri: str,
                        realm_id: str | None = None) -> None:
        creds = self.credentials
        client_id = creds.get('client_id') or ''
        client_secret = creds.get('client_secret') or ''
        if not client_id or not client_secret:
            raise AccountingAuthError('client_id / client_secret missing')
        try:
            resp = requests.post(
                self.TOKEN_URL,
                auth=(client_id, client_secret),
                data={
                    'grant_type': 'authorization_code',
                    'code': code,
                    'redirect_uri': redirect_uri,
                },
                timeout=20,
            )
        except requests.RequestException as e:
            raise AccountingProviderError(f'Xero token exchange unreachable: {e}')
        if resp.status_code != 200:
            raise AccountingAuthError(f'Xero token exchange failed: {resp.status_code} {resp.text[:200]}')
        data = resp.json()

        # Discover tenant_id (required for every API call)
        try:
            tenant_resp = requests.get(
                'https://api.xero.com/connections',
                headers={'Authorization': f'Bearer {data["access_token"]}',
                         'Accept': 'application/json'},
                timeout=15,
            )
            tenants = tenant_resp.json() if tenant_resp.status_code == 200 else []
            tenant_id = tenants[0]['tenantId'] if tenants else ''
        except Exception:
            tenant_id = ''

        self._save_tokens(
            access_token=data['access_token'],
            refresh_token=data.get('refresh_token'),
            expires_in=int(data.get('expires_in', 1800)),
            tenant_id=tenant_id,
            # A fresh consent may grant what the last one lacked; let the
            # payments pull try again rather than staying parked.
            payments_forbidden='',
        )

    def refresh_access_token(self) -> str:
        if self._is_access_token_fresh():
            return self.credentials.get('access_token', '')
        creds = self.credentials
        client_id = creds.get('client_id') or ''
        client_secret = creds.get('client_secret') or ''
        refresh_token = creds.get('refresh_token') or ''
        if not (client_id and client_secret and refresh_token):
            raise AccountingAuthError('OAuth not yet completed — connect via /integrations/accounting/<id>/connect/')
        try:
            resp = requests.post(
                self.TOKEN_URL,
                auth=(client_id, client_secret),
                data={'grant_type': 'refresh_token', 'refresh_token': refresh_token},
                timeout=20,
            )
        except requests.RequestException as e:
            raise AccountingProviderError(f'Xero token refresh unreachable: {e}')
        if resp.status_code != 200:
            raise AccountingAuthError(f'Xero token refresh failed: {resp.status_code}')
        data = resp.json()
        self._save_tokens(
            access_token=data['access_token'],
            refresh_token=data.get('refresh_token') or refresh_token,
            expires_in=int(data.get('expires_in', 1800)),
        )
        return data['access_token']

    # ---- API surface ------------------------------------------------------

    def _api(self, method: str, path: str, **kwargs) -> requests.Response:
        """One Xero API call, with the same retry treatment as QBO
        (Phase 44.4, v3.17.531)."""
        creds = self.credentials
        tenant_id = creds.get('tenant_id') or ''
        if not tenant_id:
            raise AccountingAuthError('tenant_id missing — re-run OAuth connect')
        url = f'{self.base_url}/api.xro/2.0{path}'

        def send():
            token = self.refresh_access_token()
            headers = dict(kwargs.get('headers') or {})
            headers.setdefault('Authorization', f'Bearer {token}')
            headers.setdefault('Accept', 'application/json')
            headers['Xero-tenant-id'] = tenant_id
            if 'json' in kwargs:
                headers.setdefault('Content-Type', 'application/json')
            call_kwargs = {k: v for k, v in kwargs.items() if k != 'headers'}
            return self.session.request(method, url, headers=headers, timeout=30,
                                        **call_kwargs)

        def force_refresh():
            self.connection.update_credentials(expires_at=0)
            self.connection.save(update_fields=['encrypted_credentials',
                                                'updated_at'])

        return self._request_with_retry(send, method=method,
                                        on_auth_failure=force_refresh)

    def customer_payload(self, client_org) -> dict[str, Any]:
        """Xero Contact body. Same intent as the QBO one: send what we know."""
        body: dict[str, Any] = {'Name': client_org.name[:255]}
        if client_org.email:
            body['EmailAddress'] = client_org.email
        if client_org.primary_contact_name:
            parts = client_org.primary_contact_name.split(None, 1)
            body['FirstName'] = parts[0][:50]
            if len(parts) > 1:
                body['LastName'] = parts[1][:50]
        if client_org.phone:
            body['Phones'] = [{'PhoneType': 'DEFAULT',
                               'PhoneNumber': client_org.phone[:50]}]
        addr = {
            'AddressType': 'STREET',
            'AddressLine1': client_org.street_address,
            'AddressLine2': client_org.street_address_2,
            'City': client_org.city,
            'Region': client_org.state,
            'PostalCode': client_org.postal_code,
            'Country': client_org.country,
        }
        if any(v for k, v in addr.items() if k != 'AddressType'):
            body['Addresses'] = [{k: v for k, v in addr.items() if v}]
        return body

    def _ensure_contact(self, client_org) -> str:
        """Find, match or create the Xero contact for `client_org`.

        v3.17.531: shares AccountingCustomerLink with QBO instead of keeping a
        `contact_map` dict inside the encrypted credentials blob.
        """
        link = self._link_for(client_org)
        if link:
            return link.provider_customer_id

        from urllib.parse import quote
        # Escape embedded quotes; the name goes into Xero's where-clause.
        safe = client_org.name.replace('"', '\\"')
        where = quote(f'Name=="{safe}"')
        resp = self._api('GET', f'/Contacts?where={where}')
        if resp.status_code == 200:
            results = (resp.json() or {}).get('Contacts') or []
            if results:
                contact_id = results[0]['ContactID']
                self._save_link(client_org, contact_id, source='matched',
                                display_name=results[0].get('Name', ''))
                return contact_id

        resp = self._api('POST', '/Contacts',
                         json={'Contacts': [self.customer_payload(client_org)]})
        if resp.status_code not in (200, 201):
            raise AccountingProviderError(
                f'Xero create-contact failed: {resp.status_code} {resp.text[:200]}')
        contacts = (resp.json() or {}).get('Contacts') or []
        if not contacts:
            raise AccountingProviderError('Xero create-contact returned no rows')
        contact_id = contacts[0]['ContactID']
        self._save_link(client_org, contact_id, source='push',
                        display_name=contacts[0].get('Name', ''))
        log_accounting_call(
            connection=self.connection, action='push_customer',
            resource_type='customer', resource_id=client_org.pk,
            external_id=contact_id, success=True,
            http_status=resp.status_code,
            request_summary=f'create {client_org.name}',
            response_summary=f'xero_contact_id={contact_id}',
        )
        return contact_id

    @staticmethod
    def _reference_for(invoice, key):
        """Xero Reference (shown on the invoice): our number plus the push key
        reconciliation searches for."""
        ref = f'{invoice.invoice_number} ({key})' if invoice.invoice_number else key
        return ref[:255]

    def push_invoice(self, invoice, *, idempotency_key=None, request_id=None) -> dict[str, Any]:
        """Create the invoice in Xero. Same return shape as the QBO adapter:
        `ambiguous` means it may exist in Xero without our knowing its id."""
        from django.utils import timezone

        def _fail(err, *, http_status=None, ambiguous=False, response_summary=''):
            invoice.last_push_error = str(err)[:500]
            invoice.save(update_fields=['last_push_error', 'updated_at'])
            log_accounting_call(
                connection=self.connection, action='push_invoice',
                resource_type='invoice', resource_id=invoice.pk,
                success=False, http_status=http_status, error_message=str(err),
                request_summary=f'invoice={invoice.invoice_number} key={idempotency_key or "-"}',
                response_summary=response_summary,
            )
            return {'success': False, 'error': str(err), 'ambiguous': ambiguous,
                    'preflight': False}

        # Tax first: a stale calculation is refused before anything (even a
        # contact) is written provider-side.
        try:
            line_items, amount_types = self._line_items(invoice)
        except AccountingPreflightError as exc:
            res = _fail(exc)
            res['preflight'] = True
            return res

        try:
            contact_id = self._ensure_contact(invoice.client_org)
        except Exception as exc:
            return _fail(exc)

        inv_body = {
            'Type': 'ACCREC',
            'Contact': {'ContactID': contact_id},
            'Date': invoice.invoice_date.isoformat() if invoice.invoice_date else None,
            'DueDate': invoice.due_date.isoformat() if invoice.due_date else None,
            'LineItems': line_items,
            'LineAmountTypes': amount_types,
            'Status': 'AUTHORISED',
        }
        if idempotency_key:
            inv_body['Reference'] = self._reference_for(invoice, idempotency_key)
        body = {'Invoices': [{k: v for k, v in inv_body.items() if v is not None}]}

        headers = {}
        if request_id:
            # Xero replays the original response for a repeated key.
            headers['Idempotency-Key'] = str(request_id)
        try:
            resp = self._api('POST', '/Invoices', json=body, headers=headers)
        except AccountingAmbiguousError as exc:
            return _fail(exc, ambiguous=True)
        if resp.status_code not in (200, 201):
            err = f'HTTP {resp.status_code}: {resp.text[:500]}'
            return _fail(err, http_status=resp.status_code,
                         ambiguous=resp.status_code >= 500,
                         response_summary=resp.text[:500])

        try:
            data = resp.json() or {}
            invoices = data.get('Invoices') or []
            ext_id = (invoices[0].get('InvoiceID') if invoices else '') or ''
        except Exception as exc:
            return _fail(f'unreadable Xero response: {exc}',
                         http_status=resp.status_code, ambiguous=True)
        if not ext_id:
            return _fail('Xero returned no InvoiceID',
                         http_status=resp.status_code, ambiguous=True)
        invoice.accounting_provider = self.provider_type
        invoice.accounting_external_id = str(ext_id)
        invoice.pushed_to_accounting_at = timezone.now()
        invoice.last_push_error = ''
        # Phase 27 v4 (v3.17.267): capture Xero-side tax for reconciliation
        try:
            from decimal import Decimal as _D
            xero_tax = invoices[0].get('TotalTax') if invoices else None
            if xero_tax is not None:
                invoice.provider_tax_amount = _D(str(xero_tax))
        except Exception:
            pass
        invoice.save(update_fields=[
            'accounting_provider', 'accounting_external_id',
            'pushed_to_accounting_at', 'last_push_error',
            'provider_tax_amount', 'updated_at',
        ])
        log_accounting_call(
            connection=self.connection, action='push_invoice',
            resource_type='invoice', resource_id=invoice.pk,
            external_id=invoice.accounting_external_id,
            success=True, http_status=resp.status_code,
            request_summary=f'invoice={invoice.invoice_number} lines={len(body["Invoices"][0].get("LineItems", []))} key={idempotency_key or "-"}',
            response_summary=f'xero_id={invoice.accounting_external_id}',
        )
        return {'success': True, 'invoice_id': invoice.accounting_external_id}

    def _line_items(self, invoice, *, credit=False):
        """Xero LineItems plus LineAmountTypes, with the 71.5 tax mapping.

        Phase 27 v6 (v3.17.278): AccountCode from the line's GL code, so
        revenue lands in the right Xero account. With tax configured each line
        carries its TaxType and, when Clientst0r is authoritative, the tax it
        billed (TaxAmount), amounts exclusive of tax. A credit note takes
        positive amounts, so `credit=True` sends the absolute values of a
        local (negative) credit memo.
        """
        tax = self.tax_mapping(invoice)
        tax_lines = (tax or {}).get('lines') or {}
        send_amounts = bool(tax and tax.get('send_tax'))

        def _n(v):
            v = float(v)
            return abs(v) if credit else v

        rows = []
        for li in invoice.line_items.all():
            row = {
                'Description': li.description[:4000],
                'Quantity': abs(float(li.quantity)) if credit else float(li.quantity),
                'UnitAmount': _n(li.unit_price),
            }
            if getattr(li, 'gl_account_code', '') and li.gl_account_code:
                row['AccountCode'] = li.gl_account_code
            mapped = tax_lines.get(li.pk) or {}
            if tax is not None and mapped.get('tax_code'):
                row['TaxType'] = mapped['tax_code']
                if send_amounts and mapped.get('tax') is not None:
                    row['TaxAmount'] = _n(mapped['tax'])
            rows.append(row)
        return rows, ('Exclusive' if tax is not None else None)

    def _write(self, action, method, path, body, *, resource_type, resource_id,
               summary, entity, id_field, request_id=None):
        headers = {'Idempotency-Key': str(request_id)} if request_id else {}
        try:
            resp = self._api(method, path, json=body, headers=headers)
        except AccountingAmbiguousError as exc:
            log_accounting_call(connection=self.connection, action=action,
                                resource_type=resource_type, resource_id=resource_id,
                                success=False, error_message=str(exc), request_summary=summary)
            return {'success': False, 'ambiguous': True, 'error': str(exc)}, None
        except AccountingProviderError as exc:
            log_accounting_call(connection=self.connection, action=action,
                                resource_type=resource_type, resource_id=resource_id,
                                success=False, error_message=str(exc), request_summary=summary)
            return {'success': False, 'error': str(exc)}, None
        if resp.status_code not in (200, 201):
            err = f'HTTP {resp.status_code}: {resp.text[:300]}'
            log_accounting_call(connection=self.connection, action=action,
                                resource_type=resource_type, resource_id=resource_id,
                                success=False, http_status=resp.status_code,
                                error_message=err, request_summary=summary,
                                response_summary=resp.text[:500])
            return {'success': False, 'error': err, 'http_status': resp.status_code,
                    'ambiguous': resp.status_code >= 500}, None
        try:
            rows = (resp.json() or {}).get(entity) or []
        except Exception:
            rows = []
        data = rows[0] if rows else {}
        ext = str(data.get(id_field) or '')
        log_accounting_call(connection=self.connection, action=action,
                            resource_type=resource_type, resource_id=resource_id,
                            external_id=ext, success=True, http_status=resp.status_code,
                            request_summary=summary, response_summary=f'xero_id={ext or "?"}')
        return {'success': True, 'error': '', 'http_status': resp.status_code,
                'external_id': ext}, data

    def _invoice_status(self, external_id):
        resp = self._api('GET', f'/Invoices/{external_id}')
        if resp.status_code != 200:
            return None, f'HTTP {resp.status_code}: {resp.text[:200]}'
        rows = (resp.json() or {}).get('Invoices') or []
        if not rows:
            return None, 'HTTP 404: no invoice in the Xero response'
        return rows[0], ''

    def update_invoice(self, invoice, *, request_id=None) -> dict[str, Any]:
        """Replace the lines and dates of an invoice already in Xero. A voided
        or deleted Xero invoice is never revived."""
        if not invoice.accounting_external_id:
            return {'success': False, 'preflight': True, 'error': 'invoice not pushed yet'}
        try:
            current, err = self._invoice_status(invoice.accounting_external_id)
        except AccountingProviderError as exc:
            return {'success': False, 'error': str(exc)}
        if current is None:
            return {'success': False, 'error': err}
        if str(current.get('Status') or '').upper() in ('VOIDED', 'DELETED'):
            return {'success': False, 'preflight': True,
                    'error': f'Invoice {invoice.accounting_external_id} is voided in Xero; not updated.'}
        try:
            line_items, amount_types = self._line_items(invoice)
        except AccountingPreflightError as exc:
            return {'success': False, 'preflight': True, 'error': str(exc)}
        inv = {
            'InvoiceID': invoice.accounting_external_id,
            'Date': invoice.invoice_date.isoformat() if invoice.invoice_date else None,
            'DueDate': invoice.due_date.isoformat() if invoice.due_date else None,
            'LineItems': line_items,
            'LineAmountTypes': amount_types,
        }
        body = {'Invoices': [{k: v for k, v in inv.items() if v is not None}]}
        result, _ = self._write(
            'update_invoice', 'POST', f'/Invoices/{invoice.accounting_external_id}', body,
            resource_type='invoice', resource_id=invoice.pk, entity='Invoices',
            id_field='InvoiceID', request_id=request_id,
            summary=f'update invoice={invoice.invoice_number} id={invoice.accounting_external_id}')
        return result

    def void_invoice(self, invoice, *, request_id=None) -> dict[str, Any]:
        """VOIDED for an approved invoice, DELETED for a draft one (Xero allows
        only that). Already voided or deleted counts as done."""
        if not invoice.accounting_external_id:
            return {'success': True, 'skipped': True, 'error': '',
                    'note': 'never pushed; nothing to void'}
        try:
            current, err = self._invoice_status(invoice.accounting_external_id)
        except AccountingProviderError as exc:
            return {'success': False, 'error': str(exc)}
        if current is None:
            if err.startswith('HTTP 404'):
                return {'success': True, 'skipped': True, 'error': '',
                        'note': 'not found in Xero (deleted there)'}
            return {'success': False, 'error': err}
        status = str(current.get('Status') or '').upper()
        if status in ('VOIDED', 'DELETED'):
            return {'success': True, 'skipped': True, 'error': '', 'note': f'already {status.lower()}'}
        target = 'DELETED' if status in ('DRAFT', 'SUBMITTED') else 'VOIDED'
        body = {'Invoices': [{'InvoiceID': invoice.accounting_external_id, 'Status': target}]}
        result, _ = self._write(
            'void_invoice', 'POST', f'/Invoices/{invoice.accounting_external_id}', body,
            resource_type='invoice', resource_id=invoice.pk, entity='Invoices',
            id_field='InvoiceID', request_id=request_id,
            summary=f'{target.lower()} invoice={invoice.invoice_number} id={invoice.accounting_external_id}')
        return result

    def push_credit_memo(self, memo, *, idempotency_key, request_id) -> dict[str, Any]:
        """An ACCRECCREDIT credit note, allocated to the invoice it credits
        when that invoice is in Xero and still has an amount due."""
        if memo.accounting_external_id:
            return {'success': True, 'skipped': True, 'external_id': memo.accounting_external_id,
                    'note': 'already pushed'}
        try:
            line_items, amount_types = self._line_items(memo, credit=True)
        except AccountingPreflightError as exc:
            return {'success': False, 'preflight': True, 'error': str(exc)}
        try:
            contact_id = self._ensure_contact(memo.client_org)
        except Exception as exc:
            return {'success': False, 'error': str(exc)}
        note = {
            'Type': 'ACCRECCREDIT',
            'Contact': {'ContactID': contact_id},
            'Date': memo.invoice_date.isoformat() if memo.invoice_date else None,
            'LineItems': line_items,
            'LineAmountTypes': amount_types,
            'Reference': self._reference_for(memo, idempotency_key),
            'CreditNoteNumber': (memo.invoice_number or '')[:255] or None,
            'Status': 'AUTHORISED',
        }
        body = {'CreditNotes': [{k: v for k, v in note.items() if v is not None}]}
        result, _data = self._write(
            'push_credit_memo', 'POST', '/CreditNotes', body, resource_type='invoice',
            resource_id=memo.pk, entity='CreditNotes', id_field='CreditNoteID',
            request_id=request_id,
            summary=f'credit memo={memo.invoice_number} key={idempotency_key}')
        if not result.get('success'):
            return result
        ext = result.get('external_id') or ''
        if not ext:
            return {'success': False, 'ambiguous': True, 'error': 'Xero returned no CreditNoteID'}
        self._adopt_memo(memo, ext)
        result['note'] = self._allocate_credit(memo, ext, request_id)
        return result

    def _allocate_credit(self, memo, note_id, request_id):
        from decimal import Decimal as _D
        from django.utils import timezone
        source = memo.credits_invoice
        if source is None or not source.accounting_external_id:
            return 'credit left on the contact (source invoice not in Xero)'
        try:
            fetched = self.fetch_invoice(source.accounting_external_id)
        except AccountingProviderError as exc:
            return f'credit created; could not read the source invoice to allocate it ({exc})'
        if not fetched.get('success'):
            return f'credit created; source invoice unreadable ({fetched.get("error")})'
        amount = min(abs(_D(str(memo.total or 0))), fetched['invoice']['balance'])
        if amount <= 0:
            return 'credit left on the contact (source invoice has no amount due)'
        body = {'Allocations': [{'Invoice': {'InvoiceID': source.accounting_external_id},
                                 'Amount': float(amount),
                                 'Date': timezone.localdate().isoformat()}]}
        result, _ = self._write(
            'push_credit_memo', 'PUT', f'/CreditNotes/{note_id}/Allocations', body,
            resource_type='invoice', resource_id=memo.pk, entity='Allocations',
            id_field='AllocationID',
            request_id=f'{request_id}-alloc' if request_id else None,
            summary=f'allocate credit memo={memo.invoice_number} to {source.invoice_number} amount={amount}')
        if result.get('success'):
            return f'allocated {amount} to {source.invoice_number}'
        return f'credit created but not allocated to {source.invoice_number}: {result.get("error")}'

    def find_credit_memo_by_key(self, memo, key: str) -> dict[str, Any]:
        from urllib.parse import quote
        safe = key.replace('"', '')
        where = quote(f'Type=="ACCRECCREDIT"&&Reference!=null&&Reference.Contains("{safe}")')
        try:
            resp = self._api('GET', f'/CreditNotes?where={where}')
        except AccountingProviderError as exc:
            return {'status': 'error', 'external_id': '', 'data': {}, 'error': str(exc)}
        if resp.status_code != 200:
            return {'status': 'error', 'external_id': '', 'data': {},
                    'error': f'HTTP {resp.status_code}: {resp.text[:200]}'}
        for row in (resp.json() or {}).get('CreditNotes') or []:
            if key not in str(row.get('Reference') or ''):
                continue
            if str(row.get('Status') or '').upper() in ('VOIDED', 'DELETED'):
                continue
            return {'status': 'found', 'external_id': str(row.get('CreditNoteID') or ''),
                    'data': row, 'error': ''}
        return {'status': 'absent', 'external_id': '', 'data': {}, 'error': ''}

    def record_refund(self, payment, *, idempotency_key, request_id,
                      state=None) -> dict[str, Any]:
        """Money returned to the customer: an ACCRECCREDIT credit note for the
        amount, then a refund payment against it from the payment bank
        account. Two writes; the credit note id is returned in `state` so a
        retry after the second step failed does not create a second note."""
        from decimal import Decimal as _D
        state = dict(state or {})
        invoice = payment.invoice
        account_code = (self.connection.payment_account_code or '').strip()
        if not account_code:
            return {'success': False, 'preflight': True, 'state': state,
                    'error': (f'No payment bank account configured on Xero connection '
                              f'"{self.connection.name}"; refunds are not posted until it is set.')}
        amount = abs(_D(str(payment.amount)))
        summary = f'refund payment={payment.pk} amount={amount} invoice={invoice.invoice_number}'
        note_id = state.get('credit_note_id')
        if not note_id:
            try:
                contact_id = self._ensure_contact(invoice.client_org)
            except Exception as exc:
                return {'success': False, 'error': str(exc), 'state': state}
            note = {
                'Type': 'ACCRECCREDIT',
                'Contact': {'ContactID': contact_id},
                'Date': payment.paid_on.isoformat(),
                'LineItems': [{'Description': (payment.notes or f'Refund for {invoice.invoice_number}')[:4000],
                               'Quantity': 1.0, 'UnitAmount': float(amount)}],
                'Reference': f'{invoice.invoice_number} refund ({idempotency_key})'[:255],
                'Status': 'AUTHORISED',
            }
            result, _ = self._write(
                'record_refund', 'POST', '/CreditNotes', {'CreditNotes': [note]},
                resource_type='payment', resource_id=payment.pk, entity='CreditNotes',
                id_field='CreditNoteID', request_id=f'{request_id}-cn', summary=summary)
            if not result.get('success'):
                result['state'] = state
                return result
            note_id = result.get('external_id')
            if not note_id:
                return {'success': False, 'ambiguous': True, 'state': state,
                        'error': 'Xero returned no CreditNoteID'}
            state['credit_note_id'] = note_id
        body = {'Payments': [{
            'CreditNote': {'CreditNoteID': note_id},
            'Account': {'Code': account_code},
            'Date': payment.paid_on.isoformat(),
            'Amount': float(amount),
            'Reference': (payment.reference or '')[:255],
        }]}
        result, _ = self._write(
            'record_refund', 'PUT', '/Payments', body, resource_type='payment',
            resource_id=payment.pk, entity='Payments', id_field='PaymentID',
            request_id=f'{request_id}-pay', summary=summary)
        result['state'] = state
        return result

    def find_invoice_by_key(self, invoice, key: str) -> dict[str, Any]:
        """Look for a live Xero sales invoice whose Reference holds our key."""
        from urllib.parse import quote
        safe = key.replace('"', '')
        where = quote(f'Type=="ACCREC"&&Reference!=null&&Reference.Contains("{safe}")')

        def _done(status, **kw):
            return self._reconcile_logged(invoice, key, status, **kw)

        try:
            resp = self._api('GET', f'/Invoices?where={where}')
        except AccountingProviderError as exc:
            return _done('error', error=str(exc))
        if resp.status_code != 200:
            return _done('error', http_status=resp.status_code,
                         error=f'HTTP {resp.status_code}: {resp.text[:200]}')
        for row in (resp.json() or {}).get('Invoices') or []:
            if key not in str(row.get('Reference') or ''):
                continue
            if str(row.get('Status') or '').upper() in ('VOIDED', 'DELETED'):
                continue
            return _done('found', external_id=str(row.get('InvoiceID') or ''),
                         data=row)
        return _done('absent')

    def record_payment(self, payment, *, request_id=None) -> dict[str, Any]:
        invoice = payment.invoice
        if not invoice.accounting_external_id:
            return {'skipped': True, 'reason': 'invoice not yet pushed'}
        summary = (f'payment={payment.pk} amount={payment.amount} '
                   f'invoice={invoice.invoice_number}')
        # The deposit account must be configured. This used to fall back to
        # the first ten characters of the payment's own reference (a cheque
        # number, say) or a hard-coded '090' — posting real money against
        # whatever account that happened to name.
        account_code = (getattr(self.connection, 'payment_account_code', '') or '').strip()
        if not account_code:
            err = (f'No payment bank account configured on Xero connection '
                   f'"{self.connection.name}". Set the payment account code '
                   f'on the connection before pushing payments.')
            log_accounting_call(
                connection=self.connection, action='push_refused',
                resource_type='payment', resource_id=payment.pk,
                success=False, error_message=err, request_summary=summary)
            return {'success': False, 'error': err, 'preflight': True}
        body = {
            'Payments': [{
                'Invoice': {'InvoiceID': invoice.accounting_external_id},
                'Amount': float(payment.amount),
                'Date': payment.paid_on.isoformat(),
                'Account': {'Code': account_code},
                'Reference': (payment.reference or '')[:255],
            }],
        }
        headers = {'Idempotency-Key': str(request_id)} if request_id else {}
        try:
            resp = self._api('POST', '/Payments', json=body, headers=headers)
        except AccountingProviderError as exc:
            log_accounting_call(
                connection=self.connection, action='record_payment',
                resource_type='payment', resource_id=payment.pk,
                success=False, error_message=str(exc), request_summary=summary)
            return {'success': False, 'error': str(exc),
                    'ambiguous': isinstance(exc, AccountingAmbiguousError)}
        if resp.status_code not in (200, 201):
            err = f'HTTP {resp.status_code}: {resp.text[:200]}'
            log_accounting_call(
                connection=self.connection, action='record_payment',
                resource_type='payment', resource_id=payment.pk,
                success=False, http_status=resp.status_code,
                error_message=err,
                request_summary=summary,
                response_summary=resp.text[:500],
            )
            return {'success': False, 'error': err, 'http_status': resp.status_code,
                    'ambiguous': resp.status_code >= 500}
        rows = (resp.json() or {}).get('Payments') or []
        ext_id = str((rows[0].get('PaymentID') if rows else '') or '')
        log_accounting_call(
            connection=self.connection, action='record_payment',
            resource_type='payment', resource_id=payment.pk,
            external_id=ext_id,
            success=True, http_status=resp.status_code,
            request_summary=summary,
            response_summary=f'xero_payment_id={ext_id or "?"}',
        )
        return {'success': True, 'payment_id': ext_id}

    # ---- Pull (Phase 27 gap: payments, invoice state, customers) ----------

    # Xero answers 403 when the token is valid but the consent did not cover
    # the endpoint (or the organisation disconnected the app). That will not
    # fix itself on the next run, so it is reported as something to do, not as
    # an error to repeat every hour.
    PAYMENTS_FORBIDDEN_MESSAGE = (
        'Xero refused access to Payments (HTTP 403): this connection was not '
        'granted permission to read payments. Click Connect on the connection '
        'and approve access again; if your Xero app uses granular scopes, '
        'include accounting.payments.read (or the broad '
        'accounting.transactions scope). Payment import is paused until then.')

    @staticmethod
    def _xero_date(row: dict[str, Any], key: str = 'Date'):
        """Xero JSON dates arrive as '/Date(1518652800000+0000)/' and, on most
        documents, also as an ISO `<key>String`. Returns 'YYYY-MM-DD' or None."""
        import re
        from datetime import datetime
        iso = row.get(f'{key}String')
        if isinstance(iso, str) and len(iso) >= 10:
            return iso[:10]
        raw = row.get(key)
        if isinstance(raw, str):
            m = re.match(r'/Date\((-?\d+)([+-]\d{4})?\)/', raw)
            if m:
                return datetime.fromtimestamp(int(m.group(1)) / 1000,
                                              tz=UTC).date().isoformat()
            if len(raw) >= 10 and raw[4] == '-':
                return raw[:10]
        return None

    def fetch_payments(self, since=None, limit: int = 500) -> dict[str, Any]:
        """Read Xero Payment records against sales invoices.

        GET /Payments, paged (100 per page), with If-Modified-Since so an edit
        or a deletion made after the window opened is seen, not just new rows.
        Each Xero payment settles exactly one invoice, so a partial payment is
        simply a payment smaller than the invoice. A payment removed or
        reversed in Xero comes back with Status DELETED and is reported as
        voided. Bill payments (ACCPAY), credit-note refunds and
        prepayment/overpayment allocations are left out: they are not money
        received against an invoice this system raised.
        """
        from decimal import Decimal as _D

        if self.credentials.get('payments_forbidden'):
            return {'success': False, 'needs_attention': True,
                    'error': self.PAYMENTS_FORBIDDEN_MESSAGE, 'payments': []}

        headers = {}
        if since is not None:
            stamp = since.astimezone(UTC) if since.tzinfo else since
            headers['If-Modified-Since'] = stamp.strftime('%Y-%m-%dT%H:%M:%S')

        payments, page_no, page_size = [], 1, 100
        while len(payments) < limit:
            resp = self._api('GET', f'/Payments?page={page_no}&pageSize={page_size}',
                             headers=headers)
            if resp.status_code == 403:
                self.connection.update_credentials(payments_forbidden='1')
                self.connection.save(update_fields=['encrypted_credentials',
                                                    'updated_at'])
                log_accounting_call(
                    connection=self.connection, action='pull_payments',
                    resource_type='payment', success=False, http_status=403,
                    error_message=self.PAYMENTS_FORBIDDEN_MESSAGE,
                    response_summary=resp.text[:500])
                return {'success': False, 'needs_attention': True,
                        'error': self.PAYMENTS_FORBIDDEN_MESSAGE,
                        'payments': payments}
            if resp.status_code != 200:
                return {'success': False,
                        'error': f'HTTP {resp.status_code}: {resp.text[:200]}',
                        'payments': payments}
            rows = (resp.json() or {}).get('Payments') or []
            if not rows:
                break

            for row in rows:
                invoice = row.get('Invoice') or {}
                if row.get('PaymentType', 'ACCRECPAYMENT') != 'ACCRECPAYMENT':
                    continue
                if invoice.get('Type', 'ACCREC') != 'ACCREC':
                    continue
                invoice_id = invoice.get('InvoiceID')
                status = str(row.get('Status') or '').upper()
                payments.append({
                    'external_id': str(row.get('PaymentID') or ''),
                    'amount': _D(str(row.get('Amount') or '0')),
                    'txn_date': self._xero_date(row),
                    'reference': (row.get('Reference') or '')[:120],
                    'invoice_external_ids': [str(invoice_id)] if invoice_id else [],
                    'voided': status in ('DELETED', 'VOIDED'),
                })

            if len(rows) < page_size:
                break
            page_no += 1

        return {'success': True, 'payments': payments[:limit], 'error': None}

    def fetch_invoice(self, external_id: str) -> dict[str, Any]:
        """The whole Xero invoice, in the shape sync_invoice_state reads."""
        from decimal import Decimal as _D
        resp = self._api('GET', f'/Invoices/{external_id}')
        if resp.status_code != 200:
            return {'success': False,
                    'error': f'HTTP {resp.status_code}: {resp.text[:200]}',
                    'invoice': None}
        rows = (resp.json() or {}).get('Invoices') or []
        if not rows:
            return {'success': False,
                    'error': 'HTTP 404: no invoice in the Xero response',
                    'invoice': None}
        data = rows[0]
        status = str(data.get('Status') or '').upper()
        return {
            'success': True,
            'error': None,
            'invoice': {
                'external_id': str(data.get('InvoiceID') or ''),
                'balance': _D(str(data.get('AmountDue', '0'))),
                'total': _D(str(data.get('Total', '0'))),
                'txn_date': self._xero_date(data, 'Date'),
                'due_date': self._xero_date(data, 'DueDate'),
                'doc_number': data.get('InvoiceNumber') or '',
                # Xero keeps a voided or deleted invoice and says so in Status.
                'voided': status in ('VOIDED', 'DELETED'),
            },
        }

    def pull_customers(self, limit: int = 500) -> dict[str, Any]:
        """Link Xero customer contacts to organizations by exact name.

        Same rules as the QBO pull: never creates an organization; a contact
        with no matching organization is reported as unmatched.
        """
        from urllib.parse import quote
        from core.models import Organization
        from integrations.models import AccountingCustomerLink

        linked, unmatched, already = 0, [], 0
        page_no, page_size, seen = 1, 100, 0
        where = quote('IsCustomer==true')
        while seen < limit:
            resp = self._api('GET', f'/Contacts?where={where}&page={page_no}'
                                    f'&pageSize={page_size}')
            if resp.status_code != 200:
                return {'success': False,
                        'error': f'HTTP {resp.status_code}: {resp.text[:200]}',
                        'linked': linked, 'unmatched': unmatched}
            rows = (resp.json() or {}).get('Contacts') or []
            if not rows:
                break
            for row in rows:
                seen += 1
                name = (row.get('Name') or '').strip()
                contact_id = str(row.get('ContactID') or '')
                if not name or not contact_id:
                    continue
                if str(row.get('ContactStatus') or 'ACTIVE').upper() != 'ACTIVE':
                    continue
                if AccountingCustomerLink.objects.filter(
                        connection=self.connection,
                        provider_customer_id=contact_id).exists():
                    already += 1
                    continue
                org = Organization.objects.filter(name__iexact=name).first()
                if org is None:
                    unmatched.append(name)
                    continue
                try:
                    self._save_link(org, contact_id, source='pull',
                                    display_name=name)
                    linked += 1
                except AccountingProviderError:
                    unmatched.append(name)
            if len(rows) < page_size:
                break
            page_no += 1

        log_accounting_call(
            connection=self.connection, action='pull_customers',
            resource_type='customer', success=True,
            request_summary=f'limit={limit}',
            response_summary=f'linked={linked} already={already} '
                             f'unmatched={len(unmatched)}')
        return {'success': True, 'linked': linked, 'already_linked': already,
                'unmatched': unmatched, 'error': None}

    def poll_invoice_balance(self, invoice):
        """Phase 27 v8 (v3.17.280): GET /Invoices/<id> and pull AmountDue."""
        from decimal import Decimal as _D
        if not invoice.accounting_external_id:
            return {'success': False, 'error': 'invoice not pushed yet',
                    'balance': None, 'status': None}
        resp = self._api('GET', f'/Invoices/{invoice.accounting_external_id}')
        if resp.status_code != 200:
            return {'success': False,
                    'error': f'HTTP {resp.status_code}: {resp.text[:200]}',
                    'balance': None, 'status': None}
        data = resp.json() or {}
        invoices = data.get('Invoices') or []
        if not invoices:
            return {'success': False, 'error': 'no invoice in Xero response',
                    'balance': None, 'status': None}
        amount_due = invoices[0].get('AmountDue')
        if amount_due is None:
            return {'success': False, 'error': 'no AmountDue in Xero response',
                    'balance': None, 'status': None}
        return {
            'success': True,
            'balance': _D(str(amount_due)),
            'status': 'paid' if _D(str(amount_due)) == 0 else 'open',
            'error': None,
        }

    # ---- 73.7: vendor bills (accounts payable) -------------------------------

    def _ensure_supplier(self, name: str) -> str:
        """The Xero contact for supplier `name`: an exact Name match, else a new one."""
        from urllib.parse import quote
        safe = name.replace('"', '\\"')
        where = quote(f'Name=="{safe}"')
        resp = self._api('GET', f'/Contacts?where={where}')
        if resp.status_code == 200:
            rows = (resp.json() or {}).get('Contacts') or []
            if rows:
                return rows[0]['ContactID']
        resp = self._api('POST', '/Contacts', json={'Contacts': [{'Name': name[:255]}]})
        if resp.status_code not in (200, 201):
            raise AccountingProviderError(f'Xero create-contact failed: {resp.status_code} {resp.text[:200]}')
        rows = (resp.json() or {}).get('Contacts') or []
        if not rows:
            raise AccountingProviderError('Xero create-contact returned no rows')
        return rows[0]['ContactID']

    @staticmethod
    def _vendor_bill_body(bill, rows, contact_id, idempotency_key):
        due = bill.due_date or bill.bill_date
        inv = {
            'Type': 'ACCPAY',
            'Contact': {'ContactID': contact_id},
            'Date': bill.bill_date.isoformat() if bill.bill_date else None,
            'DueDate': due.isoformat() if due else None,
            'InvoiceNumber': (bill.vendor_invoice_number or '')[:255] or None,
            'Reference': f'{bill.po.po_number} ({idempotency_key})'[:255],
            'LineItems': [{'Description': r['description'], 'Quantity': float(r['quantity']),
                           'UnitAmount': float(r['unit_price']), 'AccountCode': str(r['account'])}
                          for r in rows],
            'LineAmountTypes': 'NoTax',
            'CurrencyCode': bill.currency or None,
            'Status': 'AUTHORISED',
        }
        return {'Invoices': [{k: v for k, v in inv.items() if v is not None}]}

    def push_vendor_bill(self, bill, *, idempotency_key, request_id) -> dict[str, Any]:
        """An approved vendor bill as an ACCPAY invoice. InvoiceNumber is the
        vendor's invoice number; Reference carries the PO number and the push
        key find_vendor_bill_by_key searches for before a retry. Amounts are
        sent as NoTax: the bill's tax is its own line, as billed."""
        if bill.accounting_external_id:
            return {'success': True, 'skipped': True, 'external_id': bill.accounting_external_id,
                    'note': 'already pushed'}
        try:
            rows = self.vendor_bill_rows(bill)
            contact_id = self._ensure_supplier(bill.vendor_name)
        except AccountingPreflightError as exc:
            return {'success': False, 'preflight': True, 'error': str(exc)}
        except AccountingProviderError as exc:
            return {'success': False, 'error': str(exc)}
        result, _data = self._write(
            'push_vendor_bill', 'POST', '/Invoices', self._vendor_bill_body(bill, rows, contact_id, idempotency_key),
            resource_type='vendor_bill', resource_id=bill.pk, entity='Invoices', id_field='InvoiceID',
            request_id=request_id,
            summary=f'vendor bill={bill.vendor_invoice_number} po={bill.po.po_number} key={idempotency_key}')
        if result.get('success') and not result.get('external_id'):
            return {'success': False, 'ambiguous': True, 'error': 'Xero returned no InvoiceID'}
        return result

    @staticmethod
    def _live_bill_with_key(rows, key):
        for row in rows:
            if key in str(row.get('Reference') or '') and \
                    str(row.get('Status') or '').upper() not in ('VOIDED', 'DELETED'):
                return row
        return None

    def find_vendor_bill_by_key(self, bill, key: str) -> dict[str, Any]:
        from urllib.parse import quote
        safe = key.replace('"', '')
        where = quote(f'Type=="ACCPAY"&&Reference!=null&&Reference.Contains("{safe}")')
        try:
            resp = self._api('GET', f'/Invoices?where={where}')
        except AccountingProviderError as exc:
            return {'status': 'error', 'external_id': '', 'data': {}, 'error': str(exc)}
        if resp.status_code != 200:
            return {'status': 'error', 'external_id': '', 'data': {},
                    'error': f'HTTP {resp.status_code}: {resp.text[:200]}'}
        row = self._live_bill_with_key((resp.json() or {}).get('Invoices') or [], key)
        if row is None:
            return {'status': 'absent', 'external_id': '', 'data': {}, 'error': ''}
        return {'status': 'found', 'external_id': str(row.get('InvoiceID') or ''), 'data': row, 'error': ''}

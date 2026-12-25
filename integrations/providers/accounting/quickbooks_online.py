"""
QuickBooks Online (Intuit) accounting adapter.

OAuth2 with refresh-token rotation. Production-ready for invoice push;
customer matching falls back to creating a new Customer if the client_org
isn't already mapped (the response Id is then stored in the AccountingConnection
credentials as a per-client lookup table).

Docs:
  https://developer.intuit.com/app/developer/qbo/docs
  Auth:    https://appcenter.intuit.com/connect/oauth2
  Token:   https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer_authorization_code
  API:     https://quickbooks.api.intuit.com/v3/company/<realm_id>/...
"""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote, urlencode

import requests

from .base import (
    AccountingAmbiguousError,
    AccountingAuthError,
    AccountingPreflightError,
    AccountingProviderError,
    BaseAccountingProvider,
    log_accounting_call,
    push_key_note,
)


logger = logging.getLogger('integrations.accounting.qbo')



def _qbo_literal(value) -> str:
    """Text for a single-quoted literal in a QBO query: backslash first, then
    the quote, so a trailing backslash cannot un-escape the closing quote."""
    return str(value).replace('\\', '\\\\').replace("'", "\\'")

class QuickBooksOnlineProvider(BaseAccountingProvider):
    provider_type = 'quickbooks_online'
    provider_name = 'QuickBooks Online'
    DEFAULT_BASE_URL = 'https://quickbooks.api.intuit.com'
    AUTHORIZE_URL = 'https://appcenter.intuit.com/connect/oauth2'
    TOKEN_URL = 'https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer_authorization_code'
    DEFAULT_SCOPES = ['com.intuit.quickbooks.accounting']

    # ---- OAuth ------------------------------------------------------------

    def build_authorize_url(self, state: str, redirect_uri: str) -> str:
        creds = self.credentials
        client_id = creds.get('client_id') or ''
        if not client_id:
            raise AccountingAuthError('client_id not configured for this connection')
        params = {
            'client_id': client_id,
            'response_type': 'code',
            'scope': ' '.join(self.DEFAULT_SCOPES),
            'redirect_uri': redirect_uri,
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
                headers={'Accept': 'application/json'},
                data={
                    'grant_type': 'authorization_code',
                    'code': code,
                    'redirect_uri': redirect_uri,
                },
                timeout=20,
            )
        except requests.RequestException as e:
            raise AccountingProviderError(f'QBO token exchange unreachable: {e}')
        if resp.status_code != 200:
            raise AccountingAuthError(f'QBO token exchange failed: {resp.status_code} {resp.text[:200]}')
        data = resp.json()
        self._save_tokens(
            access_token=data['access_token'],
            refresh_token=data.get('refresh_token'),
            expires_in=int(data.get('expires_in', 3600)),
            realm_id=realm_id or creds.get('realm_id') or '',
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
                headers={'Accept': 'application/json'},
                data={'grant_type': 'refresh_token', 'refresh_token': refresh_token},
                timeout=20,
            )
        except requests.RequestException as e:
            raise AccountingProviderError(f'QBO token refresh unreachable: {e}')
        if resp.status_code != 200:
            raise AccountingAuthError(f'QBO token refresh failed: {resp.status_code}')
        data = resp.json()
        self._save_tokens(
            access_token=data['access_token'],
            refresh_token=data.get('refresh_token') or refresh_token,
            expires_in=int(data.get('expires_in', 3600)),
        )
        return data['access_token']

    # ---- API surface ------------------------------------------------------

    def _api(self, method: str, path: str, **kwargs) -> requests.Response:
        """One QBO API call, with retry (Phase 44.4, v3.17.531).

        Previously a single attempt: a rate-limit response or a momentary 503
        surfaced as a hard failure, and for an invoice push that meant somebody
        had to notice and click the button again.
        """
        creds = self.credentials
        realm_id = creds.get('realm_id') or ''
        if not realm_id:
            raise AccountingAuthError('realm_id missing — re-run OAuth connect')
        url = f'{self.base_url}/v3/company/{realm_id}{path}'

        def send():
            token = self.refresh_access_token()
            headers = dict(kwargs.get('headers') or {})
            headers.setdefault('Authorization', f'Bearer {token}')
            headers.setdefault('Accept', 'application/json')
            if 'json' in kwargs:
                headers.setdefault('Content-Type', 'application/json')
            call_kwargs = {k: v for k, v in kwargs.items() if k != 'headers'}
            return self.session.request(method, url, headers=headers, timeout=30,
                                        **call_kwargs)

        def force_refresh():
            # Expire the cached token so the replay fetches a new one. A 401
            # after a successful refresh means the grant itself is gone, and
            # that needs a human — the second attempt will surface it.
            self.connection.update_credentials(expires_at=0)
            self.connection.save(update_fields=['encrypted_credentials',
                                                'updated_at'])

        return self._request_with_retry(send, method=method,
                                        on_auth_failure=force_refresh)

    # ---- Customers (Phase 44.1, v3.17.531) ---------------------------------

    def customer_payload(self, client_org) -> dict[str, Any]:
        """Everything QBO will accept, not just the name.

        Fields are omitted when blank rather than sent empty: QBO rejects some
        empty structures, and an absent key leaves any value already set on the
        provider side alone.
        """
        body: dict[str, Any] = {'DisplayName': client_org.name[:100]}
        if client_org.legal_name:
            body['CompanyName'] = client_org.legal_name[:100]
        if client_org.email:
            body['PrimaryEmailAddr'] = {'Address': client_org.email}
        if client_org.phone:
            body['PrimaryPhone'] = {'FreeFormNumber': client_org.phone[:30]}
        if client_org.website:
            body['WebAddr'] = {'URI': client_org.website}

        addr = {
            'Line1': client_org.street_address,
            'Line2': client_org.street_address_2,
            'City': client_org.city,
            'CountrySubDivisionCode': client_org.state,
            'PostalCode': client_org.postal_code,
            'Country': client_org.country,
        }
        addr = {k: v for k, v in addr.items() if v}
        if addr:
            body['BillAddr'] = addr

        if client_org.primary_contact_name:
            parts = client_org.primary_contact_name.split(None, 1)
            body['GivenName'] = parts[0][:25]
            if len(parts) > 1:
                body['FamilyName'] = parts[1][:25]
        return body

    def _find_customer_by_name(self, name: str):
        """Return (id, display_name) for an exact DisplayName match, else None."""
        from urllib.parse import quote
        # Escape single quotes — an apostrophe in a client name would otherwise
        # break the query, and this string is interpolated into QBO's SQL-ish
        # query language.
        safe = _qbo_literal(name)
        q = quote(f"select * from Customer where DisplayName = '{safe}'")
        resp = self._api('GET', f'/query?query={q}')
        if resp.status_code != 200:
            return None
        results = (resp.json().get('QueryResponse') or {}).get('Customer') or []
        if not results:
            return None
        return str(results[0]['Id']), results[0].get('DisplayName', '')

    def _ensure_customer(self, client_org) -> str:
        """Find, match or create the QBO customer for `client_org`.

        v3.17.531: reads and writes AccountingCustomerLink rather than a dict
        inside the encrypted credentials blob, and sends the full customer
        payload on create instead of a bare DisplayName.
        """
        link = self._link_for(client_org)
        if link:
            return link.provider_customer_id

        found = self._find_customer_by_name(client_org.name)
        if found:
            customer_id, display_name = found
            self._save_link(client_org, customer_id, source='matched',
                            display_name=display_name)
            return customer_id

        resp = self._api('POST', '/customer', json=self.customer_payload(client_org))
        if resp.status_code not in (200, 201):
            raise AccountingProviderError(
                f'QBO create-customer failed: {resp.status_code} {resp.text[:200]}')
        data = resp.json()['Customer']
        customer_id = str(data['Id'])
        self._save_link(client_org, customer_id, source='push',
                        display_name=data.get('DisplayName', ''))
        log_accounting_call(
            connection=self.connection, action='push_customer',
            resource_type='customer', resource_id=client_org.pk,
            external_id=customer_id, success=True,
            http_status=resp.status_code,
            request_summary=f'create {client_org.name}',
            response_summary=f'qbo_customer_id={customer_id}',
        )
        return customer_id

    def push_customer(self, client_org) -> dict[str, Any]:
        """Create the customer, or update an already-linked one.

        QBO updates are full-replace and require the current SyncToken, so an
        update reads the record first. A stale token means somebody edited the
        customer in QBO since; that surfaces as an error rather than silently
        overwriting their edit.
        """
        link = self._link_for(client_org)
        if link is None:
            try:
                customer_id = self._ensure_customer(client_org)
                return {'success': True, 'customer_id': customer_id, 'created': True}
            except Exception as exc:
                return {'success': False, 'error': str(exc)}

        read = self._api('GET', f'/customer/{link.provider_customer_id}')
        if read.status_code != 200:
            err = f'HTTP {read.status_code}: {read.text[:200]}'
            log_accounting_call(
                connection=self.connection, action='push_customer',
                resource_type='customer', resource_id=client_org.pk,
                external_id=link.provider_customer_id, success=False,
                http_status=read.status_code, error_message=err)
            return {'success': False, 'error': err}

        current = (read.json() or {}).get('Customer') or {}
        body = self.customer_payload(client_org)
        body['Id'] = link.provider_customer_id
        body['SyncToken'] = current.get('SyncToken', '0')
        body['sparse'] = True

        resp = self._api('POST', '/customer', json=body)
        if resp.status_code not in (200, 201):
            err = f'HTTP {resp.status_code}: {resp.text[:200]}'
            link.last_error = err[:500]
            link.save(update_fields=['last_error', 'updated_at'])
            log_accounting_call(
                connection=self.connection, action='push_customer',
                resource_type='customer', resource_id=client_org.pk,
                external_id=link.provider_customer_id, success=False,
                http_status=resp.status_code, error_message=err,
                response_summary=resp.text[:500])
            return {'success': False, 'error': err}

        from django.utils import timezone
        link.last_pushed_at = timezone.now()
        link.last_error = ''
        link.display_name = (resp.json().get('Customer') or {}).get(
            'DisplayName', link.display_name)[:255]
        link.save(update_fields=['last_pushed_at', 'last_error',
                                 'display_name', 'updated_at'])
        log_accounting_call(
            connection=self.connection, action='push_customer',
            resource_type='customer', resource_id=client_org.pk,
            external_id=link.provider_customer_id, success=True,
            http_status=resp.status_code,
            request_summary=f'update {client_org.name}')
        return {'success': True, 'customer_id': link.provider_customer_id,
                'created': False}

    def pull_customers(self, limit: int = 500) -> dict[str, Any]:
        """Import QBO customers and link them to organizations by exact name.

        Deliberately does NOT create organizations. A QBO customer with no
        matching org is reported as unmatched and left alone: inventing tenants
        from an accounting system is not a decision a sync job should make on
        its own.
        """
        from urllib.parse import quote
        from core.models import Organization

        linked, unmatched, already = 0, [], 0
        start_position, page = 1, 100
        while start_position <= limit:
            q = quote(f'select * from Customer startposition {start_position} '
                      f'maxresults {page}')
            resp = self._api('GET', f'/query?query={q}')
            if resp.status_code != 200:
                return {'success': False,
                        'error': f'HTTP {resp.status_code}: {resp.text[:200]}',
                        'linked': linked, 'unmatched': unmatched}
            rows = (resp.json().get('QueryResponse') or {}).get('Customer') or []
            if not rows:
                break

            for row in rows:
                name = (row.get('DisplayName') or '').strip()
                customer_id = str(row.get('Id') or '')
                if not name or not customer_id:
                    continue
                from integrations.models import AccountingCustomerLink
                if AccountingCustomerLink.objects.filter(
                        connection=self.connection,
                        provider_customer_id=customer_id).exists():
                    already += 1
                    continue
                org = Organization.objects.filter(name__iexact=name).first()
                if org is None:
                    unmatched.append(name)
                    continue
                try:
                    self._save_link(org, customer_id, source='pull',
                                    display_name=name)
                    linked += 1
                except AccountingProviderError:
                    unmatched.append(name)

            if len(rows) < page:
                break
            start_position += page

        log_accounting_call(
            connection=self.connection, action='pull_customers',
            resource_type='customer', success=True,
            request_summary=f'limit={limit}',
            response_summary=f'linked={linked} already={already} '
                             f'unmatched={len(unmatched)}')
        return {'success': True, 'linked': linked, 'already_linked': already,
                'unmatched': unmatched, 'error': None}

    def _item_ref_resolver(self):
        """Map a line's GL code to a QBO Item id.

        QBO's SalesItemLineDetail.ItemRef is an *Item* id; the income account
        is a property of the Item, so there is no AccountRef on a sales line.
        Before this, the line's GL account code was sent as the ItemRef, which
        names an Item that does not exist (QBO rejects the invoice) or, worse,
        an unrelated Item whose id happens to equal the code.

        Resolution: AccountingItemMapping for the code, else the connection's
        default_item_id. A coded line with neither is refused — guessing where
        revenue lands is not something to do silently. An uncoded line with no
        default keeps the old behaviour (no ItemRef; QBO applies its own
        default) so invoices that pushed fine before still do.
        """
        from integrations.models import AccountingItemMapping
        mapping = dict(AccountingItemMapping.objects.filter(
            connection=self.connection).values_list(
                'gl_account_code', 'provider_item_id'))
        default = (getattr(self.connection, 'default_item_id', '') or '').strip()

        def resolve(li):
            code = (getattr(li, 'gl_account_code', '') or '').strip()
            if code:
                item_id = mapping.get(code) or default
                if not item_id:
                    raise AccountingPreflightError(
                        f'Line "{li.description[:60]}" has GL code {code}, which '
                        f'has no QuickBooks item mapping on connection '
                        f'"{self.connection.name}", and the connection has no '
                        f'default item. Map the GL code to a QuickBooks Item '
                        f'(or set a default item) on the connection, then push '
                        f'again.')
                return item_id
            return default or None
        return resolve

    def _sales_lines(self, invoice, *, credit=False):
        """QBO SalesItemLineDetail lines, with the 71.5 tax code per line.

        A credit memo's local lines are negative (that is how it reduces the
        client's balance here); a QBO CreditMemo takes positive amounts, so
        `credit=True` sends their absolute values.
        """
        resolve = self._item_ref_resolver()
        tax = self.tax_mapping(invoice)
        tax_lines = (tax or {}).get('lines') or {}

        def _n(v):
            v = float(v)
            return abs(v) if credit else v

        def _line(li):
            detail = {
                'Qty': abs(float(li.quantity)) if credit else float(li.quantity),
                'UnitPrice': _n(li.unit_price),
            }
            item_id = resolve(li)
            if item_id:
                detail['ItemRef'] = {'value': str(item_id)}
            code = (tax_lines.get(li.pk) or {}).get('tax_code')
            if tax is not None and code:
                detail['TaxCodeRef'] = {'value': str(code)}
            return {
                'DetailType': 'SalesItemLineDetail',
                'Amount': _n(li.line_total),
                'Description': li.description[:1000],
                'SalesItemLineDetail': detail,
            }
        lines = [_line(li) for li in invoice.line_items.all()]
        txn_tax = None
        if tax is not None and tax.get('send_tax') and tax.get('total_tax') is not None:
            # The amount the customer was billed, so QBO records it rather
            # than recalculating (docs/TAX.md).
            total_tax = float(tax['total_tax'])
            txn_tax = {'TotalTax': abs(total_tax) if credit else total_tax}
        return lines, txn_tax

    def _build_invoice_body(self, invoice, customer_id, idempotency_key=None):
        lines, txn_tax = self._sales_lines(invoice)
        body = {
            'CustomerRef': {'value': customer_id},
            'Line': lines,
            'TxnDate': invoice.invoice_date.isoformat() if invoice.invoice_date else None,
            'DueDate': invoice.due_date.isoformat() if invoice.due_date else None,
            'CustomerMemo': {'value': (invoice.notes or invoice.title or '')[:1000]},
            'TxnTaxDetail': txn_tax,
        }
        if idempotency_key:
            # DocNumber (max 21) carries our invoice number; PrivateNote (not
            # shown to the customer) carries the push key reconciliation
            # searches for.
            if invoice.invoice_number:
                body['DocNumber'] = invoice.invoice_number[:21]
            body['PrivateNote'] = push_key_note(idempotency_key)[:4000]
        return {k: v for k, v in body.items() if v is not None}

    def push_invoice(self, invoice, *, idempotency_key=None, request_id=None) -> dict[str, Any]:
        """Create the invoice in QBO.

        Returns {'success': bool, 'invoice_id', 'error', 'ambiguous': bool,
        'preflight': bool}. `ambiguous` means the invoice may exist in QBO even
        though we have no id (timeout / 5xx) — the caller must reconcile before
        any retry. Callers go through integrations.services.invoice_push, which
        supplies the keys and records the attempt.
        """
        from django.utils import timezone

        def _fail(err, *, http_status=None, ambiguous=False, preflight=False,
                  response_summary='', action='push_invoice'):
            invoice.last_push_error = str(err)[:500]
            invoice.save(update_fields=['last_push_error', 'updated_at'])
            log_accounting_call(
                connection=self.connection, action=action,
                resource_type='invoice', resource_id=invoice.pk,
                success=False, http_status=http_status, error_message=str(err),
                request_summary=f'invoice={invoice.invoice_number} key={idempotency_key or "-"}',
                response_summary=response_summary,
            )
            return {'success': False, 'error': str(err), 'ambiguous': ambiguous,
                    'preflight': preflight}

        # Item mapping first: a refusal must happen before anything (even a
        # customer) is written provider-side.
        try:
            resolve = self._item_ref_resolver()
            for li in invoice.line_items.all():
                resolve(li)
        except AccountingPreflightError as exc:
            return _fail(exc, preflight=True, action='push_refused')

        try:
            customer_id = self._ensure_customer(invoice.client_org)
        except Exception as exc:
            # No invoice has been sent yet, so this is a definite failure.
            return _fail(exc)

        try:
            body = self._build_invoice_body(invoice, customer_id, idempotency_key)
        except AccountingPreflightError as exc:
            return _fail(exc, preflight=True, action='push_refused')

        path = '/invoice'
        if request_id:
            # QBO request-id idempotency: a replay with the same requestid
            # returns the original response instead of creating again.
            path = f'/invoice?requestid={quote(str(request_id))}'
        try:
            resp = self._api('POST', path, json=body)
        except AccountingAmbiguousError as exc:
            return _fail(exc, ambiguous=True)
        if resp.status_code not in (200, 201):
            err = f'HTTP {resp.status_code}: {resp.text[:500]}'
            return _fail(err, http_status=resp.status_code,
                         ambiguous=resp.status_code >= 500,
                         response_summary=resp.text[:500])

        try:
            data = resp.json().get('Invoice') or {}
        except Exception as exc:
            return _fail(f'unreadable QBO response: {exc}',
                         http_status=resp.status_code, ambiguous=True)
        if not data.get('Id'):
            return _fail('QBO returned no invoice Id',
                         http_status=resp.status_code, ambiguous=True)
        invoice.accounting_provider = self.provider_type
        invoice.accounting_external_id = str(data.get('Id') or '')
        invoice.pushed_to_accounting_at = timezone.now()
        invoice.last_push_error = ''
        # Phase 27 v4 (v3.17.267): capture QBO-side tax for reconciliation
        try:
            from decimal import Decimal as _D
            qbo_tax = (data.get('TxnTaxDetail') or {}).get('TotalTax')
            if qbo_tax is not None:
                invoice.provider_tax_amount = _D(str(qbo_tax))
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
            request_summary=f'invoice={invoice.invoice_number} lines={len(body.get("Line", []))} key={idempotency_key or "-"}',
            response_summary=f'qbo_id={invoice.accounting_external_id}',
        )
        return {'success': True, 'invoice_id': invoice.accounting_external_id}

    def find_invoice_by_key(self, invoice, key: str) -> dict[str, Any]:
        """Look for a live QBO invoice carrying our push key.

        PrivateNote is not queryable, so candidates are narrowed by DocNumber
        (we set it to our invoice number) and, when the customer is linked, by
        customer + transaction date (in case the company's numbering overrode
        DocNumber). A candidate matches only when its PrivateNote holds the
        key. Voided invoices are ignored. Any failed query means absence is
        unconfirmed -> 'error'.
        """
        from urllib.parse import quote as _q
        queries = []
        if invoice.invoice_number:
            doc = _qbo_literal(invoice.invoice_number[:21])
            queries.append(f"select * from Invoice where DocNumber = '{doc}'")
        link = self._link_for(invoice.client_org)
        if link is not None and invoice.invoice_date:
            cid = _qbo_literal(str(link.provider_customer_id))
            queries.append(
                f"select * from Invoice where CustomerRef = '{cid}' "
                f"and TxnDate = '{invoice.invoice_date.isoformat()}'")
        if not queries:
            return {'status': 'error', 'external_id': '', 'data': {},
                    'error': 'nothing to search QBO by'}

        found = None
        for q in queries:
            try:
                resp = self._api('GET', f'/query?query={_q(q)}')
            except AccountingProviderError as exc:
                return self._reconcile_logged(invoice, key, 'error', error=str(exc))
            if resp.status_code != 200:
                return self._reconcile_logged(
                    invoice, key, 'error', http_status=resp.status_code,
                    error=f'HTTP {resp.status_code}: {resp.text[:200]}')
            rows = (resp.json().get('QueryResponse') or {}).get('Invoice') or []
            for row in rows:
                note = str(row.get('PrivateNote') or '')
                if key not in note:
                    continue
                if note.upper().startswith('VOIDED'):
                    continue
                found = row
                break
            if found:
                break
        if found:
            return self._reconcile_logged(invoice, key, 'found',
                                          external_id=str(found.get('Id') or ''),
                                          data=found)
        return self._reconcile_logged(invoice, key, 'absent')

    def record_payment(self, payment, *, request_id=None) -> dict[str, Any]:
        invoice = payment.invoice
        if not invoice.accounting_external_id:
            return {'skipped': True, 'reason': 'invoice not yet pushed'}
        # v3.17.531: reads the link row, not the credentials blob.
        link = self._link_for(invoice.client_org)
        if link is None:
            return {'skipped': True, 'reason': 'customer not mapped'}
        customer_id = link.provider_customer_id
        body = {
            'CustomerRef': {'value': customer_id},
            'TotalAmt': float(payment.amount),
            'TxnDate': payment.paid_on.isoformat(),
            'Line': [{
                'Amount': float(payment.amount),
                'LinkedTxn': [{
                    'TxnId': invoice.accounting_external_id,
                    'TxnType': 'Invoice',
                }],
            }],
        }
        if payment.reference:
            body['PaymentRefNum'] = payment.reference[:21]
        path = '/payment'
        if request_id:
            path = f'/payment?requestid={quote(str(request_id))}'
        try:
            resp = self._api('POST', path, json=body)
        except AccountingProviderError as exc:
            log_accounting_call(
                connection=self.connection, action='record_payment',
                resource_type='payment', resource_id=payment.pk,
                success=False, error_message=str(exc),
                request_summary=f'payment={payment.pk} amount={payment.amount} invoice={invoice.invoice_number}',
            )
            return {'success': False, 'error': str(exc),
                    'ambiguous': isinstance(exc, AccountingAmbiguousError)}
        if resp.status_code not in (200, 201):
            err = f'HTTP {resp.status_code}: {resp.text[:200]}'
            log_accounting_call(
                connection=self.connection, action='record_payment',
                resource_type='payment', resource_id=payment.pk,
                success=False, http_status=resp.status_code,
                error_message=err,
                request_summary=f'payment={payment.pk} amount={payment.amount} invoice={invoice.invoice_number}',
                response_summary=resp.text[:500],
            )
            return {'success': False, 'error': err, 'http_status': resp.status_code,
                    'ambiguous': resp.status_code >= 500}
        ext_id = resp.json().get('Payment', {}).get('Id') or ''
        log_accounting_call(
            connection=self.connection, action='record_payment',
            resource_type='payment', resource_id=payment.pk,
            external_id=str(ext_id),
            success=True, http_status=resp.status_code,
            request_summary=f'payment={payment.pk} amount={payment.amount} invoice={invoice.invoice_number}',
            response_summary=f'qbo_payment_id={ext_id}',
        )
        return {'success': True, 'payment_id': ext_id}

    # ---- Phase 71.4: update, void, credit memo, refund ---------------------

    def _write(self, action, path, body, *, resource_type, resource_id, summary,
               entity, request_id=None):
        """POST one write and normalise the outcome. Returns
        (result_dict, response_entity_or_None)."""
        if request_id:
            sep = '&' if '?' in path else '?'
            path = f'{path}{sep}requestid={quote(str(request_id))}'
        try:
            resp = self._api('POST', path, json=body)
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
            data = (resp.json() or {}).get(entity) or {}
        except Exception:
            data = {}
        log_accounting_call(connection=self.connection, action=action,
                            resource_type=resource_type, resource_id=resource_id,
                            external_id=str(data.get('Id') or ''), success=True,
                            http_status=resp.status_code, request_summary=summary,
                            response_summary=f'qbo_id={data.get("Id") or "?"}')
        return {'success': True, 'error': '', 'http_status': resp.status_code,
                'external_id': str(data.get('Id') or '')}, data

    def _read_invoice_row(self, external_id):
        resp = self._api('GET', f'/invoice/{external_id}')
        if resp.status_code != 200:
            return None, f'HTTP {resp.status_code}: {resp.text[:200]}'
        return (resp.json() or {}).get('Invoice') or {}, ''

    def update_invoice(self, invoice, *, request_id=None) -> dict[str, Any]:
        """Replace the lines, dates and tax of an invoice already in QBO.

        QBO updates need the current SyncToken, so the invoice is read first;
        the write is a sparse update, which leaves the push key (PrivateNote)
        and DocNumber alone. A voided QBO invoice is never revived.
        """
        if not invoice.accounting_external_id:
            return {'success': False, 'preflight': True, 'error': 'invoice not pushed yet'}
        try:
            current, err = self._read_invoice_row(invoice.accounting_external_id)
        except AccountingProviderError as exc:
            return {'success': False, 'error': str(exc)}
        if current is None:
            return {'success': False, 'error': err}
        if str(current.get('PrivateNote') or '').upper().startswith('VOIDED'):
            return {'success': False, 'preflight': True,
                    'error': f'Invoice {invoice.accounting_external_id} is voided in QuickBooks Online; not updated.'}
        try:
            lines, txn_tax = self._sales_lines(invoice)
        except AccountingPreflightError as exc:
            return {'success': False, 'preflight': True, 'error': str(exc)}
        body = {
            'Id': invoice.accounting_external_id,
            'SyncToken': current.get('SyncToken', '0'),
            'sparse': True,
            'Line': lines,
            'TxnDate': invoice.invoice_date.isoformat() if invoice.invoice_date else None,
            'DueDate': invoice.due_date.isoformat() if invoice.due_date else None,
            'TxnTaxDetail': txn_tax,
        }
        body = {k: v for k, v in body.items() if v is not None}
        result, _data = self._write(
            'update_invoice', '/invoice', body, resource_type='invoice',
            resource_id=invoice.pk, entity='Invoice', request_id=request_id,
            summary=f'update invoice={invoice.invoice_number} id={invoice.accounting_external_id}')
        return result

    def void_invoice(self, invoice, *, request_id=None) -> dict[str, Any]:
        """Void the QBO copy. Already voided counts as done (a retry after an
        unconfirmed void must not fail)."""
        if not invoice.accounting_external_id:
            return {'success': True, 'skipped': True, 'error': '',
                    'note': 'never pushed; nothing to void'}
        try:
            current, err = self._read_invoice_row(invoice.accounting_external_id)
        except AccountingProviderError as exc:
            return {'success': False, 'error': str(exc)}
        if current is None:
            if err.startswith('HTTP 404') or 'Object Not Found' in err:
                return {'success': True, 'skipped': True, 'error': '',
                        'note': 'not found in QuickBooks Online (deleted there)'}
            return {'success': False, 'error': err}
        if str(current.get('PrivateNote') or '').upper().startswith('VOIDED'):
            return {'success': True, 'skipped': True, 'error': '', 'note': 'already voided'}
        body = {'Id': invoice.accounting_external_id,
                'SyncToken': current.get('SyncToken', '0')}
        result, _ = self._write(
            'void_invoice', '/invoice?operation=void', body, resource_type='invoice',
            resource_id=invoice.pk, entity='Invoice', request_id=request_id,
            summary=f'void invoice={invoice.invoice_number} id={invoice.accounting_external_id}')
        return result

    def push_credit_memo(self, memo, *, idempotency_key, request_id) -> dict[str, Any]:
        """Create a QBO CreditMemo for a local credit memo, then apply it to the
        invoice it credits (when that invoice is in QBO and still has a
        balance). The application is a zero-amount Payment linking both, the
        way QBO records a credit applied to an invoice."""
        if memo.accounting_external_id:
            return {'success': True, 'skipped': True, 'external_id': memo.accounting_external_id,
                    'note': 'already pushed'}
        try:
            lines, txn_tax = self._sales_lines(memo, credit=True)
        except AccountingPreflightError as exc:
            return {'success': False, 'preflight': True, 'error': str(exc)}
        try:
            customer_id = self._ensure_customer(memo.client_org)
        except Exception as exc:
            return {'success': False, 'error': str(exc)}
        source = memo.credits_invoice
        note = push_key_note(idempotency_key)
        if source is not None:
            note += f' credits {source.invoice_number}'
        body = {
            'CustomerRef': {'value': customer_id},
            'Line': lines,
            'TxnDate': memo.invoice_date.isoformat() if memo.invoice_date else None,
            'DocNumber': (memo.invoice_number or '')[:21] or None,
            'PrivateNote': note[:4000],
            'CustomerMemo': {'value': (memo.description or memo.title or '')[:1000]},
            'TxnTaxDetail': txn_tax,
        }
        body = {k: v for k, v in body.items() if v is not None}
        result, data = self._write(
            'push_credit_memo', '/creditmemo', body, resource_type='invoice',
            resource_id=memo.pk, entity='CreditMemo', request_id=request_id,
            summary=f'credit memo={memo.invoice_number} key={idempotency_key}')
        if not result.get('success'):
            return result
        ext = result.get('external_id') or ''
        if not ext:
            return {'success': False, 'ambiguous': True, 'error': 'QBO returned no CreditMemo Id'}
        self._adopt_memo(memo, ext)
        result['note'] = self._apply_credit(memo, source, ext, data, request_id)
        return result

    def _apply_credit(self, memo, source, memo_ext, data, request_id):
        from decimal import Decimal as _D
        if source is None or not source.accounting_external_id:
            return 'credit left on the customer account (source invoice not in QuickBooks Online)'
        try:
            fetched = self.fetch_invoice(source.accounting_external_id)
        except AccountingProviderError as exc:
            return f'credit created; could not read the source invoice to apply it ({exc})'
        if not fetched.get('success'):
            return f'credit created; source invoice unreadable ({fetched.get("error")})'
        balance = fetched['invoice']['balance']
        amount = min(abs(_D(str(memo.total or 0))), balance)
        if amount <= 0:
            return 'credit left on the customer account (source invoice has no balance)'
        link = self._link_for(memo.client_org)
        body = {
            'CustomerRef': {'value': link.provider_customer_id if link else ''},
            'TotalAmt': 0,
            'Line': [
                {'Amount': float(amount), 'LinkedTxn': [
                    {'TxnId': source.accounting_external_id, 'TxnType': 'Invoice'}]},
                {'Amount': float(amount), 'LinkedTxn': [
                    {'TxnId': memo_ext, 'TxnType': 'CreditMemo'}]},
            ],
        }
        result, _ = self._write(
            'push_credit_memo', '/payment', body, resource_type='invoice',
            resource_id=memo.pk, entity='Payment',
            request_id=f'{request_id}-apply' if request_id else None,
            summary=f'apply credit memo={memo.invoice_number} to {source.invoice_number} amount={amount}')
        if result.get('success'):
            return f'applied {amount} to {source.invoice_number}'
        return f'credit created but not applied to {source.invoice_number}: {result.get("error")}'

    def find_credit_memo_by_key(self, memo, key: str) -> dict[str, Any]:
        from urllib.parse import quote as _q
        if not memo.invoice_number:
            return {'status': 'error', 'external_id': '', 'data': {}, 'error': 'no number to search by'}
        doc = _qbo_literal(memo.invoice_number[:21])
        try:
            resp = self._api('GET', '/query?query=' + _q(
                f"select * from CreditMemo where DocNumber = '{doc}'"))
        except AccountingProviderError as exc:
            return {'status': 'error', 'external_id': '', 'data': {}, 'error': str(exc)}
        if resp.status_code != 200:
            return {'status': 'error', 'external_id': '', 'data': {},
                    'error': f'HTTP {resp.status_code}: {resp.text[:200]}'}
        for row in (resp.json().get('QueryResponse') or {}).get('CreditMemo') or []:
            if key in str(row.get('PrivateNote') or ''):
                return {'status': 'found', 'external_id': str(row.get('Id') or ''),
                        'data': row, 'error': ''}
        return {'status': 'absent', 'external_id': '', 'data': {}, 'error': ''}

    def record_refund(self, payment, *, idempotency_key, request_id,
                      state=None) -> dict[str, Any]:
        """Money returned to the customer (a gateway refund or a lost
        dispute): a QBO RefundReceipt, paid from the connection's payment
        account and booked against the default item. Both must be configured;
        nothing is guessed."""
        from decimal import Decimal as _D
        invoice = payment.invoice
        item_id = (self.connection.default_item_id or '').strip()
        account = (self.connection.payment_account_code or '').strip()
        if not item_id or not account:
            return {'success': False, 'preflight': True,
                    'error': (f'Refunds to QuickBooks Online need a default item and a payment '
                              f'account id on connection "{self.connection.name}".')}
        try:
            customer_id = self._ensure_customer(invoice.client_org)
        except Exception as exc:
            return {'success': False, 'error': str(exc)}
        amount = abs(_D(str(payment.amount)))
        body = {
            'CustomerRef': {'value': customer_id},
            'TxnDate': payment.paid_on.isoformat(),
            'DepositToAccountRef': {'value': account},
            'PrivateNote': f'{push_key_note(idempotency_key)} refund for {invoice.invoice_number}'[:4000],
            'Line': [{
                'DetailType': 'SalesItemLineDetail',
                'Amount': float(amount),
                'Description': (payment.notes or f'Refund for {invoice.invoice_number}')[:1000],
                'SalesItemLineDetail': {'ItemRef': {'value': item_id},
                                        'Qty': 1, 'UnitPrice': float(amount)},
            }],
        }
        if payment.reference:
            body['PaymentRefNum'] = payment.reference[:21]
        result, _ = self._write(
            'record_refund', '/refundreceipt', body, resource_type='payment',
            resource_id=payment.pk, entity='RefundReceipt', request_id=request_id,
            summary=f'refund payment={payment.pk} amount={amount} invoice={invoice.invoice_number}')
        return result

    # ---- Real pull (Phase 44.2, v3.17.531) ---------------------------------

    def fetch_payments(self, since=None, limit: int = 500) -> dict[str, Any]:
        """Read QBO Payment records, with the invoices each one settles.

        This is what "bidirectional payment sync" was supposed to mean. The
        v3.17.280 implementation never looked at a Payment at all — it polled an
        invoice's Balance and, when that hit zero, wrote a local payment for the
        whole outstanding amount dated today with method 'other'. That could not
        see a partial payment (a non-zero balance was skipped entirely), could
        not report the real payment date, method or reference, and had no id to
        make a re-run idempotent.

        Each returned payment carries `invoice_external_ids`, taken from
        LinkedTxn, so a payment spanning several invoices is allocated rather
        than dropped.
        """
        from decimal import Decimal as _D
        from urllib.parse import quote

        clauses = []
        if since is not None:
            # QBO wants an ISO timestamp; MetaData.LastUpdatedTime is the field
            # that moves when a payment is edited or voided, not just created.
            clauses.append(f"MetaData.LastUpdatedTime > '{since.isoformat()}'")
        where = (' where ' + ' and '.join(clauses)) if clauses else ''

        payments, start_position, page = [], 1, 100
        while len(payments) < limit:
            q = quote(f'select * from Payment{where} '
                      f'startposition {start_position} maxresults {page}')
            resp = self._api('GET', f'/query?query={q}')
            if resp.status_code != 200:
                return {'success': False,
                        'error': f'HTTP {resp.status_code}: {resp.text[:200]}',
                        'payments': payments}
            rows = (resp.json().get('QueryResponse') or {}).get('Payment') or []
            if not rows:
                break

            for row in rows:
                linked = []
                for line in row.get('Line') or []:
                    for txn in line.get('LinkedTxn') or []:
                        if txn.get('TxnType') == 'Invoice' and txn.get('TxnId'):
                            linked.append(str(txn['TxnId']))
                payments.append({
                    'external_id': str(row.get('Id') or ''),
                    'amount': _D(str(row.get('TotalAmt') or '0')),
                    'txn_date': row.get('TxnDate'),
                    'reference': (row.get('PaymentRefNum') or '')[:120],
                    'invoice_external_ids': linked,
                    # QBO marks a voided payment by zeroing it and stamping the
                    # memo; there is no dedicated status field to read.
                    'voided': str(row.get('PrivateNote') or '').upper().startswith('VOIDED'),
                })

            if len(rows) < page:
                break
            start_position += page

        return {'success': True, 'payments': payments[:limit], 'error': None}

    def fetch_invoice(self, external_id: str) -> dict[str, Any]:
        """The whole invoice, not just its balance."""
        from decimal import Decimal as _D
        resp = self._api('GET', f'/invoice/{external_id}')
        if resp.status_code != 200:
            return {'success': False,
                    'error': f'HTTP {resp.status_code}: {resp.text[:200]}',
                    'invoice': None}
        data = (resp.json() or {}).get('Invoice') or {}
        return {
            'success': True,
            'error': None,
            'invoice': {
                'external_id': str(data.get('Id') or ''),
                'balance': _D(str(data.get('Balance', '0'))),
                'total': _D(str(data.get('TotalAmt', '0'))),
                'txn_date': data.get('TxnDate'),
                'due_date': data.get('DueDate'),
                'doc_number': data.get('DocNumber') or '',
                # A deleted QBO invoice 404s; a voided one survives with zero
                # total and a VOIDED memo.
                'voided': str(data.get('PrivateNote') or '').upper().startswith('VOIDED'),
            },
        }

    def poll_invoice_balance(self, invoice):
        """Phase 27 v8 (v3.17.280): GET /invoice/<id> and pull `Balance`."""
        from decimal import Decimal as _D
        if not invoice.accounting_external_id:
            return {'success': False, 'error': 'invoice not pushed yet',
                    'balance': None, 'status': None}
        resp = self._api('GET', f'/invoice/{invoice.accounting_external_id}')
        if resp.status_code != 200:
            return {'success': False,
                    'error': f'HTTP {resp.status_code}: {resp.text[:200]}',
                    'balance': None, 'status': None}
        data = (resp.json() or {}).get('Invoice') or {}
        balance = data.get('Balance')
        if balance is None:
            return {'success': False, 'error': 'no Balance in QBO response',
                    'balance': None, 'status': None}
        return {
            'success': True,
            'balance': _D(str(balance)),
            'status': 'paid' if _D(str(balance)) == 0 else 'open',
            'error': None,
        }

    # ---- 73.7: vendor bills (accounts payable) -------------------------------

    def _ensure_vendor(self, name: str) -> str:
        """The QBO Vendor for `name`: an exact DisplayName match, else a new one."""
        safe = _qbo_literal(name[:100])
        resp = self._api('GET', '/query?query=' + quote(f"select * from Vendor where DisplayName = '{safe}'"))
        if resp.status_code == 200:
            rows = (resp.json().get('QueryResponse') or {}).get('Vendor') or []
            if rows:
                return str(rows[0]['Id'])
        resp = self._api('POST', '/vendor', json={'DisplayName': name[:100]})
        if resp.status_code not in (200, 201):
            raise AccountingProviderError(f'QBO create-vendor failed: {resp.status_code} {resp.text[:200]}')
        return str(resp.json()['Vendor']['Id'])

    def _vendor_bill_body(self, bill, rows, vendor_id, idempotency_key):
        body = {
            'VendorRef': {'value': vendor_id},
            'Line': [{'DetailType': 'AccountBasedExpenseLineDetail', 'Amount': float(r['amount']),
                      'Description': r['description'],
                      'AccountBasedExpenseLineDetail': {'AccountRef': {'value': str(r['account'])}}}
                     for r in rows],
            'TxnDate': bill.bill_date.isoformat() if bill.bill_date else None,
            'DueDate': bill.due_date.isoformat() if bill.due_date else None,
            'DocNumber': (bill.vendor_invoice_number or '')[:21] or None,
            'PrivateNote': f'{push_key_note(idempotency_key)} {bill.po.po_number}'[:4000],
        }
        return {k: v for k, v in body.items() if v is not None}

    def push_vendor_bill(self, bill, *, idempotency_key, request_id) -> dict[str, Any]:
        """An approved vendor bill as a QBO Bill (AccountBasedExpenseLineDetail
        lines). DocNumber carries the vendor's invoice number, PrivateNote the
        push key find_vendor_bill_by_key searches for before a retry."""
        if bill.accounting_external_id:
            return {'success': True, 'skipped': True, 'external_id': bill.accounting_external_id,
                    'note': 'already pushed'}
        try:
            rows = self.vendor_bill_rows(bill)
            vendor_id = self._ensure_vendor(bill.vendor_name)
        except AccountingPreflightError as exc:
            return {'success': False, 'preflight': True, 'error': str(exc)}
        except AccountingProviderError as exc:
            return {'success': False, 'error': str(exc)}
        result, _data = self._write(
            'push_vendor_bill', '/bill', self._vendor_bill_body(bill, rows, vendor_id, idempotency_key),
            resource_type='vendor_bill', resource_id=bill.pk, entity='Bill', request_id=request_id,
            summary=f'vendor bill={bill.vendor_invoice_number} po={bill.po.po_number} key={idempotency_key}')
        if result.get('success') and not result.get('external_id'):
            return {'success': False, 'ambiguous': True, 'error': 'QBO returned no Bill Id'}
        return result

    def find_vendor_bill_by_key(self, bill, key: str) -> dict[str, Any]:
        if not bill.vendor_invoice_number:
            return {'status': 'error', 'external_id': '', 'data': {}, 'error': 'no number to search by'}
        doc = _qbo_literal(bill.vendor_invoice_number[:21])
        try:
            resp = self._api('GET', '/query?query=' + quote(f"select * from Bill where DocNumber = '{doc}'"))
        except AccountingProviderError as exc:
            return {'status': 'error', 'external_id': '', 'data': {}, 'error': str(exc)}
        if resp.status_code != 200:
            return {'status': 'error', 'external_id': '', 'data': {},
                    'error': f'HTTP {resp.status_code}: {resp.text[:200]}'}
        for row in (resp.json().get('QueryResponse') or {}).get('Bill') or []:
            if key in str(row.get('PrivateNote') or ''):
                return {'status': 'found', 'external_id': str(row.get('Id') or ''), 'data': row, 'error': ''}
        return {'status': 'absent', 'external_id': '', 'data': {}, 'error': ''}

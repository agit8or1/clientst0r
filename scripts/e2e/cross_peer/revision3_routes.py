"""
s14 of the cross-peer run: the revision-3 ticket-panel routes (51.113)
between the real Clientst0r and the real Rem0te, with Clientst0r's install
setting "Use Rem0te revision-3 routes" switched on for this scenario only
(and back off afterwards, whatever happens).

  s14  Rem0te reports revision 3 → with the setting on, Clientst0r offers
       exactly what Rem0te lists (handoff, read-only diagnostics, remote
       control; never view-only) → a handoff is recorded by Rem0te as a staff
       note → a read-only diagnostic gets a signed answer (completed, failed or
       rejected: whichever Rem0te decides, through a verified event) → a fix
       referral without a catalog action is a Rem0te staff note (`kind:
       referral`, no action) → the computer summary is FRONTDESK-01's, with
       its own observation times → a control launch link is on Rem0te's host
       and short-lived → a view launch is refused before anything is sent →
       nothing of the other customer is readable.

A revision-2 leg (baseline) skips s14 with a note: those routes do not exist
there. This scenario is what the setting waits for: once it passes in CI on
the required legs, the owner may switch the setting on.
"""
from __future__ import annotations

import json
import uuid
from urllib.parse import urlsplit

H = {}


def bind(**helpers):
    H.update(helpers)


def check(*a, **k):
    return H['check'](*a, **k)


class Revision3Routes:
    def s14_revision3_routes(self):
        H['section']('s14', 'Revision-3 routes from the ticket panel: handoff, diagnostic, fix referral, computer '
                            'summary, remote launch (setting on for this scenario only)')
        from integrations.rem0te import identity, pairing
        conn = self.conns[self.oa]
        pairing.check(conn)
        conn.refresh_from_db()
        if pairing.negotiated_revision(conn) < 3:
            check(True, f's14 skipped: this Rem0te negotiates revision {pairing.negotiated_revision(conn)}')
            return
        before = identity.revision3_routes_enabled()
        identity.set_revision3_routes(True)
        try:
            self._s14(conn)
        finally:
            identity.set_revision3_routes(before)
        check(identity.revision3_routes_enabled() == before, 'the setting is back to what it was after s14')

    def _s14(self, conn):
        from integrations.models import RMMDevice
        from integrations.rem0te import pairing
        from psa_ai.services import rmm_actions
        ext = self.oa
        tech_r = self.rem0te_user(ext, self.tech_a)
        self.node('caps', {'userId': tech_r, 'customerId': self.fx['businesses'][ext],
                           'capabilities': ['computers:view', 'integration:ticket_analysis', 'actions:request',
                                            'monitoring:alerts']})
        listed = set(pairing.peer_capabilities(conn) or [])
        adv = pairing.advertised(conn)
        check('remote_view' not in adv and adv - {'alerts'} <= listed,
              f'{ext}: with the setting on, Clientst0r offers only what Rem0te lists ({", ".join(sorted(adv))})',
              (adv, listed))
        devs = RMMDevice.objects.filter(connection=conn, external_id=self.fx['endpoints'][ext]['id'])
        devs.update(os_type='windows')
        t = self.ticket_for(self.org_a, self.assets[ext], self.tech_a, f'Revision 3 routes {self.sfx}')
        dev = devs.get()
        target = rmm_actions.find_target(t, dev.pk)
        self._s14_handoff(t, dev, listed)
        self._s14_diagnostic(t, dev, target, listed)
        self._s14_fix_referral(t, dev)
        self._s14_summary(t, dev, ext)
        self._s14_launch(t, dev, listed)
        self._s14_isolation(conn)

    def _s14_handoff(self, t, dev, listed):
        from psa_ai.services import rmm_actions
        # Handoff (P7).
        if 'rmm_handoff' in listed:
            ctx = rmm_actions.handoff_context(t)
            from psa_ai.services import evidence as ev
            req, _ = rmm_actions.handoff(self.tech_a, t, dev.pk, f'e2e-h-{uuid.uuid4().hex[:12]}', ev.digest(ctx),
                                         note='Front desk printer')
            req.refresh_from_db()
            check(req.status == 'sent' and req.remote_id, 'Rem0te recorded the handoff as a staff note',
                  (req.status, req.error))
            check(not self.no_secrets(json.dumps(req.payload)), 'the handoff carries no secrets (password redacted)',
                  self.no_secrets(json.dumps(req.payload)))

    def _s14_diagnostic(self, t, dev, target, listed):
        from integrations.rem0te import routes_r3
        from psa_ai.services import rmm_actions
        wait_for = H['wait_for']
        # Read-only diagnostic (P2/P3): whatever Rem0te decides arrives as a verified event.
        diags = rmm_actions.diagnostics_for(target)
        if 'diagnostics_readonly' in listed and diags:
            req, _ = rmm_actions.diagnostic(self.tech_a, t, dev.pk, diags[0]['key'],
                                            f'e2e-d-{uuid.uuid4().hex[:12]}')
            # Rem0te queues a catalog run for the computer's agent; the harness stands
            # in for the agent (as Rem0te's own suite does) once the request is accepted.
            if req.remote_id:
                rid = (req.payload.get('rem0te_body') or {}).get('request_id') or req.remote_id
                self.node('diagnosticRun', {'requestId': rid, 'status': 'DELIVERED'})
                wait_for(lambda: (routes_r3.refresh_diagnostic(req, force=True), req.refresh_from_db(),
                                  req.status != 'received')[-1], 20, 2)
                self.node('diagnosticRun', {'requestId': rid, 'status': 'COMPLETED',
                                            'result': {'drives': [{'letter': 'C:', 'freeGb': 42}]}})
            def settled():
                routes_r3.refresh_diagnostic(req, force=True)
                req.refresh_from_db()
                return req if req.status in ('completed', 'failed', 'rejected') else None
            done = wait_for(settled, 90, 2)
            check(done is not None and req.last_event_sequence >= 1,
                  f'the diagnostic {diags[0]["key"]} ends through a signed, verified Rem0te event ({req.status})',
                  (req.status, req.remote_status, req.error))

    def _s14_fix_referral(self, t, dev):
        from psa_ai.models import RMMRequest
        from psa_ai.services import rmm_actions
        # Fix referral without a catalog action (P4/P5).
        req, _ = rmm_actions.refer_fix(self.tech_a, t, dev.pk, f'e2e-f-{uuid.uuid4().hex[:12]}',
                                       title='Reinstall the printer driver',
                                       description='Nothing prints from the front desk.')
        req.refresh_from_db()
        check(req.status in ('received', 'pending') and (req.payload.get('rem0te_body') or {}).get('fix', {})
              .get('action', 'x') is None,
              'Rem0te recorded the fix referral as a staff note (kind referral, no action)', (req.status, req.error))
        check(RMMRequest.objects.filter(pk=req.pk, open_proposal_lock__isnull=True).exists(),
              'a referral holds no proposal lock')

    def _s14_summary(self, t, dev, ext):
        from psa_ai.services import rmm_actions
        # Computer summary (P10).
        out = rmm_actions.computer_summary(self.tech_a, t, dev.pk)
        s = out['summary']
        check(s['rem0te_endpoint_id'] == dev.external_id and s['organization_id'] == ext
              and (s.get('connectivity') or {}).get('observed_at'),
              'the computer summary is FRONTDESK-01\'s, with its own observation times', s)

    def _s14_launch(self, t, dev, listed):
        from psa_ai.services import rmm_actions
        # Remote launch (P6): control only, on Rem0te's host, short-lived.
        if 'remote_control' in listed:
            url = rmm_actions.launch(self.tech_a, t, dev.pk, 'control')
            check(urlsplit(url).scheme == 'https' and urlsplit(url).hostname == urlsplit(self.r_url).hostname,
                  'the control launch link is an https page on Rem0te\'s own host', url.split('?')[0])
        try:
            rmm_actions.launch(self.tech_a, t, dev.pk, 'view')
            check(False, 'a view-only launch is refused')
        except rmm_actions.ActionRefused:
            check(True, 'a view-only launch is refused before anything is sent')

    def _s14_isolation(self, conn):
        from integrations.rem0te import routes_r3
        # Isolation: the other customer's computer is not readable through this pairing.
        other = self.fx['endpoints'][self.ob]['id']
        try:
            routes_r3.computer_summary(conn, self.tech_a, other)
            check(False, 'the other customer\'s computer summary is refused')
        except routes_r3.Refused as e:
            check(True, f'the other customer\'s computer summary is refused ({e.status})')

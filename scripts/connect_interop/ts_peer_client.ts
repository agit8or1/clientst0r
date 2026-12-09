// Reference-peer interoperability run (scripts/connect_interop/reference_peer_run.py, roadmap 79.23): the PUBLIC
// TypeScript SDK (agit8or-connect-public/typescript/src, path in the config) acts as the calling side of the
// reference peer's established connection against a real Clientst0r installation over HTTPS, through the SDK's own
// GuardedTransport (approved private address, per-run test CA only, the peer's loopback source alias).
// Prints one JSON line. Harness only.
//   node ts_peer_client.ts CONFIG.json
import { readFileSync } from 'node:fs';
import { createPrivateKey, randomUUID } from 'node:crypto';
import { pathToFileURL } from 'node:url';

const cfg = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const c = await import(pathToFileURL(cfg.sdk).href);
const key = createPrivateKey(cfg.private_key_pem);
const store = new c.MemoryDestinationStore();
const u = new URL(cfg.endpoints.token);
store.put(c.newDestination('clientst0r', u.hostname, Number(u.port || 443), [{ net: `${cfg.doc_ip}/32`, private: true }],
  { caPem: cfg.ca_pem }));
const tr = new c.GuardedTransport(store, 'clientst0r', {
  resolver: async () => [cfg.doc_ip], localAddress: cfg.local_address,
  _dialer: () => ({ host: '127.0.0.1', port: cfg.dial_port, expectRemote: '127.0.0.1' }),
});
const out: Record<string, unknown> = {};
const json = (r: { body: Buffer }) => { try { return JSON.parse(r.body.toString()); } catch { return r.body.toString().slice(0, 200); } };

const form = new URLSearchParams({ grant_type: 'client_credentials', client_id: cfg.client_id,
  client_assertion_type: c.CLIENT_ASSERTION_TYPE, client_assertion: c.buildClientAssertion(key, cfg.client_id, cfg.endpoints.token) });
const tr1 = await tr.request('POST', cfg.endpoints.token, { 'Content-Type': 'application/x-www-form-urlencoded',
  DPoP: c.buildDpopProof(key, 'POST', cfg.endpoints.token) }, form.toString());
const tb = json(tr1);
if (tr1.status !== 200) { console.log(JSON.stringify({ token: 'failed', token_status: tr1.status, token_body: tb })); process.exit(0); }
const at = tb.access_token;
out.token = 'ok';
out.token_scope = tb.scope;

async function api(method: string, url: string, tenant?: string, proof?: string) {
  const h: Record<string, string> = { Authorization: `DPoP ${at}`, Accept: 'application/json',
    DPoP: proof ?? c.buildDpopProof(key, method, url, { accessToken: at }) };
  if (tenant) h['Agit8or-Tenant'] = tenant;
  return { r: await tr.request(method, url, h), proof: h.DPoP };
}
// /connect/v1/test is POST (openapi.yaml operationId test); GET answers 405.
const test = await api('POST', cfg.endpoints.test);
out.test_status = test.r.status;
out.test_body = json(test.r);
const curUrl = cfg.endpoints.api_base.replace(/\/$/, '') + '/customers/current';
const cur = await api('GET', curUrl, cfg.tenant);
out.customer_status = cur.r.status;
out.customer_name = json(cur.r)?.name;
const replay = await api('GET', curUrl, cfg.tenant, cur.proof);
out.replay_status = replay.r.status;
out.replay_error = json(replay.r)?.error;

const eventId = randomUUID();
const body = Buffer.from(c.canonicalJson({ id: eventId, type: 'alert.raised', version: 1, tenant: cfg.tenant,
  data: { alert_id: 'T01-typescript', from: 'typescript' }, sender: cfg.installation_id, origin: cfg.installation_id,
  correlation_id: eventId, causation_id: '', hops: 0, idempotency_key: eventId, occurred_at: Math.floor(Date.now() / 1000) }));
const send = async () => {
  const eh = c.signEvent(key, { connectionId: cfg.client_id, eventId, sender: cfg.installation_id, receiver: cfg.remote_installation, body });
  const er = await tr.request('POST', cfg.endpoints.events, { ...eh, 'Content-Type': 'application/json' }, body);
  return { status: er.status, body: json(er) };
};
const e1 = await send();
const e2 = await send();
out.event_status = e1.status;
out.event = e1.body;
out.event_again_status = e2.status;
out.event_again = e2.body;
out.event_id = eventId;
out.peer_address = test.r.peerAddress;
console.log(JSON.stringify(out));

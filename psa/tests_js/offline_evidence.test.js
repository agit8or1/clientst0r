// Tests of the offline field-evidence rules (static/js/ticket_offline_evidence.js), roadmap 21.1.
// Run: node --test psa/tests_js/offline_evidence.test.js   (Node >= 20, no packages, no network; CI: .github/workflows/vault-hp-js.yml)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const rules = require(path.join(__dirname, '..', '..', 'static', 'js', 'ticket_offline_evidence.js'));

const LIMITS = { maxBytes: 25 * 1024 * 1024, allowed: ['jpg', 'jpeg', 'png', 'webp', 'pdf'] };

test('files the server would refuse are refused on the device', () => {
  assert.equal(rules.checkFile({ name: 'site.jpg', size: 1000 }, LIMITS), '');
  assert.equal(rules.checkFile({ name: 'SITE.JPEG', size: 1000 }, LIMITS), '');
  assert.match(rules.checkFile({ name: 'run.exe', size: 1000 }, LIMITS), /not allowed/);
  assert.match(rules.checkFile({ name: 'noext', size: 1000 }, LIMITS), /without an extension/);
  assert.match(rules.checkFile({ name: 'big.png', size: LIMITS.maxBytes + 1 }, LIMITS), /max 25 MB/);
  assert.equal(rules.checkFile({ name: 'edge.png', size: LIMITS.maxBytes }, LIMITS), '');
  assert.match(rules.checkFile({ name: 'empty.png', size: 0 }, LIMITS), /empty/);
  assert.match(rules.checkFile(null, LIMITS), /No file/);
});

test('the queue is bounded by count and total size', () => {
  const one = { kind: 'evidence', size: 10 };
  assert.equal(rules.queueRoom([], { size: 10 }), '');
  const full = Array.from({ length: rules.MAX_QUEUED_ITEMS }, () => one);
  assert.match(rules.queueRoom(full, { size: 10 }), /already waiting/);
  // Replies and field actions do not count.
  const other = Array.from({ length: 50 }, () => ({ kind: 'comment' }));
  assert.equal(rules.queueRoom(other, { size: 10 }), '');
  const heavy = [{ kind: 'evidence', size: rules.MAX_QUEUED_BYTES - 5 }];
  assert.match(rules.queueRoom(heavy, { size: 10 }), /room/);
});

test('captured_at: the file time when plausible, otherwise now', () => {
  const now = Date.parse('2026-12-24T10:00:00Z');
  assert.equal(rules.capturedAt({ lastModified: now - 60000 }, now), '2026-12-24T09:59:00.000Z');
  // Older than the 72 h offline window, in the future, or missing: the time it was picked.
  assert.equal(rules.capturedAt({ lastModified: now - 73 * 3600 * 1000 }, now), '2026-12-24T10:00:00.000Z');
  assert.equal(rules.capturedAt({ lastModified: now + 3600 * 1000 }, now), '2026-12-24T10:00:00.000Z');
  assert.equal(rules.capturedAt({}, now), '2026-12-24T10:00:00.000Z');
  // Small clock skew is clamped to now, never in the future.
  assert.equal(rules.capturedAt({ lastModified: now + 30000 }, now), '2026-12-24T10:00:00.000Z');
});

test('notes are trimmed, bounded and free of NUL', () => {
  assert.equal(rules.cleanNote('  rack 4 \u0000 photo  '), 'rack 4  photo');
  assert.equal(rules.cleanNote('x'.repeat(900)).length, 500);
  assert.equal(rules.cleanNote(null), '');
});

test('preview names the file and size only', () => {
  assert.equal(rules.preview('a.jpg', 2048, ''), 'a.jpg (2 KB)');
  assert.equal(rules.preview('b.png', 3 * 1024 * 1024, 'front door'), 'b.png (3.0 MB) — front door');
  assert.equal(rules.extensionOf('C:\\photos\\IMG.JPG'), 'jpg');
});

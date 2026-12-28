"""Exercise browser destinations with Node and synthetic page data only."""
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]


def script(path):
    return (ROOT / path).read_text(encoding='utf-8')


def run_js(source):
    subprocess.run(['node', '-'], cwd=ROOT, input="const assert = require('node:assert/strict');\n" + source,
                   text=True, check=True, timeout=10)


class BrowserDestinations(unittest.TestCase):
    def test_dashboard_script_is_a_django_static_asset(self):
        html = script('templates/core/dashboard_modern.html')
        js = script('static/js/dashboard.js')
        self.assertTrue("src=\"{% static 'vendor/sortablejs/Sortable.min.js' %}\"" in html)
        self.assertLess(html.index('vendor/sortablejs/Sortable.min.js'), html.index('js/dashboard.js'))
        self.assertFalse('data-sortable-js' in html + js or "createElement('script')" in js)
        self.assertTrue('Sortable.create(' in js)

    def test_scope_picker_only_uses_server_destinations(self):
        template = script('templates/threat_exposure/network/scope.html')
        block = template.split('{% block extra_js %}')[1]
        self.assertFalse('el.value' in block)
        self.assertTrue("url 'threat_exposure:network_scope' org.pk s.token" in block)
        self.assertTrue('destination|escapejs' in block)
        self.assertTrue('destinations[el.selectedIndex]' in block)

        rendered = block.split('>\n', 1)[1].split('</script>')[0]
        start = rendered.index('{% for s in scopes %}')
        end = rendered.index('{% endfor %}') + len('{% endfor %}')
        run_js(r"""
const moves = [];
const window = {location: {origin: 'https://example.invalid', assign: url => moves.push(url)}};
const picker = {selectedIndex: 1, value: '//other.invalid', addEventListener: (key, fn) => {picker.change = fn;}};
const document = {querySelectorAll: () => [picker]};
""" + rendered[:start] + "'/scope/one/', '/scope/two/'" + rendered[end:] + r"""
picker.change();
picker.selectedIndex = -1;
picker.change();
assert.deepEqual(moves, ['https://example.invalid/scope/two/']);
""")

    def test_bad_timer_action_blocks_submission(self):
        run_js(r"""
const window = {location: {origin: 'https://example.invalid'}, fetch: true};
let submit;
const form = {
    getAttribute: () => '//other.invalid/psa/t/1/timer/stop/',
    addEventListener: (key, fn) => {submit = fn;}
};
const button = {};
const root = {
    getAttribute: () => '1',
    querySelector: key => key === '[data-timer-form]' ? form : button
};
const document = {querySelector: () => root};
require('./static/js/ticket_timer_inline.js');
let prevented = false;
submit({preventDefault() {prevented = true;}});
assert.ok(prevented && button.disabled);
""")

    def test_visit_routes(self):
        js = script('static/js/dispatch_board.js')
        helper = js[js.index('function visitDestination('):js.index('function openDialog(')]
        run_js("const window = {location: {origin: 'https://example.invalid'}};\n" + helper + r"""
const path = '/service-intelligence/t/PSA-2026-001/visit/';
for (const suffix of ['42/', 'prepare/1/']) {
    assert.equal(visitDestination(path + suffix), window.location.origin + path + suffix);
}
for (const bad of ['', '//other.invalid/', '/\\other.invalid/', '/\n/other.invalid/',
                   '/other/', path + '../1/', path + '1/?other', path + '0/', path + '1/#target']) {
    assert.equal(visitDestination(bad), '');
}
""")
        self.assertTrue('vurl = visitDestination(vurl)' in js)

    def test_timer_uses_original_ticket_for_refresh_post_and_offline_queue(self):
        run_js(r"""
const prefix = '/psa/t/PSA-2026-001/timer/';
const window = {location: {origin: 'https://example.invalid'}, addEventListener() {}, fetch: true};
const requests = [];
const events = {};
const form = {
    getAttribute: key => key === 'action' ? prefix + 'start/' : '',
    querySelector: () => null,
    addEventListener: (key, fn) => {events[key] = fn;},
    set action(value) {throw Error('must not rewrite form destination');},
    get action() {return 'https://other.invalid/';}
};
const root = {
    getAttribute: key => key === 'data-running' ? '0' : '//other.invalid/',
    setAttribute() {},
    querySelector: key => key === '[data-timer-form]' ? form : {setAttribute() {}}
};
const document = {
    querySelector: key => key === '[data-ticket-timer]' ? root : null,
    addEventListener() {}
};
const FormData = class extends URLSearchParams {};
const setInterval = () => 1;
const clearInterval = () => {};
const fetch = async (url, options) => {
    requests.push([url, options.method || 'GET']);
    return {ok: true, json: async () => ({running: requests.length === 2})};
};
const settle = () => new Promise(resolve => setImmediate(resolve));
require('./static/js/ticket_timer_inline.js');
(async () => {
    await settle();
    events.submit({preventDefault() {}});
    await settle();
    window.FieldGeo = {capture: async () => null, addTo() {}};
    window.FieldQueue = {submit: async url => {requests.push([url, 'queue']); return {queued:true};}};
    events.submit({preventDefault() {}});
    await settle();
    assert.deepEqual(requests, [['state/', 'GET'], ['start/', 'POST'], ['stop/', 'queue']]
        .map(([suffix, method]) => [window.location.origin + prefix + suffix, method]));
})().catch(err => {console.error(err); process.exitCode = 1;});
""")

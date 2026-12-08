"""Phase 14 — visual workflow builder: branches, chained rules, flow view,
save-time validation and the engine's loop guard."""
import json

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from core.models import Organization, SystemSetting
from psa import workflow_graph
from psa.models import Queue, Ticket, TicketPriority, TicketStatus, TicketType, WorkflowRule
from psa.tests._base import TEST_MIDDLEWARE, _setup_seed


def _rule(name, actions=None, else_actions=None, conditions=None, **kw):
    return WorkflowRule.objects.create(name=name, trigger=kw.pop('trigger', 'ticket_created'),
                                       conditions=conditions or {}, actions=actions or [],
                                       else_actions=else_actions or [], is_active=True, **kw)


class WorkflowGraphTests(TestCase):
    def test_flow_includes_chained_rule_branches(self):
        _rule('Child', conditions={'priority': 'P1'}, actions=[{'type': 'add_tag', 'tag': 'urgent'}],
              else_actions=[{'type': 'add_tag', 'tag': 'normal'}])
        parent = _rule('Parent', actions=[{'type': 'fire_rule', 'name': 'Child'}],
                       else_actions=[{'type': 'add_internal_note', 'body': 'n'}])
        flow = workflow_graph.build_flow(parent)
        self.assertEqual(flow['conditions'], ['Always'])
        step = flow['then'][0]
        self.assertEqual(step['type'], 'fire_rule')
        self.assertEqual(step['sub']['rule'].name, 'Child')
        self.assertEqual(step['sub']['conditions'], ['Priority = P1'])
        self.assertEqual([s['label'] for s in step['sub']['else']], ['Add tag: normal'])
        self.assertEqual(workflow_graph.problems(flow), [])

    def test_flow_flags_missing_target_and_loop(self):
        _rule('A', actions=[{'type': 'fire_rule', 'name': 'B'}])
        b = _rule('B', actions=[{'type': 'fire_rule', 'name': 'A'}, {'type': 'fire_rule', 'name': 'Nope'}])
        probs = workflow_graph.problems(workflow_graph.build_flow(b))
        self.assertTrue(any('loops back to "B"' in p for p in probs), probs)
        self.assertTrue(any('no active rule named "Nope"' in p for p in probs), probs)

    def test_validate_rejects_unknown_types_missing_settings_and_loops(self):
        self.assertTrue(workflow_graph.validate('X', {}, [{'type': 'explode'}], []))
        self.assertTrue(workflow_graph.validate('X', {}, [{'type': 'set_priority'}], []))
        self.assertTrue(workflow_graph.validate('X', [], [], []))
        self.assertTrue(workflow_graph.validate('X', {}, [{'type': 'fire_rule', 'name': 'X'}], []))
        # Editing B so it runs A, while A already runs B, is a loop.
        _rule('A', actions=[{'type': 'fire_rule', 'name': 'B'}])
        b = _rule('B', actions=[{'type': 'add_tag', 'tag': 't'}])
        errs = workflow_graph.validate('B', {}, [], [{'type': 'fire_rule', 'name': 'A'}], rule=b)
        self.assertTrue(any('loops back' in e for e in errs), errs)
        # A plain, valid definition passes (a new rule C running A, which runs B).
        self.assertEqual(workflow_graph.validate('C', {'priority': 'P1'}, [{'type': 'add_tag', 'tag': 't'}],
                                                 [{'type': 'fire_rule', 'name': 'A'}]), [])

    def test_validate_new_rule_that_closes_a_loop(self):
        # A runs "New"; the new rule "New" runs A -> loop although "New" is unsaved.
        _rule('A', actions=[{'type': 'fire_rule', 'name': 'New'}])
        errs = workflow_graph.validate('New', {}, [{'type': 'fire_rule', 'name': 'A'}], [])
        self.assertTrue(any('loops back' in e for e in errs), errs)

    def test_describe_condition_combinators(self):
        lines = workflow_graph.describe_condition({'any': [{'priority': 'P1'}, {'queue': 'NOC'}]})
        self.assertEqual(lines, ['(Priority = P1 OR Queue = NOC)'])


class WorkflowEngineLoopGuardTests(TestCase):
    def setUp(self):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.org = Organization.objects.create(name='WfLoop', slug='wf-loop')

    def _ticket(self):
        return Ticket.objects.create(organization=self.org, subject='T', queue=Queue.objects.first(),
                                     priority=TicketPriority.objects.first(),
                                     ticket_type=TicketType.objects.first(),
                                     status=TicketStatus.objects.filter(slug='new').first())

    def test_loop_saved_before_validation_is_refused_not_recursed(self):
        a = _rule('Loop A', actions=[{'type': 'add_tag', 'tag': 'a'}, {'type': 'fire_rule', 'name': 'Loop B'}])
        _rule('Loop B', trigger='comment_added', actions=[{'type': 'fire_rule', 'name': 'Loop A'}])
        t = self._ticket()
        a.refresh_from_db()
        self.assertIn('already running in this chain', a.last_error)
        t.refresh_from_db()
        self.assertIn('a', t.tags or [])

    def test_chain_still_runs_and_state_is_clean_afterwards(self):
        _rule('Leaf', trigger='comment_added', actions=[{'type': 'add_tag', 'tag': 'leaf'}])
        root = _rule('Root', actions=[{'type': 'fire_rule', 'name': 'Leaf'}])
        t1 = self._ticket()
        t2 = self._ticket()
        t1.refresh_from_db()
        t2.refresh_from_db()
        self.assertIn('leaf', t1.tags or [])
        self.assertIn('leaf', t2.tags or [])
        root.refresh_from_db()
        self.assertEqual(root.last_error, '')
        from psa.workflow_engine import _chain
        self.assertEqual(_chain(), [])


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WorkflowBuilderViewTests(TestCase):
    def setUp(self):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.admin = User.objects.create_superuser('wfadmin', 'wf@x.com', 'pw')
        self.client = Client()
        self.client.force_login(self.admin)
        sess = self.client.session
        sess['2fa_prompted'] = True
        sess.save()

    def _post(self, url, **over):
        data = {'name': 'Branchy', 'trigger': 'ticket_created', 'is_active': 'on',
                'conditions': json.dumps({'priority': 'P1'}),
                'actions': json.dumps([{'type': 'add_tag', 'tag': 'hot'}]),
                'else_actions': json.dumps([{'type': 'add_tag', 'tag': 'cold'}])}
        data.update(over)
        return self.client.post(url, data)

    def test_create_saves_both_branches_and_once_flag(self):
        resp = self._post('/psa/rules/new/', fire_once_per_ticket='on')
        self.assertEqual(resp.status_code, 302)
        r = WorkflowRule.objects.get(name='Branchy')
        self.assertEqual(r.actions, [{'type': 'add_tag', 'tag': 'hot'}])
        self.assertEqual(r.else_actions, [{'type': 'add_tag', 'tag': 'cold'}])
        self.assertTrue(r.fire_once_per_ticket)

    def test_invalid_definition_is_refused_and_input_kept(self):
        resp = self._post('/psa/rules/new/', else_actions=json.dumps([{'type': 'fire_rule', 'name': 'Ghost'}]))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(WorkflowRule.objects.filter(name='Branchy').exists())
        self.assertContains(resp, 'Ghost', status_code=400)
        self.assertContains(resp, 'value="Branchy"', status_code=400)

    def test_bad_json_is_refused(self):
        resp = self._post('/psa/rules/new/', actions='[not json')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(WorkflowRule.objects.exists())

    def test_edit_keeps_raw_json_compatible(self):
        r = _rule('Raw', conditions={'any': [{'priority': 'P1'}, {'priority': 'P2'}]},
                  actions=[{'type': 'create_charge', 'amount': '10.00', 'description': 'x'}])
        resp = self.client.get(f'/psa/rules/{r.pk}/edit/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'create_charge')
        self.assertContains(resp, 'json-else-actions')
        resp = self._post(f'/psa/rules/{r.pk}/edit/', name='Raw',
                          conditions=json.dumps(r.conditions), actions=json.dumps(r.actions),
                          else_actions='[]')
        self.assertEqual(resp.status_code, 302)
        r.refresh_from_db()
        self.assertEqual(r.conditions, {'any': [{'priority': 'P1'}, {'priority': 'P2'}]})
        self.assertEqual(r.actions[0]['type'], 'create_charge')

    def test_flow_pages_render_chain(self):
        _rule('Child', actions=[{'type': 'add_tag', 'tag': 'c'}])
        parent = _rule('Parent', actions=[{'type': 'fire_rule', 'name': 'Child'}])
        resp = self.client.get(f'/psa/rules/{parent.pk}/flow/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Runs rule')
        self.assertContains(resp, 'Child')
        resp = self.client.get('/psa/rules/flow/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Also run by other rules')


@override_settings(MIDDLEWARE=TEST_MIDDLEWARE, SECURE_SSL_REDIRECT=False)
class WorkflowCanvasTests(TestCase):
    """Phase 14.1 — graphical canvas over the rule builder. The canvas is
    static JS (static/js/workflow_canvas.js) writing the same conditions /
    actions / else_actions JSON as the form view, so the server checks in
    workflow_graph.validate and workflow_access still decide every save.
    These tests post exactly what the canvas serializes."""

    def setUp(self):
        _setup_seed()
        s = SystemSetting.get_settings()
        s.psa_enabled = True
        s.save()
        self.admin = User.objects.create_superuser('wfcanvas', 'wfc@x.com', 'pw')
        self.client = Client()
        self.client.force_login(self.admin)
        sess = self.client.session
        sess['2fa_prompted'] = True
        sess.save()
        self.child = _rule('Escalate', actions=[{'type': 'add_tag', 'tag': 'esc'}])

    # What workflow_canvas.js writes: conditions object, bool fields as JSON
    # booleans, round-robin without a group omits the key, fire_rule by name.
    CONDS = {'priority': 'P1', 'subject_contains': 'outage', 'is_unassigned': True}
    THEN = [{'type': 'add_tag', 'tag': 'hot'},
            {'type': 'fire_rule', 'name': 'Escalate'},
            {'type': 'assign_round_robin'}]
    ELSE = [{'type': 'add_internal_note', 'body': 'Checked, not urgent'},
            {'type': 'add_tag', 'tag': 'cold'}]

    def _post(self, url, conds, then, otherwise, **over):
        data = {'name': 'Canvas rule', 'trigger': 'ticket_created', 'is_active': 'on',
                'conditions': json.dumps(conds, indent=2), 'actions': json.dumps(then, indent=2),
                'else_actions': json.dumps(otherwise, indent=2)}
        data.update(over)
        return self.client.post(url, data)

    def test_form_renders_canvas_container_toggle_and_static_assets(self):
        resp = self.client.get('/psa/rules/new/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="wf-canvas"')
        self.assertContains(resp, 'data-wf-view-btn="canvas"')
        self.assertContains(resp, 'data-wf-view-btn="form"')
        self.assertContains(resp, 'id="wf-form-view"')
        self.assertContains(resp, 'js/workflow_canvas.js')
        self.assertContains(resp, 'css/workflow_canvas.css')
        self.assertContains(resp, 'window.wfBuilder')
        # The hidden JSON fields stay the single source the server receives.
        for field in ('name="conditions"', 'name="actions"', 'name="else_actions"'):
            self.assertContains(resp, field)
        # The chained-rule choices the canvas offers come from the same list.
        self.assertContains(resp, "value:'Escalate'")

    def test_static_assets_have_no_inline_handlers_or_cdn(self):
        from pathlib import Path
        from django.conf import settings
        root = Path(settings.BASE_DIR) / 'static'
        js = (root / 'js' / 'workflow_canvas.js').read_text()
        css = (root / 'css' / 'workflow_canvas.css').read_text()
        for needle in ('http://', 'https://', 'eval(', 'innerHTML = s', 'onclick'):
            self.assertNotIn(needle, js)
        self.assertNotIn('http', css)
        # Keyboard alternatives to dragging.
        for act in ("'up'", "'down'", "'swap'", "'add-step'", "'add-cond'", "'del-step'", "'edit-step'"):
            self.assertIn(act, js)
        self.assertIn('@media (max-width: 767.98px)', css)

    def test_canvas_definition_round_trips_both_branches_and_chain(self):
        resp = self._post('/psa/rules/new/', self.CONDS, self.THEN, self.ELSE)
        self.assertEqual(resp.status_code, 302)
        r = WorkflowRule.objects.get(name='Canvas rule')
        self.assertEqual(r.conditions, self.CONDS)
        self.assertEqual(r.actions, self.THEN)
        self.assertEqual(r.else_actions, self.ELSE)
        # The flow view draws the chained rule inline, without problems.
        flow = workflow_graph.build_flow(r)
        self.assertEqual(flow['then'][1]['sub']['rule'].name, 'Escalate')
        self.assertEqual(workflow_graph.problems(flow), [])
        # Edit page hands the stored JSON back for the canvas to draw.
        page = self.client.get(f'/psa/rules/{r.pk}/edit/')
        self.assertContains(page, '&quot;fire_rule&quot;')
        self.assertContains(page, 'id="wf-canvas"')

    def test_reordered_and_moved_steps_save_in_canvas_order(self):
        self._post('/psa/rules/new/', self.CONDS, self.THEN, self.ELSE)
        r = WorkflowRule.objects.get(name='Canvas rule')
        # Drag "Run another rule" to the top of Then, move "add_tag cold"
        # from Otherwise to the end of Then, and the note up/down is a no-op.
        then = [self.THEN[1], self.THEN[0], self.THEN[2], self.ELSE[1]]
        otherwise = [self.ELSE[0]]
        resp = self._post(f'/psa/rules/{r.pk}/edit/', {'priority': 'P1'}, then, otherwise)
        self.assertEqual(resp.status_code, 302)
        r.refresh_from_db()
        self.assertEqual([a['type'] for a in r.actions], ['fire_rule', 'add_tag', 'assign_round_robin', 'add_tag'])
        self.assertEqual(r.actions[3], {'type': 'add_tag', 'tag': 'cold'})
        self.assertEqual(r.else_actions, [{'type': 'add_internal_note', 'body': 'Checked, not urgent'}])
        self.assertEqual(r.conditions, {'priority': 'P1'})
        # Moving everything out of a branch leaves it empty, which is valid.
        resp = self._post(f'/psa/rules/{r.pk}/edit/', {}, then + otherwise, [])
        self.assertEqual(resp.status_code, 302)
        r.refresh_from_db()
        self.assertEqual(r.else_actions, [])
        self.assertEqual(len(r.actions), 5)

    def test_server_still_refuses_bad_canvas_output(self):
        # Missing chain target, empty required setting, chained loop: all
        # refused by the same server-side validation, nothing saved.
        cases = [
            ([{'type': 'fire_rule', 'name': 'Ghost'}], []),
            ([{'type': 'assign_skill_match', 'skill_group': ''}], []),
            ([{'type': 'fire_rule', 'name': 'Canvas rule'}], []),
            ([], [{'type': 'add_tag', 'tag': ''}]),
        ]
        for then, otherwise in cases:
            with self.subTest(then=then, otherwise=otherwise):
                resp = self._post('/psa/rules/new/', {}, then, otherwise)
                self.assertEqual(resp.status_code, 400)
                self.assertFalse(WorkflowRule.objects.filter(name='Canvas rule').exists())
                self.assertContains(resp, 'id="wf-canvas"', status_code=400)
        # A loop through the chained rule is refused too.
        self.child.actions = [{'type': 'fire_rule', 'name': 'Canvas rule'}]
        self.child.save()
        resp = self._post('/psa/rules/new/', {}, [{'type': 'fire_rule', 'name': 'Escalate'}], [])
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, 'loops back', status_code=400)

    def test_canvas_page_permissions(self):
        from accounts.models import Membership, Role, RoleTemplate
        from core.models import Organization
        from psa.tests._base import _make_msp_tech

        def login(user):
            c = Client()
            c.force_login(user)
            s = c.session
            s['2fa_prompted'] = True
            s.save()
            return c

        org = Organization.objects.create(name='Canvas Cust', slug='wf-canvas-cust')
        customer = User.objects.create_user('wf-canvas-cust', password='x')
        Membership.objects.create(user=customer, organization=org, role=Role.OWNER, is_active=True)
        plain = User.objects.create_user('wf-canvas-plain', password='x')
        _make_msp_tech(plain)
        plain.profile.global_role_template = RoleTemplate.objects.create(name='Canvas plain', tickets_view=True)
        plain.profile.save()
        for user in (customer, plain):
            with self.subTest(user=user.username):
                c = login(user)
                self.assertEqual(c.get('/psa/rules/new/').status_code, 403)
                self.assertEqual(c.get(f'/psa/rules/{self.child.pk}/edit/').status_code in (403, 404), True)
                resp = c.post('/psa/rules/new/', {'name': 'X', 'trigger': 'ticket_created', 'conditions': '{}',
                                                  'actions': json.dumps(self.THEN), 'else_actions': '[]'})
                self.assertEqual(resp.status_code, 403)
        self.assertFalse(WorkflowRule.objects.filter(name='X').exists())

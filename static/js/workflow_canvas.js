/* Workflow rule canvas (Phase 14.1).
 *
 * A graphical view over the rule form's builder: trigger -> conditions ->
 * then / otherwise branches -> chained rules, drawn as nodes. Steps can be
 * added, edited, deleted, dragged to reorder or to the other branch, and
 * moved with buttons (keyboard). The canvas writes the same JSON into the
 * form's conditions / actions / else_actions fields that the form view
 * does; the server validates exactly what it always validated.
 *
 * Shared pieces (option lists, value keys, "can the builder show this?")
 * come from window.wfBuilder, set by the rule form template.
 */
(function () {
    'use strict';

    var ACTION_LABELS = {
        set_priority: 'Set priority', set_queue: 'Set queue', assign_to: 'Assign to user',
        add_watcher: 'Add watcher', add_internal_note: 'Add internal note', add_tag: 'Add tag',
        assign_round_robin: 'Assign round-robin', assign_skill_match: 'Assign by skill group',
        assign_load_balanced: 'Assign least-loaded', fire_rule: 'Run another rule',
        delay: 'Wait (delay)', require_approval: 'Wait for approval', notify_user: 'E-mail a technician',
        set_vendor_follow_up: 'Set vendor follow-up'
    };
    var VALUE_HINTS = {
        add_tag: 'tag name', delay: 'e.g. 2 business hours', require_approval: 'why (shown to the approver)',
        notify_user: 'username or @assignee', set_vendor_follow_up: 'e.g. 1 business hour'
    };
    var COND_LABELS = {
        priority: 'Priority', queue: 'Queue', status: 'Status', subject_contains: 'Subject contains',
        is_unassigned: 'Is unassigned', is_paused: 'SLA paused'
    };
    var BOOL_FIELDS = {is_unassigned: true, is_paused: true};
    var OPTIONAL_VALUE = {assign_round_robin: true, assign_load_balanced: true};
    var LANES = {then: 'Then', else: 'Otherwise'};
    var STORE_KEY = 'wf-rule-view';

    function ready(fn) {
        if (document.readyState !== 'loading') fn();
        else document.addEventListener('DOMContentLoaded', fn);
    }

    function el(tag, attrs, children) {
        var node = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            if (k === 'text') node.textContent = attrs[k];
            else if (k === 'className') node.className = attrs[k];
            else node.setAttribute(k, attrs[k]);
        });
        (children || []).forEach(function (c) { if (c) node.appendChild(c); });
        return node;
    }

    function icon(name) { return el('i', {className: 'fas fa-' + name, 'aria-hidden': 'true'}); }

    function button(label, act, attrs, iconName, iconOnly) {
        var a = Object.assign({type: 'button', 'data-act': act, className: 'btn btn-sm btn-outline-secondary'}, attrs || {});
        if (iconOnly) { a['aria-label'] = label; a.title = label; }
        var b = el('button', a, iconName ? [icon(iconName)] : []);
        if (!iconOnly) b.appendChild(document.createTextNode((iconName ? ' ' : '') + label));
        return b;
    }

    ready(function () {
        var canvas = document.getElementById('wf-canvas');
        var builder = document.getElementById('visual-builder');
        var api = window.wfBuilder;
        if (!canvas || !builder || !api) return;

        var condJSON = document.getElementById('json-conditions');
        var actionJSON = document.getElementById('json-actions');
        var elseJSON = document.getElementById('json-else-actions');
        var triggerSel = document.querySelector(canvas.getAttribute('data-trigger-select'));
        var toggles = builder.querySelectorAll('[data-wf-view-btn]');
        var status = el('div', {className: 'wf-sr-status', role: 'status', 'aria-live': 'polite'});
        builder.appendChild(status);

        var state = {locked: false, conds: [], lanes: {then: [], else: []}, editing: null};
        var dragFrom = null;

        function announce(msg) { status.textContent = ''; window.setTimeout(function () { status.textContent = msg; }, 30); }

        function ruleExists(name) { return api.options.rules.some(function (o) { return o.value === name; }); }

        function optionLabel(list, value) {
            var hit = (list || []).filter(function (o) { return o.value === value; })[0];
            return hit ? hit.label : value;
        }

        // ---- JSON <-> canvas state (same shape as the form view) ----
        function readState() {
            state.editing = null;
            try {
                var conds = JSON.parse(condJSON.value || '{}');
                var acts = JSON.parse(actionJSON.value || '[]');
                var elseActs = JSON.parse(elseJSON.value || '[]');
                var empty = conds && typeof conds === 'object' && !Array.isArray(conds) && !Object.keys(conds).length;
                if (!(empty || api.isSimpleConditions(conds)) || !api.representable(acts) || !api.representable(elseActs)) {
                    state.locked = true;
                    return;
                }
                state.locked = false;
                state.conds = Object.keys(conds).map(function (k) { return {field: k, value: conds[k]}; });
                function toSteps(list) {
                    return list.map(function (a) { return {type: a.type, value: a[api.valueKey[a.type]] || ''}; });
                }
                state.lanes = {then: toSteps(acts), else: toSteps(elseActs)};
            } catch (e) {
                state.locked = true;
            }
        }

        function writeState() {
            if (state.locked) return;
            var conds = {};
            state.conds.forEach(function (c) {
                if (BOOL_FIELDS[c.field]) conds[c.field] = (c.value === true || c.value === 'true');
                else if (c.value !== '' && c.value !== null && c.value !== undefined) conds[c.field] = String(c.value);
            });
            function toJSON(steps) {
                return steps.map(function (s) {
                    var obj = {type: s.type};
                    var v = String(s.value || '').trim();
                    if (OPTIONAL_VALUE[s.type] && !v) return obj;
                    obj[api.valueKey[s.type]] = v;
                    return obj;
                });
            }
            condJSON.value = JSON.stringify(conds, null, 2);
            actionJSON.value = JSON.stringify(toJSON(state.lanes.then), null, 2);
            elseJSON.value = JSON.stringify(toJSON(state.lanes.else), null, 2);
        }

        // ---- value editors ----
        function selectFrom(list, value, cls) {
            var s = el('select', {className: 'form-select form-select-sm ' + cls});
            list.forEach(function (o) { s.appendChild(el('option', {value: o.value, text: o.label})); });
            if (value !== undefined) s.value = value;
            return s;
        }

        function condValueControl(field, value) {
            var label = 'Value for ' + (COND_LABELS[field] || field);
            var c;
            if (api.options[field]) c = selectFrom(api.options[field], value, 'wf-ed-value');
            else if (BOOL_FIELDS[field]) c = selectFrom([{value: 'true', label: 'Yes'}, {value: 'false', label: 'No'}],
                                                       value === false || value === 'false' ? 'false' : 'true', 'wf-ed-value');
            else {
                c = el('input', {type: 'text', className: 'form-control form-control-sm wf-ed-value', placeholder: 'e.g. outage'});
                c.value = value || '';
            }
            c.setAttribute('aria-label', label);
            return c;
        }

        function stepValueControl(type, value) {
            var c;
            if (type === 'set_priority') c = selectFrom(api.options.priority, value, 'wf-ed-value');
            else if (type === 'set_queue') c = selectFrom(api.options.queue, value, 'wf-ed-value');
            else if (type === 'fire_rule') {
                var opts = api.options.rules.slice();
                if (value && !ruleExists(value)) opts.unshift({value: value, label: value + ' (not found)'});
                if (!opts.length) opts.push({value: '', label: '(no other active rules)'});
                c = selectFrom(opts, value || opts[0].value, 'wf-ed-value');
            } else if (type === 'add_internal_note') {
                c = el('textarea', {className: 'form-control form-control-sm wf-ed-value', rows: '2', placeholder: 'Note text…'});
                c.value = value || '';
            } else {
                c = el('input', {type: 'text', className: 'form-control form-control-sm wf-ed-value'});
                if (type.indexOf('assign_') === 0 && type !== 'assign_to') {
                    c.setAttribute('list', 'wf-groups');
                    c.placeholder = type === 'assign_skill_match' ? 'skill group (required)' : 'group (blank = all staff)';
                } else {
                    c.placeholder = VALUE_HINTS[type] || 'username';
                }
                c.value = value || '';
            }
            c.setAttribute('aria-label', 'Setting for ' + (ACTION_LABELS[type] || type));
            return c;
        }

        function editor(kind, current) {
            var wrap = el('div', {className: 'wf-editor', 'data-editor': kind});
            var typeSel, valueSlot = el('span', {className: 'wf-ed-slot'});
            if (kind === 'cond') {
                typeSel = selectFrom(Object.keys(COND_LABELS).map(function (k) { return {value: k, label: COND_LABELS[k]}; }),
                                     current.field, 'wf-ed-type');
                typeSel.setAttribute('aria-label', 'Condition field');
                valueSlot.appendChild(condValueControl(current.field, current.value));
                typeSel.addEventListener('change', function () {
                    valueSlot.innerHTML = '';
                    valueSlot.appendChild(condValueControl(typeSel.value, ''));
                });
            } else {
                typeSel = selectFrom(Object.keys(ACTION_LABELS).map(function (k) { return {value: k, label: ACTION_LABELS[k]}; }),
                                     current.type, 'wf-ed-type');
                typeSel.setAttribute('aria-label', 'Step type');
                valueSlot.appendChild(stepValueControl(current.type, current.value));
                typeSel.addEventListener('change', function () {
                    valueSlot.innerHTML = '';
                    valueSlot.appendChild(stepValueControl(typeSel.value, ''));
                });
            }
            wrap.appendChild(typeSel);
            wrap.appendChild(valueSlot);
            wrap.appendChild(button('Apply', 'save', {className: 'btn btn-sm btn-primary'}, 'check'));
            wrap.appendChild(button('Cancel', 'cancel', {}, null));
            return wrap;
        }

        // ---- rendering ----
        function edge() { return el('div', {className: 'wf-edge', 'aria-hidden': 'true'}); }

        function triggerNode() {
            var label = triggerSel && triggerSel.selectedIndex >= 0 ? triggerSel.options[triggerSel.selectedIndex].text : '';
            var n = el('section', {className: 'wf-node wf-node--trigger', 'aria-label': 'Trigger'}, [
                el('div', {className: 'wf-node-title'}, [icon('bolt'), el('span', {text: 'When: ' + (label || 'pick a trigger')})])
            ]);
            n.appendChild(button('Change trigger', 'focus-trigger', {className: 'btn btn-sm btn-link p-0'}, null));
            return n;
        }

        function condNode() {
            var n = el('section', {className: 'wf-node wf-node--conditions', 'aria-label': 'Conditions'}, [
                el('div', {className: 'wf-node-title'}, [icon('filter'), el('span', {text: state.conds.length ? 'If all of these are true' : 'If: always (no conditions)'})])
            ]);
            var list = el('ul', {className: 'wf-cond-list'});
            state.conds.forEach(function (c, i) {
                var li = el('li', {className: 'wf-cond'});
                var shown = BOOL_FIELDS[c.field] ? ((c.value === true || c.value === 'true') ? 'yes' : 'no')
                    : optionLabel(api.options[c.field], c.value);
                li.appendChild(el('span', {text: (COND_LABELS[c.field] || c.field) + (c.field === 'subject_contains' ? ' ' : ' = ') + (shown === '' ? '(empty)' : shown)}));
                var ed = state.editing;
                if (ed && ed.kind === 'cond' && ed.idx === i) {
                    li.appendChild(editor('cond', c));
                } else {
                    li.appendChild(el('div', {className: 'wf-cond-tools'}, [
                        button('Edit condition ' + (i + 1), 'edit-cond', {'data-idx': i, 'data-focus': 'cond-edit-' + i}, 'pen', true),
                        button('Delete condition ' + (i + 1), 'del-cond', {'data-idx': i, className: 'btn btn-sm btn-outline-danger'}, 'trash', true)
                    ]));
                }
                list.appendChild(li);
            });
            if (state.editing && state.editing.kind === 'new-cond') {
                var li = el('li', {className: 'wf-cond'});
                li.appendChild(editor('cond', {field: 'priority', value: ''}));
                list.appendChild(li);
            }
            n.appendChild(list);
            n.appendChild(button('Add condition', 'add-cond', {className: 'btn btn-sm btn-outline-primary mt-2', 'data-focus': 'add-cond'}, 'plus'));
            return n;
        }

        function stepNode(lane, s, i, count) {
            var other = lane === 'then' ? 'else' : 'then';
            var label = ACTION_LABELS[s.type] || s.type;
            var shown = s.type === 'set_priority' ? optionLabel(api.options.priority, s.value) : s.value;
            var n = el('li', {className: 'wf-node wf-step', draggable: 'true', 'data-lane': lane, 'data-idx': i,
                              'aria-label': LANES[lane] + ' step ' + (i + 1) + ' of ' + count + ': ' + label});
            n.appendChild(el('div', {className: 'wf-node-title'}, [
                el('span', {className: 'wf-step-num', text: String(i + 1)}),
                el('span', {text: label})
            ]));
            if (shown || !OPTIONAL_VALUE[s.type]) n.appendChild(el('div', {className: 'wf-step-value', text: shown || '(not set)'}));
            else n.appendChild(el('div', {className: 'wf-step-value', text: 'all staff'}));
            if (s.type === 'fire_rule' && s.value) {
                var found = ruleExists(s.value);
                n.appendChild(el('div', {className: 'wf-chain' + (found ? '' : ' wf-chain--missing')}, [
                    icon('share'),
                    el('span', {text: found ? ' Chains rule “' + s.value + '”: its own conditions pick which of its branches runs.'
                                            : ' No active rule named “' + s.value + '” — saving will be refused.'})
                ]));
            }
            var ed = state.editing;
            if (ed && ed.kind === 'step' && ed.lane === lane && ed.idx === i) {
                n.appendChild(editor('step', s));
                return n;
            }
            var key = 'step-' + lane + '-' + i + '-';
            var up = button('Move step ' + (i + 1) + ' up', 'up', {'data-lane': lane, 'data-idx': i, 'data-focus': key + 'up'}, 'arrow-up', true);
            var down = button('Move step ' + (i + 1) + ' down', 'down', {'data-lane': lane, 'data-idx': i, 'data-focus': key + 'down'}, 'arrow-down', true);
            if (i === 0) up.disabled = true;
            if (i === count - 1) down.disabled = true;
            n.appendChild(el('div', {className: 'wf-step-tools'}, [
                button('Edit step ' + (i + 1), 'edit-step', {'data-lane': lane, 'data-idx': i, 'data-focus': key + 'edit'}, 'pen', true),
                up, down,
                button('Move to ' + LANES[other], 'swap', {'data-lane': lane, 'data-idx': i}, 'exchange-alt'),
                button('Delete step ' + (i + 1), 'del-step', {'data-lane': lane, 'data-idx': i, className: 'btn btn-sm btn-outline-danger'}, 'trash', true)
            ]));
            return n;
        }

        function laneNode(lane) {
            var box = el('section', {className: 'wf-lane wf-lane--' + lane, 'data-lane': lane, 'aria-label': LANES[lane] + ' branch'});
            box.appendChild(el('div', {className: 'wf-lane-title'}, [
                icon(lane === 'then' ? 'check' : 'times'),
                el('span', {text: lane === 'then' ? ' Then run these steps in order' : ' Otherwise run these steps'})
            ]));
            var steps = state.lanes[lane];
            var list = el('ol', {className: 'list-unstyled d-flex flex-column gap-2 mb-0 wf-step-list', 'data-lane': lane});
            steps.forEach(function (s, i) { list.appendChild(stepNode(lane, s, i, steps.length)); });
            if (state.editing && state.editing.kind === 'new-step' && state.editing.lane === lane) {
                var li = el('li', {className: 'wf-node'});
                li.appendChild(editor('step', {type: 'set_priority', value: ''}));
                list.appendChild(li);
            }
            box.appendChild(list);
            if (!steps.length && !(state.editing && state.editing.lane === lane)) {
                box.appendChild(el('div', {className: 'wf-lane-empty', text: lane === 'then'
                    ? 'No steps yet.' : 'Empty: the rule does nothing when the conditions are false.'}));
            }
            box.appendChild(button('Add step', 'add-step', {'data-lane': lane, className: 'btn btn-sm btn-outline-primary align-self-start',
                                                            'data-focus': 'add-step-' + lane}, 'plus'));
            return box;
        }

        function render(focusKey) {
            canvas.innerHTML = '';
            if (state.locked) {
                canvas.appendChild(el('p', {className: 'wf-canvas-locked mb-0', text:
                    'This rule uses JSON the canvas cannot show (combinators, operators or extra settings). Edit it under Advanced below.'}));
                return;
            }
            canvas.appendChild(triggerNode());
            canvas.appendChild(edge());
            canvas.appendChild(condNode());
            canvas.appendChild(edge());
            canvas.appendChild(el('div', {className: 'wf-branches'}, [laneNode('then'), laneNode('else')]));
            var target = focusKey ? canvas.querySelector('[data-focus="' + focusKey + '"]') : null;
            if (!target && state.editing) target = canvas.querySelector('.wf-editor .wf-ed-type');
            if (target && target.disabled) target = target.parentNode.querySelector('button:not([disabled])');
            if (target) target.focus();
        }

        function commit(focusKey, msg) {
            writeState();
            render(focusKey);
            if (msg) announce(msg);
        }

        // ---- step operations ----
        function move(lane, from, toLane, to) {
            var steps = state.lanes[lane];
            var item = steps.splice(from, 1)[0];
            if (!item) return;
            var dest = state.lanes[toLane];
            if (to > dest.length) to = dest.length;
            if (to < 0) to = 0;
            dest.splice(to, 0, item);
        }

        canvas.addEventListener('click', function (ev) {
            var b = ev.target.closest('[data-act]');
            if (!b || !canvas.contains(b)) return;
            var act = b.getAttribute('data-act');
            var lane = b.getAttribute('data-lane');
            var idx = parseInt(b.getAttribute('data-idx'), 10);
            var steps = lane ? state.lanes[lane] : null;
            switch (act) {
            case 'focus-trigger':
                if (triggerSel) triggerSel.focus();
                return;
            case 'add-cond': state.editing = {kind: 'new-cond'}; render(); return;
            case 'edit-cond': state.editing = {kind: 'cond', idx: idx}; render(); return;
            case 'del-cond': state.conds.splice(idx, 1); state.editing = null; commit('add-cond', 'Condition deleted'); return;
            case 'add-step': state.editing = {kind: 'new-step', lane: lane}; render(); return;
            case 'edit-step': state.editing = {kind: 'step', lane: lane, idx: idx}; render(); return;
            case 'del-step':
                steps.splice(idx, 1); state.editing = null;
                commit('add-step-' + lane, 'Step deleted from ' + LANES[lane]); return;
            case 'up':
                move(lane, idx, lane, idx - 1);
                commit('step-' + lane + '-' + (idx - 1) + '-up', 'Moved to position ' + idx); return;
            case 'down':
                move(lane, idx, lane, idx + 1);
                commit('step-' + lane + '-' + (idx + 1) + '-down', 'Moved to position ' + (idx + 2)); return;
            case 'swap':
                var other = lane === 'then' ? 'else' : 'then';
                move(lane, idx, other, state.lanes[other].length);
                commit('step-' + other + '-' + (state.lanes[other].length - 1) + '-edit', 'Step moved to the ' + LANES[other] + ' branch'); return;
            case 'cancel':
                var was = state.editing; state.editing = null;
                render(was && was.kind.indexOf('cond') !== -1 ? 'add-cond' : 'add-step-' + ((was && was.lane) || 'then'));
                return;
            case 'save':
                saveEditor(b.closest('.wf-editor'));
                return;
            }
        });

        function saveEditor(wrap) {
            var ed = state.editing;
            if (!ed || !wrap) return;
            var type = wrap.querySelector('.wf-ed-type').value;
            var valEl = wrap.querySelector('.wf-ed-value');
            var value = valEl ? valEl.value : '';
            if (ed.kind === 'cond' || ed.kind === 'new-cond') {
                var cond = {field: type, value: BOOL_FIELDS[type] ? value === 'true' : value};
                // A field appears once in the stored JSON object: an edit
                // replaces its own row, and any other row with that field goes.
                if (ed.kind === 'cond') {
                    state.conds[ed.idx] = cond;
                    state.conds = state.conds.filter(function (c, i) { return i === ed.idx || c.field !== type; });
                } else {
                    var at = -1;
                    state.conds.forEach(function (c, i) { if (c.field === type) at = i; });
                    if (at >= 0) state.conds[at] = cond; else state.conds.push(cond);
                }
                state.editing = null;
                commit('add-cond', 'Condition saved');
            } else {
                var step = {type: type, value: value};
                var lane = ed.lane;
                if (ed.kind === 'step') state.lanes[lane][ed.idx] = step;
                else state.lanes[lane].push(step);
                var i = ed.kind === 'step' ? ed.idx : state.lanes[lane].length - 1;
                state.editing = null;
                commit('step-' + lane + '-' + i + '-edit', 'Step saved in ' + LANES[lane]);
            }
        }

        canvas.addEventListener('keydown', function (ev) {
            var wrap = ev.target.closest && ev.target.closest('.wf-editor');
            if (!wrap) return;
            if (ev.key === 'Escape') { ev.preventDefault(); wrap.querySelector('[data-act="cancel"]').click(); }
            else if (ev.key === 'Enter' && ev.target.tagName !== 'TEXTAREA') { ev.preventDefault(); saveEditor(wrap); }
        });

        // ---- drag and drop (buttons above do the same from the keyboard) ----
        function dropIndex(list, y) {
            var items = Array.prototype.slice.call(list.querySelectorAll('.wf-step'));
            for (var i = 0; i < items.length; i++) {
                var r = items[i].getBoundingClientRect();
                if (y < r.top + r.height / 2) return i;
            }
            return items.length;
        }

        canvas.addEventListener('dragstart', function (ev) {
            var step = ev.target.closest && ev.target.closest('.wf-step');
            if (!step || state.editing) { if (step) ev.preventDefault(); return; }
            dragFrom = {lane: step.getAttribute('data-lane'), idx: parseInt(step.getAttribute('data-idx'), 10)};
            step.classList.add('wf-dragging');
            try { ev.dataTransfer.setData('text/plain', 'wf-step'); ev.dataTransfer.effectAllowed = 'move'; } catch (e) { /* older browsers */ }
        });
        canvas.addEventListener('dragend', function () {
            dragFrom = null;
            canvas.querySelectorAll('.wf-dragging, .wf-drop-target').forEach(function (n) { n.classList.remove('wf-dragging', 'wf-drop-target'); });
        });
        canvas.addEventListener('dragover', function (ev) {
            var lane = ev.target.closest && ev.target.closest('.wf-lane');
            if (!lane || !dragFrom) return;
            ev.preventDefault();
            canvas.querySelectorAll('.wf-drop-target').forEach(function (n) { if (n !== lane) n.classList.remove('wf-drop-target'); });
            lane.classList.add('wf-drop-target');
        });
        canvas.addEventListener('drop', function (ev) {
            var laneEl = ev.target.closest && ev.target.closest('.wf-lane');
            if (!laneEl || !dragFrom) return;
            ev.preventDefault();
            var toLane = laneEl.getAttribute('data-lane');
            var to = dropIndex(laneEl.querySelector('.wf-step-list'), ev.clientY);
            if (toLane === dragFrom.lane && to > dragFrom.idx) to -= 1;
            move(dragFrom.lane, dragFrom.idx, toLane, to);
            dragFrom = null;
            commit(null, 'Step moved to ' + LANES[toLane] + ' position ' + (to + 1));
        });

        // ---- view toggle ----
        function setView(view, remember) {
            if (view === 'canvas') {
                if (!api.isLocked()) api.serialize();   // form rows -> JSON
                readState();
                render();
                canvas.hidden = false;
            } else {
                if (builder.getAttribute('data-wf-view') === 'canvas') {
                    writeState();
                    api.reload();                         // JSON -> form rows
                }
                canvas.hidden = true;
            }
            builder.setAttribute('data-wf-view', view);
            toggles.forEach(function (t) {
                var on = t.getAttribute('data-wf-view-btn') === view;
                t.classList.toggle('active', on);
                t.setAttribute('aria-pressed', on ? 'true' : 'false');
            });
            if (remember) { try { window.localStorage.setItem(STORE_KEY, view); } catch (e) { /* storage unavailable */ } }
        }

        toggles.forEach(function (t) {
            t.addEventListener('click', function () { setView(t.getAttribute('data-wf-view-btn'), true); });
        });
        if (triggerSel) triggerSel.addEventListener('change', function () {
            if (builder.getAttribute('data-wf-view') === 'canvas') render();
        });
        // Raw JSON edited while the canvas shows: redraw from it.
        [condJSON, actionJSON, elseJSON].forEach(function (ta) {
            ta.addEventListener('change', function () {
                if (builder.getAttribute('data-wf-view') === 'canvas') { readState(); render(); }
            });
        });

        var saved = null;
        try { saved = window.localStorage.getItem(STORE_KEY); } catch (e) { saved = null; }
        if (saved === 'canvas') setView('canvas', false);
    });
})();

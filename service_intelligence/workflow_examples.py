"""Built-in example checklist templates (115.7 / 115.8).

Seeded once by migration 0004_workflows and by the management command
``si_seed_workflow_examples``. Every example is a draft, inactive and marked
``is_example``: an administrator reviews, edits and approves it before anyone
can apply it to a ticket. Seeding is idempotent by name (an example that
exists in any version is left alone).

Steps refer to each other by ``key``; ``after`` names the step they depend on
and ``branch`` ('pass' / 'fail') makes them an IF/THEN branch of that step;
``phase`` (115.9: 'pre' / 'onsite' / 'post') places an onsite visit step.
"""

EXAMPLES = [
    {
        'name': 'Example: Remote troubleshooting',
        'category': 'remote',
        'description': 'A standard remote session: confirm the problem, connect with the customer\'s '
                       'consent, diagnose, fix, verify and document.',
        'steps': [
            {'key': 'confirm', 'title': 'Confirm the reported problem and who is affected',
             'instructions': 'Restate the problem to the customer; note error messages and when it started.',
             'minutes': 5},
            {'key': 'consent', 'title': 'Get the customer\'s consent to connect remotely',
             'ack': True, 'after': 'confirm', 'minutes': 2},
            {'key': 'diagnose', 'title': 'Diagnose: event logs, recent changes, disk, network',
             'after': 'consent', 'minutes': 15,
             'instructions': 'Record what you checked and what you found in the evidence note.',
             'evidence': True},
            {'key': 'fix', 'title': 'Apply the fix', 'after': 'diagnose', 'minutes': 15,
             'rollback': 'Undo the change (restore the previous setting, version or snapshot) and tell the '
                         'customer before ending the session.'},
            {'key': 'verify', 'title': 'Verify with the customer that the problem is gone',
             'after': 'fix', 'ack': True, 'minutes': 5},
            {'key': 'doc', 'title': 'Document the cause and the resolution', 'after': 'verify',
             'evidence': True, 'minutes': 5},
        ],
    },
    {
        'name': 'Example: Onsite visit',
        'category': 'onsite',
        'description': 'Preparation, arrival, work and sign-off for a visit to a customer site.',
        'steps': [
            {'key': 'prep', 'title': 'Review the ticket, site notes and access requirements', 'minutes': 10,
             'phase': 'pre'},
            {'key': 'parts', 'title': 'Pack tools and parts', 'after': 'prep', 'minutes': 10, 'phase': 'pre'},
            {'key': 'arrive', 'title': 'Check in with the site contact on arrival', 'after': 'parts',
             'minutes': 5, 'phase': 'onsite'},
            {'key': 'work', 'title': 'Carry out the work', 'after': 'arrive', 'minutes': 60,
             'evidence': True, 'phase': 'onsite',
             'instructions': 'Take before/after photos and attach them to the ticket.'},
            {'key': 'test', 'title': 'Test with the customer', 'after': 'work', 'ack': True, 'minutes': 10,
             'phase': 'onsite'},
            {'key': 'tidy', 'title': 'Remove packaging and old parts; leave the area tidy', 'after': 'test',
             'required': False, 'minutes': 5, 'phase': 'onsite'},
            {'key': 'notes', 'title': 'Write up the visit before leaving', 'after': 'test', 'evidence': True,
             'minutes': 10, 'phase': 'post'},
        ],
    },
    {
        'name': 'Example: Network troubleshooting',
        'category': 'network',
        'description': 'Branching example: whether the default gateway answers decides the next tests '
                       '(gateway reachable → DNS tests; not reachable → cabling, switch port, VLAN, IP '
                       'configuration).',
        'steps': [
            {'key': 'scope', 'title': 'Confirm which devices and users are affected', 'minutes': 5},
            {'key': 'gw', 'title': 'Ping the default gateway from an affected device',
             'description': 'Record Pass when the gateway answers, Fail when it does not.',
             'after': 'scope', 'minutes': 5},
            {'key': 'dns1', 'title': 'Resolve a public and an internal name (nslookup)',
             'after': 'gw', 'branch': 'pass', 'minutes': 5},
            {'key': 'dns2', 'title': 'Check the device\'s DNS servers and flush the DNS cache',
             'after': 'dns1', 'minutes': 5},
            {'key': 'cable', 'title': 'Check cabling and link lights', 'after': 'gw', 'branch': 'fail',
             'minutes': 5},
            {'key': 'port', 'title': 'Check the switch port status and errors', 'after': 'cable',
             'minutes': 10},
            {'key': 'vlan', 'title': 'Verify the VLAN assignment of the port', 'after': 'port', 'minutes': 5},
            {'key': 'ip', 'title': 'Verify the IP configuration (DHCP lease or static address)',
             'after': 'vlan', 'minutes': 5},
            {'key': 'confirm', 'title': 'Confirm with the user that connectivity is restored',
             'ack': True, 'minutes': 5},
            {'key': 'doc', 'title': 'Document the cause and the fix', 'evidence': True, 'minutes': 5},
        ],
    },
]


def seed_examples(Template, Step):
    """Create the examples that don't exist yet. Works with real and
    historical (migration) models. Returns the number created."""
    created = 0
    for example in EXAMPLES:
        if Template.objects.filter(name=example['name']).exists():
            continue
        template = Template.objects.create(
            name=example['name'], description=example['description'], category=example['category'],
            status='draft', is_active=False, is_example=True, version=1,
        )
        by_key = {}
        # 115.9 added `phase`; the 0004 migration's historical model has no such field.
        has_phase = any(f.name == 'phase' for f in Step._meta.get_fields())
        for n, spec in enumerate(example['steps'], 1):
            extra = {'phase': spec.get('phase', '')} if has_phase else {}
            by_key[spec['key']] = Step.objects.create(
                template=template, order=n, title=spec['title'],
                description=spec.get('description', ''), instructions=spec.get('instructions', ''),
                rollback_instructions=spec.get('rollback', ''),
                required=spec.get('required', True), estimated_minutes=spec.get('minutes'),
                requires_evidence=spec.get('evidence', False),
                requires_customer_ack=spec.get('ack', False),
                requires_approval=spec.get('approval', False),
                depends_on=by_key.get(spec.get('after')), branch_on=spec.get('branch', ''), **extra,
            )
        created += 1
    return created

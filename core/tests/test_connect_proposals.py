"""Agit8or Connect MSP contract proposals (roadmap 79.75): the draft schemas are
valid JSON Schema documents, strict at the top level, and every one is described
in docs/agit8or-connect/proposals/MSP_CONTRACTS.md. Proposals only: nothing here
is implemented or advertised."""
import json
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

PROPOSALS = Path(settings.BASE_DIR) / 'docs' / 'agit8or-connect' / 'proposals'
SCHEMAS = sorted((PROPOSALS / 'schemas').glob('*.schema.json'))


class ConnectProposalSchemaTests(SimpleTestCase):
    def test_expected_schemas_exist(self):
        names = {p.name for p in SCHEMAS}
        for name in ('company', 'site', 'contact', 'asset', 'endpoint-inventory', 'backup-inventory', 'ticket-sync'):
            self.assertIn(f'msp.{name}-1.schema.json', names)

    def test_every_schema_is_strict_json(self):
        for path in SCHEMAS:
            with self.subTest(schema=path.name):
                doc = json.loads(path.read_text(encoding='utf-8'))
                self.assertTrue(doc['$schema'].startswith('https://json-schema.org/draft/2020-12/'))
                self.assertTrue(doc['title'])
                self.assertIs(doc['additionalProperties'], False)
                self.assertEqual(doc['type'], 'object')
                self.assertIn('schema', doc['required'])
                self.assertIn('revision', doc['required'])
                self.assertTrue(doc['properties']['schema']['const'].startswith('msp.'))

    def test_schemas_are_valid_json_schema_when_validator_available(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest('jsonschema is not installed')
        for path in SCHEMAS:
            with self.subTest(schema=path.name):
                jsonschema.Draft202012Validator.check_schema(json.loads(path.read_text(encoding='utf-8')))

    def test_document_mentions_every_schema_and_states_proposal_status(self):
        text = (PROPOSALS / 'MSP_CONTRACTS.md').read_text(encoding='utf-8')
        for path in SCHEMAS:
            self.assertIn(path.name, text)
        self.assertIn('not implemented', text.lower())
        self.assertIn('not advertised', text.lower())

"""Diagram XML is parsed without DTDs or entity expansion (117.14)."""
from django.test import SimpleTestCase

from docs.utils import parse_diagram_xml_info

BOMB = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        '<mxGraphModel><root><mxCell value="&b;"/></root></mxGraphModel>')


class DiagramXmlParsingTests(SimpleTestCase):
    def test_plain_diagram_is_counted(self):
        info = parse_diagram_xml_info('<mxGraphModel><root><mxCell value="a"/><mxCell value="b"/>'
                                      '</root></mxGraphModel>')
        self.assertEqual(info['total_elements'], 2)
        self.assertTrue(info['has_content'])

    def test_entity_expansion_document_is_refused(self):
        info = parse_diagram_xml_info(BOMB)
        self.assertEqual(info['total_elements'], 0)
        self.assertFalse(info['has_content'])
        self.assertIn('error', info)

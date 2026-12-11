"""117.24: document HTML cannot carry behaviour attributes; imports have resource limits."""
import io
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from docs.models import Document
from docs.services import document_import


def _render(body):
    return Document(title='t', body=body, content_type='html').render_content()


class DocumentDataAttributeTests(SimpleTestCase):
    def test_behaviour_data_attributes_are_removed(self):
        html = _render('<a href="#" data-action="eval" data-arg="alert(1)" data-click="#x" '
                       'data-open-url="javascript:alert(1)" data-confirm="x" data-bs-toggle="modal">go</a>'
                       '<div data-on-change="fetch" data-args=\'["x"]\'>y</div>')
        for attr in ('data-action', 'data-arg', 'data-click', 'data-open-url', 'data-confirm',
                     'data-bs-toggle', 'data-on-change', 'data-args'):
            self.assertNotIn(attr, html)
        self.assertIn('go</a>', html)

    def test_quill_attributes_survive_with_valid_values(self):
        html = _render('<ol><li data-list="bullet">a</li><li data-list="javascript:x">b</li></ol>'
                       '<pre data-language="python">x</pre><table><tr><td data-row="row-ab12">c</td></tr></table>')
        self.assertIn('data-list="bullet"', html)
        self.assertNotIn('javascript', html)
        self.assertIn('data-language="python"', html)
        self.assertIn('data-row="row-ab12"', html)


def _docx(document_xml: bytes, extra=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('word/document.xml', document_xml)
        for name, data in extra:
            zf.writestr(name, data)
    return SimpleUploadedFile('d.docx', buf.getvalue())


class ImportLimitTests(SimpleTestCase):
    NS = b'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def test_small_docx_still_imports(self):
        xml = b'<w:document ' + self.NS + b'><w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>'
        result = document_import.extract_document_text(_docx(xml))
        self.assertTrue(result['success'], result)
        self.assertEqual(result['text'], 'Hello')

    def test_decompression_bomb_docx_is_refused(self):
        bomb = b'<w:document ' + self.NS + b'><w:body>' + b' ' * (document_import.MAX_DOCX_XML_BYTES + 10) + \
            b'</w:body></w:document>'
        upload = _docx(bomb)
        self.assertLess(upload.size, 1024 * 1024, 'compresses to well under a megabyte')
        result = document_import.extract_document_text(upload)
        self.assertFalse(result['success'])
        self.assertIn('too large', result['error'])

    def test_too_many_parts_is_refused(self):
        xml = b'<w:document ' + self.NS + b'/>'
        upload = _docx(xml, extra=[(f'x/{i}', b'') for i in range(document_import.MAX_DOCX_MEMBERS + 1)])
        result = document_import.extract_document_text(upload)
        self.assertFalse(result['success'])
        self.assertIn('too many parts', result['error'])

    def test_oversized_file_is_refused_before_parsing(self):
        upload = SimpleUploadedFile('big.txt', b'a')
        upload.size = document_import.MAX_IMPORT_FILE_BYTES + 1
        result = document_import.extract_document_text(upload)
        self.assertFalse(result['success'])

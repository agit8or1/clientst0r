"""117.24: a spreadsheet import is refused before an oversized workbook is parsed."""
import io
import zipfile
from unittest import mock

from django.test import SimpleTestCase

from imports.services import tabular


class SpreadsheetLimitTests(SimpleTestCase):
    def _xlsx_bomb(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('xl/sharedStrings.xml', b' ' * (tabular.MAX_XLSX_UNCOMPRESSED_BYTES + 1))
        buf.seek(0)
        return buf

    def test_decompression_bomb_is_refused_without_loading(self):
        with mock.patch('openpyxl.load_workbook') as load:
            with self.assertRaises(tabular.TabularError):
                tabular.read_tabular(self._xlsx_bomb(), 'bomb.xlsx')
        load.assert_not_called()

    def test_oversized_upload_is_refused(self):
        with mock.patch.object(tabular, 'MAX_SPREADSHEET_BYTES', 10):
            with self.assertRaises(tabular.TabularError):
                tabular.read_tabular(io.BytesIO(b'PK' + b'x' * 20), 'big.xlsx')

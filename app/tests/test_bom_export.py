"""Excel BOM export and STEP logo stripping integration tests."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.core.app_logging import close_logging
from lcsc3d.services import backend
from lcsc3d.services.bom_export import HEADERS, bom_output_path, bom_rows, build_bom_xlsx
from lcsc3d.services.results import Result
from test_step_logo import separate_logo_step


NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def sheet_rows(payload):
    with zipfile.ZipFile(__import__('io').BytesIO(payload)) as archive:
        self_check = ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
        self_check.findall('.//m:row', NS)
        rows = []
        for row in self_check.findall('.//m:row', NS):
            rows.append([''.join(cell.itertext()) for cell in row.findall('m:c', NS)])
        return rows


class BomExportTests(unittest.TestCase):
    def test_workbook_is_valid_ooxml_with_complete_bom_columns(self):
        results = [
            Result('C20197', '成功', title='1KΩ (102) ±5%', model='R0603', brand='UNI-ROYAL',
                   package='0603', stock='62600', price='0.0034', currency_symbol='¥',
                   description='1KΩ ±5% 1/10W <贴片>', message='已保存 STEP'),
            Result('C2040', '部分完成', title='RP2040', brand='Raspberry Pi',
                   stock='0', price='', message='失败 & 重试'),
        ]
        rows = bom_rows(results, {'C20197': {'brand': '覆盖品牌', 'stock': 123456, 'price': '8.23',
                                             'currency_symbol': '¥', 'description': '来自列表简介'}})
        payload = build_bom_xlsx(rows)
        parsed = sheet_rows(payload)
        self.assertEqual(parsed[0], list(HEADERS))
        self.assertNotIn('备注', parsed[0])
        self.assertEqual(len(parsed[0]), 9)
        self.assertEqual(parsed[1][1:9], ['C20197', '1KΩ (102) ±5%', '覆盖品牌', '0603', '123,456',
                                          '¥8.23', '来自列表简介', '成功'])
        self.assertEqual(parsed[2][1:9], ['C2040', 'RP2040', 'Raspberry Pi', '', '0', '', '', '部分完成'])
        with zipfile.ZipFile(__import__('io').BytesIO(payload)) as archive:
            workbook = archive.read('xl/workbook.xml').decode('utf-8')
            sheet = archive.read('xl/worksheets/sheet1.xml').decode('utf-8')
            styles = archive.read('xl/styles.xml')
        self.assertIn('BOM清单', workbook)
        self.assertNotIn('失败 &amp; 重试', sheet)
        self.assertIn('autoFilter', sheet)
        self.assertIn('topLeftCell="A2"', sheet)
        style_text = styles.decode('utf-8')
        self.assertIn('<color rgb="FF000000"/>', style_text)
        self.assertIn('fgColor rgb="FFFFFFFF"', style_text)
        self.assertIn('vertical="center" wrapText="1"', style_text)
        self.assertNotIn('FF1F4E79', style_text)

    def test_control_characters_are_removed_and_xml_is_escaped(self):
        payload = build_bom_xlsx([{'序号': '1', '物料编号': 'C1', '型号': '=1+1\x00',
                                   '简介': '<a & b>', '单价': '=cmd'}])
        parsed = sheet_rows(payload)
        self.assertEqual(parsed[1][2], '=1+1')
        self.assertEqual(parsed[1][7], '<a & b>')
        self.assertEqual(parsed[1][6], '=cmd')

    def test_output_path_avoids_overwriting_existing_bom(self):
        with tempfile.TemporaryDirectory() as folder:
            first = bom_output_path(folder)
            first.write_bytes(b'existing')
            second = bom_output_path(folder)
            self.assertNotEqual(first, second)
            self.assertEqual(second.stem, first.stem + '_2')

    def test_bom_only_batch_queries_metadata_and_writes_workbook(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            metadata = {
                'C20197': {'title': '列表型号', 'brand': '列表品牌', 'package': '0603',
                           'stock': 100, 'price': '0.10', 'currency_symbol': '¥',
                           'description': '列表简介'},
            }

            def lookup(part, api):
                return {'title': part + ' 型号', 'model': 'M' + part, 'brand': '',
                        'package': '0603', 'stock': 200, 'price': '0.20',
                        'currency_symbol': '¥', 'description': '官方简介'}

            options = backend.Options(root, (), bom=True, bom_metadata=metadata)
            with patch.object(backend, 'get_component_metadata', side_effect=lookup):
                rows = backend.download_batch(['C20197', 'C2040'], options, api=object())
            self.assertEqual([row.status for row in rows], ['成功', '成功'])
            self.assertEqual(rows[0].part, 'C20197')
            bom_file = Path(rows[0].bom_file)
            self.assertEqual(rows[1].bom_file, str(bom_file))
            self.assertEqual(bom_file.parent, root / 'BOM')
            self.assertTrue(bom_file.is_file())
            self.assertTrue(bom_file.name.startswith('BOM清单_'))
            parsed = sheet_rows(bom_file.read_bytes())
            self.assertEqual(parsed[1][1:9], ['C20197', '列表型号', '列表品牌', '0603',
                                              '100', '¥0.1', '列表简介', '成功'])
            self.assertEqual(parsed[2][1:9], ['C2040', 'C2040 型号', '', '0603',
                                              '200', '¥0.2', '官方简介', '成功'])
            self.assertEqual(rows[0].export_errors, [])

    def test_bom_failure_is_reported_without_hiding_completed_exports(self):
        with tempfile.TemporaryDirectory() as folder:
            blocker = Path(folder) / 'not-a-directory'
            blocker.write_text('x', encoding='utf-8')
            options = backend.Options(blocker, ('STEP',), bom=True)
            result = Result('C2040', '成功', files=['model.step'], message='已保存 STEP')
            attached = backend._attach_bom_results([result], options)
            self.assertIsNone(attached)
            self.assertEqual(result.status, '部分完成')
            self.assertEqual(result.bom_file, '')
            self.assertTrue(any('BOM 清单生成失败' in error for error in result.export_errors))
            self.assertIn('BOM 清单生成失败', result.message)

    def test_cancelled_bom_only_batch_removes_workbook(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cancelled = threading.Event()
            cancelled.set()
            options = backend.Options(root, (), bom=True)
            with patch.object(backend, 'get_component_metadata') as lookup:
                rows = backend.download_batch(['C20197'], options, cancelled=cancelled, api=object())
            lookup.assert_not_called()
            self.assertEqual(rows[0].status, '已取消')
            self.assertFalse(list(root.rglob('BOM清单_*.xlsx')))


class StepLogoDownloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        environment = patch.dict(os.environ, {'LOCALAPPDATA': str(self.root / 'profile')})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(close_logging)
        data = json.loads((Path(__file__).parent / 'fixtures' / 'C2040.json').read_text(encoding='utf-8'))
        self.api = backend.NetworkApi()
        self.api.get_cad_data_of_component = lambda part: copy.deepcopy(data)
        self.raw_step = separate_logo_step().encode('utf-8')
        self.api.get_step_3d_model = lambda uuid: self.raw_step
        self.api.get_raw_3d_model_obj = lambda uuid: b'v 0 0 0'

    def test_step_logo_can_be_stripped_or_preserved(self):
        for strip in (True, False):
            with self.subTest(strip=strip):
                destination = self.root / ('strip' if strip else 'raw')
                options = backend.Options(destination, ('STEP',), bind_3d_models=False,
                                          strip_step_logo=strip)
                rows = backend.download_batch(['C2040'], options, api=self.api)
                self.assertEqual(rows[0].status, '成功')
                step_file = next(path for path in destination.rglob('*.step'))
                payload = step_file.read_bytes()
                if strip:
                    self.assertNotIn(b'Logo[', payload)
                    self.assertIn(b'MainBody', payload)
                else:
                    self.assertEqual(payload, self.raw_step)


if __name__ == '__main__':
    unittest.main()
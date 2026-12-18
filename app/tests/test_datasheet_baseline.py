"""Deterministic datasheet baseline extraction, persistence and check integration."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lcsc3d.core.errors import Cancelled, DownloadError
from lcsc3d.core.i18n import set_language
from lcsc3d.eda.datasheet_check import (PACKAGE_TYPE_LABELS, DatasheetBaseline,
                                        classify_package_type, compare_footprint_datasheet,
                                        compare_model_datasheet, footprint_measurements,
                                        parse_datasheet_pages)
from lcsc3d.eda.easyeda_import import parse_component
from lcsc3d.eda.eda_ir import Component, Model3D, ModelPlacement, D
from lcsc3d.eda.footprint_check import check_footprint
from lcsc3d.eda.model_check import check_model
from lcsc3d.services.datasheet_baseline import (baseline_path, clear_baseline,
                                                extract_datasheet_candidates, load_baseline,
                                                read_pdf_pages, save_baseline)
from test_footprint_check import make_component, chip_pads, make_pad
from test_model_check import box_obj, fixture

FIXTURES = Path(__file__).parent / 'fixtures'


def make_pdf(lines):
    stream = ['BT', '/F1 11 Tf']
    y = 760
    for line in lines:
        escaped = line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
        stream.append(f'1 0 0 1 20 {y} Tm ({escaped}) Tj')
        y -= 18
    stream.append('ET')
    content = ('\n'.join(stream) + '\n').encode('latin-1')
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
        b'/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
        b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content + b'endstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    out = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{index} 0 obj\n'.encode() + obj + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n'.encode()
    out += b'0000000000 65535 f \n'
    for offset in offsets:
        out += f'{offset:010d} 00000 n \n'.encode()
    out += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return bytes(out)


PDF_LINES = [
    'Package Dimensions (mm)',
    'Body Length L = 7.00 mm',
    'Body Width W = 7.00 mm',
    'Body Height H = 1.40 mm',
    'Recommended Land Pattern',
    'Pin count: 56',
    'Pitch e = 0.40 mm',
    'Pad width b = 0.25 mm',
    'Pad length l = 0.90 mm',
    'Pad span X = 8.80 mm',
    'Pad span Y = 8.80 mm',
]


class IsolatedCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = patch.dict(os.environ, {'LOCALAPPDATA': str(self.folder)})
        environment.start()
        self.addCleanup(environment.stop)
        from lcsc3d.core import app_logging
        app_logging.configure_logging(version='test', directory=self.folder / 'LCSC3D' / 'logs')
        self.addCleanup(app_logging.close_logging)
        set_language('zh_CN')
        self.addCleanup(set_language, 'zh_CN')

    def log_text(self):
        return (self.folder / 'LCSC3D' / 'logs' / 'LCSC3D.log').read_text('utf-8')


class ParserTests(unittest.TestCase):
    def test_grouped_outline_and_land_pattern_candidates_use_recommended_pads(self):
        outline = ('PACKAGE OUTLINE\nSmall footprint 6-pin SOT-23 package\n'
                   'A\n3.05\n2.75\nB 1.75\n1.45\n'
                   '2X 0.95\n6X 0.50\n0.25\nDBV0006A SOT-23 - 1.45 mm max height\n'
                   'All linear dimensions are in millimeters')
        land = ('EXAMPLE BOARD LAYOUT\n6X (1.1)\n6X (0.6)\n(2.6)\n2X (0.95)\n'
                'All linear dimensions are in millimeters')
        extraction = parse_datasheet_pages([outline, land])
        self.assertEqual(extraction.candidates['pad_count'].value, 6)
        self.assertEqual(extraction.candidates['pitch'].value, 0.95)
        self.assertEqual(extraction.candidates['pitch'].page, 1)
        self.assertEqual(extraction.candidates['pad_width'].value, 0.6)
        self.assertEqual(extraction.candidates['pad_length'].value, 1.1)
        self.assertEqual(extraction.candidates['pad_width'].page, 2)
        self.assertIn('6X (0.6)', extraction.candidates['pad_width'].snippet)
        for missing in ('body_l', 'body_w', 'body_h', 'pad_span_x', 'pad_span_y'):
            self.assertNotIn(missing, extraction.candidates)

    def test_english_candidates_include_page_and_snippet(self):
        extraction = parse_datasheet_pages([
            'Package Dimensions (mm)\nBody Length L = 7.00 mm\nBody Width W = 7.00 mm',
            'Body Height H = 1.40 mm',
            'Recommended Land Pattern\nPin count: 56\nPitch e = 0.40 mm\nPad width b = 0.25 mm\n'
            'Pad length l = 0.90 mm\nPad span X = 8.80 mm\nPad span Y = 8.80 mm',
        ])
        self.assertEqual(extraction.pages, 3)
        expected = {'body_l': (7.0, 1), 'body_w': (7.0, 1), 'body_h': (1.4, 2),
                    'pad_count': (56, 3), 'pitch': (0.4, 3), 'pad_width': (0.25, 3),
                    'pad_length': (0.9, 3), 'pad_span_x': (8.8, 3), 'pad_span_y': (8.8, 3)}
        for key, (value, page) in expected.items():
            with self.subTest(field=key):
                self.assertIn(key, extraction.candidates)
                self.assertEqual(extraction.candidates[key].value, value)
                self.assertEqual(extraction.candidates[key].page, page)
                self.assertTrue(extraction.candidates[key].snippet)

    def test_chinese_candidates_and_missing_units(self):
        extraction = parse_datasheet_pages([
            '封装尺寸（mm）\n本体长度：3.20 mm\n本体宽度：1.60 mm\n本体高度：0.60 mm',
            '推荐焊盘\n12 引脚\n间距：1.65 mm\n焊盘宽：0.90 mm\n焊盘长：0.95 mm\n跨距 X：2.55 mm\n跨距 Y：0.95 mm',
            'Description\nBody Length 9.9\nNo unit here',
        ])
        self.assertEqual(extraction.candidates['body_l'].value, 3.2)
        self.assertEqual(extraction.candidates['body_h'].value, 0.6)
        self.assertEqual(extraction.candidates['pad_count'].value, 12)
        self.assertEqual(extraction.candidates['pitch'].value, 1.65)
        self.assertEqual(extraction.candidates['pad_span_x'].value, 2.55)
        self.assertEqual(extraction.candidates['pad_span_y'].value, 0.95)

    def test_single_package_mechanical_table_is_parsed(self):
        extraction = parse_datasheet_pages([
            'Package mechanical data\nSymbol millimeters inches\nMin Typ Max Min Typ Max\n'
            'A - - 1.60 - - 0.0630\nD 15.80 16.00 16.20 0.6220 0.6299 0.6378\n'
            'E 15.80 16.00 16.20 0.6220 0.6299 0.6378\ne 0.50 - - 0.0197 - -\n'])
        self.assertFalse(extraction.ambiguous_packages)
        self.assertEqual(extraction.candidates['body_h'].value, 1.6)
        self.assertEqual(extraction.candidates['body_l'].value, 16.0)
        self.assertEqual(extraction.candidates['body_w'].value, 16.0)
        self.assertEqual(extraction.candidates['pitch'].value, 0.5)
        self.assertEqual(extraction.candidates['body_h'].snippet, 'A - - 1.60 - - 0.0630')

    def test_multi_package_datasheet_and_toc_lines_are_not_auto_filled(self):
        extraction = parse_datasheet_pages([
            'LQFP100 package mechanical data\nD 15.80 16.00 16.20\nE 15.80 16.00 16.20',
            'TFBGA100 package mechanical data\nD 7.20 7.40 7.60\nE 7.20 7.40 7.60',
            'Table of contents\n5 Pin descriptions . . . . . . . . . . 55',
        ])
        self.assertTrue(extraction.ambiguous_packages)
        self.assertEqual(set(extraction.packages), {'LQFP100', 'TFBGA100'})
        self.assertEqual(extraction.candidates, {})

    def test_pin_count_ignores_feature_bullets_and_uses_package_code(self):
        extraction = parse_datasheet_pages([
            'Features\n• 3-pin I2S\nTable of contents\n5 Pin descriptions . . . . . . 55',
            'RP2040 QFN-56 package mechanical data\nSymbol millimeters inches\nA - - 0.90\nD 6.90 7.00 7.10\nE 6.90 7.00 7.10',
        ])
        self.assertEqual(extraction.candidates['pad_count'].value, 56)
        self.assertEqual(extraction.candidates['pad_count'].page, 2)
        self.assertEqual(extraction.candidates['body_l'].value, 7.0)
        self.assertIn('QFN-56', extraction.candidates['pad_count'].snippet)

    def test_non_datasheet_text_and_invalid_dimensions_yield_no_candidates(self):
        self.assertEqual(parse_datasheet_pages(['LCSC3D PDF preview 12345']).candidates, {})
        extraction = parse_datasheet_pages(['Package Dimensions (mm)\nBody Length L = 0.00 mm\nPitch e = 99 mm'])
        self.assertEqual(extraction.candidates, {})

    def test_package_type_detection_covers_bga_through_hole_ic_and_chip(self):
        cases = {
            'BGA-100_L10.0-W10.0-P1.0': 'bga',
            'WLCSP-49': 'bga',
            '插件,P=2.54mm': 'through_hole',
            'DIP-8_L9.2-W6.4': 'through_hole',
            '弯插,P=2mm': 'through_hole',
            'CONN-TH_X2026WR-2-04D-46SN': 'through_hole',
            'TO-220-3': 'through_hole',
            'LQFN-56_L7.0-W7.0-P0.4-EP': 'quad',
            'LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL': 'quad',
            'SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL': 'dual',
            'RES-ARRAY-SMD_0603-8P-L3.2-W1.6-BL': 'dual',
            '0603': 'chip',
            'SMD3225-2P': 'chip',
            'SOD-123': 'chip',
            'TO-252-2': 'generic',
            'HY951180A': 'generic',
        }
        for package, expected in cases.items():
            with self.subTest(package=package):
                self.assertEqual(classify_package_type(package), expected)
                self.assertIn(expected, PACKAGE_TYPE_LABELS)
        self.assertEqual(classify_package_type('', (), ['Unknown through-hole connector']), 'through_hole')
        self.assertEqual(classify_package_type('', ('LQFP100', 'TFBGA100')), 'generic')

    def test_baseline_validation_and_mapping(self):
        baseline = DatasheetBaseline.from_mapping({
            'part': ' c2040 ', 'body_l': 7, 'body_w': '7.0', 'body_h': -1, 'pad_count': True,
            'pitch': 0.4, 'pad_width': 1000, 'pad_length': None, 'tolerance': 99,
            'source_file': 'a.pdf\nignored', 'source_sha256': 'bad',
            'source_pages': [3, 3, 0, 'x', 8], 'evidence': {
                'pitch': {'page': 3, 'snippet': 'Pitch e = 0.40 mm'},
                'body_l': {'page': 0, 'snippet': 'bad'}, 'unknown': {'page': 1, 'snippet': 'x'}},
            'confirmed_at': 1700000000,
        })
        self.assertEqual(baseline.part, 'C2040')
        self.assertEqual(baseline.body_l, 7.0)
        self.assertIsNone(baseline.body_w)
        self.assertIsNone(baseline.body_h)
        self.assertIsNone(baseline.pad_count)
        self.assertEqual(baseline.pitch, 0.4)
        self.assertIsNone(baseline.pad_width)
        self.assertEqual(baseline.tolerance, 0.15)
        self.assertEqual(baseline.source_file, 'a.pdf ignored')
        self.assertEqual(baseline.source_sha256, '')
        self.assertEqual(baseline.source_pages, (3, 8))
        self.assertEqual(baseline.evidence, {'pitch': {'page': 3, 'snippet': 'Pitch e = 0.40 mm'}})
        self.assertEqual(baseline.field_count, 2)
        self.assertTrue(baseline.has_model_fields)
        self.assertTrue(baseline.has_footprint_fields)


class BaselineStoreTests(IsolatedCase):
    def sample(self):
        return DatasheetBaseline.from_mapping({
            'part': 'C2040', 'body_l': 7.0, 'body_h': 1.4, 'pitch': 0.4,
            'tolerance': 0.15, 'source_file': 'demo.pdf', 'source_sha256': 'a' * 64,
            'source_pages': [3], 'evidence': {'body_l': {'page': 3, 'snippet': 'Body Length 7.00 mm'}},
        })

    def test_save_load_clear_roundtrip_under_app_data(self):
        stored = save_baseline(self.sample())
        path = baseline_path('C2040')
        self.assertEqual(path, self.folder / 'LCSC3D' / 'datasheets' / 'baselines' / 'C2040.json')
        self.assertTrue(path.is_file())
        self.assertGreater(stored.confirmed_at, 0)
        loaded = load_baseline('c2040')
        self.assertEqual(loaded.body_l, 7.0)
        self.assertEqual(loaded.body_h, 1.4)
        self.assertEqual(loaded.pitch, 0.4)
        self.assertEqual(loaded.source_file, 'demo.pdf')
        self.assertEqual(loaded.evidence['body_l']['page'], 3)
        self.assertTrue(clear_baseline('C2040'))
        self.assertIsNone(load_baseline('C2040'))
        self.assertFalse(clear_baseline('C2040'))
        log_text = self.log_text()
        self.assertIn('datasheet.baseline_saved', log_text)
        self.assertIn('datasheet.baseline_cleared', log_text)
        self.assertNotIn('Body Length 7.00 mm', log_text)

    def test_invalid_baseline_file_is_ignored_and_logged_without_content(self):
        path = baseline_path('C2040')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{not json Body Length 7.00 mm', encoding='utf-8')
        self.assertIsNone(load_baseline('C2040'))
        log_text = self.log_text()
        self.assertIn('datasheet.baseline_invalid', log_text)
        self.assertNotIn('Body Length', log_text)

    def test_invalid_parts_and_empty_baseline_are_rejected(self):
        with self.assertRaises(DownloadError):
            save_baseline(DatasheetBaseline(part='BAD', body_l=1.0))
        with self.assertRaises(DownloadError):
            save_baseline(DatasheetBaseline(part='C2040'))
        self.assertIsNone(load_baseline('bad'))


class PdfExtractionTests(IsolatedCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.pdf = self.folder / 'demo.pdf'
        self.pdf.write_bytes(make_pdf(PDF_LINES))

    def test_read_pdf_pages_and_parse_candidates(self):
        pages, total = read_pdf_pages(self.pdf)
        self.assertEqual(total, 1)
        self.assertEqual(len(pages), 1)
        self.assertIn('Body Length L = 7.00 mm', pages[0])
        extraction = parse_datasheet_pages(pages)
        self.assertEqual(extraction.candidates['body_l'].value, 7.0)
        self.assertEqual(extraction.candidates['pad_count'].value, 56)
        event = threading.Event()
        event.set()
        with self.assertRaises(Cancelled):
            read_pdf_pages(self.pdf, event)
        bad = self.folder / 'bad.pdf'
        bad.write_bytes(b'not a pdf')
        with self.assertRaises(DownloadError):
            read_pdf_pages(bad)

    def test_extract_candidates_from_cached_datasheet(self):
        result_data = {'title': 'Demo', 'files': [{'url': 'https://example.invalid/demo.pdf',
                                                   'path': str(self.pdf)}]}
        with patch('lcsc3d.services.datasheet_baseline.ensure_datasheet', return_value=result_data) as fetch:
            result = extract_datasheet_candidates('C2040')
        fetch.assert_called_once()
        self.assertEqual(result['pages'], 1)
        self.assertEqual(result['candidates']['body_l']['value'], 7.0)
        self.assertEqual(result['candidates']['body_l']['page'], 1)
        self.assertIn('Body Length L = 7.00 mm', result['candidates']['body_l']['snippet'])
        self.assertEqual(result['source_file'], 'demo.pdf')
        self.assertEqual(len(result['source_sha256']), 64)
        self.assertEqual(result['source_pages'], [1])
        log_text = self.log_text()
        self.assertIn('datasheet.extract_completed', log_text)
        self.assertNotIn('Body Length L = 7.00 mm', log_text)


class FootprintDatasheetTests(unittest.TestCase):
    def component(self):
        return make_component()

    def test_no_baseline_keeps_existing_report_unchanged(self):
        report = check_footprint(self.component())
        self.assertIsNone(report.datasheet)
        self.assertFalse(any(finding.code.startswith('datasheet_') for finding in report.findings))

    def test_matching_baseline_passes_all_measured_fields(self):
        component = self.component()
        measured = footprint_measurements(component)
        self.assertEqual(measured, {'pad_span_x': 2.55, 'pad_span_y': 0.95, 'pad_width': 0.9,
                                    'pad_length': 0.95, 'pitch': 1.65, 'pad_count': 2})
        baseline = DatasheetBaseline.from_mapping({
            'part': 'C1', 'pad_count': 2, 'pitch': 1.65, 'pad_width': 0.9,
            'pad_length': 0.95, 'pad_span_x': 2.55, 'pad_span_y': 0.95,
            'tolerance': 0.1, 'source_file': 'demo.pdf', 'source_pages': [2]})
        report = check_footprint(component, baseline=baseline)
        self.assertEqual(report.errors, 0)
        self.assertEqual(report.warnings, 0)
        self.assertEqual(report.datasheet['status'], 'confirmed')
        self.assertEqual(report.datasheet['mismatched'], [])
        self.assertIn('datasheet_footprint_checked',
                      [finding.code for finding in report.findings if finding.severity == 'info'])

    def test_pad_count_pitch_and_pad_size_deviations(self):
        baseline = DatasheetBaseline.from_mapping({
            'part': 'C1', 'pad_count': 3, 'pitch': 1.85, 'pad_width': 1.5,
            'pad_length': 0.95, 'pad_span_x': 3.5, 'tolerance': 0.1})
        report = check_footprint(self.component(), baseline=baseline)
        codes = {finding.code: finding.severity for finding in report.findings}
        self.assertEqual(codes['datasheet_pad_count_mismatch'], 'error')
        self.assertEqual(codes['datasheet_pitch_deviation'], 'warning')
        self.assertEqual(codes['datasheet_pad_width_mismatch'], 'error')
        self.assertEqual(codes['datasheet_pad_span_x_mismatch'], 'error')
        self.assertNotIn('datasheet_pad_length_deviation', codes)
        self.assertEqual(set(report.datasheet['mismatched']),
                         {'pad_count', 'pitch', 'pad_width', 'pad_span_x'})
        self.assertEqual(report.errors, 3)
        self.assertEqual(report.warnings, 1)

    def test_swapped_span_axes_match_best_orientation_and_report_swap(self):
        baseline = DatasheetBaseline.from_mapping({
            'part': 'C1', 'pad_span_x': 0.95, 'pad_span_y': 2.65, 'tolerance': 0.15})
        report = check_footprint(self.component(), baseline=baseline)
        self.assertEqual(report.errors, 0)
        self.assertEqual(report.warnings, 0)
        self.assertTrue(report.datasheet['swapped_axes'])
        self.assertEqual(report.datasheet['mismatched'], [])
        mismatch = DatasheetBaseline.from_mapping({
            'part': 'C1', 'pad_span_x': 0.6, 'pad_span_y': 2.5, 'tolerance': 0.1})
        report = check_footprint(self.component(), baseline=mismatch)
        self.assertTrue(report.datasheet['swapped_axes'])
        self.assertEqual(report.datasheet['mismatched'], ['pad_span_x'])
        self.assertIn('跨距 Y（对应手册 X）', str(report.findings[0].message))

    def test_through_hole_pads_measure_outer_size_and_median_drill(self):
        pads = [
            make_pad('1', 0, 0, 1.6, 1.6, shape='ellipse', drill=1.0),
            make_pad('2', 2.54, 0, 1.6, 1.6, shape='ellipse', drill=1.0),
            make_pad('3', 5.08, 0, 2.0, 2.0, shape='ellipse', drill=1.2),
            make_pad('4', 7.62, 0, 2.4, 1.2, shape='oval', drill=1.4, rotation=90),
            make_pad('', 10, 0, 3.2, 3.2, shape='ellipse', drill=3.2, mechanical=True),
        ]
        component = make_component('TH', pads=pads, pins=('1', '2', '3', '4'))
        measured = footprint_measurements(component)
        self.assertEqual(measured['pad_count'], 4)
        self.assertEqual(measured['pad_width'], 1.6)
        self.assertEqual(measured['pad_length'], 1.8)
        self.assertEqual(measured['hole_diameter'], 1.1)
        self.assertEqual(measured['pitch'], 2.54)
        self.assertAlmostEqual(measured['pad_span_x'], 9.02)
        baseline = DatasheetBaseline.from_mapping({
            'part': 'C1', 'pad_width': 1.6, 'pad_length': 1.8, 'hole_diameter': 0.9,
            'tolerance': 0.2})
        report = check_footprint(component, baseline=baseline)
        self.assertNotIn('hole_diameter', report.datasheet['mismatched'])
        self.assertIn('hole_diameter', report.datasheet['compared'])
        bad = DatasheetBaseline.from_mapping({
            'part': 'C1', 'hole_diameter': 1.6, 'tolerance': 0.1})
        report = check_footprint(component, baseline=bad)
        codes = {finding.code: finding.severity for finding in report.findings}
        self.assertEqual(codes['datasheet_hole_diameter_mismatch'], 'error')
        self.assertEqual(report.datasheet['mismatched'], ['hole_diameter'])

    def test_baseline_without_pad_fields_or_missing_pads_is_informational(self):
        baseline = DatasheetBaseline.from_mapping({'part': 'C1', 'body_l': 3.0})
        report = check_footprint(self.component(), baseline=baseline)
        info = {finding.code for finding in report.findings if finding.severity == 'info'}
        self.assertIn('datasheet_footprint_fields_missing', info)
        pad_baseline = DatasheetBaseline.from_mapping({'part': 'C1', 'pitch': 1.65})
        empty = check_footprint(Component('C1', footprint=None), baseline=pad_baseline)
        info = {finding.code for finding in empty.findings if finding.severity == 'info'}
        self.assertIn('datasheet_no_pads', info)


class ModelDatasheetTests(unittest.TestCase):
    def setUp(self):
        set_language('zh_CN')
        self.component = fixture('C20197')

    def tearDown(self):
        set_language('zh_CN')

    def baseline(self, **values):
        return DatasheetBaseline.from_mapping({'part': 'C20197', 'body_l': 3.2,
                                               'body_w': 1.6, 'body_h': 0.5,
                                               'tolerance': 0.1, **values})

    def test_no_baseline_keeps_existing_report_unchanged(self):
        report = check_model(self.component, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0.5))
        self.assertIsNone(report.datasheet)

    def test_matching_dimensions_pass(self):
        report = check_model(self.component, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0.5),
                             baseline=self.baseline())
        self.assertEqual(report.state, 'ok')
        self.assertEqual(report.datasheet['status'], 'confirmed')
        self.assertEqual(report.datasheet['mismatched'], [])
        self.assertIn('datasheet_model_checked',
                      [item.code for item in report.findings if item.severity == 'info'])

    def test_height_mismatch_and_dimension_deviation(self):
        mismatch = check_model(self.component, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 1.4),
                               baseline=self.baseline(body_h=0.5))
        self.assertIn('datasheet_model_dimension_mismatch',
                      [item.code for item in mismatch.findings if item.severity == 'error'])
        self.assertEqual(mismatch.datasheet['mismatched'], ['Z'])
        self.assertEqual(mismatch.state, 'error')
        deviation = check_model(self.component, box_obj(-1.675, 1.675, -0.8, 0.8, 0, 0.5),
                                baseline=self.baseline())
        self.assertIn('datasheet_model_dimension_deviation',
                      [item.code for item in deviation.findings if item.severity == 'warning'])
        self.assertEqual(deviation.state, 'warning')

    def test_lw_axis_swap_is_accepted(self):
        report = check_model(self.component, box_obj(-0.8, 0.8, -1.6, 1.6, 0, 0.5),
                             baseline=self.baseline())
        self.assertTrue(report.datasheet['swapped_lw'])
        self.assertEqual(report.datasheet['mismatched'], [])
        self.assertFalse(any(item.severity in ('warning', 'error') and item.code.startswith('datasheet_')
                             for item in report.findings))

    def test_lead_span_skips_body_width_and_keeps_length_and_height_checks(self):
        from lcsc3d.eda.datasheet_check import compare_model_datasheet
        from lcsc3d.eda.model_check import nominal_dimensions
        self.assertEqual(nominal_dimensions('SOT-23-6_L2.9-W1.6-P0.95-LS2.8-BL'),
                         {'L': 2.9, 'W': 1.6, 'LS': 2.8})
        findings, meta = compare_model_datasheet(self.baseline(body_l=2.9, body_h=1.45),
                                                 {'L': 2.9, 'W': 2.81, 'H': 1.65},
                                                 lead_span=2.8)
        self.assertEqual(meta['compared'], ['body_x', 'body_z'])
        self.assertEqual(meta['mismatched'], ['Z'])
        self.assertEqual([item.code for item in findings if item.severity != 'info'],
                         ['datasheet_model_dimension_deviation'])
        square, square_meta = compare_model_datasheet(self.baseline(body_l=7.0, body_w=7.0, body_h=1.4),
                                                      {'L': 9.0, 'W': 9.0, 'H': 1.4},
                                                      lead_span=9.0)
        self.assertEqual(square_meta['compared'], ['body_z'])
        self.assertEqual([item.code for item in square if item.severity != 'info'], [])

    def test_center_offset_and_missing_geometry(self):
        baseline = self.baseline()
        dims = {'L': 3.2, 'W': 1.6, 'H': 0.5}
        findings, meta = compare_model_datasheet(baseline, dims, (0.6, 0.0))
        self.assertIn('datasheet_model_center_deviation', [f.code for f in findings])
        self.assertIn('center', meta['mismatched'])
        findings, meta = compare_model_datasheet(baseline, dims, (1.6, 0.0))
        self.assertIn('datasheet_model_center_mismatch', [f.code for f in findings])
        missing = check_model(self.component, None, baseline=baseline)
        self.assertIn('datasheet_model_geometry_missing',
                      [item.code for item in missing.findings if item.severity == 'info'])

    def test_baseline_without_body_fields_is_informational(self):
        baseline = DatasheetBaseline.from_mapping({'part': 'C20197', 'pitch': 0.4})
        report = check_model(self.component, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0.5), baseline=baseline)
        self.assertIn('datasheet_model_fields_missing',
                      [item.code for item in report.findings if item.severity == 'info'])


class DialogAndUiTests(IsolatedCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def test_review_dialog_is_standalone_popup_and_fields_accept_typing(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        dialog = DatasheetReviewDialog('C2040')
        self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
        dialog._auto_start_timer.stop()
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.isWindow())
        self.assertEqual(dialog.windowFlags() & Qt.Dialog, Qt.Dialog)
        self.assertIsNone(dialog._page_host)
        self.assertLessEqual(dialog.width(), 1280)
        self.assertLessEqual(dialog.height(), 860)
        self.assertEqual(len(dialog._resize_handles), 8)
        self.assertFalse(dialog.diagram.grab().isNull())
        dialog.resize(1180, 780)
        self.app.processEvents()
        grip = dialog._resize_handles[3][1].geometry()
        self.assertEqual((grip.x(), grip.y()), (dialog.width() - 5, dialog.height() - 5))
        spin = dialog.spin_fields['body_l']
        spin.setFocus()
        self.app.processEvents()
        QTest.keyClicks(spin, '3.2')
        self.app.processEvents()
        self.assertEqual(spin.value(), 3.2)
        self.assertIn(spin.lineEdit().text(), ('3.2', '3.20'))
        count = dialog.spin_fields['pad_count']
        count.setFocus()
        self.app.processEvents()
        QTest.keyClicks(count, '12')
        self.app.processEvents()
        self.assertEqual(count.value(), 12)
        self.assertEqual(dialog.spin_fields['body_h'].value(), 0.0)
        self.assertEqual(dialog.spin_fields['body_h'].lineEdit().text(), '')
        spin.lineEdit().selectAll()
        QTest.keyClick(spin, Qt.Key_Delete)
        self.app.processEvents()
        self.assertEqual(spin.value(), 0.0)
        self.assertEqual(spin.lineEdit().text(), '')
        dialog.spin_fields['body_h'].setValue(0.5)
        dialog.reject()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.confirm_bar.isVisibleTo(dialog))
        self.assertEqual(dialog.discard_button.property('variant'), 'danger')
        self.assertFalse(dialog.keep_button.property('variant') == 'danger')

    def test_review_diagram_adapts_to_package_type_and_close_button_is_flush(self):
        from PySide6.QtCore import QBuffer, QIODevice
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog, ReviewDiagram
        dialog = DatasheetReviewDialog('C2040', package='BGA-100_L10.0-W10.0-P1.0')
        self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
        dialog._auto_start_timer.stop()
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.package_type, 'bga')
        self.assertEqual(dialog.diagram.package_type, 'bga')
        self.assertIn('BGA', dialog.package_label.text())
        self.assertIn('BGA', dialog.legend_label.text())
        self.assertEqual(dialog.field_labels['pad_count'].text(), '焊盘/锡球数量')
        header = dialog.close_button.parentWidget()
        self.assertEqual(dialog.close_button.x() + dialog.close_button.width(), header.width())
        self.assertEqual(dialog.close_button.y(), 0)
        self.assertLessEqual(header.height() - (dialog.close_button.y() + dialog.close_button.height()), 1)

        diagram = ReviewDiagram()
        self.addCleanup(diagram.deleteLater)
        diagram.resize(430, 168)
        renders = {}
        for kind in PACKAGE_TYPE_LABELS:
            diagram.set_package_type(kind)
            buffer = QBuffer()
            buffer.open(QIODevice.WriteOnly)
            self.assertTrue(diagram.grab().save(buffer, 'PNG'))
            renders[kind] = bytes(buffer.data())
        self.assertEqual(len(set(renders.values())), len(PACKAGE_TYPE_LABELS))

        other = DatasheetReviewDialog('C2040', package='插件,P=2.54mm')
        self.addCleanup(lambda: (other.force_close(), other.deleteLater()))
        other._auto_start_timer.stop()
        self.assertEqual(other.package_type, 'through_hole')
        self.assertIn('通孔', other.package_label.text())
        self.assertEqual(other.field_labels['pad_count'].text(), '引脚/焊盘数量')

    def test_explicit_package_type_is_not_overwritten_by_generic_extraction(self):
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        for package, expected, label in (
                ('BGA-100_L8.0-W8.0-P0.80-R10-C10-BL', 'bga', 'BGA'),
                ('RJ45-TH_HY951180A', 'through_hole', '通孔'),
                ('CONN-TH_X2026WR-2-04D-46SN', 'through_hole', '通孔')):
            with self.subTest(package=package):
                dialog = DatasheetReviewDialog('C2040', package=package)
                self.addCleanup(lambda d=dialog: (d.force_close(), d.deleteLater()))
                dialog._auto_start_timer.stop()
                result = {**self.extract_result(), 'package': '', 'package_type': 'generic', 'packages': []}
                dialog._extract_loaded(dialog.part, result)
                self.assertEqual(dialog.package_type, expected)
                self.assertEqual(dialog.diagram.package_type, expected)
                self.assertIn(label, dialog.package_label.text())

    def test_bga_diagram_pads_are_centered_inside_body_outline(self):
        from lcsc3d.ui.datasheet_baseline_ui import ReviewDiagram
        diagram = ReviewDiagram()
        self.addCleanup(diagram.deleteLater)
        diagram.set_package_type('bga')
        diagram.resize(430, 168)
        image = diagram.grab().toImage()
        pads = []
        for y in range(42, 101):
            for x in range(115, 202):
                color = image.pixelColor(x, y)
                if color.blue() - color.red() > 30 and color.blue() > 120:
                    pads.append((x, y))
        self.assertTrue(pads)
        min_x, max_x = min(p[0] for p in pads), max(p[0] for p in pads)
        min_y, max_y = min(p[1] for p in pads), max(p[1] for p in pads)
        self.assertLessEqual(abs((min_x - 112) - (204 - max_x)), 2)
        self.assertLessEqual(abs((min_y - 38) - (104 - max_y)), 2)

    def test_bga_side_view_places_balls_below_body_and_detail_has_no_hole(self):
        from lcsc3d.ui.datasheet_baseline_ui import ReviewDiagram
        diagram = ReviewDiagram()
        self.addCleanup(diagram.deleteLater)
        diagram.set_package_type('bga')
        diagram.resize(430, 168)
        image = diagram.grab().toImage()
        tokens = __import__('lcsc3d.ui.app_theme', fromlist=['theme_manager']).theme_manager().tokens
        accent = __import__('PySide6.QtGui', fromlist=['QColor']).QColor(tokens['accent'])
        def is_blue(x, y):
            color = image.pixelColor(x, y)
            return color.blue() - color.red() > 30 and color.blue() > 120
        # Body ends at y=64; solder balls sit below it down to y=74.
        self.assertTrue(any(is_blue(x, 69) for x in range(315, 395)))
        self.assertFalse(any(is_blue(x, 55) for x in range(315, 395)))
        # BGA ball/pad detail is solid, without a through-hole center.
        center = image.pixelColor(357, 114)
        self.assertTrue(is_blue(357, 114))
        self.assertGreater(center.blue() - center.red(), 30)

    def test_through_hole_review_shows_hole_field_and_legend(self):
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        dialog = DatasheetReviewDialog('C1', package='插件,P=2.54mm')
        dialog._auto_start_timer.stop()
        self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
        self.assertIn('hole_diameter', dialog.spin_fields)
        self.assertIn('内孔直径', dialog.legend_label.text())
        self.assertIn('d', dialog.legend_label.text())

    def test_explicit_extract_clears_stale_baseline_values_without_candidates(self):
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        save_baseline(DatasheetBaseline.from_mapping({
            'part': 'C2040', 'body_l': 1.75, 'body_w': 3.05, 'pad_length': 0.62,
            'source_pages': [1], 'evidence': {'body_l': {'page': 1, 'snippet': 'stale'}}}))
        dialog = DatasheetReviewDialog('C2040')
        self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
        dialog._auto_start_timer.stop()
        self.assertEqual(dialog.spin_fields['body_l'].value(), 1.75)
        self.assertTrue(dialog.evidence_buttons['body_l'].isVisibleTo(dialog))
        dialog._apply_candidates = True
        result = self.extract_result()
        result['candidates'] = {'pad_count': {'value': 6, 'page': 1, 'snippet': '6-pin SOT-23'}}
        dialog._extract_loaded(dialog.part, result)
        self.assertEqual(dialog.spin_fields['pad_count'].value(), 6)
        for missing in ('body_l', 'body_w', 'pad_length'):
            self.assertEqual(dialog.spin_fields[missing].value(), 0.0)
        self.assertFalse(dialog.evidence_buttons['body_l'].isVisibleTo(dialog))
        self.assertIn('6-pin SOT-23', dialog.evidence_labels['pad_count'].text())

    def test_existing_baseline_candidates_mismatch_marks_pending_review(self):
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        save_baseline(DatasheetBaseline.from_mapping({
            'part': 'C2040', 'pitch': 0.45, 'pad_count': 6, 'source_pages': [1]}))
        dialog = DatasheetReviewDialog('C2040')
        self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
        dialog._auto_start_timer.stop()
        dialog._apply_candidates = False
        dialog._extract_loaded(dialog.part, self.extract_result())
        self.assertEqual(dialog.state_badge.text(), '● 待确认')
        self.assertIn('与当前确认值不同', dialog.status.text())
        self.assertIn('2', dialog.status.text())

    def test_unified_check_chip_status_and_idle_activation(self):
        from lcsc3d.ui.check_chip import CheckChip
        chip = CheckChip('封装校对')
        self.assertEqual(chip.objectName(), 'checkChip')
        self.assertEqual(chip.height(), 26)
        calls = []
        chip.activated.connect(lambda: calls.append('click'))
        chip.set_status('存疑 1', 'warning', '提示', busy=False)
        self.assertEqual(chip.text(), '● 封装校对 · 存疑 1')
        self.assertEqual(chip.property('state'), 'warning')
        self.assertEqual(chip.toolTip(), '提示')
        chip.click()
        self.assertEqual(calls, ['click'])
        chip.set_status('核对中', 'pending', '', busy=True)
        chip.click()
        self.assertEqual(calls, ['click'])
        self.assertTrue(chip.busy)
        self.assertEqual(chip.property('state'), 'pending')

    def extract_result(self):
        return {'part': 'C2040', 'title': 'Demo', 'pages': 2,
                'package': 'LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL', 'package_type': 'quad',
                'packages': ['LQFP48'],
                'source_file': 'demo.pdf', 'source_sha256': 'b' * 64, 'source_pages': [1],
                'candidates': {
                    'body_l': {'value': 7.0, 'page': 1, 'snippet': 'Body Length L = 7.00 mm'},
                    'pad_count': {'value': 56, 'page': 2, 'snippet': 'Pin count: 56'},
                    'pitch': {'value': 0.4, 'page': 2, 'snippet': 'Pitch e = 0.40 mm'},
                }}

    def test_dialog_extracts_confirms_persists_reopens_and_clears(self):
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        from qt_wait import wait_until
        saved, cleared = [], []
        with patch('lcsc3d.ui.datasheet_baseline_ui.extract_datasheet_candidates',
                   return_value=self.extract_result()):
            dialog = DatasheetReviewDialog('C2040')
            self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
            dialog.saved.connect(lambda part, value: saved.append((part, value)))
            dialog.cleared.connect(cleared.append)
            self.assertEqual(dialog.state_badge.text(), '● 未核对')
            self.assertFalse(dialog.clear_button.isEnabled())
            dialog.extract_button.click()
            wait_until(lambda: dialog.worker is None, timeout=5,
                       message=lambda: dialog.status.text())
            self.app.processEvents()
        self.assertEqual(dialog.spin_fields['body_l'].value(), 7.0)
        self.assertEqual(dialog.spin_fields['pad_count'].value(), 56)
        self.assertEqual(dialog.spin_fields['pitch'].value(), 0.4)
        self.assertTrue(dialog.evidence_buttons['body_l'].isVisibleTo(dialog))
        self.assertIn('第 1 页', dialog.evidence_buttons['body_l'].text())
        self.assertIn('Body Length L = 7.00 mm', dialog.evidence_labels['body_l'].text())
        self.assertIn('已解析 2 页', dialog.status.text())
        self.assertEqual(dialog.state_badge.text(), '● 待确认')
        self.assertEqual(dialog.package_type, 'quad')
        self.assertIn('四边引脚 IC', dialog.package_label.text())
        dialog.spin_fields['pitch'].setValue(0.45)
        self.assertTrue(dialog.save_current())
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0][0], 'C2040')
        stored = load_baseline('C2040')
        self.assertEqual(stored.body_l, 7.0)
        self.assertEqual(stored.pitch, 0.45)
        self.assertIn('body_l', stored.evidence)
        self.assertNotIn('pitch', stored.evidence)
        self.assertEqual(stored.source_file, 'demo.pdf')
        self.assertEqual(stored.source_pages, (1, 2))
        dialog.deleteLater()

        reopened = DatasheetReviewDialog('C2040')
        self.addCleanup(lambda: (reopened.force_close(), reopened.deleteLater()))
        reopened.cleared.connect(cleared.append)
        self.assertEqual(reopened.state_badge.text(), '● 已确认')
        self.assertEqual(reopened.spin_fields['body_l'].value(), 7.0)
        self.assertEqual(reopened.spin_fields['pitch'].value(), 0.45)
        self.assertTrue(reopened.clear_button.isEnabled())
        self.assertIn('第 1 页', reopened.evidence_buttons['body_l'].text())
        self.assertIn('Body Length L = 7.00 mm', reopened.evidence_labels['body_l'].text())
        self.assertTrue(reopened.clear_current())
        self.assertIsNone(load_baseline('C2040'))
        self.assertEqual(cleared, ['C2040'])

    def test_dialog_warns_when_datasheet_has_multiple_packages(self):
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        from qt_wait import wait_until
        result = self.extract_result()
        result.update({'pages': 357, 'package': '', 'package_type': 'generic',
                       'packages': ['LQFP100', 'TFBGA100'],
                       'ambiguous_packages': True, 'candidates': {}})
        dialog = DatasheetReviewDialog('C730183')
        self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
        with patch('lcsc3d.ui.datasheet_baseline_ui.extract_datasheet_candidates', return_value=result):
            dialog.extract_button.click()
            wait_until(lambda: dialog.worker is None, timeout=5,
                       message=lambda: dialog.status.text())
            self.app.processEvents()
        self.assertIn('多个封装版本', dialog.status.text())
        self.assertEqual(dialog.spin_fields['body_l'].value(), 0.0)
        self.assertFalse(dialog.evidence_buttons['body_l'].isVisibleTo(dialog))

    def test_dialog_requires_fields_and_reports_extract_error(self):
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        from qt_wait import wait_until
        dialog = DatasheetReviewDialog('C20197')
        self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
        self.assertFalse(dialog.save_current())
        self.assertIn('至少填写', dialog.status.text())
        with patch('lcsc3d.ui.datasheet_baseline_ui.extract_datasheet_candidates',
                   side_effect=DownloadError('no datasheet')):
            dialog.extract_button.click()
            wait_until(lambda: dialog.worker is None, timeout=5,
                       message=lambda: dialog.status.text())
            self.app.processEvents()
        self.assertIn('提取失败', dialog.status.text())
        self.assertIn('no datasheet', dialog.status.text())
        self.assertEqual(dialog.state_badge.text(), '● 未核对')

    def test_dialog_uses_in_app_confirm_bar_and_evidence_jump(self):
        from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
        from qt_wait import wait_until
        with patch('lcsc3d.ui.datasheet_baseline_ui.extract_datasheet_candidates',
                   return_value=self.extract_result()):
            dialog = DatasheetReviewDialog('C2040')
            self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
            dialog.show()
            wait_until(lambda: dialog.worker is None and dialog.extraction is not None, timeout=5,
                       message=lambda: dialog.status.text())
            self.app.processEvents()
        self.assertEqual(dialog.spin_fields['body_l'].value(), 7.0)
        dialog.spin_fields['body_l'].setValue(7.1)
        dialog.reject()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.confirm_bar.isVisibleTo(dialog))
        dialog.keep_button.click()
        self.assertFalse(dialog.confirm_bar.isVisibleTo(dialog))
        dialog.evidence_buttons['body_l'].click()
        self.assertIn('尚未加载', dialog.status.text())
        self.assertFalse(dialog._dirty is False and dialog.confirm_bar.isVisibleTo(dialog))
        dialog.discard_button.click()
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(load_baseline('C2040'))

    def setUpWindow(self):
        from lcsc3d.ui import main
        for method in ('_setup_preview', 'request_component_info', 'show_preview'):
            stub = patch.object(main.MainWindow, method)
            stub.start()
            self.addCleanup(stub.stop)
        window = main.MainWindow(settings_enabled=False)
        self.addCleanup(window.deleteLater)
        return window

    def test_main_badges_and_refresh_after_baseline_change(self):
        window = self.setUpWindow()
        window.preview_mode = '3d'
        window.current_preview = 'C20197'
        window.update_datasheet_badge()
        self.assertTrue(window.datasheet_chip.isVisibleTo(window))
        self.assertEqual(window.datasheet_chip.text(), '● 手册核对 · 未核对')
        self.assertEqual(window.datasheet_chip.property('state'), 'unchecked')
        save_baseline(DatasheetBaseline.from_mapping({
            'part': 'C20197', 'body_l': 3.2, 'body_w': 1.6, 'body_h': 0.5,
            'source_file': 'demo.pdf', 'source_pages': [4]}))
        window.update_datasheet_badge()
        self.assertEqual(window.datasheet_chip.text(), '● 手册核对 · 已确认')
        self.assertEqual(window.datasheet_chip.property('state'), 'ok')
        self.assertIn('demo.pdf', window.datasheet_chip.toolTip())
        window.model_check_cache['C20197'] = {'report': {
            'state': 'error', 'errors': 1, 'warnings': 0, 'findings': [
                {'severity': 'error', 'code': 'datasheet_model_dimension_mismatch',
                 'message': '3D 模型高度不符'}], 'datasheet': {'status': 'confirmed'}}, 'error': ''}
        window.update_datasheet_badge()
        self.assertEqual(window.datasheet_chip.text(), '● 手册核对 · 异常 1')
        self.assertEqual(window.datasheet_chip.property('state'), 'error')
        self.assertIn('高度不符', window.datasheet_chip.toolTip())
        window.model_check_cache['C20197'] = {'report': {
            'state': 'warning', 'errors': 0, 'warnings': 1, 'findings': [
                {'severity': 'warning', 'code': 'datasheet_model_dimension_deviation',
                 'message': '尺寸偏差'}], 'datasheet': {'status': 'confirmed'}}, 'error': ''}
        window.update_datasheet_badge()
        self.assertEqual(window.datasheet_chip.text(), '● 手册核对 · 存疑 1')
        window.preview_mode = 'pdf'
        window.update_datasheet_badge()
        self.assertEqual(window.datasheet_chip.text(), '● 手册核对 · 已确认')
        window.preview_mode = 'photo'
        window.update_datasheet_badge()
        self.assertFalse(window.datasheet_chip.isVisibleTo(window))

    def test_refresh_datasheet_checks_and_dialog_signal(self):
        window = self.setUpWindow()
        window.preview_mode = 'footprint'
        window.current_preview = 'C5879483'
        window.footprint_cache['C5879483'] = {'report': {}, 'error': ''}
        with patch.object(window, 'recheck_footprint') as recheck:
            window.refresh_datasheet_checks('C5879483')
            recheck.assert_called_once_with()
        self.assertNotIn('C5879483', window.footprint_cache)
        with patch.object(window, 'recheck_model_check') as recheck:
            window.preview_mode = '3d'
            window.model_check_cache['C5879483'] = {'report': {}, 'error': ''}
            window.refresh_datasheet_checks('C5879483')
            recheck.assert_called_once_with()
        self.assertNotIn('C5879483', window.model_check_cache)
        window.preview_mode = 'footprint'
        with patch.object(window, 'recheck_footprint') as recheck:
            dialog = window.open_datasheet_baseline()
            self.assertIsNotNone(dialog)
            self.addCleanup(lambda: (dialog.force_close(), dialog.deleteLater()))
            self.assertEqual(dialog.part, 'C5879483')
            self.assertTrue(dialog.isWindow())
            self.assertIsNone(dialog._page_host)
            dialog._auto_start_timer.stop()
            dialog.spin_fields['body_l'].setValue(3.2)
            self.assertTrue(dialog.save_current())
            recheck.assert_called_once_with()
        self.assertIsNotNone(load_baseline('C5879483'))
        log_text = self.log_text()
        self.assertIn('datasheet.baseline_saved', log_text)
        self.assertIn('datasheet.baseline_confirmed', log_text)


if __name__ == '__main__':
    unittest.main()
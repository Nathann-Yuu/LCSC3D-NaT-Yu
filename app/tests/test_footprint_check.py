"""Deterministic footprint geometry checks and IPC-7351 nominal comparison."""
from decimal import Decimal as D
import json
import os
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.core import i18n
from lcsc3d.eda.eda_ir import Component, Footprint, Graphic, Pad, Pin, Point, Stroke, Symbol, SymbolUnit
from lcsc3d.eda.easyeda_import import parse_component
from lcsc3d.eda.footprint_check import (IPC_CHIP_NOMINAL, check_footprint, pad_polygon, _overlap_depth)

FIXTURES = Path(__file__).parent / 'fixtures'


def dec(value):
    return D(str(value))


def make_pad(number, x=0, y=0, width=0.9, height=0.95, **options):
    center = Point(dec(x), dec(y))
    return Pad(number=number, shape=options.get('shape', 'rect'), center=center, copper_center=center,
               size=Point(dec(width), dec(height)), vertices=options.get('vertices', ()),
               rotation=dec(options.get('rotation', 0)), layer=options.get('layer', 'top_copper'),
               drill=dec(options.get('drill', 0)), slot_length=dec(options.get('slot', 0)),
               plated=options.get('plated', True), mechanical_hole=options.get('mechanical', False))


def chip_pads(pitch=1.65, length=0.90, width=0.95, rotation=0):
    return [make_pad('1', -pitch / 2, 0, length, width, rotation=rotation),
            make_pad('2', pitch / 2, 0, length, width, rotation=rotation)]


def make_component(package='R0603', reference='R?', pads=None, pins=('1', '2'), graphics=()):
    pads = chip_pads() if pads is None else pads
    symbol = Symbol('TEST', reference, (SymbolUnit(1, tuple(Pin(number=number) for number in pins)),))
    footprint = Footprint(package, tuple(pads) + tuple(graphics))
    return Component('C1', 'TEST', footprint_name=package, has_footprint=True,
                     symbol=symbol, footprint=footprint)


def codes(report, severity=None):
    return [finding.code for finding in report.findings if severity is None or finding.severity == severity]


class RealFixtureTests(unittest.TestCase):
    def test_real_samples_pass_deterministic_checks(self):
        for name in ('C163691', 'C20197', 'C2040', 'C23922', 'C2765186', 'C31966', 'C5879483', 'C8734'):
            with self.subTest(part=name):
                component = parse_component(json.loads((FIXTURES / (name + '.json')).read_text('utf-8')), name)
                report = check_footprint(component)
                self.assertTrue(report.passed, [(f.code, str(f.message)) for f in report.findings if f.severity != 'info'])
                self.assertEqual(report.errors, 0)
                self.assertEqual(report.warnings, 0)

    def test_real_0603_resistor_matches_ipc_nominal_reference(self):
        component = parse_component(json.loads((FIXTURES / 'C5879483.json').read_text('utf-8')), 'C5879483')
        report = check_footprint(component)
        self.assertEqual(report.family, 'chip:0603')
        self.assertTrue(report.ipc['passed'])
        self.assertEqual(report.ipc['size'], '0603')
        self.assertEqual(report.ipc['metric'], '1608')
        self.assertAlmostEqual(report.ipc['measured']['pitch'], 1.507, places=2)
        self.assertIn('ipc_chip_ok', codes(report))
        self.assertEqual(str(report.summary()), '封装检查通过 · 阻容感已比对 IPC-7351 标称值')

    def test_report_dict_is_json_serializable_and_translates(self):
        component = parse_component(json.loads((FIXTURES / 'C2040.json').read_text('utf-8')), 'C2040')
        payload = check_footprint(component).to_dict()
        json.dumps(payload, ensure_ascii=False)
        self.assertEqual(payload['pad_count'], 57)
        self.assertEqual(payload['pin_count'], 57)
        previous = i18n._language
        try:
            i18n.set_language('en_US')
            self.assertEqual(i18n.render(payload['summary']), 'Footprint check passed')
        finally:
            i18n._language = previous
        english = i18n.ENGLISH['封装检查：{0} 项错误、{1} 项提醒']
        self.assertIn('{0}', english)


class GeometryCheckTests(unittest.TestCase):
    def test_missing_pad_for_symbol_pin_is_error(self):
        report = check_footprint(make_component(pins=('1', '2', '3')))
        self.assertEqual(codes(report, 'error'), ['pin_without_pad'])
        self.assertIn('3', str(report.findings[0].message))
        self.assertEqual(str(report.summary()), '封装检查：1 项错误')

    def test_extra_pad_is_warning(self):
        pads = chip_pads() + [make_pad('MP', 3, 0, 1, 1)]
        report = check_footprint(make_component(pads=pads))
        self.assertIn('pad_without_pin', codes(report, 'warning'))
        self.assertIn('MP', str(report.findings[0].message))

    def test_many_missing_pins_are_summarized(self):
        pads = [make_pad(str(index), index * 2, 0, 0.5, 0.5) for index in range(1, 15)]
        pins = tuple(str(index) for index in range(1, 30))
        report = check_footprint(make_component(package='HDR', reference='J?', pads=pads, pins=pins))
        message = str(report.findings[0].message)
        self.assertIn('15', message)
        self.assertIn('等 15 个', message)

    def test_overlapping_pads_are_reported_once_per_number_pair(self):
        pads = [make_pad('1', 0, 0, 1.0, 1.0), make_pad('2', 0.8, 0, 1.0, 1.0),
                make_pad('2', 1.6, 0, 1.0, 1.0)]
        report = check_footprint(make_component(package='X', reference='U?', pads=pads, pins=('1', '2')))
        overlaps = [finding for finding in report.findings if finding.code == 'pad_overlap']
        self.assertEqual(len(overlaps), 1)
        self.assertIn('焊盘 1 与焊盘 2', str(overlaps[0].message))
        self.assertEqual(overlaps[0].severity, 'error')

    def test_same_number_pads_may_share_copper(self):
        pads = [make_pad('1', 0, 0, 1.0, 1.0), make_pad('1', 0.2, 0, 1.0, 1.0), make_pad('2', 4, 0, 1.0, 1.0)]
        report = check_footprint(make_component(package='X', reference='U?', pads=pads, pins=('1', '2')))
        self.assertNotIn('pad_overlap', codes(report))
        self.assertIn('duplicate_pad_numbers', codes(report, 'info'))

    def test_rotated_pads_overlap_is_detected(self):
        pads = [make_pad('1', 0, 0, 2.0, 0.4, rotation=45), make_pad('2', 0.2, 0, 0.4, 2.0, rotation=45)]
        report = check_footprint(make_component(package='X', reference='U?', pads=pads, pins=('1', '2')))
        self.assertIn('pad_overlap', codes(report, 'error'))

    def test_touching_pads_are_not_flagged(self):
        pads = [make_pad('1', -0.5, 0, 1.0, 0.8), make_pad('2', 0.5, 0, 1.0, 0.8)]
        report = check_footprint(make_component(package='X', reference='U?', pads=pads, pins=('1', '2')))
        self.assertNotIn('pad_overlap', codes(report))

    def test_drill_larger_than_pad_is_error(self):
        pads = [make_pad('1', 0, 0, 0.9, 0.9, drill=0.9, layer='all_copper', shape='ellipse'),
                make_pad('2', 2, 0, 1.5, 1.5, drill=1.0, layer='all_copper', shape='ellipse')]
        report = check_footprint(make_component(package='X', reference='J?', pads=pads))
        self.assertIn('drill_exceeds_pad', codes(report, 'error'))

    def test_small_annular_ring_is_warning(self):
        pads = [make_pad('1', 0, 0, 0.9, 0.9, drill=0.85, layer='all_copper', shape='ellipse'),
                make_pad('2', 2, 0, 1.5, 1.5, drill=1.0, layer='all_copper', shape='ellipse')]
        report = check_footprint(make_component(package='X', reference='J?', pads=pads))
        self.assertIn('annular_ring_small', codes(report, 'warning'))
        healthy = [make_pad('1', 0, 0, 0.9, 0.9, drill=0.8, layer='all_copper', shape='ellipse'),
                   make_pad('2', 2, 0, 1.5, 1.5, drill=1.0, layer='all_copper', shape='ellipse')]
        self.assertNotIn('annular_ring_small', codes(check_footprint(make_component(package='X', reference='J?', pads=healthy))))

    def test_slot_and_layer_consistency(self):
        slot = [make_pad('1', -1, 0, 1.0, 2.6, drill=0.8, slot=3.0, layer='all_copper'),
                make_pad('2', 1, 0, 2.0, 2.0, drill=1.0, layer='all_copper')]
        report = check_footprint(make_component(package='X', reference='J?', pads=slot))
        self.assertIn('slot_exceeds_pad', codes(report, 'error'))
        layers = [make_pad('1', -1, 0, 1.5, 1.5, layer='all_copper'),
                  make_pad('2', 1, 0, 1.5, 1.5, drill=0.8)]
        report = check_footprint(make_component(package='X', reference='J?', pads=layers))
        self.assertIn('multilayer_pad_without_drill', codes(report, 'error'))
        self.assertIn('drill_outside_multilayer', codes(report, 'warning'))

    def test_invalid_pad_size_and_empty_footprint(self):
        pads = [make_pad('1', 0, 0, 0, 0.9), make_pad('2', 2, 0, 0.9, 0.9)]
        report = check_footprint(make_component(package='X', reference='U?', pads=pads))
        self.assertIn('pad_size_invalid', codes(report, 'error'))
        empty = check_footprint(make_component(package='X', reference='U?', pads=[]))
        self.assertEqual(codes(empty, 'error'), ['no_copper_pads'])
        missing = check_footprint(Component('C1', footprint=None))
        self.assertEqual(codes(missing, 'error'), ['footprint_missing'])

    def test_extent_and_silkscreen_checks(self):
        far = [make_pad('1', -100, 0, 1, 1), make_pad('2', 100, 0, 1, 1)]
        report = check_footprint(make_component(package='R0603', reference='R?', pads=far))
        self.assertIn('footprint_extent_large', codes(report, 'warning'))
        self.assertIn('no_silkscreen', codes(report, 'info'))
        silk = Graphic('rect', (Point(dec(-1), dec(-1)),), size=Point(dec(2), dec(2)),
                       stroke=Stroke(), layer='top_silk')
        report = check_footprint(make_component(graphics=(silk,)))
        self.assertNotIn('no_silkscreen', codes(report))


class IPCChipTests(unittest.TestCase):
    def test_nominal_chip_passes(self):
        for size, nominal in IPC_CHIP_NOMINAL.items():
            with self.subTest(size=size):
                pads = chip_pads(nominal['pitch'], nominal['length'], nominal['width'])
                report = check_footprint(make_component(package='R' + size, pads=pads))
                self.assertTrue(report.ipc['passed'])
                self.assertEqual(report.family, 'chip:' + size)
                self.assertIn('ipc_chip_ok', codes(report, 'info'))
                self.assertNotIn('ipc_chip_deviation', codes(report))
                self.assertNotIn('ipc_chip_mismatch', codes(report))

    def test_vertical_chip_orientation_is_supported(self):
        pads = [make_pad('1', 0, -0.825, 0.90, 0.95), make_pad('2', 0, 0.825, 0.90, 0.95)]
        report = check_footprint(make_component(package='C0603', reference='C?', pads=pads))
        self.assertTrue(report.ipc['passed'])

    def test_moderate_deviation_warns(self):
        pads = chip_pads(pitch=2.05)  # +24% pitch, other dimensions nominal
        report = check_footprint(make_component(package='R0603', pads=pads))
        self.assertIn('ipc_chip_deviation', codes(report, 'warning'))
        self.assertEqual(report.errors, 0)
        self.assertFalse(report.ipc['passed'])
        self.assertEqual(str(report.summary()), '封装检查：1 项提醒')

    def test_large_deviation_is_error(self):
        pads = chip_pads(pitch=2.6, length=1.3, width=1.4)  # ~+50% on all axes
        report = check_footprint(make_component(package='R0603', pads=pads))
        self.assertIn('ipc_chip_mismatch', codes(report, 'error'))
        self.assertIn('严重不符', str(report.findings[0].message))
        self.assertGreater(report.ipc['worst'], 0.40)

    def test_metric_package_names_are_resolved(self):
        nominal = IPC_CHIP_NOMINAL['0603']
        pads = chip_pads(nominal['pitch'], nominal['length'], nominal['width'])
        report = check_footprint(make_component(package='R_0603_1608Metric', pads=pads))
        self.assertEqual(report.ipc['size'], '0603')
        metric_only = check_footprint(make_component(package='R_1608Metric', pads=pads))
        self.assertEqual(metric_only.ipc['size'], '0603')
        self.assertTrue(metric_only.ipc['passed'])

    def test_non_passive_and_arrays_skip_ipc_comparison(self):
        big = [make_pad('1', -5.7, 0, 3.2, 3.5), make_pad('2', 5.7, 0, 3.2, 3.5)]
        inductor = check_footprint(make_component(package='IND-SMD_L12.5-W12.5', reference='L?', pads=big))
        self.assertIsNone(inductor.ipc)
        self.assertEqual(inductor.family, '')
        array = [make_pad(str(index), index, 0, 0.5, 0.8) for index in range(1, 9)]
        report = check_footprint(make_component(package='RES-ARRAY-SMD_0603-8P-L3.2-W1.6-BL',
                                                reference='RN?', pads=array,
                                                pins=tuple(str(index) for index in range(1, 9))))
        self.assertIsNone(report.ipc)

    def test_through_hole_two_pin_part_is_not_compared(self):
        pads = [make_pad('1', -1.27, 0, 1.6, 1.6, drill=0.8, layer='all_copper', shape='ellipse'),
                make_pad('2', 1.27, 0, 1.6, 1.6, drill=0.8, layer='all_copper', shape='ellipse')]
        report = check_footprint(make_component(package='C0603', reference='C?', pads=pads))
        self.assertIsNone(report.ipc)

    def test_polygon_pad_outline_is_used_for_measurement(self):
        vertices = (Point(dec(-0.1), dec(-0.4)), Point(dec(0.1), dec(-0.4)),
                    Point(dec(0.1), dec(0.4)), Point(dec(-0.1), dec(0.4)))
        pad = make_pad('X', 0, 0, 0.2, 0.8, vertices=vertices)
        polygon = pad_polygon(pad)
        self.assertEqual(len(polygon), 4)
        depth = _overlap_depth(polygon, [(0.0, -0.5), (0.3, -0.5), (0.3, 0.5), (0.0, 0.5)])
        self.assertGreater(depth, 0.05)



class DownloadIntegrationTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from unittest.mock import patch
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        environment = patch.dict(os.environ, {'LOCALAPPDATA': self.folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        from lcsc3d.core.app_logging import configure_logging, close_logging
        configure_logging(version='test', directory=Path(self.folder.name) / 'logs')
        self.addCleanup(close_logging)
        self.data = json.loads((FIXTURES / 'C5879483.json').read_text('utf-8'))

    def api(self):
        data = self.data

        class Api:
            check_cancelled = staticmethod(lambda: None)

            def get_cad_data_of_component(self, part):
                return data
        return Api()

    @unittest.skipUnless(sys.platform == 'win32', 'AD CFB export uses Windows structured storage')
    def test_download_part_records_footprint_report_in_result(self):
        from unittest.mock import patch
        from lcsc3d.services.backend import Options, download_part
        output = Path(self.folder.name) / 'out'
        with patch('lcsc3d.services.backend.model_reference', return_value=None):
            result = download_part('C5879483', Options(output, ('PCBLIB',), bind_3d_models=False), self.api())
        self.assertEqual(result.status, '成功', result.message)
        self.assertEqual(result.footprint_report['family'], 'chip:0603')
        self.assertTrue(result.footprint_report['passed'])
        self.assertNotIn('封装检查', result.message)

    @unittest.skipUnless(sys.platform == 'win32', 'AD CFB export uses Windows structured storage')
    def test_download_part_appends_check_note_when_flagged(self):
        from unittest.mock import patch
        from lcsc3d.eda.footprint_check import Finding, FootprintReport
        from lcsc3d.services.backend import Options, download_part
        report = FootprintReport(part='C5879483', package='R0603', family='chip:0603', ipc={'passed': False},
                                 findings=(Finding('warning', 'ipc_chip_deviation', '封装偏离 IPC-7351'),))
        output = Path(self.folder.name) / 'out'
        with patch('lcsc3d.services.backend.model_reference', return_value=None), \
                patch('lcsc3d.services.backend.check_footprint', return_value=report):
            result = download_part('C5879483', Options(output, ('PCBLIB',), bind_3d_models=False), self.api())
        self.assertEqual(result.status, '成功', result.message)
        self.assertEqual(result.footprint_report['warnings'], 1)
        self.assertIn('封装检查：1 项提醒', result.message)
        log_text = (Path(self.folder.name) / 'logs' / 'LCSC3D.log').read_text(encoding='utf-8')
        self.assertIn('footprint.check_completed', log_text)


if __name__ == '__main__':
    unittest.main()

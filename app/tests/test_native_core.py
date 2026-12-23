"""The native core CLI must mirror the Python footprint checker exactly."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.eda.easyeda_import import parse_component
from lcsc3d.eda import footprint_check as checker
from lcsc3d.core import native_core

FIXTURES = Path(__file__).parent / 'fixtures'
FIXTURE_PARTS = ('C163691', 'C20197', 'C2040', 'C23922', 'C2765186', 'C31966', 'C5879483', 'C8734')


class NativeCoreProtocolTests(unittest.TestCase):
    def setUp(self):
        if not native_core.available():
            self.skipTest('native core executable is not built')

    def test_persistent_client_answers_ping_and_recovers_after_error(self):
        result = native_core.call('ping')
        self.assertEqual(result['name'], 'lcsc3d-core')
        self.assertEqual(result['protocol'], 1)
        self.assertIn('footprint.check', result['methods'])
        self.assertIn('ir.validate', result['methods'])
        self.assertIn('easyeda.pad_outline', result['methods'])
        with self.assertRaises(native_core.NativeCoreError) as caught:
            native_core.call('missing.method')
        self.assertEqual(caught.exception.code, 'unknown_method')
        self.assertEqual(native_core.call('ping')['protocol'], 1)

    def test_cli_single_request_mode_uses_the_same_protocol(self):
        executable = native_core.native_core_path()
        completed = subprocess.run([str(executable), '--request', '{"id":7,"method":"ping"}'],
                                   capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        response = json.loads(completed.stdout)
        self.assertEqual((response['id'], response['ok']), (7, True))
        self.assertEqual(response['result']['name'], 'lcsc3d-core')

    def test_working_directory_stays_outside_extracted_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            exe = base / 'bundle' / 'native' / 'bin' / 'lcsc3d-core.exe'
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b'MZ')
            temp = base / 'temp'
            temp.mkdir()
            client = native_core.NativeCoreClient()
            with patch.object(native_core.sys, 'frozen', True, create=True), \
                 patch.object(native_core, 'native_core_path', return_value=exe), \
                 patch.object(native_core, 'temporary_directory', return_value=temp), \
                 patch.object(native_core.subprocess, 'Popen') as popen:
                popen.return_value.stdout = None
                client._start()
            cwd = Path(popen.call_args.kwargs['cwd'])
            self.assertEqual(cwd, temp)
            self.assertNotIn('bundle', cwd.parts)
            client._process = None


class NativeCoreParityTests(unittest.TestCase):
    def setUp(self):
        if not native_core.available():
            self.skipTest('native core executable is not built')
        from test_footprint_check import (chip_pads, make_component, make_pad)
        self.make_component = make_component
        self.make_pad = make_pad
        self.chip_pads = chip_pads

    def assert_parity(self, component, package=''):
        direct = native_core.check_footprint(checker._component_payload(component, package))
        native_report = checker._report_from_native(component, package, direct)
        python_report = checker._python_check_footprint(component, package)
        self.assertEqual(native_report.to_dict(), python_report.to_dict())

    def test_real_fixtures_match_python_reference(self):
        for name in FIXTURE_PARTS:
            with self.subTest(part=name):
                component = parse_component(json.loads((FIXTURES / f'{name}.json').read_text('utf-8')), name)
                self.assert_parity(component)

    def test_geometry_ipc_and_package_name_edge_cases_match_python_reference(self):
        cases = [
            self.make_component(),
            self.make_component(pins=('1', '2', '3')),
            self.make_component(package='X', reference='U?', pads=[
                self.make_pad('1', 0, 0, 1.0, 1.0), self.make_pad('2', 0.8, 0, 1.0, 1.0),
                self.make_pad('2', 1.6, 0, 1.0, 1.0)], pins=('1', '2')),
            self.make_component(package='X', reference='U?', pads=[
                self.make_pad('1', 0, 0, 2.0, 0.4, rotation=45),
                self.make_pad('2', 0.2, 0, 0.4, 2.0, rotation=45)], pins=('1', '2')),
            self.make_component(package='X', reference='J?', pads=[
                self.make_pad('1', -1, 0, 1.5, 1.5, layer='all_copper'),
                self.make_pad('2', 1, 0, 1.5, 1.5, drill=0.8)]),
            self.make_component(package='X', reference='J?', pads=[
                self.make_pad('1', -1, 0, 1.0, 2.6, drill=0.8, slot=3.0, layer='all_copper'),
                self.make_pad('2', 1, 0, 2.0, 2.0, drill=1.0, layer='all_copper')]),
            self.make_component(package='R0603', reference='R?', pads=self.chip_pads(pitch=2.05)),
            self.make_component(package='R0603', reference='R?', pads=self.chip_pads(pitch=2.6, length=1.3, width=1.4)),
            self.make_component(package='R_0603_1608Metric', reference='R?', pads=self.chip_pads()),
            self.make_component(package='R_1608Metric', reference='R?', pads=self.chip_pads()),
            self.make_component(package='R0603', reference='R?', pads=[
                self.make_pad('1', -100, 0, 1, 1), self.make_pad('2', 100, 0, 1, 1)]),
            self.make_component(package='X', reference='U?', pads=[]),
        ]
        for index, component in enumerate(cases):
            with self.subTest(case=index):
                self.assert_parity(component)

    def test_missing_native_core_falls_back_to_python_reference(self):
        component = parse_component(json.loads((FIXTURES / 'C5879483.json').read_text('utf-8')), 'C5879483')
        expected = checker._python_check_footprint(component).to_dict()
        with patch.object(native_core, 'native_core_path', return_value=Path(tempfile.gettempdir()) / 'missing-core.exe'):
            self.assertFalse(native_core.available())
            self.assertEqual(checker.check_footprint(component).to_dict(), expected)
        with patch.object(native_core, 'check_footprint', side_effect=native_core.NativeCoreError('timeout', 'slow')):
            self.assertEqual(checker.check_footprint(component).to_dict(), expected)


class NativeIrValidationTests(unittest.TestCase):
    def setUp(self):
        if not native_core.available():
            self.skipTest('native core executable is not built')
        from lcsc3d.eda import eda_ir
        from lcsc3d.eda.eda_ir import Component, Model3D, ModelAsset, ModelPlacement, Point, D, dumps, loads
        self.eda_ir = eda_ir
        self.Component = Component
        self.Model3D = Model3D
        self.ModelAsset = ModelAsset
        self.ModelPlacement = ModelPlacement
        self.Point = Point
        self.D = D

    def native_validate(self, component):
        document = self.eda_ir._encode(component)
        return native_core.call('ir.validate', {'document': document})

    def test_real_and_historical_documents_validate_in_native_core(self):
        for name in FIXTURE_PARTS:
            with self.subTest(part=name):
                component = parse_component(json.loads((FIXTURES / f'{name}.json').read_text('utf-8')), name)
                self.assertEqual(self.native_validate(component), {'valid': True})
        for name in ('ir_v1_0.json', 'ir_v1_1_via.json', 'ir_v1_2_model.json'):
            with self.subTest(document=name):
                component = self.eda_ir.loads((FIXTURES / name).read_text('utf-8'))
                self.assertEqual(self.native_validate(component), {'valid': True})

    def test_native_validation_matches_python_for_invalid_fields_and_versions(self):
        from dataclasses import replace
        component = parse_component(json.loads((FIXTURES / 'C5879483.json').read_text('utf-8')), 'C5879483')
        cases = [
            (replace(component, schema_version='2.0'), 'schema_version'),
            (replace(component, schema_version='1.bad'), 'schema_format'),
            (replace(component, required_features=('local-mm-y-up', 'blind-vias')), 'features'),
            (replace(component, part=3), 'field_type'),
            (replace(component, has_footprint=1), 'field_type'),
        ]
        for mutated, code in cases:
            with self.subTest(code=code):
                result = self.native_validate(mutated)
                self.assertFalse(result['valid'])
                self.assertEqual(result['code'], code)
                with self.assertRaises(self.eda_ir.DownloadError):
                    self.eda_ir._python_validate(mutated)
                with self.assertRaises(self.eda_ir.DownloadError):
                    self.eda_ir.dumps(mutated)
        decoded = self.eda_ir.loads((FIXTURES / 'ir_v1_0.json').read_text('utf-8'))
        pin = next(item for unit in decoded.symbol.units for item in unit.items if item.number == 'A1')
        bad_style = replace(pin.name_style, height=self.D('NaN'))
        unit = replace(decoded.symbol.units[0],
                       items=(replace(pin, name_style=bad_style),) + decoded.symbol.units[0].items[1:])
        mutated = replace(decoded, symbol=replace(decoded.symbol, units=(unit,) + decoded.symbol.units[1:]))
        result = self.native_validate(mutated)
        self.assertEqual((result['valid'], result['code']), (False, 'decimal_range'))
        with self.assertRaisesRegex(self.eda_ir.DownloadError, '超出支持范围'):
            self.eda_ir.validate(mutated)

    def test_native_model_asset_and_transform_rules_match_python(self):
        from dataclasses import replace
        base = self.Component(part='C1')
        sha = 'a' * 64
        asset = self.ModelAsset(identifier='asset', sha256=sha,
                                bounds=(self.D(0), self.D(0), self.D(0), self.D(1), self.D(2), self.D(3)))
        placement = self.ModelPlacement(position=(self.D(0), self.D(0), self.D(0)),
                                        angles=(self.D(0), self.D(0), self.D(0)), size=(self.D(1), self.D(1)))
        valid = replace(base, model_assets=(asset,),
                        models=(self.Model3D(identifier='m', placement=placement),),
                        required_features=('local-mm-y-up',))
        self.assertTrue(self.native_validate(valid)['valid'])
        self.eda_ir._python_validate(valid)
        zero, one = self.D(0), self.D(1)
        model = valid.models[0]
        transform = tuple(self.D(i) for i in range(12)) + (zero, zero, zero, one)
        scale = (one, one, one)
        anchored_model = replace(model, asset_id=sha, transform=transform, scale=scale,
                                 placement=replace(placement, convention='source-anchor-zxy'))
        cases = [
            (replace(valid, model_assets=(replace(asset, format='OBJ'),)), 'asset_meta'),
            (replace(valid, model_assets=(replace(asset, bounds=()),)), 'asset_meta'),
            (replace(valid, model_assets=(replace(asset, bounds=(zero, zero, zero, zero, one, one)),)), 'asset_meta'),
            (replace(valid, model_assets=(asset, replace(asset, identifier='second'))), 'asset_duplicate'),
            (replace(valid, models=(replace(model, placement=replace(placement, position=(zero,))),)), 'placement'),
            (replace(valid, models=(replace(model, transform=(zero,)),)), 'transform'),
            (replace(valid, models=(replace(model, transform=tuple(self.D(i) for i in range(16)), asset_id=''),)), 'transform'),
            (replace(valid, models=(replace(model, transform=tuple(self.D(i) for i in range(15)) + (one,),
                                           asset_id=sha),)), 'transform'),
            (replace(valid, models=(replace(model, asset_id='missing', transform=transform, scale=scale),)), 'transform_asset'),
            (replace(valid, models=(anchored_model,)), 'transform_asset'),
            (replace(valid, models=(anchored_model,), required_features=('local-mm-y-up', 'model-placement')), 'source_anchor'),
        ]
        for mutated, code in cases:
            with self.subTest(code=code):
                result = self.native_validate(mutated)
                self.assertFalse(result['valid'])
                self.assertEqual(result['code'], code)
                with self.assertRaises(self.eda_ir.DownloadError):
                    self.eda_ir._python_validate(mutated)
        anchored = replace(valid, models=(anchored_model,),
                           required_features=('local-mm-y-up', 'model-placement', 'model-source-anchor'))
        self.assertTrue(self.native_validate(anchored)['valid'])
        self.eda_ir._python_validate(anchored)

    def test_missing_native_core_falls_back_to_python_ir_validation(self):
        component = parse_component(json.loads((FIXTURES / 'C5879483.json').read_text('utf-8')), 'C5879483')
        expected = self.eda_ir.dumps(component)
        payload = expected
        with patch.object(native_core, 'native_core_path', return_value=Path(tempfile.gettempdir()) / 'missing-core.exe'):
            self.assertFalse(native_core.available())
            self.assertEqual(self.eda_ir.dumps(component), expected)
            self.assertEqual(self.eda_ir.loads(payload), component)
        with patch.object(native_core, 'call', side_effect=native_core.NativeCoreError('timeout', 'slow')):
            self.assertEqual(self.eda_ir.dumps(component), expected)
        self.assertEqual(self.native_validate(self.eda_ir.loads(payload)), {'valid': True})


class NativeOutlineTests(unittest.TestCase):
    def setUp(self):
        if not native_core.available():
            self.skipTest('native core executable is not built')
        from lcsc3d.eda import eda_geometry
        self.geometry = eda_geometry

    @staticmethod
    def rotated(vertices, angle, origin=(0, 0)):
        import math
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        return [(origin[0] + c * x - s * y, origin[1] + s * x + c * y) for x, y in vertices]

    def assert_outline_parity(self, vertices, rotation=0):
        expected = self.geometry._python_pad_outline(
            self.geometry._clean_outline(vertices, lambda: None), rotation, self.geometry.PAD_TOLERANCE)
        actual = self.geometry.pad_outline(vertices, rotation)
        self.assertEqual(actual.shape, expected.shape)
        self.assertAlmostEqual(actual.rotation, expected.rotation, places=7)
        for left, right in zip(actual.center, expected.center):
            self.assertAlmostEqual(left, right, places=7)
        for left, right in zip(actual.size, expected.size):
            self.assertAlmostEqual(left, right, places=7)
        self.assertEqual(len(actual.vertices), len(expected.vertices))
        return actual

    def test_native_outline_recognition_matches_python_reference(self):
        import math
        rect = [(-2, -1), (2, -1), (2, 1), (-2, 1)]
        for angle in (0, 37, 90, 180, 270):
            with self.subTest(kind='RECT', angle=angle):
                self.assertEqual(self.assert_outline_parity(self.rotated(rect, angle, (4000, 3000)), angle).shape, 'RECT')
        steps = [(0, 0), (0, 0), (2, 0), (2, .0006), (4, .0006), (4, 2), (2, 2), (2, 2.0006), (0, 2.0006), (0, 0)]
        self.assertEqual(self.assert_outline_parity(steps).shape, 'RECT')
        self.assertEqual(self.assert_outline_parity(self.rotated(rect, 37), 0).shape, 'RECT')
        notch = [(0, 0), (4, 0), (4, 2), (2, 2), (2, 1), (0, 1)]
        self.assertIsNone(self.assert_outline_parity(notch).shape)
        for size, angle in [((2, 2), 0), ((4, 2), 37), ((2, 5), 90)]:
            w, h = size
            radius, shift = min(w, h) / 2, abs(w - h) / 2
            points = []
            for side in (0, 1):
                for index in range(65):
                    a = -math.pi / 2 + side * math.pi + index * math.pi / 64
                    u, v = radius * math.cos(a) + (shift if side == 0 else -shift), radius * math.sin(a)
                    points.append((u, v) if w >= h else (-v, u))
            with self.subTest(kind='OVAL', size=size, angle=angle):
                self.assertEqual(self.assert_outline_parity(self.rotated(points, angle), angle).shape, 'OVAL')
        ellipse = [(2 * math.cos(i * math.pi / 32), math.sin(i * math.pi / 32)) for i in range(64)]
        self.assertIsNone(self.assert_outline_parity(ellipse).shape)
        octagon = [(-1.5, -1), (1.5, -1), (2, -.5), (2, .5), (1.5, 1), (-1.5, 1), (-2, .5), (-2, -.5)]
        self.assertEqual(self.assert_outline_parity(self.rotated(octagon, 23), 23).shape, 'OCTAGON')
        octagon[0] = (-1.7, -1)
        self.assertIsNone(self.assert_outline_parity(octagon, 23).shape)

    def test_native_outline_errors_and_fallback_match_reference(self):
        geometry = self.geometry
        for vertices, code in (([(0, 0), (2, 2), (0, 2), (2, 0)], 'outline_self_intersect'),
                               ([(0, 0), (1, 0), (2, 0)], 'outline_zero_area')):
            with self.subTest(code=code):
                result = native_core.call('easyeda.pad_outline', {'vertices': vertices, 'rotation': 0, 'tolerance': 0.005})
                self.assertFalse(result['valid'])
                self.assertEqual(result['code'], code)
                with self.assertRaises(geometry.DownloadError):
                    geometry.pad_outline(vertices)
        vertices = self.rotated([(-2, -1), (2, -1), (2, 1), (-2, 1)], 37)
        expected = geometry.pad_outline(vertices, 37)
        with patch.object(native_core, 'pad_outline', side_effect=native_core.NativeCoreError('timeout', 'slow')):
            self.assertEqual(geometry.pad_outline(vertices, 37), expected)
        with patch.object(native_core, 'pad_outline', return_value={'valid': False, 'code': 'outline_self_intersect'}):
            with self.assertRaisesRegex(geometry.DownloadError, '自交'):
                geometry.pad_outline(vertices, 37)


if __name__ == '__main__':
    unittest.main()

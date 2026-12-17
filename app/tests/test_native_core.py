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


if __name__ == '__main__':
    unittest.main()

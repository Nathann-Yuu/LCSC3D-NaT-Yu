"""Deterministic 3D model geometry consistency checks and preview badge UI."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lcsc3d.core.errors import DownloadError
from lcsc3d.core import i18n
from lcsc3d.core.i18n import set_language
from lcsc3d.eda.easyeda_import import parse_component
from lcsc3d.eda.eda_ir import D, Model3D, ModelPlacement
from lcsc3d.eda.model_check import check_model, nominal_dimensions, obj_bounds
from test_footprint_check import make_component, make_pad

FIXTURES = Path(__file__).parent / 'fixtures'


def box_obj(x0, x1, y0, y1, z0, z1, faces=True):
    corners = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    lines = ['v %s %s %s' % point for point in corners]
    if faces:
        lines += ['f 1 2 4 3', 'f 5 6 8 7', 'f 1 5 7 3', 'f 2 6 8 4', 'f 1 2 6 5', 'f 3 4 8 7']
    return '\n'.join(lines) + '\n'


def fixture(name):
    return parse_component(json.loads((FIXTURES / f'{name}.json').read_text('utf-8')), name)


def codes(report, severity=None):
    payload = report.to_dict()
    return [item['code'] for item in payload['findings']
            if severity is None or item['severity'] == severity]


class ModelGeometryTests(unittest.TestCase):
    def setUp(self):
        set_language('zh_CN')
        self.component = fixture('C20197')

    def tearDown(self):
        set_language('zh_CN')

    def test_official_fixture_matches_envelope_and_named_dimensions(self):
        report = check_model(self.component, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0.5))
        self.assertEqual(report.state, 'ok')
        self.assertTrue(report.passed)
        self.assertEqual(report.to_dict()['nominal'], {'L': 3.2, 'W': 1.6, 'H': 0.6})
        self.assertEqual([round(v, 2) for v in report.model_bounds], [3.2, 1.6, 0.5])
        self.assertEqual(str(report.summary()), '当前 3D 模型与封装及名称标注范围相符')
        self.assertIsNotNone(report.footprint_bounds)

    def test_scale_offset_and_flat_findings(self):
        small = check_model(self.component, box_obj(-0.2, 0.2, -0.2, 0.2, 0, 0.1))
        self.assertEqual(small.state, 'error')
        self.assertIn('model_scale_small', codes(small, 'error'))
        large = check_model(self.component, box_obj(-20, 20, -20, 20, 0, 1))
        self.assertIn('model_scale_large', codes(large, 'error'))
        model = self.component.models[0]
        moved = replace(self.component, models=(replace(model, placement=replace(
            model.placement, position=(D(50), D(0), D(0)))),))
        offset = check_model(moved, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0.5))
        self.assertIn('model_offset_no_overlap', codes(offset, 'error'))
        flat = check_model(self.component, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0))
        self.assertIn('model_flat', codes(flat, 'warning'))
        self.assertIn('model_dimension_deviation', codes(flat, 'warning'))

    def test_nominal_dimension_mismatch_is_reported_as_error(self):
        component = fixture('C2040')
        report = check_model(component, box_obj(-5, 5, -5, 5, 0, 1))
        self.assertEqual(report.state, 'error')
        self.assertIn('model_dimension_mismatch', codes(report, 'error'))
        self.assertEqual(nominal_dimensions('LQFN-56_L7.0-W7.0-P0.4-EP'), {'L': 7.0, 'W': 7.0})
        self.assertEqual(nominal_dimensions('RES-ARRAY-SMD_0603-8P-L3.2-W1.6-BL', 'R0603-8P_L3.2-W1.6-H0.6'),
                         {'L': 3.2, 'W': 1.6, 'H': 0.6})
        self.assertIsNone(nominal_dimensions('LED-0603', 'C2040', 'DB15-TH_09682537613'))

    def test_lead_span_compares_envelope_without_flagging_body_width(self):
        component = replace(fixture('C20197'), footprint_name='SOT-23-6_L2.9-W1.6-P0.95-LS2.8-BL')
        report = check_model(component, box_obj(-1.45, 1.45, -1.405, 1.405, 0, 1.45),
                             model_name='SOT-23-6_L2.9-W1.6-P0.95-LS2.8-BL')
        self.assertNotIn('model_dimension_mismatch', codes(report))
        self.assertNotIn('model_dimension_deviation', codes(report))
        self.assertIn('LS', report.to_dict()['nominal'])
        from lcsc3d.eda.datasheet_check import DatasheetBaseline
        baseline = DatasheetBaseline.from_mapping({
            'part': 'C20197', 'body_l': 2.9, 'body_w': 1.6, 'body_h': 1.45, 'tolerance': 0.1})
        matched = check_model(component, box_obj(-1.45, 1.45, -1.405, 1.405, 0, 1.45), baseline=baseline,
                              model_name='SOT-23-6_L2.9-W1.6-P0.95-LS2.8-BL')
        self.assertEqual([item.code for item in matched.findings if item.code.startswith('datasheet_model_dimension')],
                         [])
        taller = check_model(component, box_obj(-1.45, 1.45, -1.405, 1.405, 0, 1.65), baseline=baseline,
                             model_name='SOT-23-6_L2.9-W1.6-P0.95-LS2.8-BL')
        self.assertEqual([item.code for item in taller.findings if item.code.startswith('datasheet_model_dimension')],
                         ['datasheet_model_dimension_deviation'])
        wrong = check_model(component, box_obj(-1.9, 1.9, -1.405, 1.405, 0, 1.45), baseline=baseline,
                            model_name='SOT-23-6_L2.9-W1.6-P0.95-LS2.8-BL')
        self.assertEqual([item.code for item in wrong.findings
                          if item.severity != 'info' and item.code in
                          ('model_dimension_mismatch', 'model_dimension_deviation',
                           'datasheet_model_dimension_mismatch', 'datasheet_model_dimension_deviation')],
                         ['datasheet_model_dimension_mismatch'])

    def test_swapped_model_orientation_is_a_warning(self):
        component = make_component(package='TEST', pads=[make_pad('1', -4, 0, 2, 2), make_pad('2', 4, 0, 2, 2)])
        component = replace(component, models=(Model3D('model', 'model', placement=ModelPlacement(
            (D(0), D(0), D(0)), (D(0), D(0), D(0)), convention='source-anchor-zxy')),))
        report = check_model(component, box_obj(-1, 1, -5, 5, 0, 1), model_name='model')
        self.assertIn('model_orientation', codes(report, 'warning'))
        self.assertEqual(report.state, 'warning')

    def test_missing_invalid_and_faceless_models(self):
        missing = check_model(replace(self.component, models=()), None)
        self.assertEqual(missing.state, 'warning')
        self.assertEqual(codes(missing, 'warning'), ['model_missing'])
        self.assertFalse(missing.passed)
        invalid = check_model(self.component, '<html>blocked</html>')
        self.assertEqual(invalid.state, 'error')
        self.assertIn('model_geometry_invalid', codes(invalid, 'error'))
        faceless = check_model(self.component, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0.5, faces=False))
        self.assertIn('model_faces_missing', codes(faceless, 'error'))
        for raw in ('', 'v 0 0 0', 'v nan 0 0\nv 1 0 0\nv 0 1 0'):
            with self.subTest(raw=raw), self.assertRaises(DownloadError):
                obj_bounds(raw)
        bounds = obj_bounds(box_obj(-1, 2, -2, 3, -3, 4))
        self.assertEqual(bounds['size'], (3.0, 5.0, 7.0))
        self.assertEqual(bounds['vertices'], 8)
        self.assertEqual(bounds['faces'], 6)

    def test_report_is_json_serializable_and_translates(self):
        report = check_model(self.component, box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0.5))
        payload = report.to_dict()
        json.dumps(payload, ensure_ascii=False)
        previous = i18n._language
        try:
            set_language('en_US')
            from lcsc3d.core.i18n import render
            self.assertEqual(render(payload['summary']), 'Current 3D model matches the footprint and name annotation envelope')
        finally:
            i18n._language = previous


class ModelCheckUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from test_settings import Preferences, set_preferences
        from lcsc3d.ui import main
        self.Preferences, self.set_preferences = Preferences, set_preferences
        for method in ('_setup_preview', 'request_component_info', 'show_preview'):
            stub = patch.object(main.MainWindow, method)
            stub.start()
            self.addCleanup(stub.stop)
        self.window = main.MainWindow(settings_enabled=False)
        self.addCleanup(self.window.deleteLater)
        self.window.preview_mode = '3d'
        self.window.current_preview = 'C5879483'

    def test_model_badge_states_and_tooltips(self):
        window = self.window
        window.model_check_cache.pop('C5879483', None)
        window.update_model_check_ui('C5879483')
        self.assertTrue(window.model_check_chip.isVisibleTo(window))
        self.assertEqual(window.model_check_chip.text(), '● 3D 校对 · 核对中')
        self.assertEqual(window.model_check_chip.property('state'), 'pending')
        self.assertTrue(window.model_check_chip.busy)
        ok = {'state': 'ok', 'errors': 0, 'warnings': 0, 'passed': True,
              'summary': '当前 3D 模型与封装及名称标注范围相符', 'findings': []}
        window.model_check_cache['C5879483'] = {'report': ok, 'error': ''}
        window.update_model_check_ui('C5879483')
        self.assertEqual(window.model_check_chip.text(), '● 3D 校对 · 通过')
        self.assertEqual(window.model_check_chip.property('state'), 'ok')
        self.assertEqual(window.model_check_chip.toolTip(), '当前 3D 模型与封装及名称标注范围相符')
        self.assertFalse(window.model_check_chip.busy)
        warning = {'state': 'warning', 'errors': 0, 'warnings': 1, 'passed': False,
                   'summary': '3D 模型校对：1 项提醒',
                   'findings': [{'severity': 'warning', 'code': 'model_orientation', 'message': '方向可能相差 90°'}]}
        window.model_check_cache['C5879483'] = {'report': warning, 'error': ''}
        window.update_model_check_ui('C5879483')
        self.assertEqual(window.model_check_chip.text(), '● 3D 校对 · 存疑 1')
        self.assertEqual(window.model_check_chip.property('state'), 'warning')
        self.assertIn('方向可能相差', window.model_check_chip.toolTip())
        error = {'state': 'error', 'errors': 2, 'warnings': 0, 'passed': False,
                 'summary': '3D 模型校对：2 项异常',
                 'findings': [{'severity': 'error', 'code': 'model_scale_small', 'message': '模型远小于焊盘'}]}
        window.model_check_cache['C5879483'] = {'report': error, 'error': ''}
        window.update_model_check_ui('C5879483')
        self.assertEqual(window.model_check_chip.text(), '● 3D 校对 · 异常 2')
        self.assertEqual(window.model_check_chip.property('state'), 'error')
        window.model_check_cache['C5879483'] = {'report': None, 'error': 'network down'}
        window.update_model_check_ui('C5879483')
        self.assertEqual(window.model_check_chip.text(), '● 3D 校对 · 异常')
        self.assertIn('network down', window.model_check_chip.toolTip())
        window.preview_mode = 'photo'
        window.update_model_check_ui('C5879483')
        self.assertFalse(window.model_check_chip.isVisibleTo(window))

    def test_recheck_discards_cached_report_and_starts_fresh_check(self):
        window = self.window
        window.model_check_cache['C5879483'] = {'report': {'state': 'ok', 'errors': 0, 'warnings': 0,
            'findings': [], 'summary': 'ok'}, 'error': ''}
        with patch.object(window, 'start_model_check') as start:
            window.recheck_model_check()
            start.assert_called_once_with('C5879483', True, True)
        self.assertNotIn('C5879483', window.model_check_cache)
        self.assertEqual(window.model_check_chip.text(), '● 3D 校对 · 核对中')
        self.assertEqual(window.model_check_chip.property('state'), 'pending')
        self.assertTrue(window.model_check_chip.busy)

    def test_model_check_result_waits_for_model_view_ready(self):
        from types import SimpleNamespace
        window = self.window
        original_web = window.web
        self.addCleanup(setattr, window, 'web', original_web)
        calls = []
        page = SimpleNamespace(runJavaScript=lambda script, *args: calls.append(script))
        window.web = SimpleNamespace(page=lambda: page)
        window.viewer_ready = True
        window.preview_mode = '3d'
        window.current_preview = 'C20197'
        window.current_3d = 'C20197'
        window.web_state = ('loading', '正在获取 3D 模型…')
        window.web_revision = 5
        window.viewer_mesh_revision = None
        window.viewer_displayed_revision = None
        warning = {'state': 'warning', 'errors': 0, 'warnings': 1, 'passed': False,
                   'summary': '3D 模型校对：1 项提醒',
                   'findings': [{'severity': 'warning', 'code': 'model_orientation',
                                 'message': '方向可能相差 90°'}]}
        window.model_check_cache['C20197'] = {'report': warning, 'error': ''}
        window.model_scan_shown_for = ''
        window.model_scan_dismissed_for = ''
        window.model_check_pending = None
        window.model_check_ready_for = 'C20197'
        window.model_scan_request = None
        window.model_scan_result = None
        window.model_scan_shown = False
        window._present_model_check_result('C20197')
        self.assertEqual(window.model_check_chip.property('state'), 'pending')
        self.assertTrue(window.model_check_chip.busy)
        self.assertFalse(any('updateModelScan' in call for call in calls))
        window.model_scan_request = window.model_scan_payload('C20197')
        window.model_scan_shown_for = 'C20197'
        window._present_model_check_result('C20197')
        self.assertFalse(any('updateModelScan' in call for call in calls))
        self.assertTrue(window.model_check_chip.busy)
        window._present_model_check_result('C20197')
        window.viewer_mesh_revision = 5
        window.on_web_preview_state(5, 'ready', 'C20197 · WebGL ready')
        self.assertFalse(window.model_check_chip.busy)
        self.assertEqual(window.model_check_chip.property('state'), 'warning')
        self.assertTrue(any('updateModelScan' in call for call in calls))

    def test_model_scan_payload_counts_errors_and_warnings_separately(self):
        window = self.window
        report = {
            'state': 'error', 'errors': 2, 'warnings': 1, 'passed': False,
            'summary': '3D 模型校对：2 项异常、1 项提醒',
            'findings': [
                {'severity': 'error', 'code': 'model_dimension_mismatch', 'message': 'e1'},
                {'severity': 'error', 'code': 'datasheet_model_dimension_mismatch', 'message': 'e2'},
                {'severity': 'warning', 'code': 'datasheet_model_dimension_deviation', 'message': 'w1'}]}
        payload = window.model_scan_payload('C20197', {'report': report, 'error': ''})
        metrics = {item['label']: item['value'] for item in payload['metrics']}
        self.assertEqual(metrics['异常 / 提醒'], '2 / 1')
        self.assertNotIn('提醒', metrics)
        self.assertEqual(payload['summary'], '3D 模型校对：1 项异常 · 手册核对：1 项错误、1 项提醒')

    def test_manual_datasheet_findings_do_not_inflate_native_model_chip(self):
        window = self.window
        report = {
            'state': 'error', 'errors': 1, 'warnings': 1, 'passed': False,
            'summary': '3D 模型校对：1 项异常、1 项提醒',
            'findings': [
                {'severity': 'error', 'code': 'datasheet_model_dimension_mismatch', 'message': 'manual e'},
                {'severity': 'warning', 'code': 'datasheet_model_dimension_deviation', 'message': 'manual w'}]}
        window.model_check_cache['C5879483'] = {'report': report, 'error': ''}
        window.update_model_check_ui('C5879483')
        self.assertEqual(window.model_check_chip.text(), '● 3D 校对 · 通过')
        self.assertEqual(window.model_check_chip.property('state'), 'ok')
        payload = window.model_scan_payload('C5879483', window.model_check_cache['C5879483'])
        metrics = {item['label']: item['value'] for item in payload['metrics']}
        self.assertEqual(metrics['异常 / 提醒'], '1 / 1')
        self.assertEqual(payload['summary'], '当前 3D 模型与封装及名称标注范围相符 · 手册核对：1 项错误、1 项提醒')

    def test_model_check_worker_starts_only_after_model_preview_is_ready(self):
        from types import SimpleNamespace
        window = self.window
        original_web = window.web
        self.addCleanup(setattr, window, 'web', original_web)
        calls = []
        page = SimpleNamespace(runJavaScript=lambda script, *args: calls.append(script))
        window.web = SimpleNamespace(page=lambda: page)
        window.viewer_started = True
        window.viewer_ready = True
        window.preview_mode = '3d'
        window.current_preview = 'C20197'
        window.current_3d = 'C20197'
        window.web_revision = 9
        window.viewer_displayed_revision = None
        window.viewer_mesh_revision = None
        window.web_state = ('loading', '正在获取 3D 模型…')
        window.model_check_pending = None
        window.model_check_ready_for = ''
        window.model_scan_request = None
        window.model_scan_result = None
        window.model_scan_shown = False
        window.model_check_cache.pop('C20197', None)
        with patch.object(window, 'start_model_check') as start:
            window.request_model_check('C20197', refresh=False, manual=False)
            start.assert_not_called()
            self.assertEqual(window.model_check_pending, ('C20197', False, False))
            window.viewer_mesh_revision = 9
            window.on_web_preview_state(9, 'ready', 'C20197 · WebGL ready')
            start.assert_called_once_with('C20197', False, False)

    def test_missing_model_shows_friendly_state_without_scan_or_native_dialog(self):
        from types import SimpleNamespace
        window = self.window
        original_web = window.web
        self.addCleanup(setattr, window, 'web', original_web)
        calls = []
        page = SimpleNamespace(runJavaScript=lambda script, *args: calls.append(script))
        window.web = SimpleNamespace(page=lambda: page)
        window.viewer_started = True
        window.viewer_ready = True
        window.preview_mode = '3d'
        window.current_preview = 'C20197'
        window.current_3d = 'C20197'
        window.web_revision = 4
        window.viewer_mesh_revision = None
        window.viewer_displayed_revision = None
        window.model_check_cache.pop('C20197', None)
        window.model_scan_request = None
        window.model_scan_result = None
        window.model_scan_shown = False
        with patch.object(window, 'start_model_check') as start:
            window.model_preview_failed('C20197', 4,
                                        '立创商城未提供该器件的 3D 模型，无法预览或校对')
            start.assert_not_called()
        self.assertEqual(window.model_check_chip.property('state'), 'warning')
        self.assertIn('无模型', window.model_check_chip.text())
        self.assertIn('未提供', window.model_check_chip.toolTip())
        self.assertFalse(any('startModelScan' in call for call in calls))
        self.assertEqual(window.preview_state, 'error')
        self.assertIn('未提供该器件的 3D 模型', window.preview_status.text())

    def test_model_scan_payload_diagram_and_retention_rules(self):
        from types import SimpleNamespace
        window = self.window
        original_web = window.web
        self.addCleanup(setattr, window, 'web', original_web)
        calls = []
        page = SimpleNamespace(runJavaScript=lambda script, *args: calls.append(script))
        window.web = SimpleNamespace(page=lambda: page)
        window.viewer_ready = True
        window.preview_mode = '3d'
        window.current_preview = 'C20197'
        window.current_3d = 'C20197'
        window.web_state = ('ready', 'C20197 WebGL ready')
        window.viewer_displayed_revision = window.web_revision
        scanning = window.model_scan_payload('C20197')
        self.assertEqual(scanning['state'], 'scanning')
        self.assertEqual([stage['label'] for stage in scanning['stages']],
                         ['读取元件数据', '获取立创模型', '放置变换对齐', '尺寸与标称比对'])
        self.assertFalse(scanning['persist'])
        self.assertTrue(window.model_scan_payload('C20197', manual=True)['persist'])
        self.assertEqual(scanning['closeLabel'], '关闭校对')
        self.assertEqual(scanning['disclaimer'], '校对不能确保一定准确，投产使用前请务必再次核对')
        report = check_model(fixture('C20197'), box_obj(-1.6, 1.6, -0.8, 0.8, 0, 0.5)).to_dict()
        ok = window.model_scan_payload('C20197', {'report': report, 'error': ''})
        self.assertEqual(ok['state'], 'ok')
        self.assertEqual(ok['disclaimer'], scanning['disclaimer'])
        self.assertFalse(ok['persist'])
        self.assertEqual(ok['state'], 'ok')
        self.assertEqual([item['label'] for item in ok['metrics']], ['模型', '焊盘', '标称', '提醒'])
        self.assertIsNotNone(ok['diagram']['footprint'])
        self.assertEqual(ok['diagram']['model'][0], 3.2)
        warning = dict(report)
        warning.update({'state': 'warning', 'warnings': 1, 'passed': False,
                        'summary': '3D 模型校对：1 项提醒',
                        'findings': [{'severity': 'warning', 'code': 'model_orientation',
                                      'message': '3D 模型与封装方向可能相差约 90°，请核对放置旋转'}]})
        warned = window.model_scan_payload('C20197', {'report': warning, 'error': ''})
        self.assertEqual(warned['state'], 'warning')
        self.assertTrue(warned['persist'])
        self.assertEqual(warned['findings'][0]['code'], 'model_orientation')
        self.assertIn('model_orientation', warned['diagram']['codes'])
        self.assertTrue(window.model_scan_payload('C20197', {'report': report, 'error': ''}, manual=True)['persist'])
        # Cached warning restores a persistent canvas result; auto ok does not.
        window.model_check_cache['C20197'] = {'report': warning, 'error': ''}
        window.model_scan_shown_for = ''
        window.model_scan_dismissed_for = ''
        window.request_model_check('C20197', refresh=False, manual=False)
        self.assertTrue(any('updateModelScan' in call for call in calls))
        self.assertEqual(window.model_scan_shown_for, 'C20197')
        calls.clear()
        window.model_scan_shown_for = ''
        window.dismiss_model_scan()
        self.assertEqual(window.model_scan_dismissed_for, 'C20197')
        window.request_model_check('C20197', refresh=False, manual=False)
        self.assertFalse(any('updateModelScan' in call for call in calls))
        ok_cache = window.model_check_cache['C20197']
        self.assertEqual(window._model_entry_state(ok_cache), 'warning')
        window.model_check_cache['C20197'] = {'report': report, 'error': ''}
        window.model_scan_dismissed_for = ''
        calls.clear()
        window.request_model_check('C20197', refresh=False, manual=False)
        self.assertFalse(any('updateModelScan' in call for call in calls))
        # Manual recheck clears dismissal, discards cache and persists even when ok.
        window.model_check_cache['C20197'] = {'report': report, 'error': ''}
        with patch.object(window, 'start_model_check') as start:
            window.recheck_model_check()
            start.assert_called_once_with('C20197', True, True)
        self.assertEqual(window.model_scan_dismissed_for, '')
        self.assertNotIn('C20197', window.model_check_cache)
        viewer = (Path(__file__).resolve().parents[1] / 'viewer.html').read_text('utf-8')
        for token in ('startModelScan', 'updateModelScan', 'stopModelScan', 'drawModelDiagram',
                      'consumeModelScanPointer', 'LCSC3D_SCAN_DISMISSED:3d',
                      'TOP VIEW', 'MODEL CHECK COMPLETE', '校对不能确保一定准确，投产使用前请务必再次核对',
                      'MODEL_SCAN_MIN_MS = 1800', 'closeGap = 10', 'const bx = x + cardW - closeW, by = y - closeH - closeGap;'):
            self.assertIn(token, viewer)


if __name__ == '__main__':
    unittest.main()

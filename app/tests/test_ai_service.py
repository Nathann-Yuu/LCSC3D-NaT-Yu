"""AI service configuration, OpenAI/Anthropic-compatible client and settings UI."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.core import app_logging
from lcsc3d.core.app_settings import (Preferences, diagnostic_mapping, get_preferences,
                                      preferences_from_stored, set_preferences, stored_mapping)
from lcsc3d.services import ai_service
from lcsc3d.services.ai_service import (AIServiceError, chat, configuration_state, detect_kind,
                                        normalize_base_url, review_messages, test_connection)
from lcsc3d.services.log_support import package_logs
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
from qt_wait import wait_until


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        original = get_preferences()
        self.addCleanup(set_preferences, original)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = patch.dict(os.environ, {'LOCALAPPDATA': str(self.folder)})
        environment.start()
        self.addCleanup(environment.stop)
        set_preferences(Preferences())
        self.log_dir = self.folder / 'LCSC3D' / 'logs'
        app_logging.configure_logging(version='test', directory=self.log_dir)
        self.addCleanup(app_logging.close_logging)

    def server(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get('Content-Length', 0))
                try:
                    body = json.loads(self.rfile.read(length).decode('utf-8'))
                except ValueError:
                    body = None
                requests.append({'path': self.path, 'headers': {k.lower(): v for k, v in self.headers.items()},
                                 'body': body})
                key = self.headers.get('Authorization', '').removeprefix('Bearer ') or self.headers.get('x-api-key', '')
                if key == 'bad-key':
                    status, payload = 401, {'error': {'message': 'Incorrect API key provided'}}
                elif self.path.endswith('/messages'):
                    status, payload = 200, {'content': [{'type': 'thinking', 'thinking': 'hidden'},
                                                        {'type': 'text', 'text': 'OK from anthropic'}]}
                else:
                    status, payload = 200, {'choices': [{'message': {'role': 'assistant',
                                                                     'content': 'OK from openai'}}]}
                data = json.dumps(payload).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()

        def close():
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.addCleanup(close)
        return f'http://127.0.0.1:{server.server_port}', requests

    def log_text(self):
        return (self.log_dir / 'LCSC3D.log').read_text(encoding='utf-8')


class EndpointTests(ServiceTestCase):
    def test_base_url_normalization_and_endpoint_building(self):
        self.assertEqual(normalize_base_url(' https://api.example.com/v1/ '), 'https://api.example.com/v1')
        self.assertEqual(normalize_base_url('https://azure.example.com/openai/deployments/x?api-version=1'),
                         'https://azure.example.com/openai/deployments/x?api-version=1')
        for bad in ('ftp://example.com', 'https://user:pass@example.com', 'not a url', 'https://example.com/a b'):
            with self.subTest(bad=bad), self.assertRaises(AIServiceError):
                normalize_base_url(bad)
        self.assertEqual(ai_service.build_endpoint('openai', 'https://api.example.com'),
                         'https://api.example.com/v1/chat/completions')
        self.assertEqual(ai_service.build_endpoint('openai', 'https://api.example.com/compatible-mode/v1'),
                         'https://api.example.com/compatible-mode/v1/chat/completions')
        self.assertEqual(ai_service.build_endpoint('openai', 'https://api.example.com/v1/chat/completions'),
                         'https://api.example.com/v1/chat/completions')
        self.assertEqual(ai_service.build_endpoint('anthropic', 'https://api.anthropic.com'),
                         'https://api.anthropic.com/v1/messages')
        self.assertEqual(ai_service.build_endpoint('anthropic', 'https://proxy.example.com/anthropic/v1'),
                         'https://proxy.example.com/anthropic/v1/messages')
        self.assertEqual(ai_service.build_endpoint('anthropic', 'https://proxy.example.com/v1/messages'),
                         'https://proxy.example.com/v1/messages')

    def test_auto_detection_prefers_explicit_type_and_known_endpoints(self):
        self.assertEqual(detect_kind('auto', 'https://api.anthropic.com'), 'anthropic')
        self.assertEqual(detect_kind('auto', 'https://proxy.example.com/v1/messages'), 'anthropic')
        self.assertEqual(detect_kind('auto', 'https://api.openai.com/v1'), 'openai')
        self.assertEqual(detect_kind('auto', 'https://token-plan.example.com/compatible-mode/v1'), 'openai')
        self.assertEqual(detect_kind('anthropic', 'https://api.openai.com/v1'), 'anthropic')
        self.assertEqual(detect_kind('openai', 'https://api.anthropic.com'), 'openai')

    def test_configuration_state_never_raises_for_partial_input(self):
        self.assertEqual(configuration_state(Preferences()), (False, None, True))
        partial = Preferences(ai_service_type='auto', ai_base_url='https://api.openai.com/v1', ai_model='m')
        self.assertEqual(configuration_state(partial), (False, 'openai', True))
        broken = Preferences(ai_base_url='ftp://bad', ai_model='m', ai_api_key='k')
        self.assertEqual(configuration_state(broken), (False, None, True))
        ready = Preferences(ai_service_type='anthropic', ai_base_url='https://api.anthropic.com',
                            ai_model='claude', ai_api_key='k')
        self.assertEqual(configuration_state(ready), (True, 'anthropic', False))


class ClientTests(ServiceTestCase):
    def test_openai_compatible_connection_and_request_shape(self):
        base, requests = self.server()
        preferences = Preferences(ai_service_type='auto', ai_base_url=base + '/v1', ai_model='demo-model',
                                  ai_api_key='secret-key')
        result = test_connection(preferences, timeout=5)
        self.assertEqual(result['kind'], 'openai')
        self.assertEqual(result['model'], 'demo-model')
        self.assertEqual(result['endpoint_path'], '/v1/chat/completions')
        self.assertGreater(result['reply_chars'], 0)
        request = requests[0]
        self.assertEqual(request['path'], '/v1/chat/completions')
        self.assertEqual(request['headers']['authorization'], 'Bearer secret-key')
        self.assertEqual(request['body']['model'], 'demo-model')
        self.assertNotIn('reasoning_effort', request['body'])
        self.assertEqual(chat(preferences, [{'role': 'user', 'content': 'hello'}], timeout=5), 'OK from openai')

    def test_openai_thinking_level_maps_to_reasoning_effort(self):
        base, requests = self.server()
        preferences = Preferences(ai_service_type='openai', ai_base_url=base + '/v1', ai_model='demo',
                                  ai_api_key='secret-key', ai_thinking_level='high')
        test_connection(preferences, timeout=5)
        self.assertEqual(requests[0]['body']['reasoning_effort'], 'high')

    def test_anthropic_compatible_connection_and_thinking_budget(self):
        base, requests = self.server()
        preferences = Preferences(ai_service_type='anthropic', ai_base_url=base, ai_model='claude-demo',
                                  ai_api_key='secret-key')
        result = test_connection(preferences, timeout=5)
        self.assertEqual(result['kind'], 'anthropic')
        self.assertEqual(result['endpoint_path'], '/v1/messages')
        request = requests[0]
        self.assertEqual(request['headers']['x-api-key'], 'secret-key')
        self.assertEqual(request['headers']['anthropic-version'], '2023-06-01')
        self.assertNotIn('thinking', request['body'])
        self.assertGreaterEqual(request['body']['max_tokens'], 64)
        self.assertNotIn('Authorization', request['headers'])
        thinking = Preferences(ai_service_type='anthropic', ai_base_url=base, ai_model='claude-demo',
                               ai_api_key='secret-key', ai_thinking_level='medium')
        test_connection(thinking, timeout=5)
        body = requests[1]['body']
        self.assertEqual(body['thinking'], {'type': 'enabled', 'budget_tokens': 2048})
        self.assertEqual(body['max_tokens'], 3072)

    def test_http_errors_are_friendly_and_never_echo_the_key(self):
        base, requests = self.server()
        preferences = Preferences(ai_base_url=base + '/v1', ai_model='demo', ai_api_key='bad-key')
        with self.assertRaises(AIServiceError) as context:
            test_connection(preferences, timeout=5)
        self.assertEqual(context.exception.ai_code, 'http')
        self.assertIn('401', str(context.exception))
        self.assertIn('Incorrect API key provided', str(context.exception))
        self.assertNotIn('bad-key', str(context.exception))
        self.assertEqual(len(requests), 1)

    def test_missing_configuration_is_rejected_before_network(self):
        preferences = Preferences(ai_base_url='https://api.openai.com/v1', ai_model='demo')
        with self.assertRaises(AIServiceError) as context:
            test_connection(preferences, timeout=1)
        self.assertEqual(context.exception.ai_code, 'invalid_config')

    def test_review_messages_contain_part_and_structured_check_data(self):
        messages = review_messages('C5879483', {'summary': '封装检查：1 项提醒', 'findings': [{'code': 'ipc_chip_deviation'}]})
        self.assertEqual([message['role'] for message in messages], ['system', 'user'])
        self.assertIn('C5879483', messages[1]['content'])
        self.assertIn('ipc_chip_deviation', messages[1]['content'])


class SecretStorageTests(ServiceTestCase):
    def test_api_key_is_protected_at_rest_and_round_trips(self):
        preferences = Preferences(ai_base_url='https://api.openai.com/v1', ai_model='demo', ai_api_key='sk-secret-value')
        mapping = stored_mapping(preferences)
        self.assertNotIn('sk-secret-value', json.dumps(mapping))
        self.assertTrue(mapping['ai_api_key'])
        restored = preferences_from_stored({**preferences.to_mapping(), 'ai_api_key': mapping['ai_api_key']})
        self.assertEqual(restored.ai_api_key, 'sk-secret-value')
        self.assertEqual(restored.ai_model, 'demo')

    def test_diagnostics_redact_the_api_key(self):
        preferences = Preferences(ai_base_url='https://api.openai.com/v1', ai_model='demo', ai_api_key='sk-secret-value')
        redacted = diagnostic_mapping(preferences)
        self.assertEqual(redacted['ai_api_key'], '<configured>')
        self.assertNotIn('sk-secret-value', json.dumps(redacted))
        self.assertEqual(diagnostic_mapping(Preferences())['ai_api_key'], '')
        set_preferences(preferences)
        package_logs()
        bundles = list((self.folder / 'LCSC3D' / 'diagnostics').glob('*.zip'))
        self.assertEqual(len(bundles), 1)
        with zipfile.ZipFile(bundles[0]) as archive:
            metadata = json.loads(archive.read('diagnostics.json').decode('utf-8'))
        self.assertEqual(metadata['preferences']['ai_api_key'], '<configured>')
        self.assertNotIn('sk-secret-value', json.dumps(metadata))
        self.assertNotIn('sk-secret-value', self.log_text())


@unittest.skipUnless(sys.platform == 'win32', 'Native Qt settings window')
class AISettingsUiTests(ServiceTestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from lcsc3d.ui.app_theme import theme_manager
        theme_manager().apply(Preferences(theme_mode='light'))

    def test_settings_page_saves_tests_and_clears_key(self):
        from lcsc3d.ui.settings_ui import SettingsDialog

        class Parent(QWidget):
            def check_updates(self):
                pass

        parent = Parent()
        self.addCleanup(parent.deleteLater)
        base, requests = self.server()
        saved = []
        dialog = SettingsDialog(Preferences(), lambda preferences: saved.append(preferences) or True, parent)
        self.addCleanup(dialog.deleteLater)
        dialog.select_section(1)
        self.assertEqual(dialog.page_title.text(), 'AI 服务')
        self.assertEqual(dialog.ai_reserved_notice.objectName(), 'aiReservedNotice')
        self.assertIn('尚未开发', dialog.ai_reserved_notice.text())
        self.assertIn('预留', dialog.ai_reserved_notice.text())
        self.assertEqual(dialog.ai_badge.text(), '未配置')
        self.assertFalse(dialog.ai_clear_key_button.isEnabled())
        dialog.ai_base_url_input.setText(base + '/v1/')
        dialog.ai_model_input.setText('demo-model')
        dialog.ai_key_input.setText('secret-key')
        dialog.ai_thinking_combo.setCurrentIndex(dialog.ai_thinking_combo.findData('high'))
        dialog.ai_save_button.click()
        self.assertEqual(len(saved), 1)
        preferences = saved[-1]
        self.assertEqual(preferences.ai_base_url, base + '/v1')
        self.assertEqual(preferences.ai_model, 'demo-model')
        self.assertEqual(preferences.ai_api_key, 'secret-key')
        self.assertEqual(preferences.ai_thinking_level, 'high')
        self.assertEqual(dialog.ai_key_input.text(), '')
        self.assertEqual(dialog.ai_key_input.placeholderText(), '已保存密钥，留空保持不变')
        self.assertEqual(dialog.ai_badge.text(), '已配置 · demo-model')
        self.assertIn('OpenAI 兼容', dialog.ai_hint.text())
        self.assertTrue(dialog.ai_clear_key_button.isEnabled())

        dialog.ai_test_button.click()
        wait_until(lambda: dialog.ai_worker is None, timeout=8,
                   message=lambda: f'status={dialog.status.text()!r}')
        self.app.processEvents()
        self.assertIn('连接成功', dialog.status.text())
        self.assertEqual(requests[0]['headers']['authorization'], 'Bearer secret-key')
        self.assertEqual(requests[0]['body']['model'], 'demo-model')
        self.assertEqual(requests[0]['body']['reasoning_effort'], 'high')

        dialog.ai_key_input.setText('bad-key')
        dialog.ai_test_button.click()
        wait_until(lambda: dialog.ai_worker is None, timeout=8,
                   message=lambda: f'status={dialog.status.text()!r}')
        self.app.processEvents()
        self.assertIn('连接失败', dialog.status.text())
        self.assertIn('401', dialog.status.text())

        dialog.ai_key_input.clear()
        dialog.ai_clear_key_button.click()
        self.assertEqual(saved[-1].ai_api_key, '')
        self.assertEqual(dialog.ai_badge.text(), '配置不完整')
        self.assertFalse(dialog.ai_clear_key_button.isEnabled())

        count = len(saved)
        dialog.ai_base_url_input.setText('ftp://invalid')
        dialog.ai_save_button.click()
        self.assertEqual(len(saved), count)
        self.assertIn('接口地址', dialog.status.text())
        log_text = self.log_text()
        self.assertIn('ai.test_succeeded', log_text)
        self.assertIn('ai.test_failed', log_text)
        self.assertNotIn('secret-key', log_text)
        self.assertNotIn('bad-key', log_text)
        dialog.close()


@unittest.skipUnless(sys.platform == 'win32', 'Native Qt main window')
class FootprintCheckUiTests(ServiceTestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from lcsc3d.ui import main
        for method in ('_setup_preview', 'request_component_info', 'show_preview'):
            stub = patch.object(main.MainWindow, method)
            stub.start()
            self.addCleanup(stub.stop)
        self.window = main.MainWindow(settings_enabled=False)
        self.addCleanup(self.window.deleteLater)
        self.window.welcome_about_seen = True
        self.window.preview_mode = 'footprint'
        self.window.current_preview = 'C5879483'
        folder = Path(__file__).parent / 'fixtures'
        from lcsc3d.eda.easyeda_import import parse_component
        from lcsc3d.eda.footprint_check import check_footprint
        component = parse_component(json.loads((folder / 'C5879483.json').read_text('utf-8')), 'C5879483')
        self.report = check_footprint(component).to_dict()

    def test_check_panel_shows_progress_then_result_badge_and_ai_review(self):
        window = self.window
        window.footprint_cache.pop('C5879483', None)
        set_preferences(Preferences())
        window.update_footprint_check_ui('C5879483')
        self.assertTrue(window.footprint_check_chip.isVisibleTo(window))
        
        self.assertEqual(window.footprint_check_chip.text(), '● 封装校对 · 核对中')
        self.assertEqual(window.footprint_check_chip.property('state'), 'pending')
        self.assertFalse(hasattr(window, 'footprint_check_progress'))
        self.assertTrue(window.footprint_check_chip.busy)
        self.assertFalse(window.ai_review_button.isVisibleTo(window))

        flagged = dict(self.report)
        flagged.update({'warnings': 1, 'passed': False, 'summary': '封装检查：1 项提醒',
                        'findings': [{'severity': 'warning', 'code': 'ipc_chip_deviation', 'message': '封装偏离 IPC-7351'}]})
        window.footprint_cache['C5879483'] = {'report': flagged, 'error': ''}
        window.update_footprint_check_ui('C5879483')
        
        self.assertEqual(window.footprint_check_chip.text(), '● 封装校对 · 存疑 1')
        self.assertEqual(window.footprint_check_chip.property('state'), 'warning')
        self.assertIn('封装偏离 IPC-7351', window.footprint_check_chip.toolTip())
        self.assertFalse(window.footprint_check_chip.busy)
        self.assertTrue(window.ai_review_button.isVisibleTo(window))
        self.assertFalse(window.ai_review_button.isEnabled())
        self.assertIn('设置', window.ai_review_button.toolTip())

        set_preferences(Preferences(ai_base_url='https://api.openai.com/v1', ai_model='demo', ai_api_key='sk-test'))
        window.update_footprint_check_ui('C5879483')
        self.assertTrue(window.ai_review_button.isEnabled())

        errors = dict(flagged)
        errors.update({'errors': 2, 'warnings': 1})
        window.footprint_cache['C5879483'] = {'report': errors, 'error': ''}
        window.update_footprint_check_ui('C5879483')
        self.assertEqual(window.footprint_check_chip.text(), '● 封装校对 · 异常 2')
        self.assertEqual(window.footprint_check_chip.property('state'), 'error')

        window.footprint_cache['C5879483'] = {'report': self.report, 'error': ''}
        window.update_footprint_check_ui('C5879483')
        self.assertEqual(window.footprint_check_chip.property('state'), 'ok')
        self.assertEqual(window.footprint_check_chip.text(), '● 封装校对 · 通过')
        self.assertFalse(window.ai_review_button.isVisibleTo(window))

        window.footprint_cache['C5879483'] = {'report': None, 'error': 'network down'}
        window.update_footprint_check_ui('C5879483')
        self.assertEqual(window.footprint_check_chip.text(), '● 封装校对 · 异常')
        self.assertEqual(window.footprint_check_chip.property('state'), 'error')
        self.assertIn('network down', window.footprint_check_chip.toolTip())

    def test_footprint_badge_is_compact_and_preview_geometry_stays_stable(self):
        from PySide6.QtCore import QPoint
        window = self.window
        window.resize(1380, 880)
        window.show()
        self.app.processEvents()
        window.footprint_cache['C5879483'] = {'report': self.report, 'error': ''}
        with patch.object(window, 'show_preview'):
            window.set_preview_mode('3d')
            self.app.processEvents()
            plain = {name: getattr(window, name).geometry() for name in
                     ('preview_header', 'preview_stack', 'preview_options', 'preview_caption')}
            window.set_preview_mode('footprint')
            window.update_footprint_check_ui('C5879483')
            self.app.processEvents()
        self.assertTrue(window.footprint_check_chip.isVisibleTo(window))
        checked = {name: getattr(window, name).geometry() for name in
                   ('preview_header', 'preview_stack', 'preview_options', 'preview_caption')}
        self.assertEqual(plain, checked)
        badge = window.footprint_check_chip
        self.assertEqual(badge.height(), 26)
        self.assertGreaterEqual(badge.width(), badge.fontMetrics().horizontalAdvance(badge.text()))
        self.assertEqual(badge.property('state'), 'ok')
        self.assertEqual(badge.objectName(), 'checkChip')
        self.assertTrue(window.datasheet_chip.isVisibleTo(window))

    def test_recheck_discards_cached_report_and_starts_a_new_check(self):
        window = self.window
        window.footprint_cache['C5879483'] = {'report': self.report, 'error': ''}
        with patch.object(window, 'start_footprint_check') as start:
            window.recheck_footprint()
            start.assert_called_once_with('C5879483')
        self.assertNotIn('C5879483', window.footprint_cache)
        
        self.assertEqual(window.footprint_check_chip.text(), '● 封装校对 · 核对中')
        self.assertEqual(window.footprint_check_chip.property('state'), 'pending')
        self.assertTrue(window.footprint_check_chip.busy)

    def test_scan_payload_separates_error_warning_counts_and_manual_scope(self):
        window = self.window
        report = dict(self.report)
        report.update({
            'state': 'error', 'errors': 2, 'warnings': 1, 'summary': '封装检查：2 项错误、1 项提醒',
            'findings': [
                {'severity': 'error', 'code': 'datasheet_pad_length_mismatch', 'message': 'm1'},
                {'severity': 'error', 'code': 'datasheet_pad_span_x_mismatch', 'message': 'm2'},
                {'severity': 'warning', 'code': 'datasheet_pad_span_y_deviation', 'message': 'm3'},
                {'severity': 'info', 'code': 'datasheet_footprint_checked', 'message': 'info'}]})
        payload = window.footprint_scan_payload('C5879483', {'report': report, 'error': ''})
        metrics = {item['label']: item['value'] for item in payload['metrics']}
        self.assertEqual(metrics['异常 / 提醒'], '2 / 1')
        self.assertNotIn('提醒', metrics)
        self.assertEqual(payload['summary'], '封装检查通过 · 手册核对：2 项错误、1 项提醒')

    def test_manual_datasheet_findings_do_not_inflate_native_footprint_chip(self):
        window = self.window
        report = dict(self.report)
        report.update({
            'state': 'error', 'errors': 3, 'warnings': 0, 'passed': False,
            'summary': '封装检查：3 项错误',
            'findings': [
                {'severity': 'error', 'code': 'datasheet_pad_length_mismatch', 'message': 'm1'},
                {'severity': 'error', 'code': 'datasheet_pad_span_x_mismatch', 'message': 'm2'},
                {'severity': 'error', 'code': 'datasheet_pad_span_y_mismatch', 'message': 'm3'}]})
        window.footprint_cache['C5879483'] = {'report': report, 'error': ''}
        window.update_footprint_check_ui('C5879483')
        self.assertEqual(window.footprint_check_chip.text(), '● 封装校对 · 通过')
        self.assertEqual(window.footprint_check_chip.property('state'), 'ok')
        self.assertIn('封装几何与 IPC 检查通过', window.footprint_check_chip.toolTip())
        payload = window.footprint_scan_payload('C5879483', window.footprint_cache['C5879483'])
        metrics = {item['label']: item['value'] for item in payload['metrics']}
        self.assertEqual(metrics['异常'], '3')
        self.assertEqual(payload['summary'], '封装检查通过 · 手册核对：3 项错误')

    def test_footprint_scan_payload_reflects_real_report_and_checks_canvas_script(self):
        window = self.window
        scanning = window.footprint_scan_payload('C5879483')
        self.assertEqual(scanning['state'], 'scanning')
        self.assertEqual([stage['label'] for stage in scanning['stages']],
                         ['读取封装数据', '识别焊盘轮廓', '几何关系检查', 'IPC-7351 比对'])
        flagged = dict(self.report)
        flagged.update({'warnings': 1, 'passed': False, 'summary': '封装检查：1 项提醒',
                        'findings': [{'severity': 'warning', 'code': 'ipc_chip_deviation', 'message': '偏差提示'}]})
        payload = window.footprint_scan_payload('C5879483', {'report': flagged, 'error': ''})
        self.assertEqual(payload['state'], 'warning')
        self.assertEqual(payload['summary'], '封装检查：1 项提醒')
        metrics = {item['label']: item['value'] for item in payload['metrics']}
        self.assertEqual(metrics['焊盘'], str(flagged['pad_count']))
        self.assertEqual(metrics['引脚'], str(flagged['pin_count']))
        self.assertEqual(metrics['提醒'], '1')
        self.assertEqual(payload['findings'][0]['message'], '偏差提示')
        self.assertTrue(all('未发现' not in stage['detail'] for stage in payload['stages'][2:3]))
        # The view queues scan calls until the SVG renderer reports ready.
        view = window.footprint_view
        calls = []
        with patch.object(view.page(), 'runJavaScript', side_effect=lambda script, *a: calls.append(script)):
            view.shell_ready = False
            view.start_scan(scanning)
            self.assertEqual(calls, [])
            view.scan_result = payload
            view.shell_ready = True
            view.load_state = ('ready', '')
            view._flush_scan()
        self.assertTrue(any('startFootprintScan' in call for call in calls))
        self.assertTrue(any('updateFootprintScan' in call for call in calls))
        with patch.object(view.page(), 'runJavaScript', side_effect=lambda script, *a: calls.append(script)):
            view.stop_scan()
        self.assertTrue(any('stopFootprintScan' in call for call in calls))
        self.assertTrue(payload['persist'])
        self.assertEqual(payload['closeLabel'], '关闭校对')
        self.assertEqual(payload['disclaimer'], '校对不能确保一定准确，投产使用前请务必再次核对')
        self.assertEqual(scanning['disclaimer'], payload['disclaimer'])
        self.assertFalse(window.footprint_scan_payload('C5879483', {'report': self.report, 'error': ''})['persist'])
        self.assertTrue(window.footprint_scan_payload(
            'C5879483', {'report': self.report, 'error': ''}, manual=True)['persist'])
        self.assertTrue(scanning['manual'] is False)
        script = (Path(__file__).resolve().parents[1] / 'vector_viewer.html').read_text('utf-8')
        for token in ('consumeFootprintScanPointer', 'scan.persist', 'LCSC3D_SCAN_DISMISSED:footprint',
                      '关闭校对', '校对不能确保一定准确，投产使用前请务必再次核对', 'SCAN_MIN_MS = 1800',
                      'closeGap = 10', 'const bx = x + cardW - closeW, by = y - closeH - closeGap;'):
            self.assertIn(token, script)

    def test_footprint_check_waits_for_loaded_preview_and_shows_friendly_missing_error(self):
        from lcsc3d.ui.library_preview import LibraryPreview, VectorPreview
        dummy_svg = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
        window = self.window
        window.preview_mode = 'footprint'
        window.current_preview = 'C5879483'
        window.footprint_loading_part = 'C5879483'
        window.footprint_cache.pop('C5879483', None)
        with patch.object(window, 'start_footprint_check') as start:
            window.request_footprint_check('C5879483')
            start.assert_not_called()
            self.assertEqual(window.footprint_pending, 'C5879483')
            window.footprint_loading_part = ''
            window.footprint_displayed_part = 'C5879483'
            window.preview_stack.setCurrentWidget(window.footprint_view)
            window.footprint_view.document = VectorPreview(dummy_svg, 'FP', 2)
            window.footprint_view.load_state = ('ready', '')
            window._footprint_loaded('C5879483')
            start.assert_called_once_with('C5879483')
        window.footprint_view.document = None
        window.footprint_view.load_state = ('empty', '')
        window.footprint_displayed_part = ''
        preview = LibraryPreview(title='TEST', symbols=(VectorPreview(dummy_svg, 'SYM', 1),),
                                 footprint=VectorPreview(error='官方库中没有封装 SVG 数据'))
        with patch.object(window, 'start_footprint_check') as start:
            window.display_library_preview('C5879483', preview)
            start.assert_not_called()
        self.assertEqual(window.preview_state, 'error')
        self.assertIn('未提供该器件的封装数据', window.preview_status.text())
        self.assertEqual(window.footprint_check_chip.property('state'), 'warning')
        self.assertIn('缺失', window.footprint_check_chip.text())
        self.assertIn('未提供该器件的封装数据', window.footprint_check_chip.toolTip())

    def test_footprint_scan_keeps_pad_glow_with_bracket_lock_effect(self):
        script = (Path(__file__).resolve().parents[1] / 'vector_viewer.html').read_text('utf-8')
        self.assertIn('function drawScanBrackets', script)
        self.assertNotIn('ctx.arc(pad.x, pad.y', script)
        self.assertNotIn('arc(cx, cy, 28 + ringT', script)
        self.assertIn('pad glow + lock-on brackets', script)
        self.assertIn('padScreenBounds', script)
        self.assertIn('pad.getBBox()', script)
        self.assertIn('scan.padRetryAt', script)
        self.assertIn('SCAN_PAD_PULSE_MS = 420', script)
        self.assertIn('SCAN_WAVE_SLANT', script)
        self.assertNotIn('Math.abs(pad.y - sweepY) < 28', script)
        self.assertIn('ctx.createRadialGradient(gx, gy, 0, gx, gy, radius)', script)
        self.assertIn("ctx.globalCompositeOperation = 'lighter'", script)
        self.assertIn('rotating corner-lock reticle', script)

    def test_download_table_headers_and_cells_are_centered(self):
        window = self.window
        window._append_queue_rows(['C964146', 'C730183'])
        for column in range(window.table.columnCount()):
            header = window.table.horizontalHeaderItem(column)
            self.assertTrue(int(header.textAlignment()) & int(Qt.AlignHCenter), column)
        for row in range(window.table.rowCount()):
            for column in range(window.table.columnCount()):
                item = window.table.item(row, column)
                self.assertIsNotNone(item, (row, column))
                self.assertTrue(int(item.textAlignment()) & int(Qt.AlignHCenter), (row, column))

    def test_wheel_does_not_change_closed_combo_and_export_target_keeps_layout_height(self):
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        window = self.window
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        self.app.processEvents()
        window.adjust_export_layout()
        self.app.processEvents()
        before_height = window.export_card.minimumHeight()
        before_canvas = window.workspace_splitter.minimumHeight()
        combo = window.export_target_box
        current = combo.currentIndex()
        event = QWheelEvent(QPointF(8, 8), QPointF(8, 8), QPoint(0, -120), QPoint(0, -120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(combo, event)
        self.assertEqual(combo.currentIndex(), current)
        other = (current + 1) % combo.count()
        combo.setCurrentIndex(other)
        self.app.processEvents()
        window.adjust_export_layout()
        self.assertEqual(window.export_card.minimumHeight(), before_height)
        self.assertEqual(window.workspace_splitter.minimumHeight(), before_canvas)
        combo.setCurrentIndex(current)
        self.app.processEvents()
        window.adjust_export_layout()
        self.assertEqual(window.export_card.minimumHeight(), before_height)
        self.assertEqual(window.workspace_splitter.minimumHeight(), before_canvas)

if __name__ == '__main__':
    unittest.main()
"""Saved settings control real request routing and log output independently."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dataclasses import replace
import io
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.ui import main
from lcsc3d.services import backend
from lcsc3d.services import updater
from lcsc3d.core import app_logging
from lcsc3d.core.app_settings import Preferences, get_preferences, set_preferences, proxy_for_url, write_settings, read_settings, initial_log_level
from lcsc3d.core.app_paths import data_directory, default_download_directory, temporary_directory, replace_file
from lcsc3d.services.store_session import SessionVault
from lcsc3d.services.store import MemorySession
from lcsc3d.core import file_io
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from qt_wait import wait_until


class PreferencesTestCase(unittest.TestCase):
    def setUp(self):
        original = get_preferences()
        self.addCleanup(set_preferences, original)
        level = app_logging.LOGGER.level
        self.addCleanup(app_logging.set_log_level, logging.getLevelName(level))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = patch.dict(os.environ, {'LOCALAPPDATA': str(self.folder)})
        environment.start()
        self.addCleanup(environment.stop)
        set_preferences(Preferences())
        self.log_dir = self.folder / 'LCSC3D' / 'logs'
        app_logging.configure_logging(version=main.VERSION, directory=self.log_dir)
        self.addCleanup(app_logging.close_logging)

    def log_entries(self):
        return [json.loads(line) for line in (self.log_dir / 'LCSC3D.log').read_text(encoding='utf-8').splitlines()]


class ProxyRoutingTests(PreferencesTestCase):
    def server(self, kind):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append({'path': self.path, 'cookie': self.headers.get('Cookie', '')})
                data = json.dumps({'route': kind}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Set-Cookie', 'synthetic_session=1; Path=/; HttpOnly')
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

    def test_store_session_changes_route_immediately_and_retains_cookies(self):
        origin, origin_requests = self.server('direct')
        proxy, proxy_requests = self.server('proxy')
        with patch('urllib.request.getproxies', return_value={'http': proxy}), \
                patch('urllib.request.proxy_bypass', return_value=False):
            session = MemorySession()
            body, _ = session.request(origin + '/first')
            self.assertEqual(json.loads(body)['route'], 'proxy')
            cookies = session.cookies
            set_preferences(Preferences(store_proxy='direct'))
            body, _ = session.request(origin + '/second')
            self.assertEqual(json.loads(body)['route'], 'direct')
            self.assertIs(session.cookies, cookies)
            set_preferences(Preferences(store_proxy='system'))
            body, _ = session.request(origin + '/third')
            self.assertEqual(json.loads(body)['route'], 'proxy')
        self.assertEqual(len(origin_requests), 1)
        self.assertEqual(len(proxy_requests), 2)
        self.assertIn('synthetic_session=1', origin_requests[0]['cookie'])
        self.assertIn('synthetic_session=1', proxy_requests[-1]['cookie'])

    def test_direct_store_requests_ignore_environment_and_system_proxy_settings(self):
        origin, origin_requests = self.server('direct')
        set_preferences(Preferences(store_proxy='direct', update_proxy='system'))
        with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:1', 'HTTPS_PROXY': 'http://127.0.0.1:1'}), \
                patch('urllib.request.getproxies', side_effect=AssertionError('System proxy should not be read')):
            body, _ = MemorySession().request(origin + '/direct')
            self.assertEqual(json.loads(body)['route'], 'direct')
        self.assertEqual(len(origin_requests), 1)

    def test_resource_and_update_clients_follow_independent_live_preferences(self):
        proxy = 'http://127.0.0.1:12345'

        class Response(io.BytesIO):
            status = 200
            headers = {}

            def read(self, size=-1, **kwargs):
                return super().read(size)

            def release_conn(self):
                pass

        api = backend.NetworkApi()
        update = updater.UpdateClient()
        routes = []

        def pool(route):
            routes.append(route)
            result = MagicMock()
            result.request.side_effect = lambda *args, **kwargs: Response(b'public resource')
            return result

        with patch('urllib.request.getproxies', return_value={'https': proxy}), \
                patch('urllib.request.proxy_bypass', return_value=False), \
                patch('lcsc3d.services.backend.connection_pool', side_effect=pool), \
                patch('lcsc3d.services.updater.connection_pool', side_effect=pool):
            set_preferences(Preferences(store_proxy='direct', update_proxy='system'))
            self.assertEqual(api.fetch('https://lceda.cn/api/public'), b'public resource')
            update._open(updater.LATEST_API).close()
            set_preferences(Preferences(store_proxy='system', update_proxy='direct'))
            self.assertEqual(api.fetch('https://lceda.cn/api/public'), b'public resource')
            update._open(updater.LATEST_API).close()
        self.assertEqual(routes, [None, proxy, proxy, None])

    def test_system_proxy_bypass_is_honored(self):
        with patch('urllib.request.proxy_bypass', return_value=True), \
                patch('urllib.request.getproxies') as read:
            self.assertIsNone(proxy_for_url('https://passport.jlc.com/api/public', 'store'))
            self.assertIsNone(proxy_for_url(updater.LATEST_API, 'update'))
        read.assert_not_called()

    def test_request_logs_hide_query_strings_and_proxy_credentials(self):
        origin, _ = self.server('direct')
        proxy, _ = self.server('proxy')
        private = 'PRIVATE-auth-cookie-password'
        proxy = proxy.replace('http://', 'http://user:' + private + '@')
        with patch('urllib.request.getproxies', return_value={'http': proxy}), \
                patch('urllib.request.proxy_bypass', return_value=False):
            MemorySession().request(origin + '/login?code=' + private)
        contents = (self.log_dir / 'LCSC3D.log').read_text(encoding='utf-8')
        self.assertNotIn(private, contents)
        self.assertNotIn(origin, contents)
        self.assertNotIn(proxy, contents)
        self.assertTrue(any(entry['event'] == 'store.request_completed' for entry in self.log_entries()))


class LogOutputTests(PreferencesTestCase):
    def test_debug_is_the_default_and_levels_filter_real_output(self):
        levels = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')
        self.assertEqual(Preferences().log_level, 'DEBUG')
        for selected in levels:
            app_logging.set_log_level(selected)
            for level in levels:
                app_logging.log_event(level, 'test.level', selected=selected)
        entries = self.log_entries()
        for selected in levels:
            actual = [entry['level'] for entry in entries if entry['selected'] == selected]
            self.assertEqual(actual, list(levels[levels.index(selected):]))
        self.assertTrue(all(entry['version'] == main.VERSION for entry in entries))

    def test_third_party_debug_messages_are_excluded(self):
        third_party = logging.getLogger('urllib3.connectionpool')
        previous = third_party.level
        self.addCleanup(third_party.setLevel, previous)
        third_party.setLevel(logging.DEBUG)
        third_party.debug('PRIVATE-Cookie-Authorization')
        app_logging.log_event('DEBUG', 'test.public_event')
        contents = (self.log_dir / 'LCSC3D.log').read_text(encoding='utf-8')
        self.assertNotIn('PRIVATE', contents)
        self.assertIn('test.public_event', contents)

    def test_rotation_limits_backups_and_retains_recent_entries(self):
        with patch('lcsc3d.core.app_logging.MAX_LOG_BYTES', 500), patch('lcsc3d.core.app_logging.LOG_BACKUPS', 2):
            app_logging.configure_logging(directory=self.log_dir)
            for index in range(30):
                app_logging.log_event('DEBUG', 'test.rotation', index=index)
        files = list(self.log_dir.glob('LCSC3D.log*'))
        self.assertLessEqual(len(files), 3)
        self.assertTrue(all(path.stat().st_size <= 500 for path in files))
        self.assertEqual(self.log_entries()[-1]['index'], 29)


class SettingsPersistenceTests(PreferencesTestCase):
    def test_deeply_corrupt_configuration_uses_defaults_and_preserves_original(self):
        path = self.folder / 'corrupt-settings.json'
        raw = '[' * 20000 + '0' + ']' * 20000
        path.write_text(raw, encoding='utf-8')
        self.assertEqual(initial_log_level(path), 'DEBUG')
        self.assertEqual(read_settings(path), {})
        self.assertEqual(path.read_text('utf-8'), raw)
        target = self.folder / 'new-settings.json'
        self.assertEqual(read_settings(target, path), {})
        self.assertFalse(target.exists())

    def test_existing_and_invalid_preferences_get_compatible_defaults(self):
        self.assertEqual(Preferences.from_mapping({'destination': 'existing'}), Preferences())
        self.assertEqual(Preferences.from_mapping({'close_action': 'exit'}).close_action, 'exit')
        self.assertEqual(Preferences.from_mapping({'close_action': 'tray'}).close_action, 'tray')
        invalid = {'store_proxy': {'invalid': 1}, 'update_proxy': [], 'log_level': False,
                   'close_action': 'invalid'}
        self.assertEqual(Preferences.from_mapping(invalid), Preferences())

    def test_interrupted_save_preserves_previous_file_and_removes_temporary_file(self):
        path = self.folder / 'LCSC3D-settings.json'
        path.write_text('{"destination":"existing"}', encoding='utf-8')
        previous = path.read_bytes()
        with patch('lcsc3d.core.app_settings.os.replace', side_effect=PermissionError()), self.assertRaises(OSError):
            write_settings(path, {'store_proxy': 'direct'})
        self.assertEqual(path.read_bytes(), previous)
        self.assertFalse(list(self.folder.glob('.LCSC3D-settings-*')))

    def test_legacy_configuration_migrates_once_to_app_data_and_removes_old_file(self):
        legacy = self.folder / '软件目录' / 'LCSC3D-settings.json'
        legacy.parent.mkdir()
        settings = {'destination': '已有下载目录', 'step': True, 'store_proxy': 'direct', 'log_level': 'INFO'}
        legacy.write_text(json.dumps(settings), encoding='utf-8')
        target = data_directory() / 'LCSC3D-settings.json'
        self.assertEqual(read_settings(target, legacy), settings)
        self.assertFalse(legacy.exists())
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')), settings)

    def test_existing_app_data_configuration_takes_priority_over_legacy_file(self):
        target = data_directory() / 'LCSC3D-settings.json'
        write_settings(target, {'destination': '新配置'})
        legacy = self.folder / 'legacy.json'
        legacy.write_text('{"destination":"old"}', encoding='utf-8')
        self.assertEqual(read_settings(target, legacy), {'destination': '新配置'})
        self.assertTrue(legacy.exists())

    def test_failed_migration_preserves_old_configuration(self):
        legacy = self.folder / 'legacy.json'
        legacy.write_text('{"store_proxy":"direct"}', encoding='utf-8')
        with patch('lcsc3d.core.app_settings.write_settings', side_effect=PermissionError()):
            self.assertEqual(read_settings(data_directory() / 'LCSC3D-settings.json', legacy), {'store_proxy': 'direct'})
        self.assertTrue(legacy.exists())

    def test_default_paths_and_partial_downloads_stay_in_app_data(self):
        base = data_directory()
        self.assertEqual(base, self.folder / 'LCSC3D')
        self.assertEqual(app_logging.default_log_directory().parent, base)
        self.assertEqual(SessionVault().path.parent, base)
        output = self.folder / '导出目录' / 'model.step'
        paths = []
        real_replace = backend.replace_file

        def inspect(source, destination):
            paths.append(Path(source))
            real_replace(source, destination)

        with patch('lcsc3d.core.file_io.replace_file', side_effect=inspect):
            file_io.atomic_write(output, b'public model')
        self.assertEqual(output.read_bytes(), b'public model')
        self.assertEqual(paths[0].parent, temporary_directory())
        self.assertEqual(list(output.parent.iterdir()), [output])
        self.assertFalse(list(temporary_directory().iterdir()))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows cross-volume replacement')
    def test_cross_volume_replacement_fallback_moves_without_a_sidecar(self):
        import errno
        source = temporary_directory() / 'model.tmp'
        source.write_bytes(b'complete model')
        target = self.folder / 'exports' / 'model.step'
        target.parent.mkdir()
        with patch('lcsc3d.core.app_paths.os.replace', side_effect=OSError(errno.EXDEV, 'different volumes')):
            replace_file(source, target)
        self.assertEqual(target.read_bytes(), b'complete model')
        self.assertFalse(source.exists())
        self.assertEqual(list(target.parent.iterdir()), [target])


@unittest.skipUnless(sys.platform == 'win32', 'Native Qt settings window')
class SettingsWindowTests(PreferencesTestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        for method in ('_setup_preview', 'request_component_info', 'show_preview'):
            stub = patch.object(main.MainWindow, method)
            stub.start()
            self.addCleanup(stub.stop)
        self.settings_path = self.folder / 'LCSC3D-settings.json'
        path = patch.object(main, 'SETTINGS_PATH', self.settings_path)
        path.start()
        self.addCleanup(path.stop)
        self.window = main.MainWindow(settings_enabled=False)
        self.window.settings_enabled = True
        self.window.welcome_about_seen = True
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_header_opens_the_settings_window_with_requested_defaults(self):
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.windowTitle(), '设置')
        self.assertEqual([button.text() for button in dialog.section_buttons],
                         ['外观与网络', 'AI 服务', '日志与诊断', '帮助', '关于与支持'])
        self.assertFalse(hasattr(dialog, 'save_button'))
        self.assertFalse(hasattr(dialog, 'cancel_button'))
        self.assertTrue(dialog.pages.widget(0).isAncestorOf(dialog.store_proxy_combo))
        self.assertTrue(dialog.pages.widget(0).isAncestorOf(dialog.update_proxy_combo))
        self.assertEqual([dialog.store_proxy_combo.itemText(i) for i in range(2)],
                         ['使用系统代理', '不使用系统代理'])
        self.assertEqual(dialog.store_proxy_combo.currentData(), 'system')
        self.assertEqual(dialog.update_proxy_combo.currentData(), 'system')
        self.assertEqual(dialog.log_level_combo.currentText(), 'Debug')
        for button in (dialog.update_button, dialog.star_button, dialog.feedback_button,
                       dialog.sponsor_button):
            self.assertEqual(button.toolTip(), '')
        self.window.open_settings()
        self.assertIs(self.window.settings_dialog, dialog)

    def test_settings_header_button_tracks_dialog_visibility(self):
        w = self.window
        self.assertFalse(w.settings_button.isChecked())
        w.settings_button.click()
        self.app.processEvents()
        dialog = w.settings_dialog
        self.assertTrue(dialog.isVisible())
        self.assertTrue(w.settings_button.isChecked())
        self.assertFalse(w.workspace_button.isChecked())
        dialog.close()
        self.app.processEvents()
        self.assertFalse(w.settings_button.isChecked())
        self.assertTrue(w.workspace_button.isChecked())
        w.open_settings()
        self.app.processEvents()
        self.assertTrue(w.settings_button.isChecked())
        w.settings_dialog.done(0)
        self.app.processEvents()
        self.assertFalse(w.settings_button.isChecked())
        self.assertTrue(w.workspace_button.isChecked())

    def test_startup_opens_support_popup_and_escape_or_close_exits_settings(self):
        self.window.settings_dialog = None
        self.window.welcome_about_seen = False
        self.window._welcome_checked = False
        self.window.hide()
        self.window.show()
        wait_until(lambda: self.window.settings_dialog is not None and self.window.settings_dialog.isVisible()
                   and self.window.settings_dialog.sponsor_popup.isVisible(),
                   message=lambda: f'settings_dialog={self.window.settings_dialog!r}')
        self.app.processEvents()
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.pages.currentIndex(), 4)
        self.assertEqual(dialog.page_title.text(), '关于与支持')
        self.assertTrue(dialog.section_buttons[4].isChecked())
        self.assertTrue(dialog.sponsor_popup.pinned)
        self.assertTrue(dialog.sponsor_popup.isVisible())
        self.assertIn('navigation.welcome_about_shown', [row['event'] for row in self.log_entries()])
        self.assertIn('navigation.startup_support_shown', [row['event'] for row in self.log_entries()])
        # Clicking outside the QR card only hides it and keeps the settings page open.
        QTest.mouseClick(dialog, Qt.LeftButton, pos=QPoint(210, 500))
        wait_until(lambda: not dialog.sponsor_popup.isVisible(),
                   message=lambda: 'clicking outside did not hide the QR card')
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.pages.currentIndex(), 4)
        # Clicking another sidebar section hides the QR card and switches pages normally.
        dialog.show_startup_support()
        self.assertTrue(dialog.sponsor_popup.isVisible())
        QTest.mouseClick(dialog.section_buttons[0], Qt.LeftButton)
        wait_until(lambda: not dialog.sponsor_popup.isVisible(),
                   message=lambda: 'sidebar click did not hide the QR card')
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.pages.currentIndex(), 0)
        # Esc with the QR card visible exits the settings page and reveals the workspace.
        dialog.show_startup_support()
        self.assertTrue(dialog.sponsor_popup.isVisible())
        QTest.keyClick(dialog.sponsor_popup, Qt.Key_Escape)
        wait_until(lambda: not dialog.isVisible(), timeout=10, message=lambda: 'Esc did not dismiss the settings dialog')
        self.app.processEvents()
        self.assertTrue(self.window.isVisible())
        self.assertIn('navigation.settings_closed_escape', [row['event'] for row in self.log_entries()])
        # Esc with the QR card hidden also closes settings through the normal dialog path.
        self.window.open_settings()
        wait_until(lambda: self.window.settings_dialog is not None and self.window.settings_dialog.isVisible(), message=lambda: 'settings did not reopen')
        current = self.window.settings_dialog
        QTest.keyClick(current, Qt.Key_Escape)
        wait_until(lambda: not current.isVisible(), timeout=10, message=lambda: 'Esc did not close settings without the QR card')
        self.assertTrue(self.window.isVisible())
        # A new launch shows the support popup again; the close button exits settings.
        self.window.settings_dialog = None
        self.window.welcome_about_seen = False
        self.window._welcome_checked = False
        self.window.hide()
        self.window.show()
        wait_until(lambda: self.window.settings_dialog is not None and self.window.settings_dialog.isVisible()
                   and self.window.settings_dialog.sponsor_popup.isVisible(), timeout=10,
                   message=lambda: 'support popup did not reappear on the next launch')
        again = self.window.settings_dialog
        self.assertIsNot(again, dialog)
        self.assertTrue(again.sponsor_popup.isVisible())
        again.close_button.click()
        wait_until(lambda: not again.isVisible(), timeout=10, message=lambda: 'close button did not dismiss settings')
        self.app.processEvents()
        self.assertTrue(self.window.isVisible())

    def test_startup_popup_auto_opens_seven_times_then_stays_closed(self):
        self.window.settings_dialog = None
        self.window.welcome_about_count = 6
        self.window.welcome_about_seen = False
        self.window._welcome_checked = False
        self.window.hide()
        self.window.show()
        wait_until(lambda: self.window.settings_dialog is not None and self.window.settings_dialog.isVisible()
                   and self.window.settings_dialog.sponsor_popup.isVisible(),
                   message=lambda: 'seventh startup popup did not open')
        self.assertEqual(self.window.welcome_about_count, 7)
        self.assertEqual(json.loads(self.settings_path.read_text(encoding='utf-8'))['welcome_about_count'], 7)
        dialog = self.window.settings_dialog
        shown = [row for row in self.log_entries() if row['event'] == 'navigation.welcome_about_shown']
        self.assertEqual(shown[-1]['count'], 7)
        self.assertEqual(shown[-1]['limit'], 7)
        dialog.close_button.click()
        wait_until(lambda: not dialog.isVisible(), timeout=10, message=lambda: 'seventh popup did not close')

        self.window.settings_dialog = None
        self.window._restore_settings()
        self.assertEqual(self.window.welcome_about_count, 7)
        self.assertTrue(self.window.welcome_about_seen)
        self.window._welcome_checked = False
        self.window.hide()
        self.window.show()
        QTest.qWait(250)
        self.app.processEvents()
        self.assertIsNone(self.window.settings_dialog)
        self.assertTrue(self.window.isVisible())

    def test_saved_preferences_are_live_and_restore_with_existing_download_settings(self):
        self.window.path_input.setText(str(self.folder / '元件目录'))
        self.window.obj_box.setChecked(True)
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        dialog.store_proxy_combo.setCurrentIndex(1)
        dialog.log_level_combo.setCurrentIndex(dialog.log_level_combo.findData('WARNING'))
        self.assertTrue(dialog.isVisible())
        expected = Preferences(store_proxy='direct', update_proxy='system', log_level='WARNING')
        self.assertEqual(get_preferences(), expected)
        self.assertEqual(app_logging.LOGGER.level, logging.WARNING)
        saved = json.loads(self.settings_path.read_text(encoding='utf-8'))
        self.assertTrue(saved['obj'])
        self.assertEqual(saved['destination'], str(self.folder / '元件目录'))
        self.assertEqual(Preferences.from_mapping(saved), expected)
        dialog.close()
        self.assertEqual(get_preferences(), expected)
        set_preferences(Preferences())
        self.window._restore_settings()
        self.assertEqual(get_preferences(), expected)
        self.assertTrue(self.window.obj_box.isChecked())
        self.window.settings_button.click()
        reopened = self.window.settings_dialog
        self.assertEqual(reopened.store_proxy_combo.currentData(), 'direct')
        self.assertEqual(reopened.log_level_combo.currentData(), 'WARNING')

    def test_close_action_can_be_remembered_and_reset_in_settings(self):
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.close_action_combo.currentData(), 'ask')
        self.assertEqual([dialog.close_action_combo.itemData(i) for i in range(dialog.close_action_combo.count())],
                         ['ask', 'tray', 'exit'])
        dialog.close_action_combo.setCurrentIndex(dialog.close_action_combo.findData('tray'))
        self.assertTrue(dialog.isVisible())
        self.assertEqual(get_preferences().close_action, 'tray')
        saved = json.loads(self.settings_path.read_text(encoding='utf-8'))
        self.assertEqual(saved['close_action'], 'tray')
        set_preferences(Preferences())
        self.window._restore_settings()
        self.assertEqual(self.window.preferences.close_action, 'tray')
        self.window.open_settings()
        reopened = self.window.settings_dialog
        self.assertEqual(reopened.close_action_combo.currentData(), 'tray')
        reopened.close_action_combo.setCurrentIndex(reopened.close_action_combo.findData('ask'))
        self.assertEqual(get_preferences().close_action, 'ask')

    def test_changes_apply_immediately_and_survive_closing_settings(self):
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        dialog.store_proxy_combo.setCurrentIndex(1)
        dialog.update_proxy_combo.setCurrentIndex(1)
        dialog.log_level_combo.setCurrentIndex(dialog.log_level_combo.findData('ERROR'))
        expected = Preferences(store_proxy='direct', update_proxy='direct', log_level='ERROR')
        self.assertEqual(get_preferences(), expected)
        self.assertEqual(app_logging.LOGGER.level, logging.ERROR)
        saved = json.loads(self.settings_path.read_text(encoding='utf-8'))
        self.assertEqual(Preferences.from_mapping(saved), expected)
        dialog.close()
        self.app.processEvents()
        self.assertEqual(get_preferences(), expected)
        self.assertEqual(self.window.preferences, expected)
        self.window._restore_settings()
        self.assertEqual(self.window.preferences, expected)

    def test_merge_preferences_persist_independently_and_lock_while_downloading(self):
        window = self.window
        self.assertFalse(window.merge_schlib_box.isChecked())
        self.assertFalse(window.merge_pcblib_box.isChecked())
        self.assertFalse(window.schlib_name_input.isEnabled())
        window.schlib_box.setChecked(True)
        window.merge_schlib_box.setChecked(True)
        window.lib_merge_box.setChecked(True)
        window.schlib_name_input.setText('我的符号')
        window.pcblib_name_input.setText('我的封装.PcbLib')
        window.save_settings()
        window.merge_schlib_box.setChecked(False)
        window.schlib_name_input.clear()
        window._restore_settings()
        self.assertTrue(window.merge_schlib_box.isChecked())
        self.assertFalse(window.merge_pcblib_box.isChecked())
        self.assertEqual(window.schlib_name_input.text(), '我的符号')
        self.assertEqual(window.pcblib_name_input.text(), '我的封装.PcbLib')
        self.assertTrue(window.schlib_name_input.isEnabled())
        self.assertFalse(window.pcblib_name_input.isEnabled())
        window.set_running(True)
        self.assertFalse(window.merge_schlib_box.isEnabled())
        self.assertFalse(window.schlib_name_input.isEnabled())
        window.set_running(False)
        self.assertTrue(window.merge_schlib_box.isEnabled())
        self.assertTrue(window.schlib_name_input.isEnabled())
        window.schlib_box.setChecked(False)
        self.assertFalse(window.merge_schlib_box.isEnabled())
        self.assertFalse(window.schlib_name_input.isEnabled())

    def test_save_error_leaves_settings_open_and_runtime_preferences_unchanged(self):
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        with patch('lcsc3d.ui.main.write_settings', side_effect=PermissionError()):
            dialog.store_proxy_combo.setCurrentIndex(1)
        self.assertTrue(dialog.isVisible())
        self.assertIn('无法保存设置', dialog.status.text())
        self.assertEqual(get_preferences(), Preferences())
        self.assertFalse(self.settings_path.exists())

    def test_theme_save_failure_keeps_language_palette_and_download_inputs(self):
        from lcsc3d.ui.app_theme import theme_manager
        self.window.input.setPlainText('C2040\nC20197')
        self.window.path_input.setText('F:/用户选择/模型')
        before = dict(theme_manager().tokens)
        self.window.open_settings()
        dialog = self.window.settings_dialog
        with patch('lcsc3d.ui.main.write_settings', side_effect=PermissionError()):
            dialog.language_combo.setCurrentIndex(dialog.language_combo.findData('en_US'))
            dialog.theme_mode_combo.setCurrentIndex(dialog.theme_mode_combo.findData('dark'))
            dialog.accent_combo.setCurrentIndex(dialog.accent_combo.findData('#7c3aed'))
            dialog.text_color_combo.setCurrentIndex(dialog.text_color_combo.findData('#ffffff'))
            dialog.font_combo.setCurrentText('Segoe UI')
            dialog.font_size_spin.setValue(24)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.window.settings_button.text(), '')
        self.assertEqual(self.window.settings_button.accessibleName(), '设置')
        self.assertEqual(theme_manager().tokens, before)
        self.assertEqual(self.window.input.toPlainText(), 'C2040\nC20197')
        self.assertEqual(self.window.path_input.text(), 'F:/用户选择/模型')

    def test_text_color_and_font_apply_live_restore_and_reset_without_affecting_other_preferences(self):
        from PySide6.QtGui import QColor
        from lcsc3d.ui.app_theme import theme_manager, effective_font_family
        from lcsc3d.core.app_settings import DEFAULT_FONT_FAMILY
        self.window.open_settings()
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.font_combo.currentData(), DEFAULT_FONT_FAMILY)
        dialog.text_color_button.click()
        dialog.color_page.setCurrentColor(QColor('#fff1d6'))
        dialog.color_page.accept()
        dialog.font_combo.setCurrentText('Segoe UI')
        dialog.font_size_spin.setValue(18)
        dialog.larger_font_button.click()
        self.assertEqual(dialog.font_size_spin.value(), 19)
        dialog.smaller_font_button.click()
        family = dialog.font_combo.currentText()
        self.assertIn('color:#fff1d6;', dialog.color_preview.styleSheet())
        self.assertEqual(dialog.color_preview.font().family(), family)
        self.assertEqual(dialog.color_preview.font().pixelSize(), 18)
        from PySide6.QtGui import QFont
        self.assertTrue(dialog.color_preview.font().styleStrategy() & QFont.PreferAntialias)
        self.assertEqual(dialog.color_preview.font().hintingPreference(), QFont.PreferNoHinting)
        saved = json.loads(self.settings_path.read_text(encoding='utf-8'))
        self.assertEqual(saved['accent_text_color'], '#fff1d6')
        self.assertEqual(saved['font_family'], family)
        self.assertEqual(saved['font_size'], 18)
        self.assertEqual(self.window.settings_button.font().pixelSize(), 18)
        self.assertEqual(saved['store_proxy'], 'system')
        self.assertEqual(theme_manager().tokens['on_accent'], '#fff1d6')
        self.window._restore_settings()
        self.window.open_settings()
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.text_color_combo.currentData(), '#fff1d6')
        self.assertEqual(dialog.font_combo.currentText(), family)
        self.assertEqual(dialog.font_size_spin.value(), 18)
        dialog.text_color_combo.setCurrentIndex(dialog.text_color_combo.findData('auto'))
        dialog.reset_font_button.click()
        dialog.reset_size_button.click()
        self.assertEqual(get_preferences().accent_text_color, 'auto')
        self.assertEqual(get_preferences().font_family, DEFAULT_FONT_FAMILY)
        self.assertEqual(self.window.settings_button.font().family(), effective_font_family(DEFAULT_FONT_FAMILY))
        self.assertEqual(get_preferences().font_size, 12)

    def test_rejected_text_picker_keeps_color_and_live_changes_persist_on_close(self):
        from PySide6.QtGui import QColor
        from lcsc3d.ui.app_theme import theme_manager
        self.window.open_settings()
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.text_color_button.text(), '选择颜色…')
        self.assertLessEqual(dialog.font_combo.width(), 176)
        self.assertLessEqual(dialog.log_level_combo.width(), 140)
        self.assertLess(dialog.log_level_combo.width(), 140)
        dialog.text_color_button.click()
        self.assertFalse(dialog.color_page.isWindow())
        self.assertIs(dialog.color_page.parentWidget(), dialog)
        self.assertIs(dialog.color_page.window(), dialog)
        dialog.color_page.setCurrentColor(QColor('#123456'))
        dialog.color_page.reject()
        self.assertEqual(dialog.text_color_combo.currentData(), 'auto')
        self.assertEqual(get_preferences(), Preferences())
        self.assertFalse(self.settings_path.exists())
        dialog.text_color_combo.setCurrentIndex(dialog.text_color_combo.findData('#ffffff'))
        dialog.font_combo.setCurrentText('Segoe UI')
        dialog.font_size_spin.setValue(24)
        self.assertEqual(get_preferences().accent_text_color, '#ffffff')
        self.assertEqual(get_preferences().font_family, 'Segoe UI')
        self.assertEqual(get_preferences().font_size, 24)
        self.assertEqual(theme_manager().tokens['on_accent'], '#ffffff')
        dialog.close()
        self.app.processEvents()
        self.assertEqual(get_preferences().font_size, 24)
        self.assertTrue(self.settings_path.exists())

    def test_font_popup_is_compact_scrollable_and_escape_preserves_selection(self):
        from PySide6.QtTest import QTest
        self.addCleanup(self.app.setStyle, self.app.style().objectName())
        self.app.setStyle('Fusion')
        self.window.open_settings()
        dialog = self.window.settings_dialog
        combo = dialog.font_combo
        self.app.processEvents()
        combo.showPopup()
        self.app.processEvents()
        view = combo.view()
        popup = combo.popup_frame
        self.assertTrue(popup.isVisible())
        self.assertIs(popup.window(), dialog)
        self.assertLessEqual(popup.width(), combo.width() + 2)
        self.assertLessEqual(popup.height(), 250)
        self.assertTrue(view.verticalScrollBar().isVisible())
        self.assertGreater(view.verticalScrollBar().maximum(), 0)
        QTest.keyClick(view, Qt.Key_End)
        QTest.keyClick(view, Qt.Key_Return)
        family = combo.itemText(combo.count() - 1)
        self.assertEqual(combo.currentText(), family)
        self.assertEqual(dialog.color_preview.font().family(), family)
        self.assertFalse(popup.isVisible())
        combo.showPopup()
        self.assertTrue(popup.isVisible())
        QTest.keyClick(view, Qt.Key_Home)
        QTest.keyClick(view, Qt.Key_Escape)
        self.assertFalse(popup.isVisible())
        self.assertTrue(dialog.isVisible())
        self.assertEqual(combo.currentText(), family)
        self.assertEqual(get_preferences().font_family, family)

    def test_larger_font_reflows_existing_lists_and_preserves_checks(self):
        from dataclasses import replace
        self.window.input.setPlainText('C2040\nC20197')
        self.window.load_queue()
        self.window.table.item(1, main.DOWNLOAD_COLUMN).setCheckState(Qt.Unchecked)
        store = self.window.ensure_store()
        store.append_row(store.favorite_table, {'part': 'C2040', 'title': 'RP2040'})
        store.favorite_table.item(0, 0).setCheckState(Qt.Checked)
        for size in (24, 10, 13):
            self.window.apply_preferences(replace(self.window.preferences, font_size=size))
            self.app.processEvents()
            for table in (self.window.table, store.favorite_table, store.search_table):
                self.assertEqual(table.font().pixelSize(), size)
                self.assertGreaterEqual(table.verticalHeader().defaultSectionSize(), table.fontMetrics().height() + 10)
            self.assertEqual(self.window.ids, ['C2040', 'C20197'])
            self.assertEqual(self.window.table.item(1, main.DOWNLOAD_COLUMN).checkState(), Qt.Unchecked)
            self.assertEqual(store.favorite_checked, {'C2040'})

    def test_language_roundtrip_keeps_queue_checks_and_does_not_read_mainland_session_in_english(self):
        from dataclasses import replace
        from lcsc3d.core.i18n import set_language
        self.addCleanup(set_language, 'zh_CN')
        self.window.input.setPlainText('C2040\nC20197')
        self.window.load_queue()
        self.window.table.item(1, main.DOWNLOAD_COLUMN).setCheckState(Qt.Unchecked)
        self.window.apply_preferences(replace(self.window.preferences, language='en_US', theme_mode='dark'))
        self.assertEqual(self.window.settings_button.accessibleName(), 'Settings')
        with patch('lcsc3d.ui.favorites.SessionVault', side_effect=AssertionError('Mainland session must not be opened')):
            store = self.window.ensure_store()
            self.assertTrue(store.international)
        self.assertEqual(self.window.ids, ['C2040', 'C20197'])
        self.assertEqual(self.window.table.item(1, main.DOWNLOAD_COLUMN).checkState(), Qt.Unchecked)
        self.window.apply_preferences(Preferences())
        self.assertEqual(self.window.settings_button.accessibleName(), '设置')
        self.assertEqual(self.window.ids, ['C2040', 'C20197'])
        self.assertEqual(self.window.table.item(1, main.DOWNLOAD_COLUMN).checkState(), Qt.Unchecked)

    def test_english_import_notices_use_operation_result_including_duplicate_and_invalid_input(self):
        from lcsc3d.core.i18n import set_language
        self.addCleanup(set_language, 'zh_CN')
        self.window.apply_preferences(replace(self.window.preferences, language='en_US'))
        dialog = self.window.ensure_store()
        self.window.import_store_selection([{'part': 'C2040', 'title': 'RP2040'}])
        self.assertEqual(dialog.import_notice.icon(), QMessageBox.Information)
        self.assertEqual(dialog.import_notice.windowTitle(), 'Added to download list')
        self.window.import_store_selection([{'part': 'C2040', 'title': 'RP2040'}])
        self.assertEqual(dialog.import_notice.icon(), QMessageBox.Information)
        self.assertIn('skipped 1', dialog.import_notice.text())
        self.window.input.setPlainText('invalid-input')
        self.window.import_store_selection([{'part': 'C20197'}])
        self.assertEqual(dialog.import_notice.icon(), QMessageBox.Warning)
        self.assertEqual(self.window.ids, ['C2040'])

    def test_open_log_button_opens_the_log_directory(self):
        self.window.settings_button.click()
        with patch('lcsc3d.ui.settings_ui.QDesktopServices.openUrl', return_value=True) as opened:
            self.window.settings_dialog.open_log_button.click()
        self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), self.log_dir)
        self.assertTrue(self.log_dir.is_dir())

    def test_package_button_creates_zip_and_opens_its_directory(self):
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        with patch('lcsc3d.ui.settings_ui.QDesktopServices.openUrl', return_value=True) as opened:
            dialog.package_log_button.click()
            self.assertFalse(dialog.clear_log_button.isEnabled())
            wait_until(lambda: dialog.worker is None,
                       message=lambda: f'log worker={dialog.worker!r}, status={dialog.status.text()!r}')
        self.assertIsNone(dialog.worker)
        bundles = list((data_directory() / 'diagnostics').glob('*.zip'))
        self.assertEqual(len(bundles), 1)
        self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), bundles[0].parent)
        self.assertIn('日志已打包', dialog.status.text())
        self.assertTrue(dialog.clear_log_button.isEnabled())

    def test_clear_requires_confirmation_and_logging_continues(self):
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        app_logging.log_event('ERROR', 'test.before_clear')
        dialog.clear_log_button.click()
        dialog.confirmation_notice.action_buttons[0].click()
        self.assertIn('test.before_clear', [row['event'] for row in self.log_entries()])
        dialog.clear_log_button.click()
        dialog.confirmation_notice.action_buttons[1].click()
        self.assertNotIn('test.before_clear', [row['event'] for row in self.log_entries()])
        self.assertTrue(app_logging.log_event('ERROR', 'test.after_clear'))
        self.assertIn('日志已清除', dialog.status.text())

    def test_packaging_failure_restores_controls_and_allows_retry(self):
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        with patch('lcsc3d.ui.settings_ui.package_logs', side_effect=PermissionError()):
            dialog.package_log_button.click()
            wait_until(lambda: dialog.worker is None,
                       message=lambda: f'log worker={dialog.worker!r}, status={dialog.status.text()!r}')
        self.assertIsNone(dialog.worker)
        self.assertIn('打包失败', dialog.status.text())
        self.assertTrue(dialog.package_log_button.isEnabled())
        self.assertTrue(dialog.store_proxy_combo.isEnabled())

    def test_closing_during_packaging_waits_for_the_worker(self):
        self.window.settings_button.click()
        dialog = self.window.settings_dialog
        release = threading.Event()
        from lcsc3d.ui import settings_ui
        original = settings_ui.package_logs
        def delayed():
            release.wait(timeout=3)
            return original()
        with patch('lcsc3d.ui.settings_ui.package_logs', side_effect=delayed), \
                patch('lcsc3d.ui.settings_ui.QDesktopServices.openUrl', return_value=True):
            dialog.package_log_button.click()
            dialog.reject()
            self.assertTrue(dialog.isVisible())
            self.window.close()
            self.assertTrue(self.window.isVisible())
            release.set()
            wait_until(lambda: not self.window.isVisible(),
                       message=lambda: f'window visible={self.window.isVisible()}, log worker={dialog.worker!r}')
        self.assertIsNone(dialog.worker)
        self.assertFalse(self.window.isVisible())

    def test_frozen_default_download_directory_sits_beside_the_executable(self):
        exe_directory = self.folder / '便携目录'
        exe_directory.mkdir()
        exe = exe_directory / 'LC-Lib.Conversion.Tools.exe'
        exe.write_bytes(b'synthetic executable')
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', str(exe)):
            self.assertEqual(default_download_directory(), exe_directory / 'LC-Lib CT Downloads')
            self.assertEqual(list(exe_directory.iterdir()), [exe])
            settings = data_directory() / 'LCSC3D-settings.json'
            with patch.object(main, 'SETTINGS_PATH', settings):
                write_settings(settings, {'destination': str(data_directory() / 'downloads')})
                self.window._restore_settings()
                self.assertEqual(self.window.path_input.text(), str(exe_directory / 'LC-Lib CT Downloads'))
                write_settings(settings, {'destination': str(data_directory() / 'LC-Lib CT Downloads')})
                self.window._restore_settings()
                self.assertEqual(self.window.path_input.text(), str(exe_directory / 'LC-Lib CT Downloads'))
                write_settings(settings, {'destination': str(exe_directory / 'LCSC3D' / 'downloads')})
                self.window._restore_settings()
                self.assertEqual(self.window.path_input.text(), str(exe_directory / 'LC-Lib CT Downloads'))
                write_settings(settings, {'destination': str(exe_directory / 'outputs' / 'LCSC3D' / 'downloads')})
                self.window._restore_settings()
                self.assertEqual(self.window.path_input.text(), str(exe_directory / 'LC-Lib CT Downloads'))
                write_settings(settings, {'destination': str(self.folder / '自定义目录')})
                self.window._restore_settings()
                self.assertEqual(self.window.path_input.text(), str(self.folder / '自定义目录'))
                custom_named = self.folder / 'custom' / 'LCSC3D' / 'downloads'
                write_settings(settings, {'destination': str(custom_named), 'destination_custom': True})
                self.window._restore_settings()
                self.assertEqual(self.window.path_input.text(), str(custom_named))
                write_settings(settings, {'destination': str(custom_named), 'destination_custom': False})
                self.window._restore_settings()
                self.assertEqual(self.window.path_input.text(), str(exe_directory / 'LC-Lib CT Downloads'))

    def test_normal_close_writes_only_to_app_data_and_keeps_exe_directory_clean(self):
        exe_directory = self.folder / '软件目录'
        exe_directory.mkdir()
        exe = exe_directory / 'LC-Lib.Conversion.Tools.exe'
        exe.write_bytes(b'synthetic executable')
        settings = data_directory() / 'LCSC3D-settings.json'
        with patch.object(main, 'SETTINGS_PATH', settings), \
                patch.object(main, 'LEGACY_SETTINGS_PATH', exe_directory / 'LCSC3D-settings.json'):
            self.window._restore_settings()
            self.assertEqual(self.window.path_input.text(), str(data_directory() / 'LC-Lib CT Downloads'))
            self.window.close()
        self.assertTrue(settings.is_file())
        self.assertEqual(list(exe_directory.iterdir()), [exe])


if __name__ == '__main__':
    unittest.main()

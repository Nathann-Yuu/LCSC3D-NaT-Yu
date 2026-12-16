"""Window controls and actual Win32 client geometry for the integrated title bar."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from lcsc3d.core.app_logging import close_logging
from lcsc3d.core.app_settings import Preferences
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.ui.shell_ui import notify
from lcsc3d.ui import main


class WindowChromeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, LOCALAPPDATA=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(close_logging)
        for target in ('lcsc3d.ui.main.MainWindow._setup_preview', 'lcsc3d.ui.main.MainWindow.request_component_info'):
            stub = patch(target)
            stub.start()
            self.addCleanup(stub.stop)
        self.window = main.MainWindow(settings_enabled=False)
        # Restore only to a size supported by this monitor, including the
        # 1024x720 work area on hosted Windows runners and high-DPI desktops.
        available = self.window.screen().availableGeometry()
        self.window.resize(min(1060, available.width()), min(740, available.height()))
        self.window.show()
        self.settle()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window.close()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def settle(self):
        for _ in range(5):
            self.app.processEvents()

    def test_controls_maximize_restore_and_minimize_without_recreating_window(self):
        w, bar = self.window, self.window.title_bar
        hwnd, geometry = int(w.winId()), w.geometry()
        QTest.mouseClick(bar.maximize_button, Qt.LeftButton)
        self.settle()
        self.assertTrue(w.isMaximized())
        self.assertEqual(bar.maximize_button.accessibleName(), '还原')
        QTest.mouseClick(bar.maximize_button, Qt.LeftButton)
        self.settle()
        self.assertFalse(w.isMaximized())
        self.assertEqual(w.geometry(), geometry)
        self.assertEqual(bar.maximize_button.accessibleName(), '最大化')
        QTest.mouseClick(bar.minimize_button, Qt.LeftButton)
        self.settle()
        self.assertTrue(w.isMinimized())
        w.showNormal()
        self.settle()
        self.assertEqual(int(w.winId()), hwnd)
        self.assertEqual(w.geometry(), geometry)

    def test_close_button_confirms_state_and_respects_close_event(self):
        w = self.window
        QTest.mouseClick(w.title_bar.close_button, Qt.LeftButton)
        self.settle()
        overlay = w.close_overlay
        self.assertIsNotNone(overlay)
        self.assertTrue(overlay.isVisible())
        self.assertTrue(overlay.isWindow())
        self.assertTrue(overlay.windowFlags() & Qt.WindowStaysOnTopHint)
        self.assertTrue(w.isVisible())
        self.assertIsNone(overlay.state_box)
        self.assertIsNone(overlay.state_title)
        self.assertEqual(overlay.detail_labels, [])
        self.assertEqual(overlay.cancel_button.objectName(), 'closeCancelButton')
        self.assertEqual(overlay.confirm_button.objectName(), 'closeConfirmButton')
        self.assertEqual(overlay.confirm_button.text(), '退出程序')
        self.assertIsNotNone(overlay.remember_box)
        self.assertEqual(overlay.remember_box.text(), '记住我的选择，下次不再询问')
        self.assertFalse(overlay.remember_box.isChecked())
        QTest.mouseClick(overlay, Qt.LeftButton, pos=QPoint(4, 4))
        self.settle()
        self.assertIs(w.close_overlay, overlay)
        self.assertTrue(overlay.isVisible())
        overlay.cancel_button.click()
        self.settle()
        self.assertIsNone(w.close_overlay)
        self.assertTrue(w.isVisible())
        w.batch_running, w.ids = True, ['C2040']
        QTest.mouseClick(w.title_bar.close_button, Qt.LeftButton)
        self.settle()
        overlay = w.close_overlay
        self.assertIsNotNone(overlay.state_box)
        self.assertEqual(overlay.state_title.text(), '有任务正在进行')
        self.assertEqual(overlay.confirm_button.text(), '停止任务并退出')
        self.assertTrue(overlay.detail_labels)
        QTest.keyClick(overlay, Qt.Key_Escape)
        self.settle()
        self.assertIsNone(w.close_overlay)
        self.assertTrue(w.isVisible())
        w.batch_running, w.ids = False, []
        with patch.object(w, 'closeEvent', side_effect=lambda event: event.ignore()) as handler:
            QTest.mouseClick(w.title_bar.close_button, Qt.LeftButton)
            self.settle()
            w.close_overlay.confirm_button.click()
            self.settle()
            self.assertTrue(handler.called)
            self.assertTrue(w.isVisible())
        QTest.mouseClick(w.title_bar.close_button, Qt.LeftButton)
        self.settle()
        w.close_overlay.confirm_button.click()
        self.settle()
        self.assertFalse(w.isVisible())

    def test_close_dialog_remembers_tray_choice_and_reopens_settings_prompt(self):
        w = self.window
        with patch.object(main.QSystemTrayIcon, 'isSystemTrayAvailable', return_value=True):
            w.tray_icon = None
            w.request_close()
            self.settle()
            overlay = w.close_overlay
            overlay.remember_box.setChecked(True)
            overlay.tray_button.click()
            self.settle()
            self.assertEqual(w.preferences.close_action, 'tray')
            self.assertIsNone(w.close_overlay)
            self.assertFalse(w.isVisible())
            w.show_from_tray()
            self.settle()
            w.request_close()
            self.settle()
            self.assertIsNone(w.close_overlay)
            self.assertFalse(w.isVisible())
            w.show_from_tray()
            self.settle()
            w.request_close(from_tray=True)
            self.settle()
            self.assertIsNotNone(w.close_overlay)
            self.assertIsNotNone(w.close_overlay.remember_box)
            self.assertFalse(w.close_overlay.remember_box.isChecked())
            w.close_overlay.cancel_button.click()
            self.settle()
            self.assertEqual(w.preferences.close_action, 'tray')
        if w.tray_icon is not None:
            w.tray_icon.hide()

    def test_close_dialog_remembers_exit_but_keeps_warning_for_active_tasks(self):
        w = self.window
        w.request_close()
        self.settle()
        overlay = w.close_overlay
        overlay.remember_box.setChecked(True)
        with patch.object(w, 'close') as closed:
            overlay.confirm_button.click()
            self.settle()
            self.assertTrue(closed.called)
            self.assertEqual(w.preferences.close_action, 'exit')
            self.assertIsNone(w.close_overlay)
        with patch.object(w, 'close') as closed:
            w.request_close()
            self.settle()
            self.assertTrue(closed.called)
            self.assertIsNone(w.close_overlay)
        w.batch_running, w.ids = True, ['C2040']
        try:
            w.request_close()
            self.settle()
            self.assertIsNotNone(w.close_overlay)
            self.assertEqual(w.close_overlay.state_title.text(), '有任务正在进行')
            w.close_overlay.cancel_button.click()
            self.settle()
            self.assertEqual(w.preferences.close_action, 'exit')
        finally:
            w.batch_running, w.ids = False, []

    def test_close_dialog_cancel_never_remembers_choice(self):
        w = self.window
        self.assertEqual(w.preferences.close_action, 'ask')
        w.request_close()
        self.settle()
        overlay = w.close_overlay
        overlay.remember_box.setChecked(True)
        overlay.cancel_button.click()
        self.settle()
        self.assertEqual(w.preferences.close_action, 'ask')
        self.assertIsNone(w.close_overlay)

    def test_close_dialog_tray_option_hides_window_and_restores_it(self):
        w = self.window
        with patch.object(main.QSystemTrayIcon, 'isSystemTrayAvailable', return_value=True):
            w.tray_icon = None
            w.request_close()
            self.settle()
            overlay = w.close_overlay
            self.assertIsNotNone(overlay.tray_button)
            self.assertEqual(overlay.tray_button.objectName(), 'closeTrayButton')
            self.assertEqual(overlay.tray_button.text(), '最小化到托盘')
            overlay.tray_button.click()
            self.settle()
        self.assertIsNone(w.close_overlay)
        self.assertFalse(w.isVisible())
        self.assertIsNotNone(w.tray_icon)
        w._tray_activated(main.QSystemTrayIcon.Trigger)
        self.settle()
        self.assertFalse(w.isVisible())
        w._tray_activated(main.QSystemTrayIcon.DoubleClick)
        self.settle()
        self.assertTrue(w.isVisible())
        if w.tray_icon is not None:
            w.tray_icon.hide()

    def test_tray_context_menu_supports_show_settings_and_quit(self):
        w = self.window
        with patch.object(main.QSystemTrayIcon, 'isSystemTrayAvailable', return_value=True), \
                patch.object(main.QSystemTrayIcon, 'supportsMessages', return_value=False):
            w.tray_icon = None
            w.minimize_to_tray()
            self.settle()
            self.assertFalse(w.isVisible())
            menu = w.tray_menu
            self.assertIsNotNone(menu)
            self.assertEqual(menu.objectName(), 'trayMenu')
            labels = [action.text() for action in menu.actions() if not action.isSeparator()]
            self.assertEqual(labels, ['显示主窗口', '打开设置', '退出程序'])
            self.assertTrue(all(not action.icon().isNull() for action in menu.actions() if not action.isSeparator()))
            w._tray_activated(main.QSystemTrayIcon.Trigger)
            self.settle()
            self.assertFalse(w.isVisible())
            w._tray_activated(main.QSystemTrayIcon.Context)
            QTest.qWait(20)
            self.settle()
            self.assertTrue(menu.isVisible())
            w.tray_settings_action.trigger()
            self.settle()
            self.assertFalse(menu.isVisible())
            self.assertTrue(w.isVisible())
            self.assertIsNotNone(w.settings_dialog)
            self.assertTrue(w.settings_dialog.isVisible())
            w.settings_dialog.reject()
            self.settle()
            w.minimize_to_tray()
            self.settle()
            self.assertFalse(w.isVisible())
            w.tray_show_action.trigger()
            self.settle()
            self.assertTrue(w.isVisible())
            w.minimize_to_tray()
            self.settle()
            with patch.object(w, 'request_close') as request:
                w.tray_quit_action.trigger()
                self.settle()
                request.assert_called_once_with(from_tray=True)
                self.assertTrue(w.isVisible())
        if w.tray_icon is not None:
            w.tray_icon.hide()

    def test_controls_remain_visible_on_pages_large_fonts_and_both_themes(self):
        w = self.window
        for mode, language, size in (('light', 'zh_CN', 13), ('dark', 'en_US', 24)):
            w.apply_preferences(Preferences(theme_mode=mode, language=language, font_size=size))
            w.resize(1060, 740)
            w.open_settings()
            self.settle()
            bar = w.title_bar
            for button in (bar.minimize_button, bar.maximize_button, bar.close_button):
                self.assertTrue(button.isVisible())
                self.assertTrue(w.rect().contains(button.mapTo(w, button.rect().center())))
            self.assertLessEqual(w.account_button.mapTo(w, w.account_button.rect().topRight()).x(),
                                 bar.minimize_button.mapTo(w, QPoint()).x())
            self.assertLessEqual(w.width(), 1060)
            self.assertEqual(bar.maximize_button.toolTip(), 'Maximize' if language == 'en_US' else '最大化')
            w.settings_dialog.reject()

    def test_compact_title_bar_and_navigation_keep_labels_unclipped(self):
        w = self.window
        w.apply_preferences(Preferences(language='zh_CN', theme_mode='light', font_size=13))
        w.resize(1380, 880)
        self.settle()
        self.assertLessEqual(w.title_bar.height(), 36)
        self.assertEqual(w.brand_tagline.text(), 'Design By Insight, Not Hindsight')
        self.assertTrue(w.brand_tagline.isVisible())
        self.assertGreaterEqual(w.brand_tagline.width(), w.brand_tagline.sizeHint().width())
        self.assertLessEqual(w.navigation.width(), 96)
        for button in (w.workspace_button, w.market_button, w.messages_button, w.settings_button):
            self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())

    def test_navigation_collapses_to_icon_rail_and_restores_with_shortcut(self):
        w = self.window
        w.apply_preferences(Preferences(language='zh_CN', theme_mode='light', font_size=13))
        w.resize(1380, 880)
        self.settle()
        expanded = w.navigation.width()
        w.navigation_toggle.click()
        self.settle()
        self.assertTrue(w.navigation_collapsed)
        self.assertEqual(w.navigation.width(), 44)
        self.assertEqual(w.workspace_button.text(), '')
        self.assertEqual(w.workspace_button.toolTip(), '工作台')
        self.assertEqual(w.workspace_button.accessibleName(), '工作台')
        self.assertFalse(w.version_label.isVisible())
        self.assertIn('展开导航', w.navigation_toggle.toolTip())
        QTest.keyClick(w, Qt.Key_B, Qt.ControlModifier)
        self.settle()
        self.assertFalse(w.navigation_collapsed)
        self.assertEqual(w.navigation.width(), expanded)
        self.assertEqual(w.workspace_button.text(), '工作台')
        self.assertTrue(w.version_label.isVisible())

    def test_navigation_collapsed_state_is_saved_and_restored(self):
        w = self.window
        w.settings_enabled = True
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings.json'
            try:
                with patch.object(main, 'SETTINGS_PATH', path):
                    w.navigation_toggle.click()
                    self.settle()
                    self.assertTrue(json.loads(path.read_text(encoding='utf-8'))['navigation_collapsed'])
                    w.set_navigation_collapsed(False)
                    w._restore_settings()
                    self.settle()
                    self.assertTrue(w.navigation_collapsed)
                    self.assertEqual(w.navigation.width(), 44)
            finally:
                w.settings_enabled = False
                w.set_navigation_collapsed(False)

    def test_title_bar_theme_toggle_updates_icon_and_saves_preference(self):
        w = self.window
        w.settings_enabled = True
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings.json'
            try:
                with patch.object(main, 'SETTINGS_PATH', path):
                    w.apply_preferences(Preferences(theme_mode='light'))
                    self.assertFalse(theme_manager().dark)
                    self.assertEqual(w.theme_button.symbol, 'moon')
                    self.assertEqual(w.theme_button.toolTip(), '切换到深色模式')
                    w.theme_button.click()
                    self.settle()
                    self.assertTrue(theme_manager().dark)
                    self.assertEqual(w.theme_button.symbol, 'sun')
                    self.assertEqual(w.theme_button.toolTip(), '切换到浅色模式')
                    self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['theme_mode'], 'dark')
                    w.theme_button.click()
                    self.settle()
                    self.assertFalse(theme_manager().dark)
                    self.assertEqual(w.theme_button.symbol, 'moon')
                    self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['theme_mode'], 'light')
            finally:
                w.settings_enabled = False
                w.apply_preferences(Preferences(theme_mode='light'))

    def test_notifications_leave_window_controls_accessible(self):
        w = self.window
        toast = notify(w, 'Title', 'Message', persistent=True)
        toast.animation.setCurrentTime(toast.animation.duration())
        self.settle()
        bar_bottom = w.title_bar.mapTo(toast.parentWidget(), QPoint(0, w.title_bar.height())).y()
        self.assertGreater(toast.y(), bar_bottom)
        for button in (w.title_bar.maximize_button, w.title_bar.close_button):
            self.assertIs(w.childAt(button.mapTo(w, button.rect().center())), button)
        # Leave it open: destroying the window must also close the notification
        # even if Qt has already destroyed the title bar used for its inset.

    @unittest.skipUnless(sys.platform == 'win32', 'Native Windows frame')
    def test_native_client_has_no_titlebar_and_maximizes_inside_work_area(self):
        w = self.window
        # Reproduce the small-screen reflow even on a large developer display.
        with patch.object(w, 'screen') as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 1024, 720)
            w.adjust_export_layout()
            self.assertLessEqual(w.minimumWidth(), 1024)
            self.assertLessEqual(w.minimumHeight(), 720)
        w.adjust_export_layout()
        user = w._native_frame.user
        user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]

        def client_rect():
            rect, point = wintypes.RECT(), wintypes.POINT()
            self.assertTrue(user.GetClientRect(int(w.winId()), ctypes.byref(rect)))
            self.assertTrue(user.ClientToScreen(int(w.winId()), ctypes.byref(point)))
            return point.x, point.y, point.x + rect.right, point.y + rect.bottom

        outer = wintypes.RECT()
        available = w.screen().availableGeometry()
        self.assertLessEqual(w.minimumWidth(), available.width())
        self.assertLessEqual(w.minimumHeight(), available.height())
        self.assertTrue(user.GetWindowRect(int(w.winId()), ctypes.byref(outer)))
        self.assertEqual(client_rect(), (outer.left, outer.top, outer.right, outer.bottom))
        w.showMaximized()
        self.settle()
        frame = w._native_frame
        info = frame.MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        self.assertTrue(user.GetMonitorInfoW(user.MonitorFromWindow(int(w.winId()), 2), ctypes.byref(info)))
        self.assertEqual(client_rect(), (info.rcWork.left, info.rcWork.top, info.rcWork.right, info.rcWork.bottom))
        w.showNormal()
        self.settle()

    @unittest.skipUnless(sys.platform == 'win32', 'Native Windows frame')
    def test_native_hit_testing_all_edges_caption_and_interactive_controls(self):
        w = self.window
        user = w._native_frame.user
        user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user.SendMessageW.restype = ctypes.c_ssize_t
        rect = wintypes.RECT()
        self.assertTrue(user.GetWindowRect(int(w.winId()), ctypes.byref(rect)))

        def hit(x, y):
            return user.SendMessageW(int(w.winId()), 0x84, 0, (x & 0xffff) | ((y & 0xffff) << 16))

        x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
        for point, expected in (((rect.left + 1, y), 10), ((rect.right - 2, y), 11),
                                ((x, rect.top + 1), 12), ((x, rect.bottom - 2), 15),
                                ((rect.left + 1, rect.top + 1), 13), ((rect.right - 2, rect.top + 1), 14),
                                ((rect.left + 1, rect.bottom - 2), 16), ((rect.right - 2, rect.bottom - 2), 17)):
            self.assertEqual(hit(*point), expected)
        ratio = w.devicePixelRatioF()

        def widget_hit(widget):
            point = widget.mapTo(w, widget.rect().center())
            return hit(rect.left + round(point.x() * ratio), rect.top + round(point.y() * ratio))

        title_point = w.title_bar.mapTo(w, w.title_bar.rect().center())
        self.assertEqual(hit(rect.left + round(title_point.x() * ratio),
                             rect.top + round(title_point.y() * ratio)), 2)
        for widget in (w.account_button, w.theme_button, w.title_bar.maximize_button, w.title_bar.close_button, w.input):
            self.assertEqual(widget_hit(widget), 1)
        # A live theme change must not turn title-bar buttons into a drag region.
        w.open_settings()
        self.settle()
        self.assertEqual(hit(rect.left + round(title_point.x() * ratio),
                             rect.top + round(title_point.y() * ratio)), 2)
        self.assertEqual(widget_hit(w.theme_button), 1)


if __name__ == '__main__':
    unittest.main()

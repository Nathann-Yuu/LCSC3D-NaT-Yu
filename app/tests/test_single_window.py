"""In-app navigation, notifications and visual regressions from user screenshots."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QGroupBox, QLabel
from lcsc3d.core.app_logging import close_logging
from lcsc3d.core.app_settings import Preferences
from lcsc3d.ui.shell_ui import notify
from lcsc3d.ui.ui_components import ColumnSplitter
from lcsc3d.ui import main


class SingleWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        env = patch.dict(os.environ, LOCALAPPDATA=self.folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(close_logging)
        for target in ('lcsc3d.ui.main.MainWindow._setup_preview', 'lcsc3d.ui.main.MainWindow.request_component_info',
                       'lcsc3d.ui.main.MainWindow.show_preview', 'lcsc3d.ui.favorites.LoginDialog.begin'):
            stub = patch(target)
            stub.start()
            self.addCleanup(stub.stop)
        self.window = main.MainWindow(settings_enabled=False)
        self.window.show()
        self.settle()
        self.addCleanup(self.close)

    def close(self):
        self.window.close()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def settle(self):
        for _ in range(5):
            self.app.processEvents()

    def visible_windows(self):
        return [widget for widget in self.app.topLevelWidgets() if widget.isVisible()
                and widget.windowType() != Qt.ToolTip]

    def assert_one_window(self):
        self.settle()
        self.assertIsNone(self.app.activeModalWidget())
        self.assertEqual(self.visible_windows(), [self.window])

    def assert_settings_window(self, dialog):
        self.settle()
        self.assertTrue(dialog.isVisible() and dialog.isWindow())
        self.assertIs(dialog.parentWidget(), self.window)
        self.assertIn(dialog, self.visible_windows())
        self.assertEqual(set(self.visible_windows()), {self.window, dialog})

    def test_navigation_keeps_queue_and_unsaved_settings_in_one_native_window(self):
        w = self.window
        w.input.setPlainText('C2040\nC20197')
        w.load_queue()
        w.table.item(1, main.DOWNLOAD_COLUMN).setCheckState(Qt.Unchecked)
        w.open_favorites()
        store = w.favorites_dialog
        store.search_input.setText('RP2040')
        w.open_settings()
        settings = w.settings_dialog
        self.assert_settings_window(settings)
        settings.font_size_spin.setValue(18)
        w.open_favorites()
        self.assertEqual(store.search_input.text(), 'RP2040')
        w.open_settings()
        self.assertIs(w.settings_dialog, settings)
        self.assertEqual(settings.font_size_spin.value(), 18)
        self.assertEqual(w.preferences.font_size, 18)
        w.workspace_button.click()
        self.assertEqual(w.ids, ['C2040', 'C20197'])
        self.assertEqual(w.table.item(1, main.DOWNLOAD_COLUMN).checkState(), Qt.Unchecked)
        settings.reject()
        self.assert_one_window()

    def test_settings_icon_is_fourth_in_primary_navigation(self):
        w = self.window
        layout = w.navigation.layout()
        buttons = [w.workspace_button, w.market_button, w.messages_button, w.settings_button]
        self.assertEqual([layout.itemAt(index).widget() for index in range(4)], buttons)
        self.assertIsNotNone(layout.itemAt(4).spacerItem())
        positions = [button.y() for button in buttons]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(w.settings_button.y(), w.navigation.height() // 2)

    def test_color_file_login_sponsor_export_and_help_are_embedded_pages(self):
        w = self.window
        w.open_settings()
        settings = w.settings_dialog
        self.assert_settings_window(settings)
        settings.color_button.click()
        popup = settings.color_page
        self.assertIs(popup.parentWidget(), settings)
        self.assertFalse(popup.isWindow())
        self.assert_settings_window(settings)
        popup.setCurrentColor(QColor('#334455'))
        popup.accept()
        self.assertEqual(settings.accent_combo.currentData(), '#334455')
        self.assertTrue(settings.isWindow())
        self.assertFalse(hasattr(w, 'help_button'))
        self.assertTrue(hasattr(settings, 'sponsor_button'))
        self.assertFalse(hasattr(settings, 'sponsorship_dialog'))
        self.assertEqual(settings.sponsor_button.text(), '帮作者喂点Token~')
        settings.section_buttons[3].click()
        help_groups = [group.title() for group in settings.pages.widget(3).findChildren(QGroupBox)]
        self.assertIn('快速上手', help_groups)
        self.assertIn('来源与许可', help_groups)
        settings.section_buttons[4].click()
        self.assertTrue(settings.sponsor_button.isVisible())
        settings.sponsor_button.click()
        self.assertTrue(settings.sponsor_popup.isVisible())
        self.assertTrue(settings.sponsor_popup.pinned)
        self.assertIs(settings.sponsor_popup.parentWidget(), settings)
        self.assertTrue(settings.rect().contains(settings.sponsor_popup.geometry()))
        self.assertFalse(settings.sponsor_popup.image.pixmap().isNull())
        self.assertTrue(settings.sponsor_popup.hint.isHidden())
        settings.sponsor_button.click()
        self.assertFalse(settings.sponsor_popup.isVisible())
        qr_missing = Path(self.folder.name) / 'missing-sponsor-qr.png'
        with patch('lcsc3d.ui.settings_ui.SPONSOR_QR_PATH', qr_missing):
            settings.sponsor_button.click()
            self.assertTrue(settings.sponsor_popup.hint.isVisible())
            self.assertTrue(settings.sponsor_popup.image.pixmap().isNull())
            settings.sponsor_button.click()
        qr_file = Path(self.folder.name) / 'sponsor-qr.png'
        qr_pixmap = QPixmap(120, 64)
        qr_pixmap.fill(QColor('white'))
        self.assertTrue(qr_pixmap.save(str(qr_file)))
        with patch('lcsc3d.ui.settings_ui.SPONSOR_QR_PATH', qr_file):
            settings.sponsor_button.click()
            self.assertFalse(settings.sponsor_popup.image.pixmap().isNull())
            self.assertTrue(settings.sponsor_popup.hint.isHidden())
            settings.sponsor_button.click()
        QApplication.sendEvent(settings.sponsor_button, QEvent(QEvent.Enter))
        self.assertTrue(settings.sponsor_popup.isVisible())
        self.assertFalse(settings.sponsor_popup.pinned)
        QApplication.sendEvent(settings.sponsor_button, QEvent(QEvent.Leave))
        self.assertFalse(settings.sponsor_popup.isVisible())
        settings.reject()
        self.assert_one_window()
        w.open_account()
        self.assertIs(w._page_host.current_page(), w.favorites_dialog.login_dialog)
        self.assert_one_window()
        w._page_host.back()
        w.configure_export_targets()
        dialog = w.export_dialog
        self.settle()
        self.assertTrue(dialog.isVisible() and dialog.isWindow())
        self.assertIs(dialog.parentWidget(), w)
        self.assertEqual(set(self.visible_windows()), {w, dialog})
        self.assertIs(w._page_host.current_page(), w._page_host.workspace)
        dialog.reject()
        self.assert_one_window()
        w.choose_folder()
        self.assert_one_window()
        w.folder_page.selectFile(self.folder.name)
        w.folder_page.accept()
        self.assertEqual(Path(w.path_input.text()).resolve(), Path(self.folder.name).resolve())

    def test_notification_slides_from_right_and_confirmation_requires_a_click(self):
        calls = []
        toast = notify(self.window, 'Title', 'Message', persistent=True,
                       actions=(('Cancel', None), ('Confirm', lambda: calls.append(True))))
        start = toast.x()
        QTest.qWait(300)
        self.assertLess(toast.x(), start)
        self.assertEqual(toast.geometry().right(), toast.parentWidget().width() - 17)
        self.assertFalse(calls)
        self.assert_one_window()
        toast.action_buttons[1].click()
        self.assertEqual(calls, [True])

    def test_every_combo_opens_below_its_field_with_same_width_and_escape_keeps_value(self):
        w = self.window
        for mode in ('light', 'dark'):
            w.apply_preferences(Preferences(theme_mode=mode, font_family='Cascadia Code', font_size=12))
            w.open_settings()
            settings = w.settings_dialog
            self.assert_settings_window(settings)
            for combo in (settings.language_combo, settings.text_color_combo, settings.font_combo):
                self.settle()
                original = combo.currentIndex()
                combo.showPopup()
                self.settle()
                popup = combo.popup_frame
                expected = combo.mapTo(popup.parentWidget(), QPoint(0, combo.height() + 4))
                self.assertEqual(popup.pos(), expected)
                self.assertEqual(popup.width(), combo.width())
                self.assertFalse(popup.isWindow())
                self.assert_settings_window(settings)
                QTest.keyClick(combo.view(), Qt.Key_End)
                QTest.keyClick(combo.view(), Qt.Key_Escape)
                self.assertEqual(combo.currentIndex(), original)
                self.assertFalse(popup.isVisible())
            settings.reject()
            self.assert_one_window()

    def test_account_popup_closes_on_outside_click_and_window_deactivation(self):
        w = self.window
        store = w.ensure_store()
        store.client.account = {'name': 'Account'}
        w.refresh_store_account()
        w.open_account()
        self.settle()
        self.assertTrue(w.account_menu.isVisible())
        QTest.mouseClick(w.content_scroll.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
        self.settle()
        self.assertFalse(w.account_menu.isVisible())
        w.open_account()
        self.settle()
        self.assertTrue(w.account_menu.isVisible())
        self.app.sendEvent(w, QEvent(QEvent.WindowDeactivate))
        self.settle()
        self.assertFalse(w.account_menu.isVisible())
        w.open_account()
        self.settle()
        self.assertTrue(w.account_menu.isVisible())
        self.app.sendEvent(self.app, QEvent(QEvent.ApplicationDeactivate))
        self.settle()
        self.assertFalse(w.account_menu.isVisible())

    def test_messages_and_store_headers_have_no_explanatory_subtitles(self):
        w = self.window
        w.open_messages()
        self.settle()
        self.assertFalse(any(label.objectName() == 'pageSubtitle'
                             for label in w.messages_page.findChildren(QLabel)))
        self.assertNotIn('软件弹出的通知会保存在这里，最新在前',
                         [label.text() for label in w.messages_page.findChildren(QLabel)])
        w.open_favorites('favorites')
        store = w.favorites_dialog
        self.settle()
        labels = store.findChildren(QLabel)
        self.assertFalse(any(label.objectName() == 'pageSubtitle' for label in labels))
        self.assertNotIn('选型 · 资料 · 采购', [label.text() for label in labels])

    def test_account_rows_follow_content_width_without_clipping_names(self):
        w = self.window
        store = w.ensure_store()
        for name in ('A', 'Account with a much longer name'):
            store.client.account = {'name': name}
            w.refresh_store_account()
            w.open_account()
            self.settle()
            panel = w.account_menu
            self.assertGreaterEqual(panel.width(), 260)
            self.assertLessEqual(panel.width(), 300)
            self.assertLessEqual(panel.width(), w.width() - 16)
            self.assertEqual(panel.name.text(), name)
            self.assertTrue(panel.name.wordWrap())
            self.assertEqual(panel.geometry().right() + 1,
                             w.account_button.mapTo(w, QPoint(w.account_button.width(), 0)).x())
            self.assertEqual(len({button.width() for button in panel.buttons}), 1)
            self.assertLess(panel.buttons[0].width(), panel.width() - 20)
            self.assertLess(panel.status.width(), panel.width() - 20)
            self.assert_one_window()
            panel.close()

    def test_file_chooser_dropdowns_stay_inside_the_same_window(self):
        self.window.choose_folder()
        page = self.window.folder_page
        self.settle()
        for dropdown in page.dropdowns:
            if not dropdown.combo.isVisible() or not dropdown.combo.count():
                continue
            QTest.mouseClick(dropdown.combo, Qt.LeftButton)
            self.settle()
            self.assertTrue(dropdown.frame.isVisible())
            self.assertEqual(dropdown.frame.width(), dropdown.combo.width())
            self.assert_one_window()
            QTest.keyClick(dropdown.view, Qt.Key_Escape)
            self.assertFalse(dropdown.frame.isVisible())
        page.reject()

    def test_store_uses_shared_splitter_has_no_native_tab_base_and_support_text_is_restored(self):
        w = self.window
        w.open_favorites()
        store = w.favorites_dialog
        self.assertIsInstance(store.product_splitter, ColumnSplitter)
        self.assertEqual(store.product_splitter.handleWidth(), w.workspace_splitter.handleWidth())
        self.assertFalse(store.tabs.tabBar().drawBase())
        w.open_settings()
        d = w.settings_dialog
        self.assert_settings_window(d)
        self.assertEqual(d.star_button.text(), '⭐点个Star⭐')
        self.assertEqual(d.feedback_button.text(), '问题反馈')
        self.assertTrue(hasattr(d, 'sponsor_popup'))
        self.assertEqual(d.sponsor_button.text(), '帮作者喂点Token~')
        d.reject()

    def test_workspace_splitter_double_click_restores_default_ratio(self):
        w = self.window
        w.resize(1380, 880)
        self.settle()
        QTest.qWait(40)
        self.settle()
        splitter = w.workspace_splitter
        ratio = splitter.default_ratio
        sizes = splitter.sizes()
        self.assertAlmostEqual(sizes[0] / sum(sizes), ratio, delta=0.03)
        splitter.setSizes([280, 900])
        self.settle()
        QTest.mouseDClick(splitter.handle(1), Qt.LeftButton)
        self.settle()
        sizes = splitter.sizes()
        self.assertAlmostEqual(sizes[0] / sum(sizes), ratio, delta=0.03)

    def test_purple_checkbox_has_no_black_outer_frame(self):
        self.window.apply_preferences(Preferences(theme_mode='light', accent_color='#7c3aed'))
        box = QCheckBox('', self.window)
        box.setChecked(True)
        box.resize(28, 28)
        image = box.grab().toImage()
        black = sum(image.pixelColor(x, y).alpha() > 0 and image.pixelColor(x, y).name() == '#000000'
                    for y in range(image.height()) for x in range(image.width()))
        self.assertEqual(black, 0)
        purple = sum(image.pixelColor(x, y).name() == '#7c3aed'
                     for y in range(image.height()) for x in range(image.width()))
        self.assertGreater(purple, 25)


if __name__ == '__main__':
    unittest.main()

"""Material integration boundaries and usable navigation at supported sizes."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt, QEvent, QPoint, QPointF, QObject
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest, QSignalSpy
from PySide6.QtWidgets import QApplication, QSizePolicy
from lcsc3d.core.app_settings import Preferences
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.core.app_paths import data_directory
from lcsc3d.core.app_logging import close_logging
from lcsc3d.ui import main


class MaterialUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='Material UI 中文 ')
        self.addCleanup(self.directory.cleanup)
        self.env = patch.dict(os.environ, LOCALAPPDATA=self.directory.name)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(close_logging)
        theme_manager().applied = False
        self.window = main.MainWindow(settings_enabled=False)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window.close()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def wait_until(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            QTest.qWait(20)
        self.app.processEvents()
        return bool(predicate())

    def test_upstream_theme_and_icons_are_cached_only_in_app_data_and_reused(self):
        manager = theme_manager()
        self.assertIn('Qt-Material', manager.stylesheet)
        self.assertNotIn('icon:/', manager.stylesheet)
        self.assertIn('Qt-Material', self.window.styleSheet())
        self.assertNotIn('icon:/', self.window.styleSheet())
        cache = data_directory() / 'cache' / 'qt-material-2.17'
        icons = list(cache.glob('*/icons/primary/downarrow.svg'))
        self.assertEqual(len(icons), 1)
        first = {path: path.stat().st_mtime_ns for path in cache.rglob('*') if path.is_file()}
        manager.apply(Preferences(theme_mode='dark'))
        manager.apply(Preferences(theme_mode='light'))
        for path, timestamp in first.items():
            self.assertEqual(path.stat().st_mtime_ns, timestamp)
        self.assertFalse(list(cache.glob('build-*')))
        self.assertEqual({p.name for p in Path(self.directory.name).iterdir()}, {'LCSC3D'})

    def test_export_action_remains_reachable_in_small_window_and_large_fonts(self):
        w = self.window
        for language, size in (('zh_CN', 13), ('en_US', 24)):
            w.apply_preferences(Preferences(language=language, font_size=size))
            w.resize(1060, 740)
            w.schlib_box.setChecked(True)
            w.lib_merge_box.setChecked(True)
            for _ in range(5):
                self.app.processEvents()
            w.content_scroll.ensureWidgetVisible(w.start_button)
            self.app.processEvents()
            viewport = w.content_scroll.viewport()
            point = w.start_button.mapTo(viewport, w.start_button.rect().center())
            self.assertTrue(viewport.rect().contains(point))
            self.assertGreater(w.table.height(), 80)
            self.assertTrue(w.export_card.isAncestorOf(w.progress_bar))
            self.assertTrue(w.export_card.isAncestorOf(w.run_status))
            self.assertLessEqual(w.width(), 1060)
            self.assertLessEqual(w.height(), 740)

    def test_download_queue_shows_five_rows_and_scrolls_without_moving_workspace(self):
        w = self.window
        with patch.object(w, 'request_component_info'), patch.object(w, 'show_preview'):
            w.input.setPlainText('\n'.join('C' + str(n) for n in range(1, 41)))
            w.load_queue()
        w.resize(1380, 880)
        QTest.qWait(100)
        self.assertGreaterEqual(w.table.viewport().height(), 5 * w.table.rowHeight(0))
        self.assertEqual(w.content_scroll.verticalScrollBar().maximum(), 0)
        bar = w.table.verticalScrollBar()
        self.assertGreaterEqual(bar.width(), 14)
        point = w.table.viewport().rect().center()
        wheel = QWheelEvent(QPointF(point), QPointF(w.table.viewport().mapToGlobal(point)), QPoint(), QPoint(0, -120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(w.table.viewport(), wheel)
        QTest.qWait(50)
        self.assertGreater(bar.value(), 0)
        self.assertEqual(w.content_scroll.verticalScrollBar().value(), 0)
        bar.setFocus()
        QTest.keyClick(bar, Qt.Key_End)
        self.assertEqual(bar.value(), bar.maximum())
        self.assertTrue(w.table.viewport().rect().intersects(w.table.visualItemRect(w.table.item(39, 1))))
        self.assertTrue(w.export_card.isAncestorOf(w.progress_bar))
        self.assertTrue(w.export_card.isAncestorOf(w.run_status))

    def test_inputs_dropdowns_and_toolbar_buttons_share_consistent_height(self):
        w = self.window
        w.resize(1060, 740)
        w.open_favorites()
        store = w.favorites_dialog
        self.app.processEvents()
        cart = store.cart_panel
        orders = store.orders_panel
        widgets = (store.search_input, store.filter_input, store.local_filters.combos['category'],
                   store.search_button, store.search_stop_button,
                   cart.cart_combo, cart.group_combo, cart.refresh,
                   orders.keyword, orders.filter, orders.refresh)
        heights = {widget.sizeHint().height() for widget in widgets}
        self.assertEqual(len(heights), 1, [(widget.objectName(), widget.sizeHint().height()) for widget in widgets])
        store.tabs.setCurrentIndex(2)
        self.app.processEvents()
        self.assertEqual(cart.cart_combo.width(), cart.group_combo.width())
        self.assertLessEqual(cart.cart_combo.width(), 200)
        self.assertLessEqual(abs(cart.cart_combo.geometry().center().y() - cart.group_combo.geometry().center().y()), 2)
        self.assertLessEqual(abs(cart.cart_combo.geometry().center().y() - cart.cart_label.geometry().center().y()), 2)
        self.assertGreater(cart.group_label.geometry().left(), cart.cart_combo.geometry().right())
        self.assertGreater(cart.refresh.geometry().left(), cart.group_combo.geometry().right())
        self.assertEqual(cart.cart_combo.height(), cart.group_combo.height())
        self.assertEqual(cart.cart_combo.height(), cart.refresh.height())
        self.assertFalse(hasattr(cart, 'hint'))
        for removed in ('new_cart_button', 'rename_cart_button', 'new_group_button',
                        'move_group_button', 'manage_group_button'):
            self.assertFalse(hasattr(cart, removed))
        store.tabs.setCurrentIndex(3)
        self.app.processEvents()
        self.assertEqual(orders.filter.objectName(), 'orderStatusFilter')
        self.assertEqual(orders.filter.sizePolicy().horizontalPolicy(), QSizePolicy.Fixed)
        self.assertLessEqual(orders.filter.width(), 150)
        self.assertLess(orders.filter.width(), orders.keyword.width())
        w.open_messages()
        self.app.processEvents()
        page = w.messages_page
        self.assertEqual(page.search.sizeHint().height(), heights.pop())
        self.assertEqual(page.level.sizeHint().height(), page.search.sizeHint().height())
        self.assertEqual(page.clear_button.sizeHint().height(), page.search.sizeHint().height())

    def test_settings_categories_merge_appearance_network_and_apply_live(self):
        w = self.window
        w.settings_button.click()
        d = w.settings_dialog
        self.assertEqual([button.text() for button in d.section_buttons],
                         ['外观与网络', 'AI 服务', '日志与诊断', '帮助', '关于与支持'])
        self.assertFalse(hasattr(d, 'backup_panel'))
        d.font_size_spin.setValue(18)
        d.theme_mode_combo.setCurrentIndex(d.theme_mode_combo.findData('dark'))
        self.assertEqual(w.preferences.font_size, 18)
        self.assertEqual(w.preferences.theme_mode, 'dark')
        d.section_buttons[0].click()
        self.assertTrue(d.font_combo.isVisible())
        self.assertTrue(d.store_proxy_combo.isVisible())
        self.assertTrue(d.update_proxy_combo.isVisible())
        d.section_buttons[1].click()
        self.assertTrue(d.ai_base_url_input.isVisible())
        self.assertTrue(d.ai_test_button.isVisible())
        d.section_buttons[2].click()
        self.assertTrue(d.package_log_button.isVisible())
        d.section_buttons[3].click()
        self.assertTrue(d.pages.widget(3).isVisible())
        d.section_buttons[4].click()
        self.assertTrue(d.update_button.isVisible())
        d.section_buttons[0].click()
        self.assertEqual(d.font_size_spin.value(), 18)
        d.close()
        self.assertEqual(w.preferences.font_size, 18)
        self.assertEqual(w.preferences.theme_mode, 'dark')

    def test_result_column_follows_the_table_right_edge_after_window_and_splitter_resize(self):
        w = self.window
        header = w.table.horizontalHeader()
        columns = [w.table.columnWidth(col) for col in range(main.RESULT_COLUMN)]
        # Stretching must preserve the requested result width when a small
        # screen/splitter leaves less room than the columns need in total.
        result_width = round(100 * w.preferences.font_size / 13)
        minimum_width = sum(columns) + result_width

        def assert_filled_or_scrollable():
            def settled():
                if [w.table.columnWidth(col) for col in range(main.RESULT_COLUMN)] != columns:
                    return False
                if header.length() < max(minimum_width, w.table.viewport().width()):
                    return False
                bar = w.table.horizontalScrollBar()
                bar.setValue(bar.maximum())
                try:
                    edge = header.sectionViewportPosition(main.RESULT_COLUMN) + header.sectionSize(main.RESULT_COLUMN)
                    return edge == w.table.viewport().width()
                finally:
                    bar.setValue(0)
            self.assertTrue(self.wait_until(settled), (
                [w.table.columnWidth(col) for col in range(main.RESULT_COLUMN)], columns, header.length(),
                minimum_width, w.table.viewport().width(), w.table.horizontalScrollBar().isVisible()))

        for width, sizes in ((1380, [620, 420]), (1600, [820, 420]), (1200, [580, 350])):
            w.resize(width, 900)
            w.workspace_splitter.setSizes(sizes)
            QTest.qWait(60)
            assert_filled_or_scrollable()
        # Exercise overflow even on a large local display, both without and
        # with the vertical scrollbar taking space from the viewport.
        w.table.setFixedWidth(minimum_width - 10)
        self.assertTrue(self.wait_until(lambda: w.table.horizontalScrollBar().isVisible()))
        assert_filled_or_scrollable()
        with patch.object(w, 'request_component_info'), patch.object(w, 'show_preview'):
            w.input.setPlainText('\n'.join('C' + str(n) for n in range(1, 41)))
            w.load_queue()
        self.assertTrue(self.wait_until(lambda: w.table.verticalScrollBar().isVisible()))
        assert_filled_or_scrollable()
        w.table.setColumnWidth(main.MODEL_COLUMN, 240)
        w.apply_preferences(Preferences(theme_mode='dark'))
        QTest.qWait(50)
        self.assertEqual(w.table.columnWidth(main.MODEL_COLUMN), 240)

    def test_add_parts_card_and_preview_header_keep_their_bottoms_aligned(self):
        w = self.window
        for language, size in (('zh_CN', 13), ('en_US', 24)):
            w.apply_preferences(Preferences(language=language, font_size=size))
            w.resize(1380, 880)
            QTest.qWait(120)
            def aligned():
                input_bottom = w.input_card.mapTo(w, QPoint(0, 0)).y() + w.input_card.height()
                header_bottom = w.preview_header.mapTo(w, QPoint(0, 0)).y() + w.preview_header.height()
                if abs(input_bottom - header_bottom) > 1:
                    return False
                queue_top = w.queue_button.mapTo(w, QPoint(0, 0)).y()
                mode_tops = [button.mapTo(w, QPoint(0, 0)).y() for button in w.preview_mode_buttons.values()]
                return max(mode_tops) - queue_top <= 2 and queue_top - min(mode_tops) <= 2
            self.assertTrue(self.wait_until(aligned), (
                language, size, w.input_card.geometry(), w.preview_header.geometry(), w.queue_button.geometry(),
                [button.geometry() for button in w.preview_mode_buttons.values()]))
        self.assertFalse(hasattr(w, 'sample_button'))
        self.assertTrue(w.input_card.isAncestorOf(w.clear_button))
        self.assertTrue(w.clear_button.isVisible())
        self.assertGreaterEqual(w.clear_button.geometry().width(), 60)
        self.assertIn(w.queue_button.text(), ('载入列表', 'Load list'))
        self.assertTrue(w.queue_button.icon().isNull())
        self.assertIn(w.clear_button.text(), ('清空输入', 'Clear input'))
        queue_y = w.queue_button.mapTo(w, QPoint(0, 0)).y()
        clear_y = w.clear_button.mapTo(w, QPoint(0, 0)).y()
        self.assertGreater(clear_y, queue_y + w.queue_button.height() - 1)
        self.assertEqual(w.queue_button.width(), w.clear_button.width())
        for language, size in (('zh_CN', 13), ('zh_CN', 24), ('en_US', 13), ('en_US', 24)):
            w.apply_preferences(Preferences(language=language, font_size=size))
            w.resize(1380, 880)
            QTest.qWait(120)
            input_top = w.input.mapTo(w, QPoint(0, 0)).y()
            input_bottom = input_top + w.input.height()
            queue_top = w.queue_button.mapTo(w, QPoint(0, 0)).y()
            clear_bottom = w.clear_button.mapTo(w, QPoint(0, 0)).y() + w.clear_button.height()
            self.assertLessEqual(abs(queue_top - input_top), 1, (language, size))
            self.assertLessEqual(abs(clear_bottom - input_bottom), 1, (language, size))

    def test_controls_use_desktop_arrow_cursor_and_preview_pages_are_not_grab_hand(self):
        w = self.window
        for button in (w.queue_button, w.clear_button, w.browse_button, w.start_button,
                       w.workspace_button, w.settings_button, w.reload_button):
            self.assertEqual(button.cursor().shape(), Qt.ArrowCursor, button.text())
        for name in ('vector_viewer.html', 'viewer.html'):
            source = (main.ROOT / name).read_text('utf-8')
            self.assertNotIn('cursor:grab', source)
            self.assertNotIn('cursor:grabbing', source)
            self.assertIn('cursor:default', source)

    def test_directory_edition_update_dialog_points_to_release_package(self):
        from lcsc3d.services.updater import Release
        from lcsc3d.ui import update_ui
        release = Release('9.9.9', 'https://example.invalid/tag', 'https://example.invalid/app.exe',
                          'https://example.invalid/SHA256SUMS.txt', None, 'notes')
        with patch.object(update_ui, 'directory_edition', return_value=True), \
             patch('lcsc3d.ui.shell_ui.notify'):
            dialog = update_ui.UpdateDialog(main.VERSION, self.window, release=release)
            try:
                self.assertFalse(dialog.install.isEnabled())
                self.assertIn('目录版', dialog.status.text())
                self.assertEqual(dialog.install.text(), '下载并重启')
            finally:
                dialog.close()

    def test_preview_canvas_keeps_geometry_when_switching_modes_and_fonts(self):
        w = self.window
        w.resize(1380, 880)
        for language, size in (('zh_CN', 13), ('en_US', 24)):
            w.apply_preferences(Preferences(language=language, font_size=size))
            QTest.qWait(80)
            geometries = []
            for mode in ('3d', 'symbol', 'footprint', 'photo', 'pdf'):
                w.set_preview_caption('C2040 · ' + mode)
                w.on_preview_state('ready', 'status ' + mode)
                with patch.object(w, 'show_preview'):
                    w.set_preview_mode(mode)
                QTest.qWait(80)
                geometries.append(w.preview_stack.geometry())
            self.assertEqual(len(set(geometries)), 1, (language, size, geometries))
            input_bottom = w.input_card.mapTo(w, QPoint(0, 0)).y() + w.input_card.height()
            header_bottom = w.preview_header.mapTo(w, QPoint(0, 0)).y() + w.preview_header.height()
            self.assertLessEqual(abs(input_bottom - header_bottom), 1, (language, size))
            self.assertTrue(w.preview_legend.isHidden())
            self.assertTrue(w.preview_caption.isVisible())
            self.assertEqual(w.preview_caption.height(), w.preview_caption.fontMetrics().height())

    def test_switching_to_symbol_mode_does_not_stretch_the_input_card(self):
        w = self.window
        w.apply_preferences(Preferences(language='zh_CN', font_size=12))
        w.resize(1380, 880)
        QTest.qWait(120)
        before = w.input_card.height()
        with patch.object(w, 'show_preview'):
            w.set_preview_mode('symbol')
        QTest.qWait(120)
        self.assertTrue(w.symbol_style_row.isVisible())
        self.assertEqual(w.input_card.height(), before)
        self.assertEqual(w.input_card.minimumHeight(), w.input_card.maximumHeight())
        with patch.object(w, 'show_preview'):
            w.set_preview_mode('3d')
        QTest.qWait(120)
        self.assertEqual(w.input_card.height(), before)
        input_bottom = w.input_card.mapTo(w, QPoint(0, 0)).y() + w.input_card.height()
        header_bottom = w.preview_header.mapTo(w, QPoint(0, 0)).y() + w.preview_header.height()
        self.assertLessEqual(abs(input_bottom - header_bottom), 1)

    def test_settings_pages_use_compact_width_without_horizontal_overflow(self):
        w = self.window
        w.open_settings()
        d = w.settings_dialog
        self.app.processEvents()
        self.assertTrue(d.isVisible() and d.isWindow())
        self.assertIs(d.parentWidget(), w)
        self.assertLessEqual(d.width(), 960)
        edge = d.grab().toImage()
        self.assertEqual(edge.pixelColor(0, edge.height() // 2).name(), theme_manager().tokens['window_border'])
        heights = {}
        for index in range(len(d.section_buttons)):
            d.section_buttons[index].click()
            self.app.processEvents()
            page = d.pages.widget(index)
            self.assertEqual(page.horizontalScrollBar().maximum(), 0)
            if index == 0 and d.height() >= 680:
                self.assertEqual(page.verticalScrollBar().maximum(), 0)
            heights[index] = d.height()
        self.assertEqual(len(set(heights.values())), 1)
        self.assertIn('\nv', d.version_label.text())
        self.assertTrue(d.version_label.text().startswith('LC-Lib Conversion Tools'))
        for _ in range(200):
            if d.worker is None:
                break
            self.app.processEvents()
            QTest.qWait(10)
        self.assertIsNone(d.worker)
        d.reject()
        self.assertFalse(d.isVisible())
        self.assertIs(w._page_host.current_page(), w.content_scroll)

    def test_download_list_shows_brand_stock_and_price_metadata(self):
        w = self.window
        with patch.object(w, 'request_component_info'), patch.object(w, 'show_preview'):
            w.input.setPlainText('C2040')
            w.load_queue()
        self.assertEqual(w.table.columnCount(), 7)
        self.assertEqual([w.table.horizontalHeaderItem(col).text() for col in (main.BRAND_COLUMN, main.STOCK_COLUMN, main.PRICE_COLUMN)],
                         ['品牌', '库存', '单价'])
        w.update_component_info(w.info_revision, 'C2040', {'title': 'RP2040', 'model': 'QFN/56',
                              'brand': 'Raspberry Pi(树莓派)', 'stock': 62600, 'price': 0.0034}, '')
        self.assertEqual([w.table.item(0, col).text() for col in (main.MODEL_COLUMN, main.BRAND_COLUMN,
                                                                 main.STOCK_COLUMN, main.PRICE_COLUMN)],
                         ['RP2040', 'Raspberry Pi(树莓派)', '62,600', '¥0.0034'])
        w.update_component_info(w.info_revision, 'C2040', {'title': 'RP2040', 'model': 'QFN/56'}, '')
        self.assertEqual([w.table.item(0, col).text() for col in (main.BRAND_COLUMN, main.STOCK_COLUMN, main.PRICE_COLUMN)],
                         ['Raspberry Pi(树莓派)', '62,600', '¥0.0034'])

    def test_wrapped_result_details_and_export_controls_never_overlap(self):
        w = self.window
        with patch.object(w, 'request_component_info'), patch.object(w, 'show_preview'):
            w.input.setPlainText('\n'.join(f'C{i}' for i in range(12)))
            w.load_queue()
        message = 'C5879483 · 已合并 PCBLIB → lcsc3d_v2_3_0_hb.PcbLib（12 个元件），已复用 2 个相同 footprint；已合并 SCHLIB → lcsc3d_v2_3_0_hb.SchLib（12 个元件）'
        def top(widget):
            return widget.mapTo(w, QPoint(0,0)).y()
        for language, font, width, height in (('zh_CN',13,1380,880),('zh_CN',18,1060,740),('en_US',24,1060,740)):
            w.apply_preferences(Preferences(language=language,font_size=font))
            w.resize(width,height)
            w.schlib_box.setChecked(True)
            w.pcblib_box.setChecked(True)
            w.lib_merge_box.setChecked(True)
            for text, sizes in ((message,[560,590]), (message*3,[350,800]), ('Ready',[700,450])):
                w.detail.setText(text)
                w.detail.show()
                w.workspace_splitter.setSizes(sizes)
                QTest.qWait(80)
                self.assertGreaterEqual(top(w.detail),top(w.table)+w.table.height()+8)
                self.assertGreaterEqual(w.detail.height(),w.detail.heightForWidth(w.detail.width()))
                self.assertGreaterEqual(top(w.export_card),top(w.workspace_splitter)+w.workspace_splitter.height()+12)
                self.assertGreaterEqual(w.workspace_splitter.widget(0).height(),w.workspace_splitter.widget(0).layout().minimumHeightForWidth(w.workspace_splitter.widget(0).width()))
            w.lib_merge_box.setChecked(False)
            QTest.qWait(80)
            self.assertGreaterEqual(top(w.export_card),top(w.workspace_splitter)+w.workspace_splitter.height()+12)

    def test_export_option_rows_align_controls_with_compact_panels(self):
        w = self.window
        w.resize(1380, 880)
        w.export_target_box.setCurrentIndex(0)
        w.schlib_box.setChecked(True)
        w.pcblib_box.setChecked(True)
        w.lib_merge_box.setChecked(True)
        self.app.processEvents()

        def center_y(widget):
            return widget.mapTo(w, QPoint(0, widget.height() // 2)).y()

        content = [center_y(widget) for widget in
                   (w.step_box, w.obj_box, w.pdf_box, w.bom_box, w.strip_logo_box)]
        self.assertLessEqual(max(content) - min(content), 1.5)
        library = [center_y(widget) for widget in
                   (w.schlib_box, w.pcblib_box, w.lib_merge_box, w.lib_append_box)]
        self.assertLessEqual(max(library) - min(library), 1.5)
        merging = [center_y(widget) for widget in
                   (w.merge_schlib_box, w.schlib_name_input, w.keep_schlib_box)]
        self.assertLessEqual(max(merging) - min(merging), 1.5)
        self.assertEqual(w.merge_options.objectName(), 'secondaryPanel')
        self.assertEqual(w.append_options.objectName(), 'secondaryPanel')
        self.assertGreaterEqual(w.library_label.height(), w.export_target_box.sizeHint().height())

    def test_merge_toggle_paints_only_final_card_geometry(self):
        w=self.window
        frames=[]
        class Observer(QObject):
            def eventFilter(self,widget,event):
                if event.type() == QEvent.Paint:
                    frames.append((widget.geometry().getRect(),widget.mapTo(w,QPoint()).y()))
                return False
        observer=Observer(w)
        w.export_card.installEventFilter(observer)
        try:
            for language,size,width,height in (('zh_CN',13,1380,880),('en_US',24,1060,740)):
                w.apply_preferences(Preferences(language=language,font_size=size))
                w.resize(width,height)
                for target in ('ad','kicad'):
                    w.export_target_box.setCurrentIndex(w.export_target_box.findData(target))
                    w.schlib_box.setChecked(True);w.pcblib_box.setChecked(True)
                    w.kicad_symbol_box.setChecked(True);w.kicad_footprint_box.setChecked(True)
                    box=w.lib_merge_box if target=='ad' else w.kicad_lib_merge_box
                    # Discard the normal mouse-down paint of the previous state.
                    box.toggled.connect(frames.clear)
                    for _ in range(4):
                        w.content_scroll.ensureWidgetVisible(box)
                        QTest.qWait(60)
                        before=box.isChecked()
                        QTest.mouseClick(box,Qt.LeftButton)
                        QTest.qWait(120)
                        self.assertNotEqual(box.isChecked(),before,(language,size,target))
                        self.assertTrue(frames)
                        self.assertEqual(set(frames),{(w.export_card.geometry().getRect(),w.export_card.mapTo(w,QPoint()).y())},
                            (language,size,target,box.isChecked(),frames))
                    box.toggled.disconnect(frames.clear)
            idle=QSignalSpy(w.export_layout_timer.timeout)
            QTest.qWait(100)
            self.assertEqual(idle.count(),0,'Layout must stop scheduling work after it settles')
        finally:
            w.export_card.removeEventFilter(observer)


if __name__ == '__main__':
    unittest.main()

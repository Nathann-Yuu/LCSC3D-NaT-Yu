"""Datasheet cache, worker and in-app PDF preview tests."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import QApplication

from lcsc3d.core.app_logging import close_logging
from lcsc3d.core.errors import Cancelled, DownloadError
from lcsc3d.services import datasheet_preview
from lcsc3d.services.datasheet_preview import NO_DATASHEET, cache_directory, ensure_datasheet
from lcsc3d.ui import main
from lcsc3d.ui.pdf_preview import PdfPreview
from qt_wait import wait_until
from lcsc3d.core.i18n import set_language

FIXTURE = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'datasheet.pdf'


class FakeBatch:
    instances = 0
    links = ['https://example.invalid/C2040.pdf']
    title = 'RP2040'

    def __init__(self, cancelled):
        self.cancelled, FakeBatch.instances = cancelled, FakeBatch.instances + 1

    def product(self, part):
        return {'title': self.title, 'package': 'LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL',
                    'datasheets': list(self.links)}

    def payload(self, url, on_bytes=None):
        payload = FIXTURE.read_bytes()
        if on_bytes:
            on_bytes(len(payload), len(payload))
        return payload


class DatasheetCacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.folder))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(close_logging)
        FakeBatch.instances, FakeBatch.links, FakeBatch.title = 0, ['https://example.invalid/C2040.pdf'], 'RP2040'
        patch.object(datasheet_preview, 'DatasheetBatch', FakeBatch).start()
        self.addCleanup(patch.stopall)

    def test_fetch_caches_pdf_and_reuses_it_without_network(self):
        progress = []
        result = ensure_datasheet('C2040', threading.Event(), progress.append)
        self.assertFalse(result['from_cache'])
        self.assertEqual((result['part'], result['title'], len(result['files'])), ('C2040', 'RP2040', 1))
        self.assertEqual(result['package'], 'LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL')
        path = Path(result['files'][0]['path'])
        self.assertEqual(path.read_bytes(), FIXTURE.read_bytes())
        self.assertTrue(str(path).lower().startswith(str(cache_directory()).lower()))
        self.assertTrue((cache_directory() / 'C2040' / 'manifest.json').is_file())
        self.assertEqual(progress[-1], 1.0)
        calls = FakeBatch.instances
        cached = ensure_datasheet('C2040', threading.Event())
        self.assertTrue(cached['from_cache'])
        self.assertEqual(cached['package'], result['package'])
        self.assertEqual(Path(cached['files'][0]['path']), path)
        self.assertEqual(FakeBatch.instances, calls)
        refreshed = ensure_datasheet('C2040', threading.Event(), refresh=True)
        self.assertFalse(refreshed['from_cache'])
        self.assertEqual(FakeBatch.instances, calls + 1)

    def test_corrupt_cache_entry_is_replaced(self):
        result = ensure_datasheet('C2040', threading.Event())
        Path(result['files'][0]['path']).write_bytes(b'not a pdf')
        refreshed = ensure_datasheet('C2040', threading.Event())
        self.assertFalse(refreshed['from_cache'])
        self.assertTrue(Path(refreshed['files'][0]['path']).read_bytes().startswith(b'%PDF-'))

    def test_missing_datasheet_and_cancellation_are_distinct(self):
        FakeBatch.links = []
        with self.assertRaises(DownloadError) as caught:
            ensure_datasheet('C20197', threading.Event())
        self.assertEqual(str(caught.exception), NO_DATASHEET)
        event = threading.Event()
        event.set()
        with self.assertRaises(Cancelled):
            ensure_datasheet('C2040', event)

    def test_multiple_datasheets_are_cached_in_order(self):
        FakeBatch.links = ['https://example.invalid/a.pdf', 'https://example.invalid/b.pdf']
        result = ensure_datasheet('C2040', threading.Event())
        self.assertEqual([Path(item['path']).name for item in result['files']],
                         [Path(result['files'][0]['path']).name, Path(result['files'][1]['path']).name])
        self.assertEqual(len(list((cache_directory() / 'C2040').glob('*.pdf'))), 2)
        self.assertNotEqual(result['files'][0]['path'], result['files'][1]['path'])


class PdfPreviewWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.pdf = self.folder / 'datasheet.pdf'
        shutil.copyfile(FIXTURE, self.pdf)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.folder))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(close_logging)
        self.widget = PdfPreview()
        self.widget.resize(520, 420)
        self.widget.show()
        self.states = []
        self.widget.state.connect(lambda status, message: self.states.append((status, message)))

    def tearDown(self):
        self.widget.clear()
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        set_language('zh_CN')

    def result(self, title='RP2040', files=None):
        files = files or [self.pdf]
        return {'part': 'C2040', 'title': title, 'from_cache': False,
                'files': [{'url': f'https://example.invalid/{index}.pdf', 'path': str(path)}
                          for index, path in enumerate(files)]}

    def test_document_renders_with_page_and_toolbar_controls(self):
        self.widget.begin_part('C2040')
        self.assertEqual(self.states[-1][0], 'loading')
        self.assertTrue(self.widget.show_result('C2040', self.result()))
        self.app.processEvents()
        self.assertEqual(self.states[-1][0], 'ready')
        self.assertIn('1 页', self.states[-1][1])
        self.assertEqual(self.widget.page_count(), 1)
        self.assertEqual(self.widget.page_label.text(), '1 / 1')
        self.assertFalse(self.widget.previous_button.isEnabled())
        self.assertFalse(self.widget.next_button.isEnabled())
        for button in (self.widget.zoom_in_button, self.widget.zoom_out_button, self.widget.fit_button,
                       self.widget.external_button, self.widget.save_button):
            self.assertTrue(button.isEnabled())
        self.widget.zoom_in_button.click()
        self.assertGreater(self.widget.zoom, 1.0)
        self.widget.fit_button.click()
        self.assertEqual(self.widget.zoom, 1.0)
        self.widget.show_error('预览失败')
        self.assertEqual(self.states[-1], ('error', '预览失败'))
        self.assertFalse(self.widget.save_button.isEnabled())
        self.widget.clear()
        self.assertEqual(self.widget.files, [])

    def test_zoom_anchors_at_cursor_and_view_center(self):
        from PySide6.QtCore import QPointF
        self.widget.resize(640, 520)
        self.widget.begin_part('C2040')
        self.assertTrue(self.widget.show_result('C2040', self.result()))
        self.app.processEvents()
        self.assertTrue(self.widget.zoom_in_button.isEnabled())
        before_fit = self.widget._current_zoom()
        self.widget.zoom_in_button.click()
        self.app.processEvents()
        self.assertGreater(self.widget.zoom, before_fit)
        self.widget.set_zoom(2.5)
        self.app.processEvents()
        cursor = QPointF(120, 100)
        focus = self.widget.document_point(cursor)
        self.widget.set_zoom(3.2, cursor)
        self.app.processEvents()
        after = self.widget.document_point(cursor)
        self.assertLess(abs(after.x() - focus.x()), 1.5)
        self.assertLess(abs(after.y() - focus.y()), 1.5)
        self.widget.set_zoom(2.0)
        self.app.processEvents()
        self.widget.view.verticalScrollBar().setValue(self.widget.view.verticalScrollBar().maximum() // 2)
        center = QPointF(self.widget.view.viewport().width() / 2, self.widget.view.viewport().height() / 2)
        mid = self.widget.document_point(center)
        self.widget.zoom_in_button.click()
        self.app.processEvents()
        moved = self.widget.document_point(center)
        self.assertLess(abs(moved.x() - mid.x()), 1.5)
        self.assertLess(abs(moved.y() - mid.y()), 1.5)

    def test_space_key_switches_to_hand_pan_after_zoom(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        self.widget.resize(520, 420)
        self.widget.begin_part('C2040')
        self.assertTrue(self.widget.show_result('C2040', self.result()))
        self.app.processEvents()
        self.assertFalse(self.widget._pan_available())
        self.assertFalse(self.widget._space_key_pressed())
        self.assertIsNone(QApplication.overrideCursor())
        self.widget.set_zoom(2.5)
        self.app.processEvents()
        self.assertTrue(self.widget._pan_available())
        horizontal = self.widget.view.horizontalScrollBar()
        vertical = self.widget.view.verticalScrollBar()
        horizontal.setValue(horizontal.maximum() // 2)
        vertical.setValue(vertical.maximum() // 2)
        self.app.processEvents()
        before = (horizontal.value(), vertical.value())
        self.assertTrue(self.widget._space_key_pressed())
        self.assertTrue(self.widget._space_pan)
        self.assertEqual(QApplication.overrideCursor().shape(), Qt.OpenHandCursor)
        viewport = self.widget.view.viewport()
        QTest.mousePress(viewport, Qt.LeftButton, pos=QPoint(180, 140))
        QTest.mouseMove(viewport, QPoint(100, 80))
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=QPoint(100, 80))
        self.app.processEvents()
        self.assertGreater(horizontal.value(), before[0])
        self.assertGreater(vertical.value(), before[1])
        self.assertTrue(self.widget._space_key_released())
        self.assertFalse(self.widget._space_pan)
        self.assertIsNone(QApplication.overrideCursor())
        self.widget.fit_button.click()
        self.app.processEvents()
        self.assertFalse(self.widget._pan_available())

    def test_multiple_documents_can_be_selected(self):
        second = self.folder / 'second.pdf'
        shutil.copyfile(FIXTURE, second)
        self.widget.begin_part('C2040')
        self.assertTrue(self.widget.show_result('C2040', self.result(files=[self.pdf, second])))
        self.assertTrue(self.widget.document_box.isVisible())
        self.assertEqual(self.widget.document_box.count(), 2)
        self.widget.document_box.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(self.widget.current_path(), str(second))

    def test_refresh_keeps_document_and_reuses_same_file_without_blanking(self):
        self.widget.begin_part('C2040')
        self.assertTrue(self.widget.show_result('C2040', self.result()))
        self.app.processEvents()
        document = self.widget.document
        self.widget.begin_refresh('C2040')
        self.assertIs(self.widget.document, document)
        self.assertIs(self.widget.view.document(), document)
        self.assertEqual(self.states[-1][0], 'loading')
        self.assertTrue(self.widget.show_result('C2040', self.result()))
        self.assertIs(self.widget.document, document)
        self.assertIs(self.widget.stack.currentWidget(), self.widget.view)
        self.assertEqual(self.states[-1][0], 'ready')
        self.assertTrue(self.widget.zoom_in_button.isEnabled())

    def test_invalid_pdf_reports_preview_error(self):
        bad = self.folder / 'bad.pdf'
        bad.write_bytes(b'not a pdf')
        self.widget.begin_part('C2040')
        self.assertFalse(self.widget.show_result('C2040', self.result(files=[bad])))
        self.assertEqual(self.states[-1][0], 'error')
        self.assertIn('数据手册', self.states[-1][1])


class PdfPreviewWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.folder))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(close_logging)
        self.pdf = self.folder / 'datasheet.pdf'
        shutil.copyfile(FIXTURE, self.pdf)
        for target in ('lcsc3d.ui.main.MainWindow._setup_preview', 'lcsc3d.ui.main.MainWindow.request_component_info'):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = main.MainWindow(settings_enabled=False)
        self.window.resize(1280, 820)
        self.window.show()
        with patch.object(self.window, 'show_preview'):
            self.window.input.setPlainText('C2040')
            self.window.load_queue()
        self.window.current_preview = 'C2040'
        set_language('zh_CN')
        self.addCleanup(self.close_window)
        self.addCleanup(set_language, 'zh_CN')

    def close_window(self):
        if self.window.pdf_worker is not None:
            self.window.pdf_worker.cancelled.set()
            self.window.pdf_worker.wait(5000)
            self.app.processEvents()
        self.window.pdf_preview.clear()
        self.window.close()
        self.app.processEvents()

    def result(self):
        return {'part': 'C2040', 'title': 'RP2040', 'from_cache': False,
                'files': [{'url': 'https://example.invalid/C2040.pdf', 'path': str(self.pdf)}]}

    def test_datasheet_tab_loads_worker_result_and_saves_pdf(self):
        with patch('lcsc3d.ui.pdf_preview.ensure_datasheet', return_value=self.result()) as fetch:
            self.window.preview_mode_buttons['pdf'].click()
            wait_until(lambda: self.window.preview_state == 'ready' and self.window.pdf_worker is None,
                       message=lambda: (self.window.preview_state, self.window.preview_status.text()))
            self.assertIs(self.window.preview_stack.currentWidget(), self.window.pdf_preview)
            self.assertIn('数据手册', self.window.preview_caption.text())
            self.assertIn('RP2040', self.window.preview_caption.text())
            self.assertTrue(self.window.pdf_preview.save_button.isEnabled())
            self.assertFalse(self.window.fit_button.isVisible())
            self.assertIs(fetch.call_args.kwargs['refresh'], False)
            output = self.folder / 'exports'
            self.window.path_input.setText(str(output))
            self.assertTrue(self.window.save_pdf_datasheet())
            saved = output / 'PDF' / 'C2040_RP2040.pdf'
            self.assertEqual(saved.read_bytes(), FIXTURE.read_bytes())
            self.assertIsNone(self.window.pdf_worker)

    def test_repeated_reload_clicks_do_not_restart_an_active_pdf_fetch(self):
        started, release = threading.Event(), threading.Event()
        def slow(part, cancelled, progress=None, refresh=False):
            if not started.is_set():
                started.set()
                release.wait(3)
            if cancelled.is_set():
                raise Cancelled()
            return self.result()
        with patch('lcsc3d.ui.pdf_preview.ensure_datasheet', side_effect=slow) as fetch:
            self.window.preview_mode_buttons['pdf'].click()
            self.assertTrue(started.wait(1))
            self.window.reload_button.click()
            self.window.reload_button.click()
            self.window.reload_button.click()
            release.set()
            wait_until(lambda: self.window.preview_state == 'ready' and self.window.pdf_worker is None,
                       message=lambda: (self.window.preview_state, fetch.call_count))
            self.assertEqual(fetch.call_count, 1)
            document = self.window.pdf_preview.document
        with patch('lcsc3d.ui.pdf_preview.ensure_datasheet', return_value=self.result()) as fetch2:
            self.window.reload_button.click()
            wait_until(lambda: self.window.preview_state == 'ready' and self.window.pdf_worker is None
                       and fetch2.call_count == 1,
                       message=lambda: (self.window.preview_state, fetch2.call_count))
            self.assertIs(self.window.pdf_preview.document, document)
            self.assertTrue(fetch2.call_args.kwargs['refresh'])

    def test_datasheet_missing_shows_error_and_reload_requests_refresh(self):
        with patch('lcsc3d.ui.pdf_preview.ensure_datasheet', return_value=self.result()) as fetch:
            self.window.preview_mode_buttons['pdf'].click()
            wait_until(lambda: self.window.preview_state == 'ready' and self.window.pdf_worker is None,
                       message=lambda: (self.window.preview_state, self.window.preview_status.text()))
            self.window.reload_button.click()
            wait_until(lambda: self.window.preview_state == 'ready' and self.window.pdf_worker is None
                       and fetch.call_count == 2,
                       message=lambda: (self.window.preview_state, fetch.call_count))
            self.assertIs(fetch.call_args.kwargs['refresh'], True)
        with patch('lcsc3d.ui.pdf_preview.ensure_datasheet',
                   side_effect=DownloadError(NO_DATASHEET)):
            self.window.current_preview = 'C20197'
            self.window.show_preview('C20197', reload=True)
            wait_until(lambda: self.window.preview_state == 'error' and self.window.pdf_worker is None,
                       message=lambda: (self.window.preview_state, self.window.preview_status.text()))
            self.assertIn('未提供', self.window.preview_status.text())
            self.assertFalse(self.window.pdf_preview.save_button.isEnabled())


if __name__ == '__main__':
    unittest.main()
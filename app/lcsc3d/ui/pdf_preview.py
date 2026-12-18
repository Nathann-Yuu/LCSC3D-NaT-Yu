"""In-app datasheet preview rendered locally with QtPdf."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QEvent, QMargins, QPointF, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPalette
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox,
                               QHBoxLayout, QLineEdit, QPlainTextEdit, QStackedWidget,
                               QTextEdit, QVBoxLayout, QWidget)
import shiboken6

from lcsc3d.core.app_logging import (contextual, log_event, new_context, record_error, safe_part)
from lcsc3d.core.errors import Cancelled, DownloadError
from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.services.datasheet_preview import NO_DATASHEET, ensure_datasheet
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.ui.localized_widgets import QComboBox, QLabel, QPushButton
from lcsc3d.ui.ui_components import IconButton

PDF_ERRORS = {
    QPdfDocument.Error.IncorrectPassword: '数据手册已加密，无法预览',
    QPdfDocument.Error.InvalidFileFormat: '数据手册文件无效，无法预览',
    QPdfDocument.Error.FileNotFound: '数据手册文件不存在',
    QPdfDocument.Error.UnsupportedSecurityScheme: '数据手册已加密，无法预览',
}


def _dispose_document(document):
    # QtPdf keeps the source file open until the document is destroyed, not
    # merely closed; release it synchronously so refresh and cache pruning can
    # replace the PDF on Windows.
    document.close()
    shiboken6.delete(document)


class PdfPreviewWorker(QThread):
    loaded = Signal(str, int, object)
    failed = Signal(str, int, str)
    progress = Signal(str, int)

    def __init__(self, part, revision, refresh=False, parent=None):
        super().__init__(parent)
        self.part, self.revision, self.refresh = part, revision, refresh
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='preview', part=safe_part(part), viewer='pdf', revision=revision)

    @contextual
    def run(self):
        try:
            log_event('DEBUG', 'preview.pdf_load_started', refresh=self.refresh)
            last = -1

            def report(fraction):
                nonlocal last
                percent = max(0, min(100, round(fraction * 100)))
                if percent >= last + 5 or percent == 100:
                    last = percent
                    self.progress.emit(self.part, percent)

            result = ensure_datasheet(self.part, self.cancelled, report, refresh=self.refresh)
            if self.cancelled.is_set():
                raise Cancelled()
            self.loaded.emit(self.part, self.revision, result)
            log_event('DEBUG', 'preview.pdf_load_completed', from_cache=result['from_cache'],
                      files=len(result['files']))
        except Cancelled:
            log_event('INFO', 'preview.pdf_load_cancelled')
        except Exception as exc:
            if self.cancelled.is_set():
                return
            if isinstance(exc, DownloadError) and str(exc) == NO_DATASHEET:
                log_event('WARNING', 'preview.pdf_load_failed', reason='no_datasheet')
            else:
                record_error(exc, 'preview.pdf_load_failed')
            self.failed.emit(self.part, self.revision, str(exc))


class PdfPreview(QWidget):
    state = Signal(str, str)
    save_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.part, self.title, self.files = '', '', []
        self.document = None
        self.document_path = ''
        self._metrics_valid = False
        self._metrics = []
        self.zoom = 1.0
        self.load_state = ('empty', ui_text('选择器件后加载数据手册'))
        self._fit_timer = None
        self._space_pan = False
        self._space_dragging = False
        self._space_start = None
        self._space_scroll = (0, 0)
        self._space_moved = False
        self._override_cursor = False
        self._app = QApplication.instance()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(4)
        self.previous_button = self._tool_button('chevron-left', '上一页')
        self.next_button = self._tool_button('chevron-right', '下一页')
        self.page_label = QLabel('')
        self.page_label.setMinimumWidth(44)
        self.document_box = QComboBox()
        self.document_box.setToolTip(ui_text('选择数据手册'))
        self.document_box.hide()
        toolbar.addWidget(self.previous_button)
        toolbar.addWidget(self.next_button)
        toolbar.addWidget(self.page_label)
        toolbar.addWidget(self.document_box)
        toolbar.addStretch()
        self.zoom_out_button = self._tool_button('zoom-out', '缩小')
        self.zoom_in_button = self._tool_button('zoom-in', '放大')
        self.fit_button = QPushButton(ui_text('适应宽度'))
        self.external_button = self._tool_button('external', '使用系统打开')
        self.save_button = self._tool_button('save', '保存到导出目录')
        for widget in (self.zoom_out_button, self.zoom_in_button, self.fit_button,
                       self.external_button, self.save_button):
            toolbar.addWidget(widget)
        layout.addLayout(toolbar)
        self.stack = QStackedWidget()
        self.notice = QLabel('')
        self.notice.setObjectName('previewHint')
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setWordWrap(True)
        self.view = QPdfView()
        self.view.setObjectName('pdfCanvas')
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.view.setPageSpacing(8)
        self.view.setDocumentMargins(QMargins(8, 8, 8, 8))
        self.view.setFocusPolicy(Qt.StrongFocus)
        self.view.viewport().setFocusPolicy(Qt.StrongFocus)
        self.view.setToolTip(ui_text('放大后可按住空格键拖动手型平移'))
        self.view.pageNavigator().currentPageChanged.connect(self.update_page_label)
        self.view.viewport().installEventFilter(self)
        if self._app is not None:
            self._app.installEventFilter(self)
        theme_manager().changed.connect(self.refresh_theme)
        self.refresh_theme()
        self.stack.addWidget(self.notice)
        self.stack.addWidget(self.view)
        self.stack.setCurrentWidget(self.notice)
        layout.addWidget(self.stack, 1)
        self.previous_button.clicked.connect(lambda: self.select_page(-1))
        self.next_button.clicked.connect(lambda: self.select_page(1))
        self.zoom_out_button.clicked.connect(lambda: self.zoom_step(1 / 1.25))
        self.zoom_in_button.clicked.connect(lambda: self.zoom_step(1.25))
        self.fit_button.clicked.connect(self.fit_page)
        self.external_button.clicked.connect(self.open_external)
        self.save_button.clicked.connect(self.save_requested.emit)
        self.document_box.currentIndexChanged.connect(self._document_selected)
        self.update_controls()

    def refresh_theme(self):
        palette = QPalette(self.view.palette())
        for role in (QPalette.ColorRole.Shadow, QPalette.ColorRole.Dark, QPalette.ColorRole.Mid):
            palette.setColor(role, QColor(theme_manager().tokens['border']))
        self.view.setPalette(palette)

    def _tool_button(self, symbol, caption):
        button = IconButton('', symbol, role='toolIcon')
        button.setMinimumSize(28, 28)
        button.setAccessibleName(caption)
        button.setToolTip(caption)
        return button

    def set_state(self, status, message):
        self.load_state = (status, message)
        self.state.emit(status, message)

    def begin_part(self, part):
        self.part, self.title, self.files = part, '', []
        self._set_document(None)
        self.document_path = ''
        self.notice.setText(ui_message('正在获取 {0} 的数据手册…', part))
        self.stack.setCurrentWidget(self.notice)
        self.document_box.blockSignals(True)
        self.document_box.clear()
        self.document_box.blockSignals(False)
        self.document_box.hide()
        self.set_state('loading', ui_text('正在获取官方数据手册…'))

    def begin_refresh(self, part):
        """Keep the current page visible while the same datasheet is refreshed."""
        if part != self.part or self.document is None:
            self.begin_part(part)
            return
        self.set_state('loading', ui_text('正在刷新官方数据手册…'))

    def show_error(self, message):
        self._end_space_pan()
        self._set_document(None)
        self.document_path = ''
        self.notice.setText(message)
        self.stack.setCurrentWidget(self.notice)
        self.update_controls()
        self.set_state('error', message)

    def show_result(self, part, result):
        if part != self.part:
            return False
        self.title = result.get('title') or part
        self.files = result.get('files') or []
        if not self.files:
            self.show_error(ui_text('立创商城未提供 PDF 数据手册'))
            return False
        self.document_box.blockSignals(True)
        self.document_box.clear()
        if len(self.files) > 1:
            for index in range(len(self.files)):
                self.document_box.addItem(ui_message('数据手册 {0}', index + 1))
        self.document_box.blockSignals(False)
        self.document_box.setVisible(len(self.files) > 1)
        path = str(self.files[0]['path'])
        if self.document is not None and self.document_path == path and self.page_count() > 0:
            self.stack.setCurrentWidget(self.view)
            self.update_page_label()
            self.update_controls()
            pages = self.page_count()
            log_event('DEBUG', 'preview.pdf_reused', part=safe_part(self.part), pages=pages)
            self.set_state('ready', ui_message('{0} · {1} 页 · 可缩放与保存', self.title or self.part, pages))
            return True
        return self._display_document(0)

    def _document_selected(self, index):
        if 0 <= index < len(self.files):
            self._display_document(index)

    def _display_document(self, index):
        path = str(self.files[index]['path'])
        started = time.perf_counter()
        try:
            document = QPdfDocument(self)
            error = document.load(path)
            if error != QPdfDocument.Error.None_:
                _dispose_document(document)
                raise ValueError(PDF_ERRORS.get(error, '数据手册无法打开，请重新加载'))
            if document.pageCount() <= 0:
                _dispose_document(document)
                raise ValueError('数据手册文件无效，无法预览')
        except Exception as exc:
            record_error(exc, 'preview.pdf_open_failed', level='WARNING',
                         part=safe_part(self.part), index=index)
            self.show_error(ui_text(str(exc)) if str(exc) in PDF_ERRORS.values() else ui_text('数据手册无法打开，请重新加载'))
            return False
        self._set_document(document)
        self.document_path = path
        self._end_space_pan()
        self.zoom = 1.0
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.view.pageNavigator().jump(0, QPointF(0, 0), 0.0)
        self.stack.setCurrentWidget(self.view)
        self.view.viewport().update()
        self.update_page_label()
        self.update_controls()
        pages = document.pageCount()
        log_event('DEBUG', 'preview.pdf_displayed', part=safe_part(self.part), index=index,
                  pages=pages, elapsed_ms=round((time.perf_counter() - started) * 1000, 1))
        self.set_state('ready', ui_message('{0} · {1} 页 · 可缩放与保存', self.title or self.part, pages))
        return True

    def _set_document(self, document):
        old, self.document = self.document, document
        if old is not None or document is not None:
            self.view.setDocument(document)
        if old is not None and old is not document:
            _dispose_document(old)
        self._metrics_valid = False
        self._metrics = []

    def current_path(self):
        index = max(0, self.document_box.currentIndex())
        return self.files[index]['path'] if 0 <= index < len(self.files) else ''

    def page_count(self):
        return self.document.pageCount() if self.document is not None else 0

    def current_page(self):
        return self.view.pageNavigator().currentPage() if self.document is not None else 0

    def select_page(self, offset):
        count = self.page_count()
        target = max(0, min(count - 1, self.current_page() + offset))
        if count and target != self.current_page():
            self.view.pageNavigator().jump(target, QPointF(0, 0), 0.0)
            self.update_page_label()

    def show_page(self, page):
        count = self.page_count()
        if not count:
            return False
        target = max(0, min(count - 1, int(page)))
        if target != self.current_page():
            self.view.pageNavigator().jump(target, QPointF(0, 0), 0.0)
        self.update_page_label()
        return True

    def update_page_label(self, *_):
        count = self.page_count()
        if count:
            self.page_label.setText(ui_message('{0} / {1}', self.current_page() + 1, count))
        else:
            self.page_label.setText('')
        self.update_controls()

    def update_controls(self):
        ready = self.document is not None and self.page_count() > 0
        count = self.page_count()
        page = self.current_page()
        self.previous_button.setEnabled(ready and page > 0)
        self.next_button.setEnabled(ready and page < count - 1)
        for widget in (self.zoom_out_button, self.zoom_in_button, self.fit_button,
                       self.external_button, self.save_button):
            widget.setEnabled(ready)

    PAGE_PIXEL_RATIO = 96.0 / 72.0

    def _page_size(self, page, zoom):
        size = self.document.pagePointSize(page)
        return size.width() * self.PAGE_PIXEL_RATIO * zoom, size.height() * self.PAGE_PIXEL_RATIO * zoom

    def page_metrics(self):
        if not self._metrics_valid and self.document is not None:
            self._metrics = [self.document.pagePointSize(page) for page in range(self.page_count())]
            self._metrics_valid = True
        return self._metrics

    def _fit_width_zoom(self):
        metrics = self.page_metrics()
        if self.document is None or not metrics:
            return 1.0
        margins = self.view.documentMargins()
        usable = max(1, self.view.viewport().width() - margins.left() - margins.right())
        widest = max(size.width() for size in metrics)
        return max(0.25, min(4.0, usable / max(1.0, widest * self.PAGE_PIXEL_RATIO)))

    def _current_zoom(self):
        if self.view.zoomMode() == QPdfView.ZoomMode.Custom:
            return self.view.zoomFactor()
        return self._fit_width_zoom()

    def _page_origin(self, page, zoom):
        metrics = self.page_metrics()
        margins = self.view.documentMargins()
        spacing = self.view.pageSpacing()
        scale = self.PAGE_PIXEL_RATIO * zoom
        widest = max(size.width() for size in metrics) * scale
        width = widest + margins.left() + margins.right()
        height = (sum(size.height() for size in metrics) * scale
                  + margins.top() + margins.bottom() + spacing * len(metrics))
        left = margins.left() + max(0.0, (self.view.viewport().width() - width) / 2)
        top = margins.top() + page * spacing + sum(
            metrics[index].height() * scale for index in range(page))
        top += max(0.0, (self.view.viewport().height() - height) / 2)
        return left, top

    def document_point(self, anchor=None):
        if self.document is None or self.page_count() <= 0:
            return QPointF(0, 0)
        anchor = anchor or QPointF(self.view.viewport().width() / 2, self.view.viewport().height() / 2)
        zoom = self._current_zoom()
        scale = self.PAGE_PIXEL_RATIO * zoom
        page = max(0, min(self.page_count() - 1, self.current_page()))
        left, top = self._page_origin(page, zoom)
        x = (self.view.horizontalScrollBar().value() + anchor.x() - left) / scale
        y = (self.view.verticalScrollBar().value() + anchor.y() - top) / scale
        return QPointF(x, y)

    def zoom_step(self, factor, anchor=None):
        if self.document is None:
            return
        self.set_zoom(self._current_zoom() * factor, anchor)

    def set_zoom(self, zoom, anchor=None):
        if self.document is None:
            return
        anchor = anchor or QPointF(self.view.viewport().width() / 2, self.view.viewport().height() / 2)
        focus = self.document_point(anchor)
        page = max(0, min(self.page_count() - 1, self.current_page()))
        self.zoom = max(0.25, min(4.0, zoom))
        self.view.setZoomMode(QPdfView.ZoomMode.Custom)
        self.view.setZoomFactor(self.zoom)
        # QPdfView updates scrollbar ranges and the viewport on the next layout pass.
        QApplication.processEvents()
        scale = self.PAGE_PIXEL_RATIO * self.zoom
        left, top = self._page_origin(page, self.zoom)
        target_x = focus.x() * scale + left - anchor.x()
        target_y = focus.y() * scale + top - anchor.y()
        horizontal, vertical = self.view.horizontalScrollBar(), self.view.verticalScrollBar()
        horizontal.setValue(max(0, min(horizontal.maximum(), round(target_x))))
        vertical.setValue(max(0, min(vertical.maximum(), round(target_y))))

    def fit_page(self):
        if self.document is None:
            return
        self._end_space_pan()
        self.zoom = 1.0
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)

    def open_external(self):
        path = self.current_path()
        if path:
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            log_event('INFO' if opened else 'WARNING', 'preview.pdf_external_open', part=safe_part(self.part), opened=opened)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and event.key() == Qt.Key_Space:
            if self.isVisible() and self.window() is not None and self.window().isActiveWindow() and self._space_target_allowed():
                if event.type() == QEvent.KeyPress:
                    return self._space_key_pressed()
                return self._space_key_released()
            if event.type() == QEvent.KeyRelease and self._space_pan:
                self._end_space_pan()
            return False
        if watched is self.view.viewport() and self._space_pan:
            if self._handle_space_mouse(event):
                return True
        if watched is self.window() and event.type() == QEvent.WindowDeactivate:
            self._end_space_pan()
            return False
        if watched is self.view.viewport() and event.type() == QEvent.Wheel and event.modifiers() & Qt.ControlModifier:
            self._end_space_pan()
            self.zoom_step(1.25 if event.angleDelta().y() > 0 else 0.8, event.position())
            return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        self._end_space_pan()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._end_space_pan()
        super().closeEvent(event)

    def _pan_available(self):
        if self.document is None or self.stack.currentWidget() is not self.view:
            return False
        if self.view.zoomMode() != QPdfView.ZoomMode.Custom:
            return False
        return (self.view.horizontalScrollBar().maximum() > 0
                or self.view.verticalScrollBar().maximum() > 0)

    def _restore_pan_cursor(self):
        if self._override_cursor:
            QApplication.restoreOverrideCursor()
            self._override_cursor = False

    def _space_target_allowed(self):
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QAbstractSpinBox, QAbstractItemView, QComboBox,
                              QTextEdit, QPlainTextEdit)):
            return False
        if self.view.viewport().underMouse():
            return True
        return (focus is self.view or focus is self.view.viewport()
                or (focus is not None and self.view.isAncestorOf(focus)))

    def _space_key_pressed(self):
        if not self._pan_available():
            return False
        if not self._space_pan:
            self._space_pan = True
            self._space_dragging = False
            self._space_start = None
            self._space_moved = False
            QApplication.setOverrideCursor(Qt.OpenHandCursor)
            self._override_cursor = True
        return True

    def _end_space_pan(self):
        log_moved = self._space_dragging or self._space_moved
        self._space_pan = False
        self._space_dragging = False
        self._space_start = None
        self._space_moved = False
        self._restore_pan_cursor()
        if log_moved:
            log_event('DEBUG', 'preview.pdf_space_pan', part=safe_part(self.part),
                      zoom=round(self.zoom, 2))

    def _space_key_released(self):
        if self._space_pan:
            self._end_space_pan()
            return True
        return False

    def _handle_space_mouse(self, event):
        if event.type() == QEvent.MouseButtonPress:
            if event.button() != Qt.LeftButton:
                return False
            self._space_dragging = True
            self._space_start = event.position()
            horizontal, vertical = self.view.horizontalScrollBar(), self.view.verticalScrollBar()
            self._space_scroll = (horizontal.value(), vertical.value())
            QApplication.changeOverrideCursor(Qt.ClosedHandCursor)
            return True
        if event.type() == QEvent.MouseMove and self._space_dragging:
            delta = event.position() - self._space_start
            horizontal, vertical = self.view.horizontalScrollBar(), self.view.verticalScrollBar()
            target_x = max(0, min(horizontal.maximum(), self._space_scroll[0] - round(delta.x())))
            target_y = max(0, min(vertical.maximum(), self._space_scroll[1] - round(delta.y())))
            if target_x != horizontal.value() or target_y != vertical.value():
                self._space_moved = True
                horizontal.setValue(target_x)
                vertical.setValue(target_y)
            return True
        if event.type() == QEvent.MouseButtonRelease:
            if event.button() == Qt.LeftButton and self._space_dragging:
                self._space_dragging = False
                if self._space_pan:
                    QApplication.changeOverrideCursor(Qt.OpenHandCursor)
                return True
        return False

    def clear(self):
        self._end_space_pan()
        self.part, self.title, self.files = '', '', []
        self.document_path = ''
        self._set_document(None)
        self.document_box.blockSignals(True)
        self.document_box.clear()
        self.document_box.blockSignals(False)
        self.document_box.hide()
        self.notice.setText(ui_text('选择器件后加载数据手册'))
        self.stack.setCurrentWidget(self.notice)
        self.update_controls()
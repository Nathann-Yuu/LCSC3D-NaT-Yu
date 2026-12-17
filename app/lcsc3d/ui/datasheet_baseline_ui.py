"""Designed in-app PDF review dialog for manual datasheet verification."""
from __future__ import annotations

import threading

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QValidator
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QDoubleSpinBox, QFrame, QHBoxLayout,
                               QSizePolicy, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from lcsc3d.core.app_logging import contextual, log_event, new_context, record_error, safe_part
from lcsc3d.core.errors import Cancelled
from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.eda.datasheet_check import (DEFAULT_TOLERANCE, MAX_TOLERANCE, MIN_TOLERANCE,
                                        DatasheetBaseline)
from lcsc3d.services.datasheet_baseline import (clear_baseline, extract_datasheet_candidates,
                                                load_baseline, save_baseline)
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.ui.localized_widgets import QDialog, QLabel, QPushButton
from lcsc3d.ui.pdf_preview import PdfPreview
from lcsc3d.ui.ui_components import scroll_page, surface
from lcsc3d.ui.window_chrome import WindowButton

DOUBLE_FIELDS = (
    ('body_l', '本体长度 L（mm）'),
    ('body_w', '本体宽度 W（mm）'),
    ('body_h', '本体高度 H（mm）'),
    ('pitch', '引脚间距 e（mm）'),
    ('pad_width', '焊盘宽 b（mm，较短边）'),
    ('pad_length', '焊盘长 l（mm，较长边）'),
    ('pad_span_x', '焊盘外沿跨距 X（mm）'),
    ('pad_span_y', '焊盘外沿跨距 Y（mm）'),
)
INT_FIELDS = (('pad_count', '焊盘/引脚数量'),)
ALL_FIELDS = DOUBLE_FIELDS + INT_FIELDS


class OptionalDoubleSpinBox(QDoubleSpinBox):
    """A spin box that shows a placeholder for 0 and accepts direct typing."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.setDecimals(2)
        self.setRange(0.0, 500.0)
        self.setSingleStep(0.05)
        self.setValue(0.0)
        self.lineEdit().setPlaceholderText(ui_text('未设置'))

    def textFromValue(self, value):
        return '' if abs(value) < 1e-12 else super().textFromValue(value)

    def validate(self, text, pos):
        if not str(text).strip():
            return (QValidator.Acceptable, text, pos)
        return super().validate(text, pos)

    def valueFromText(self, text):
        clean = str(text).strip().replace('mm', '').strip()
        if not clean or clean == ui_text('未设置'):
            return 0.0
        try:
            return super().valueFromText(clean)
        except ValueError:
            return self.value()


class OptionalSpinBox(QSpinBox):
    """An integer spin box that shows a placeholder for 0 and accepts direct typing."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.setRange(0, 2000)
        self.setValue(0)
        self.lineEdit().setPlaceholderText(ui_text('未设置'))

    def textFromValue(self, value):
        return '' if value == 0 else super().textFromValue(value)

    def validate(self, text, pos):
        if not str(text).strip():
            return (QValidator.Acceptable, text, pos)
        return super().validate(text, pos)

    def valueFromText(self, text):
        clean = str(text).strip()
        if not clean or clean == ui_text('未设置'):
            return 0
        try:
            return super().valueFromText(clean)
        except ValueError:
            return self.value()


class ReviewDiagram(QWidget):
    """Compact schematic mapping the review fields to package dimensions."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.setMaximumHeight(176)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(ui_text('参数示意图'))
        theme_manager().changed.connect(self.update)

    def paintEvent(self, event):
        tokens = theme_manager().tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.width(), self.height()
        scale = min(width / 430.0, height / 158.0)
        painter.translate((width - 430 * scale) / 2, (height - 158 * scale) / 2)
        painter.scale(scale, scale)
        ink = QColor(tokens['text'])
        muted = QColor(tokens['muted'])
        border = QColor(tokens['border'])
        accent = QColor(tokens['accent_ink'])
        pad_fill = QColor(tokens['accent'])
        pad_fill.setAlpha(185)
        body_fill = QColor(tokens['field'])
        font = painter.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)

        def text_center(x, y, value, color=None):
            painter.setPen(QPen(color or ink))
            painter.drawText(QRectF(x - 12, y - 8, 24, 16), Qt.AlignCenter, value)

        def hdim(x1, x2, y, value, label_y=None):
            painter.setPen(QPen(accent, 1.1))
            painter.drawLine(QPointF(x1, y), QPointF(x2, y))
            for x in (x1, x2):
                painter.drawLine(QPointF(x, y - 3), QPointF(x, y + 3))
            text_center((x1 + x2) / 2, (label_y if label_y is not None else y - 11), value, accent)

        def vdim(x, y1, y2, value, label_x=None):
            painter.setPen(QPen(accent, 1.1))
            painter.drawLine(QPointF(x, y1), QPointF(x, y2))
            for y in (y1, y2):
                painter.drawLine(QPointF(x - 3, y), QPointF(x + 3, y))
            text_center((label_x if label_x is not None else x + 12), (y1 + y2) / 2, value, accent)

        # Top view: body, six pads, dimensions L / W / e / X / Y / N
        body = QRectF(104, 34, 96, 68)
        painter.setPen(QPen(border, 1.2))
        painter.setBrush(body_fill)
        painter.drawRoundedRect(body, 7, 7)
        painter.setPen(QPen(accent, 1))
        painter.setBrush(pad_fill)
        for center_y in (46, 70, 94):
            painter.drawRoundedRect(QRectF(76, center_y - 5, 28, 10), 2, 2)
            painter.drawRoundedRect(QRectF(200, center_y - 5, 28, 10), 2, 2)
        hdim(104, 200, 20, 'L', 10)
        vdim(60, 34, 102, 'W', 46)
        vdim(236, 46, 70, 'e', 248)
        vdim(262, 41, 99, 'Y', 275)
        hdim(76, 228, 116, 'X', 130)
        painter.setPen(QPen(accent, 1))
        painter.drawLine(QPointF(236, 25), QPointF(216, 41))
        text_center(244, 20, 'N', accent)

        # Side view: body height H
        painter.setPen(QPen(border, 1.2))
        painter.setBrush(body_fill)
        painter.drawRoundedRect(QRectF(309, 38, 82, 32), 5, 5)
        painter.setPen(QPen(accent, 1.4))
        painter.drawLine(QPointF(309, 58), QPointF(298, 58))
        painter.drawLine(QPointF(298, 58), QPointF(298, 67))
        painter.drawLine(QPointF(391, 58), QPointF(402, 58))
        painter.drawLine(QPointF(402, 58), QPointF(402, 67))
        vdim(406, 38, 70, 'H', 418)

        # Single pad detail: shorter side b and longer side l
        painter.setPen(QPen(accent, 1))
        painter.setBrush(pad_fill)
        painter.drawRoundedRect(QRectF(328, 102, 58, 24), 3, 3)
        hdim(328, 386, 136, 'l', 148)
        vdim(316, 102, 126, 'b', 305)

        # Subtle separator between top view and details
        painter.setPen(QPen(border, 1, Qt.DotLine))
        painter.drawLine(QPointF(293, 30), QPointF(293, 132))
        painter.end()


class ResizeHandle(QWidget):
    """Border grip for resizing the frameless dialog like a native window."""

    def __init__(self, edges, cursor, parent=None):
        super().__init__(parent)
        self.edges = edges
        self.setCursor(cursor)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and handle.startSystemResize(self.edges):
                event.accept()
                return
        super().mousePressEvent(event)


class DatasheetExtractWorker(QThread):
    pdf_ready = Signal(str, object)
    loaded = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, part, refresh=False, parent=None):
        super().__init__(parent)
        self.part, self.refresh = part, refresh
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='datasheet', part=safe_part(part), viewer='baseline_extract')

    @contextual
    def run(self):
        try:
            def report_pdf(payload):
                if not self.cancelled.is_set():
                    self.pdf_ready.emit(self.part, payload)

            result = extract_datasheet_candidates(self.part, self.cancelled, refresh=self.refresh,
                                                  pdf_ready=report_pdf)
            if self.cancelled.is_set():
                return
            self.loaded.emit(self.part, result)
        except Cancelled:
            log_event('INFO', 'datasheet.extract_cancelled')
        except Exception as exc:
            if self.cancelled.is_set():
                return
            record_error(exc, 'datasheet.extract_failed', part=safe_part(self.part))
            self.failed.emit(self.part, str(exc))


class ReviewHeader(QFrame):
    def __init__(self, owner):
        super().__init__(owner)
        self.setObjectName('reviewHeader')

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
            event.accept()
            return
        super().mousePressEvent(event)


class DatasheetReviewDialog(QDialog):
    saved = Signal(str, object)
    cleared = Signal(str)

    def initialize_page(self, owner):
        # The review stays a standalone popup instead of an embedded page.
        self._page_owner = owner
        self._page_host = None
        self._page_finished = False

    def __init__(self, part, parent=None):
        super().__init__(parent)
        self.part = (part or '').upper()
        self.extraction = None
        self.baseline = load_baseline(self.part)
        self.worker = None
        self.spin_fields = {}
        self.evidence_buttons = {}
        self.evidence_labels = {}
        self._evidence_pages = {}
        self._loading_values = False
        self._dirty = False
        self._apply_candidates = False
        self._shutting_down = False
        self._badge_state = 'unchecked'
        self._positioned = False
        self.setObjectName('datasheetReviewDialog')
        self.setWindowTitle(ui_message('手册核对 · {0}', self.part))
        self.setWindowModality(Qt.WindowModal)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_StyledBackground, True)
        screen = parent.screen() if parent is not None and hasattr(parent, 'screen') else None
        available = (screen or QApplication.primaryScreen()).availableGeometry()
        width = min(1280, max(900, available.width() - 120))
        height = min(860, max(620, available.height() - 120))
        width = min(width, max(760, available.width() - 40))
        height = min(height, max(540, available.height() - 40))
        self.resize(width, height)
        self.setMinimumSize(min(860, max(720, available.width() - 80)),
                            min(560, max(480, available.height() - 80)))

        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)
        surface_frame = QFrame()
        surface_frame.setObjectName('reviewSurface')
        inner = QVBoxLayout(surface_frame)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(0)
        root.addWidget(surface_frame)

        header = ReviewHeader(self)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(18, 6, 0, 6)
        header_layout.setSpacing(10)
        self.header_title = QLabel(ui_message('手册核对 · {0}', self.part))
        self.header_title.setObjectName('reviewTitle')
        header_layout.addWidget(self.header_title)
        self.state_badge = QLabel('')
        self.state_badge.setObjectName('checkChip')
        self.state_badge.setAlignment(Qt.AlignCenter)
        self.state_badge.setFixedHeight(24)
        header_layout.addWidget(self.state_badge, 0, Qt.AlignVCenter)
        header_layout.addStretch(1)
        self.close_button = WindowButton('close', '关闭', header)
        self.close_button.clicked.connect(self.reject)
        header_layout.addWidget(self.close_button)
        inner.addWidget(header)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 10, 16, 12)
        body_layout.setSpacing(8)
        subtitle = QLabel(ui_text('对照数据手册 PDF 人工确认尺寸，再与封装与 3D 模型比对；本地规则提取，不调用 AI'))
        subtitle.setObjectName('muted')
        subtitle.setWordWrap(True)
        body_layout.addWidget(subtitle)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)

        pdf_card, pdf_layout = surface()
        pdf_layout.setContentsMargins(10, 10, 10, 10)
        self.pdf = PdfPreview()
        self.pdf.external_button.hide()
        self.pdf.save_button.hide()
        self.pdf.begin_part(self.part)
        pdf_layout.addWidget(self.pdf, 1)
        splitter.addWidget(pdf_card)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 8, 0)
        content_layout.setSpacing(8)

        diagram_card, diagram_layout = surface()
        diagram_layout.setContentsMargins(12, 10, 12, 10)
        diagram_layout.setSpacing(4)
        diagram_title = QLabel(ui_text('参数示意'))
        diagram_title.setObjectName('reviewSectionTitle')
        diagram_layout.addWidget(diagram_title)
        self.diagram = ReviewDiagram()
        diagram_layout.addWidget(self.diagram)
        legend = QLabel(ui_text('示意：L/W = 本体长/宽，H = 本体高；e = 相邻焊盘中心最小间距；b/l = 单个焊盘的短边/长边；X/Y = 全部焊盘外沿总跨距；N = 焊盘/引脚数量。IC 与阻容感、二极管、晶体管等均使用本表，不适用项留空。'))
        legend.setObjectName('muted')
        legend.setWordWrap(True)
        diagram_layout.addWidget(legend)
        content_layout.addWidget(diagram_card)

        fields_card, fields_layout = surface()
        fields_layout.setContentsMargins(14, 12, 14, 12)
        fields_layout.setSpacing(6)
        steps = QLabel(ui_text('① 对照左侧 PDF 定位原文 ② 填写或确认尺寸 ③ 保存并重新核对'))
        steps.setObjectName('muted')
        steps.setWordWrap(True)
        fields_layout.addWidget(steps)
        hint = QLabel(ui_text('留空表示该项不作为核对基准；焊盘宽/长为单个焊盘的较短边/较长边中位数。'))
        hint.setObjectName('muted')
        hint.setWordWrap(True)
        fields_layout.addWidget(hint)
        for index, (key, title) in enumerate(ALL_FIELDS):
            if index:
                fields_layout.addWidget(self._divider())
            spin = OptionalSpinBox() if key in dict(INT_FIELDS) else OptionalDoubleSpinBox()
            spin.setAccessibleName(ui_text(title))
            spin.setMinimumWidth(104)
            spin.setMaximumWidth(136)
            spin.valueChanged.connect(self._mark_dirty)
            self.spin_fields[key] = spin
            fields_layout.addWidget(self._field_row(key, title, spin))

        fields_layout.addWidget(self._divider())
        self.tolerance_spin = QDoubleSpinBox()
        self.tolerance_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.tolerance_spin.setDecimals(2)
        self.tolerance_spin.setRange(MIN_TOLERANCE, MAX_TOLERANCE)
        self.tolerance_spin.setSingleStep(0.05)
        self.tolerance_spin.setValue(DEFAULT_TOLERANCE)
        self.tolerance_spin.setAccessibleName(ui_text('判定容差（mm）'))
        self.tolerance_spin.setToolTip(ui_text('超过容差提醒，超过 2 倍容差异常'))
        self.tolerance_spin.setMinimumWidth(104)
        self.tolerance_spin.setMaximumWidth(136)
        self.tolerance_spin.valueChanged.connect(self._mark_dirty)
        fields_layout.addWidget(self._field_row('tolerance', '判定容差（mm）', self.tolerance_spin,
                                                evidence=False))
        content_layout.addWidget(fields_card)

        note = QLabel(ui_text('说明：本页为本地确定性 PDF 文本规则提取与人工确认，不调用 AI，不保证自动识别覆盖所有封装；未确认时校对状态显示「手册核对 · 未核对」。'))
        note.setObjectName('muted')
        note.setWordWrap(True)
        content_layout.addWidget(note)
        content_layout.addStretch(1)
        self.content_scroll = scroll_page(content)
        right_layout.addWidget(self.content_scroll, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([600, 380])
        body_layout.addWidget(splitter, 1)

        self.confirm_bar = QFrame()
        self.confirm_bar.setObjectName('reviewConfirmBar')
        confirm_layout = QHBoxLayout(self.confirm_bar)
        confirm_layout.setContentsMargins(12, 7, 10, 7)
        confirm_layout.setSpacing(8)
        self.confirm_label = QLabel(ui_text('有未保存的核对修改，是否放弃？'))
        self.confirm_label.setWordWrap(True)
        confirm_layout.addWidget(self.confirm_label, 1)
        self.keep_button = QPushButton(ui_text('继续填写'))
        self.keep_button.setAutoDefault(False)
        self.keep_button.clicked.connect(self.confirm_bar.hide)
        confirm_layout.addWidget(self.keep_button)
        self.discard_button = QPushButton(ui_text('放弃修改并关闭'))
        self.discard_button.setProperty('variant', 'danger')
        self.discard_button.setAutoDefault(False)
        self.discard_button.clicked.connect(self._discard_and_close)
        confirm_layout.addWidget(self.discard_button)
        self.confirm_bar.hide()
        body_layout.addWidget(self.confirm_bar)

        self.status = QLabel('')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        body_layout.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 2, 0, 0)
        buttons.setSpacing(8)
        self.clear_button = QPushButton(ui_text('清除确认'))
        self.clear_button.setAutoDefault(False)
        self.clear_button.clicked.connect(self.clear_current)
        buttons.addWidget(self.clear_button)
        buttons.addStretch(1)
        self.extract_button = QPushButton(ui_text('提取 PDF 候选'))
        self.extract_button.setAutoDefault(False)
        self.extract_button.setToolTip(ui_text('重新从立创商城数据手册提取页面文本候选值；结果需要人工确认'))
        self.extract_button.clicked.connect(self.start_extract)
        buttons.addWidget(self.extract_button)
        self.cancel_button = QPushButton(ui_text('关闭'))
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        self.save_button = QPushButton(ui_text('保存并重新核对'))
        self.save_button.setObjectName('primary')
        self.save_button.clicked.connect(self.save_current)
        buttons.addWidget(self.save_button)
        body_layout.addLayout(buttons)
        inner.addWidget(body, 1)

        self._resize_handles = []
        for edges, shape in (
                (Qt.LeftEdge | Qt.TopEdge, Qt.SizeFDiagCursor),
                (Qt.RightEdge | Qt.TopEdge, Qt.SizeBDiagCursor),
                (Qt.LeftEdge | Qt.BottomEdge, Qt.SizeBDiagCursor),
                (Qt.RightEdge | Qt.BottomEdge, Qt.SizeFDiagCursor),
                (Qt.LeftEdge, Qt.SizeHorCursor),
                (Qt.RightEdge, Qt.SizeHorCursor),
                (Qt.TopEdge, Qt.SizeVerCursor),
                (Qt.BottomEdge, Qt.SizeVerCursor)):
            handle = ResizeHandle(edges, shape, self)
            handle.raise_()
            self._resize_handles.append((edges, handle))
        self._layout_resize_handles()
        self._load_existing()
        self._auto_start_timer = QTimer(self)
        self._auto_start_timer.setSingleShot(True)
        self._auto_start_timer.timeout.connect(self._auto_start)
        self._auto_start_timer.start(0)

    def showEvent(self, event):
        if not self._positioned:
            self._positioned = True
            self._center_on_parent()
        self._layout_resize_handles()
        super().showEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_resize_handles()

    def _layout_resize_handles(self):
        handles = getattr(self, '_resize_handles', None)
        if not handles:
            return
        margin = 5
        w, h = self.width(), self.height()
        rects = (
            (0, 0, margin, margin),
            (w - margin, 0, margin, margin),
            (0, h - margin, margin, margin),
            (w - margin, h - margin, margin, margin),
            (0, margin, margin, max(0, h - 2 * margin)),
            (w - margin, margin, margin, max(0, h - 2 * margin)),
            (margin, 0, max(0, w - 2 * margin), margin),
            (margin, h - margin, max(0, w - 2 * margin), margin),
        )
        for (_, handle), (x, y, rw, rh) in zip(handles, rects):
            handle.setGeometry(x, y, rw, rh)
            handle.raise_()

    def _center_on_parent(self):
        parent = self.parentWidget()
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        if parent is not None:
            frame = parent.frameGeometry()
            x = frame.x() + (frame.width() - self.width()) // 2
            y = frame.y() + (frame.height() - self.height()) // 2
        elif area is not None:
            x = area.x() + (area.width() - self.width()) // 2
            y = area.y() + (area.height() - self.height()) // 2
        else:
            x = y = 0
        if area is not None:
            x = max(area.left(), min(x, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)

    @staticmethod
    def _divider():
        divider = QFrame()
        divider.setObjectName('reviewFieldDivider')
        divider.setFixedHeight(1)
        return divider

    def _field_row(self, key, title, spin, *, evidence=True):
        container = QWidget()
        column = QVBoxLayout(container)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        line = QHBoxLayout()
        line.setSpacing(8)
        label = QLabel(ui_text(title))
        label.setObjectName('reviewFieldLabel')
        line.addWidget(label)
        line.addStretch(1)
        line.addWidget(spin)
        column.addLayout(line)
        evidence_line = QHBoxLayout()
        evidence_line.setSpacing(6)
        button = QPushButton('')
        button.setObjectName('evidenceLink')
        button.setAutoDefault(False)
        button.hide()
        evidence_line.addWidget(button, 0, Qt.AlignLeft)
        evidence_line.addStretch(1)
        column.addLayout(evidence_line)
        snippet = QLabel('')
        snippet.setObjectName('reviewSnippet')
        snippet.setWordWrap(True)
        snippet.hide()
        column.addWidget(snippet)
        if evidence:
            self.evidence_buttons[key] = button
            self.evidence_labels[key] = snippet
            button.clicked.connect(lambda checked=False, field=key: self.jump_to_evidence(field))
        return container

    def _set_badge(self, label_text, state):
        self._badge_state = state
        self.state_badge.setText(ui_text('● ') + label_text)
        self.state_badge.setProperty('state', state)
        self.state_badge.style().unpolish(self.state_badge)
        self.state_badge.style().polish(self.state_badge)
        self.state_badge.updateGeometry()

    def _load_existing(self):
        self._loading_values = True
        try:
            baseline = self.baseline
            if baseline is None:
                self._set_badge(ui_text('未核对'), 'unchecked')
                self.clear_button.setEnabled(False)
                self.status.setText(ui_text('尚未进行手册核对；正在加载数据手册与候选…'))
            else:
                self._set_badge(ui_text('已确认'), 'ok')
                self.clear_button.setEnabled(True)
                for key, spin in self.spin_fields.items():
                    value = getattr(baseline, key)
                    spin.setValue(0 if value is None else value)
                self.tolerance_spin.setValue(baseline.tolerance)
                pieces = [ui_message('已确认手册核对：{0} 个字段（判定容差 ±{1} mm）',
                                     baseline.field_count, baseline.tolerance)]
                if baseline.source_file:
                    pieces.append(ui_message('来源文件：{0}', baseline.source_file))
                if baseline.source_pages:
                    pieces.append(ui_message('来源页：{0}', '、'.join(str(page) for page in baseline.source_pages)))
                self.status.setText('\n'.join(pieces))
                for key, item in (baseline.evidence or {}).items():
                    if key not in self.spin_fields or not isinstance(item, dict):
                        continue
                    self._show_evidence(key, getattr(baseline, key, None), item.get('page'),
                                        item.get('snippet', ''), saved=True)
        finally:
            self._loading_values = False
            self._dirty = False

    def _show_evidence(self, key, value, page, snippet, *, saved=False):
        button = self.evidence_buttons.get(key)
        label = self.evidence_labels.get(key)
        if button is None or label is None:
            return
        if isinstance(page, int) and not isinstance(page, bool) and page > 0:
            self._evidence_pages[key] = page
            if saved:
                text = ui_message('第 {0} 页 →', page)
            else:
                text = ui_message('候选 {0} · 第 {1} 页', self._format_value(key, value), page)
            button.setText(text)
            button.setAccessibleName(text)
            button.setToolTip(ui_text('点击跳转到 PDF 对应页'))
            button.show()
        else:
            self._evidence_pages.pop(key, None)
            button.hide()
        if snippet:
            label.setText(ui_message('原文：{0}', snippet))
            label.show()
        else:
            label.setText('')
            label.hide()

    def jump_to_evidence(self, key):
        page = self._evidence_pages.get(key)
        if not page:
            return
        if self.pdf.show_page(page - 1):
            log_event('INFO', 'datasheet.evidence_page_opened', part=safe_part(self.part), page=int(page))
            return
        self.status.setText(ui_text('数据手册尚未加载，无法跳转页码。'))

    def _mark_dirty(self, *_):
        if self._loading_values:
            return
        self._dirty = True
        if self.confirm_bar.isVisible():
            self.confirm_bar.hide()

    def _set_busy(self, busy):
        self.extract_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy)
        self.clear_button.setEnabled(not busy and self.baseline is not None)
        if busy:
            self.status.setText(ui_text('正在获取并解析 PDF 文本…'))
            self._set_badge(ui_text('核对中'), 'pending')

    def _auto_start(self):
        if self._shutting_down or self.worker is not None:
            return
        self._begin_extract(self.baseline is None)

    def start_extract(self):
        self._auto_start_timer.stop()
        self._begin_extract(True)

    def _begin_extract(self, apply_candidates):
        if self.worker is not None:
            return
        self._apply_candidates = bool(apply_candidates)
        self._set_busy(True)
        worker = DatasheetExtractWorker(self.part, parent=self)
        self.worker = worker
        worker.pdf_ready.connect(self._pdf_ready)
        worker.loaded.connect(self._extract_loaded)
        worker.failed.connect(self._extract_failed)
        worker.finished.connect(self._extract_finished)
        worker.start()

    def _pdf_ready(self, part, payload):
        if part != self.part or self._shutting_down:
            return
        self.pdf.show_result(self.part, payload)

    def _extract_loaded(self, part, result):
        if part != self.part or self._shutting_down:
            return
        self.extraction = result if isinstance(result, dict) else {}
        candidates = self.extraction.get('candidates') or {}
        files = self.extraction.get('files') or []
        if files:
            self.pdf.show_result(self.part, {'title': self.extraction.get('title') or self.part,
                                             'files': files})
        elif self.pdf.document is None:
            self.pdf.show_error(ui_text('未加载到数据手册 PDF'))
        self._loading_values = True
        try:
            for key, item in candidates.items():
                if not isinstance(item, dict):
                    continue
                value = item.get('value')
                spin = self.spin_fields.get(key)
                if spin is not None and value is not None and self._apply_candidates:
                    spin.setValue(value)
                self._show_evidence(key, value, item.get('page'), item.get('snippet', ''))
        finally:
            self._loading_values = False
        ambiguous = bool(self.extraction.get('ambiguous_packages'))
        if ambiguous:
            self.status.setText(ui_message('已解析 {0} 页，文档包含多个封装版本，请人工填写当前封装尺寸。',
                                           self.extraction.get('pages', 0)))
        elif candidates:
            self.status.setText(ui_message('已解析 {0} 页，找到 {1} 个候选字段；请人工核对后保存。',
                                           self.extraction.get('pages', 0), len(candidates)))
        else:
            self.status.setText(ui_message('已解析 {0} 页，未识别到候选字段；请对照 PDF 手动填写。',
                                           self.extraction.get('pages', 0)))
        if self.baseline is not None and not self._apply_candidates:
            self._set_badge(ui_text('已确认'), 'ok')
        else:
            self._set_badge(ui_text('待确认'), 'warning')
        log_event('INFO', 'datasheet.baseline_candidates_viewed', part=safe_part(self.part),
                  pages=int(self.extraction.get('pages', 0) or 0), candidates=len(candidates))

    def _extract_failed(self, part, message):
        if part != self.part or self._shutting_down:
            return
        self.extraction = None
        self.status.setText(ui_message('提取失败：{0}', message))
        if self.pdf.document is None:
            self.pdf.show_error(ui_message('提取失败：{0}', message))
        if self.baseline is None:
            self._set_badge(ui_text('未核对'), 'unchecked')
        else:
            self._set_badge(ui_text('已确认'), 'ok')

    def _extract_finished(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.deleteLater()
        if self._shutting_down:
            return
        self._set_busy(False)
        if self._badge_state == 'pending':
            if self.baseline is None:
                self._set_badge(ui_text('未核对'), 'unchecked')
            else:
                self._set_badge(ui_text('已确认'), 'ok')

    @staticmethod
    def _format_value(key, value):
        if value is None or value == '':
            return '—'
        if key == 'pad_count':
            return str(int(value))
        return f'{float(value):.2f}'.rstrip('0').rstrip('.')

    def collect_baseline(self):
        values = {'part': self.part}
        for key, spin in self.spin_fields.items():
            value = spin.value()
            values[key] = None if not value else value
        values['tolerance'] = self.tolerance_spin.value()
        candidates = (self.extraction or {}).get('candidates') or {}
        evidence = {}
        for key, item in candidates.items():
            if not isinstance(item, dict) or key not in self.spin_fields:
                continue
            chosen = values.get(key)
            candidate = item.get('value')
            if chosen is None or candidate is None:
                continue
            if abs(float(chosen) - float(candidate)) <= 1e-9:
                evidence[key] = {'page': item.get('page'), 'snippet': item.get('snippet')}
        if self.extraction:
            values['source_file'] = self.extraction.get('source_file', '')
            values['source_sha256'] = self.extraction.get('source_sha256', '')
            pages = sorted({int(item['page']) for item in evidence.values()
                            if isinstance(item.get('page'), int) and item['page'] > 0})
            values['source_pages'] = pages
            values['evidence'] = evidence
        elif self.baseline is not None:
            values['source_file'] = self.baseline.source_file
            values['source_sha256'] = self.baseline.source_sha256
            values['source_pages'] = self.baseline.source_pages
            values['evidence'] = {}
        return DatasheetBaseline.from_mapping(values)

    def save_current(self):
        baseline = self.collect_baseline()
        if not baseline.has_any_fields:
            self.status.setText(ui_text('请至少填写一个数据手册字段后再保存。'))
            return False
        try:
            stored = save_baseline(baseline)
        except Exception as exc:
            self.status.setText(ui_message('保存失败：{0}', exc))
            return False
        self.baseline = stored
        self._dirty = False
        self.status.setText(ui_text('已保存并重新核对。'))
        self.saved.emit(self.part, stored)
        self.accept()
        return True

    def clear_current(self):
        try:
            clear_baseline(self.part)
        except Exception as exc:
            self.status.setText(ui_message('清除失败：{0}', exc))
            return False
        self.baseline = None
        self.extraction = None
        self._loading_values = True
        try:
            for spin in self.spin_fields.values():
                spin.setValue(0)
            self.tolerance_spin.setValue(DEFAULT_TOLERANCE)
        finally:
            self._loading_values = False
        for key in list(self.evidence_buttons):
            self._evidence_pages.pop(key, None)
        self._dirty = False
        self.cleared.emit(self.part)
        self.accept()
        return True

    def _discard_and_close(self):
        self._dirty = False
        self.confirm_bar.hide()
        super().reject()

    def reject(self):
        if self._dirty and self.isVisible():
            self.confirm_bar.show()
            return
        self._dirty = False
        super().reject()

    def accept(self):
        self._dirty = False
        super().accept()

    def force_close(self):
        self._dirty = False
        self.confirm_bar.hide()
        super().reject()

    def _shutdown_worker(self):
        self._shutting_down = True
        self._auto_start_timer.stop()
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.cancelled.set()
            worker.wait(5000)
            worker.deleteLater()

    def done(self, result):
        self._shutdown_worker()
        self.pdf.clear()
        super().done(result)

    def closeEvent(self, event):
        if self._dirty and self.isVisible():
            event.ignore()
            self.confirm_bar.show()
            return
        self._dirty = False
        super().closeEvent(event)
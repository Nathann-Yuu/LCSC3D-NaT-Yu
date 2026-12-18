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
                                        PACKAGE_TYPE_LABELS, DatasheetBaseline, classify_package_type)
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
    ('hole_diameter', '焊盘内孔直径 d（mm）'),
    ('pad_span_x', '焊盘外沿跨距 X（mm）'),
    ('pad_span_y', '焊盘外沿跨距 Y（mm）'),
)
INT_FIELDS = (('pad_count', '焊盘/引脚数量'),)
ALL_FIELDS = DOUBLE_FIELDS + INT_FIELDS
DEFAULT_FIELD_TITLES = dict(ALL_FIELDS)
TYPE_FIELD_TITLES = {
    'bga': {
        'pitch': '锡球间距 e（mm）',
        'pad_width': '焊盘/锡球宽 b（mm，圆形取直径）',
        'pad_length': '焊盘/锡球长 l（mm，圆形 b=l）',
        'pad_count': '焊盘/锡球数量',
    },
    'through_hole': {
        'pitch': '引脚间距 e（mm）',
        'pad_width': '焊盘宽 b（mm，圆形取外径）',
        'pad_length': '焊盘长 l（mm，圆形 b=l）',
        'hole_diameter': '焊盘内孔直径 d（mm）',
        'pad_count': '引脚/焊盘数量',
    },
    'chip': {
        'pitch': '焊盘中心距 e（mm）',
        'pad_width': '焊盘宽 b（mm，较短边）',
        'pad_length': '焊盘长 l（mm，较长边）',
    },
}
DIAGRAM_LEGENDS = {
    'generic': '示意：L/W = 本体长/宽，H = 本体高；e = 相邻焊盘中心最小间距；b/l = 单个焊盘的短边/长边；d = 插件焊盘内孔直径；X/Y = 全部焊盘外沿总跨距；N = 焊盘/引脚数量。未识别到具体封装类型时使用此通用示意，不适用项留空。',
    'bga': '示意（BGA / 栅格阵列）：L/W = 本体长/宽，H = 本体高；e = 相邻锡球中心间距；b/l = 锡球或焊盘直径（圆形时 b = l）；X/Y = 最外锡球/焊盘外沿总跨距；N = 锡球/焊盘数量。',
    'through_hole': '示意（插件 / 通孔封装）：L/W = 本体长/宽，H = 本体高；e = 相邻引脚中心最小间距；b/l = 单个焊盘（铜环）外径，圆形焊盘 b = l；d = 焊盘内孔直径（钻孔）；X/Y = 最外引脚焊盘外沿总跨距；N = 引脚/焊盘数量。',
    'quad': '示意（四边引脚 IC）：L/W = 本体长/宽，H = 本体高；e = 相邻焊盘中心最小间距；b/l = 单个焊盘的短边/长边；X/Y = 全部焊盘外沿总跨距；N = 焊盘/引脚数量。',
    'dual': '示意（双边引脚 IC）：L/W = 本体长/宽，H = 本体高；e = 相邻焊盘中心最小间距；b/l = 单个焊盘的短边/长边；X/Y = 全部焊盘外沿总跨距；N = 焊盘/引脚数量。',
    'chip': '示意（片式阻容感 / 二极管等两端封装）：L/W = 本体长/宽，H = 本体高；e = 两个焊盘中心间距；b/l = 单个焊盘的短边/长边；X/Y = 两焊盘外沿总跨距；N = 焊盘/引脚数量。',
}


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
    """Package-aware schematic mapping the review fields to dimensions."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.package_type = 'generic'
        self.setMinimumHeight(158)
        self.setMaximumHeight(184)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(ui_text('参数示意图'))
        theme_manager().changed.connect(self.update)

    def set_package_type(self, package_type):
        value = package_type if package_type in PACKAGE_TYPE_LABELS else 'generic'
        if value != self.package_type:
            self.package_type = value
            self.update()

    def paintEvent(self, event):
        tokens = theme_manager().tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.width(), self.height()
        scale = min(width / 430.0, height / 168.0)
        painter.translate((width - 430 * scale) / 2, (height - 168 * scale) / 2)
        painter.scale(scale, scale)
        ink = QColor(tokens['text'])
        muted = QColor(tokens['muted'])
        border = QColor(tokens['border'])
        accent = QColor(tokens['accent_ink'])
        pad_fill = QColor(tokens['accent'])
        pad_fill.setAlpha(185)
        body_fill = QColor(tokens['field'])
        bg_fill = QColor(tokens['bg'])
        font = painter.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)

        def text_center(x, y, value, color=None):
            painter.setPen(QPen(color or ink))
            painter.drawText(QRectF(x - 14, y - 8, 28, 16), Qt.AlignCenter, value)

        def hdim(x1, x2, y, value, label_y=None, arrow=True):
            painter.setPen(QPen(accent, 1.1))
            painter.drawLine(QPointF(x1, y), QPointF(x2, y))
            if arrow:
                for x in (x1, x2):
                    painter.drawLine(QPointF(x, y - 3), QPointF(x, y + 3))
            text_center((x1 + x2) / 2, (label_y if label_y is not None else y - 11), value, accent)

        def vdim(x, y1, y2, value, label_x=None, arrow=True):
            painter.setPen(QPen(accent, 1.1))
            painter.drawLine(QPointF(x, y1), QPointF(x, y2))
            if arrow:
                for y in (y1, y2):
                    painter.drawLine(QPointF(x - 3, y), QPointF(x + 3, y))
            text_center((label_x if label_x is not None else x + 12), (y1 + y2) / 2, value, accent)

        def body_rect(x, y, w, h, radius=7):
            painter.setPen(QPen(border, 1.2))
            painter.setBrush(body_fill)
            painter.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

        def smd_pad(x, y, w, h, radius=2):
            painter.setPen(QPen(accent, 1))
            painter.setBrush(pad_fill)
            painter.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

        def circle_pad(cx, cy, outer, hole=0):
            painter.setPen(QPen(accent, 1))
            painter.setBrush(pad_fill)
            painter.drawEllipse(QPointF(cx, cy), outer, outer)
            if hole:
                painter.setBrush(bg_fill)
                painter.drawEllipse(QPointF(cx, cy), hole, hole)

        def side_view():
            body_rect(309, 38, 82, 32, 5)
            painter.setPen(QPen(accent, 1.4))
            painter.drawLine(QPointF(309, 58), QPointF(298, 58))
            painter.drawLine(QPointF(298, 58), QPointF(298, 67))
            painter.drawLine(QPointF(391, 58), QPointF(402, 58))
            painter.drawLine(QPointF(402, 58), QPointF(402, 67))
            vdim(406, 38, 70, 'H', 418)

        def bga_side_view():
            body_rect(309, 38, 82, 26, 5)
            painter.setPen(QPen(accent, 1))
            painter.setBrush(pad_fill)
            for cx in (323, 344, 365, 386):
                painter.drawEllipse(QPointF(cx, 69), 5, 5)
            vdim(406, 38, 74, 'H', 418)

        def separator():
            painter.setPen(QPen(border, 1, Qt.DotLine))
            painter.drawLine(QPointF(293, 30), QPointF(293, 134))

        def pad_detail():
            smd_pad(328, 102, 58, 24, 3)
            hdim(328, 386, 140, 'l', 152)
            vdim(316, 102, 126, 'b', 304)

        def circle_detail(hole=7):
            circle_pad(357, 114, 17, hole)
            if hole:
                detail_font = painter.font()
                detail_font.setPixelSize(9)
                painter.setFont(detail_font)
                text_center(357, 114, 'd', accent)
                detail_font.setPixelSize(11)
                painter.setFont(detail_font)
            hdim(340, 374, 144, 'l', 156)
            vdim(326, 97, 131, 'b', 312)

        def paint_generic():
            body_rect(104, 34, 96, 68)
            for center_y in (46, 70, 94):
                smd_pad(76, center_y - 5, 28, 10)
                smd_pad(200, center_y - 5, 28, 10)
            hdim(104, 200, 20, 'L', 10)
            vdim(60, 34, 102, 'W', 46)
            vdim(236, 46, 70, 'e', 250)
            vdim(262, 41, 99, 'Y', 277)
            hdim(76, 228, 118, 'X', 131)
            painter.setPen(QPen(accent, 1))
            painter.drawLine(QPointF(236, 25), QPointF(216, 41))
            text_center(244, 20, 'N', accent)
            side_view()
            pad_detail()
            separator()

        def paint_dual():
            body_rect(108, 40, 88, 68)
            for center_y in (49, 65, 81, 97):
                smd_pad(78, center_y - 4.5, 28, 9)
                smd_pad(198, center_y - 4.5, 28, 9)
            hdim(108, 196, 22, 'L', 12)
            vdim(64, 40, 108, 'W', 50)
            vdim(232, 49, 65, 'e', 244)
            vdim(262, 44.5, 101.5, 'Y', 276)
            hdim(78, 226, 126, 'X', 139)
            painter.setPen(QPen(accent, 1))
            painter.drawLine(QPointF(234, 27), QPointF(214, 45))
            text_center(242, 21, 'N', accent)
            side_view()
            pad_detail()
            separator()

        def paint_quad():
            body_rect(114, 46, 72, 58)
            for center_x in (130, 150, 170):
                smd_pad(center_x - 4.5, 28, 9, 16)
                smd_pad(center_x - 4.5, 106, 9, 16)
            for center_y in (60, 75, 90):
                smd_pad(96, center_y - 4.5, 16, 9)
                smd_pad(188, center_y - 4.5, 16, 9)
            hdim(114, 186, 20, 'L', 11)
            vdim(92, 46, 104, 'W', 78)
            vdim(212, 60, 75, 'e', 224)
            vdim(246, 28, 122, 'Y', 260)
            hdim(96, 204, 138, 'X', 150)
            painter.setPen(QPen(accent, 1))
            painter.drawLine(QPointF(208, 18), QPointF(190, 30))
            text_center(216, 14, 'N', accent)
            side_view()
            pad_detail()
            separator()

        def paint_bga():
            body_rect(112, 38, 92, 66)
            for row, cy in enumerate((47, 63, 79, 95)):
                for col, cx in enumerate((131, 149, 167, 185)):
                    circle_pad(cx, cy, 4.2)
                    if row == 0 and col == 0:
                        painter.setPen(QPen(ink, 1.1))
                        painter.setBrush(Qt.NoBrush)
                        painter.drawEllipse(QPointF(cx, cy), 6.3, 6.3)
            hdim(112, 204, 20, 'L', 11)
            vdim(98, 38, 104, 'W', 82)
            vdim(210, 47, 63, 'e', 222)
            vdim(240, 42.8, 99.2, 'Y', 254)
            hdim(126.8, 189.2, 122, 'X', 134)
            painter.setPen(QPen(accent, 1))
            painter.drawLine(QPointF(212, 24), QPointF(189, 43))
            text_center(220, 19, 'N', accent)
            bga_side_view()
            circle_detail(hole=0)
            separator()

        def paint_through_hole():
            body_rect(108, 40, 88, 56)
            for cx in (122, 144, 166, 188):
                circle_pad(cx, 40, 7.5, 3)
                circle_pad(cx, 96, 7.5, 3)
            hdim(108, 196, 18, 'L', 9)
            vdim(94, 40, 96, 'W', 78)
            hdim(122, 144, 116, 'e', 105)
            hdim(114.5, 195.5, 138, 'X', 127)
            vdim(212, 32.5, 103.5, 'Y', 226)
            painter.setPen(QPen(accent, 1))
            painter.drawLine(QPointF(208, 20), QPointF(188, 34))
            text_center(218, 15, 'N', accent)
            side_view()
            circle_detail()
            separator()

        def paint_chip():
            body_rect(128, 44, 46, 48, 5)
            smd_pad(92, 50, 30, 36, 3)
            smd_pad(180, 50, 30, 36, 3)
            hdim(128, 174, 22, 'L', 12)
            vdim(84, 44, 92, 'W', 70)
            hdim(107, 195, 130, 'e', 142)
            hdim(92, 210, 112, 'X', 122)
            vdim(224, 50, 86, 'Y', 238)
            painter.setPen(QPen(accent, 1))
            painter.drawLine(QPointF(222, 30), QPointF(196, 52))
            text_center(230, 24, 'N', accent)
            side_view()
            pad_detail()
            separator()

        painters = {
            'generic': paint_generic, 'dual': paint_dual, 'quad': paint_quad,
            'bga': paint_bga, 'through_hole': paint_through_hole, 'chip': paint_chip,
        }
        painters.get(self.package_type, paint_generic)()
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

    def __init__(self, part, parent=None, *, package='', package_type=''):
        super().__init__(parent)
        self.part = (part or '').upper()
        self.package_name = ' '.join(package.split())[:160] if isinstance(package, str) else ''
        self.package_type = (package_type if package_type in PACKAGE_TYPE_LABELS
                             else classify_package_type(self.package_name))
        self.extraction = None
        self.baseline = load_baseline(self.part)
        self.worker = None
        self.spin_fields = {}
        self.field_labels = {}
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
        header_layout.setContentsMargins(18, 0, 0, 0)
        header_layout.setSpacing(10)
        self.header_title = QLabel(ui_message('手册核对 · {0}', self.part))
        self.header_title.setObjectName('reviewTitle')
        header_layout.addWidget(self.header_title, 0, Qt.AlignVCenter)
        self.state_badge = QLabel('')
        self.state_badge.setObjectName('checkChip')
        self.state_badge.setAlignment(Qt.AlignCenter)
        self.state_badge.setFixedHeight(24)
        header_layout.addWidget(self.state_badge, 0, Qt.AlignVCenter)
        header_layout.addStretch(1)
        self.close_button = WindowButton('close', '关闭', header)
        self.close_button.setFixedWidth(46)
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
        self.package_label = QLabel('')
        self.package_label.setObjectName('muted')
        self.package_label.setWordWrap(True)
        diagram_layout.addWidget(self.package_label)
        self.diagram = ReviewDiagram()
        diagram_layout.addWidget(self.diagram)
        self.legend_label = QLabel('')
        self.legend_label.setObjectName('muted')
        self.legend_label.setWordWrap(True)
        diagram_layout.addWidget(self.legend_label)
        content_layout.addWidget(diagram_card)

        fields_card, fields_layout = surface()
        fields_layout.setContentsMargins(14, 12, 14, 12)
        fields_layout.setSpacing(6)
        steps = QLabel(ui_text('① 对照左侧 PDF 定位原文 ② 填写或确认尺寸 ③ 保存并重新核对'))
        steps.setObjectName('muted')
        steps.setWordWrap(True)
        fields_layout.addWidget(steps)
        hint = QLabel(ui_text('留空表示该项不作为核对基准；焊盘宽/长为单个焊盘的较短边/较长边中位数，内孔直径取钻孔中位数。'))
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

        self._apply_package_type()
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
        self.field_labels[key] = label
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

    def _apply_package_type(self):
        kind = self.package_type if self.package_type in PACKAGE_TYPE_LABELS else 'generic'
        self.package_type = kind
        self.diagram.set_package_type(kind)
        self.legend_label.setText(ui_text(DIAGRAM_LEGENDS[kind]))
        caption = ui_message('封装类型：{0}', ui_text(PACKAGE_TYPE_LABELS[kind]))
        if self.package_name:
            short = self.package_name if len(self.package_name) <= 36 else self.package_name[:34] + '…'
            caption += ui_message(' · 当前封装：{0}', short)
        self.package_label.setText(caption)
        self.package_label.setToolTip(self.package_name)
        titles = dict(DEFAULT_FIELD_TITLES)
        titles.update(TYPE_FIELD_TITLES.get(kind, {}))
        for key, label in self.field_labels.items():
            if key in titles:
                label.setText(ui_text(titles[key]))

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
        package = self.extraction.get('package')
        if isinstance(package, str) and package.strip() and not self.package_name:
            self.package_name = ' '.join(package.split())[:160]
        package_type = self.extraction.get('package_type')
        packages = self.extraction.get('packages') or []
        explicit_type = classify_package_type(self.package_name) if self.package_name else ''
        if explicit_type and explicit_type != 'generic':
            kind = explicit_type
        elif package_type in PACKAGE_TYPE_LABELS and package_type != 'generic':
            kind = package_type
        else:
            kind = classify_package_type(self.package_name, packages)
            if kind == 'generic' and package_type in PACKAGE_TYPE_LABELS:
                kind = package_type
        self.package_type = kind if kind in PACKAGE_TYPE_LABELS else 'generic'
        self._apply_package_type()
        candidates = self.extraction.get('candidates') or {}
        files = self.extraction.get('files') or []
        if files:
            self.pdf.show_result(self.part, {'title': self.extraction.get('title') or self.part,
                                             'files': files})
        elif self.pdf.document is None:
            self.pdf.show_error(ui_text('未加载到数据手册 PDF'))
        self._loading_values = True
        try:
            if self._apply_candidates:
                for key in list(self.evidence_buttons):
                    self._evidence_pages.pop(key, None)
                    self.evidence_buttons[key].setText('')
                    self.evidence_buttons[key].hide()
                    self.evidence_labels[key].setText('')
                    self.evidence_labels[key].hide()
                for spin in self.spin_fields.values():
                    spin.setValue(0)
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
        mismatches = []
        for key, item in candidates.items():
            if not isinstance(item, dict) or key not in self.spin_fields:
                continue
            value = item.get('value')
            current = self.spin_fields[key].value()
            if value is not None and current and abs(float(current) - float(value)) > 1e-9:
                mismatches.append(key)
        if ambiguous:
            self.status.setText(ui_message('已解析 {0} 页，文档包含多个封装版本，请人工填写当前封装尺寸。',
                                           self.extraction.get('pages', 0)))
        elif self.baseline is not None and not self._apply_candidates and mismatches:
            self.status.setText(ui_message(
                '已解析 {0} 页，找到 {1} 个候选字段，其中 {2} 项与当前确认值不同；可点击「提取 PDF 候选」重新填入并核对。',
                self.extraction.get('pages', 0), len(candidates), len(mismatches)))
        elif candidates:
            self.status.setText(ui_message('已解析 {0} 页，找到 {1} 个候选字段；请人工核对后保存。',
                                           self.extraction.get('pages', 0), len(candidates)))
        else:
            self.status.setText(ui_message('已解析 {0} 页，未识别到候选字段；请对照 PDF 手动填写。',
                                           self.extraction.get('pages', 0)))
        if self.baseline is not None and not self._apply_candidates and not mismatches:
            self._set_badge(ui_text('已确认'), 'ok')
        else:
            self._set_badge(ui_text('待确认'), 'warning')
        log_event('INFO', 'datasheet.baseline_candidates_viewed', part=safe_part(self.part),
                  pages=int(self.extraction.get('pages', 0) or 0), candidates=len(candidates),
                  mismatches=len(mismatches))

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
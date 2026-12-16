"""Paint readable product introductions without creating a widget per row."""
from collections import OrderedDict
from html import escape
from PySide6.QtCore import Qt, QRectF, QPointF, QSize, QEvent, QPersistentModelIndex
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTextLayout, QTextOption, QGuiApplication
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QStyledItemDelegate, QStyle,
                               QStyleOptionViewItem, QVBoxLayout, QWidget, QGraphicsDropShadowEffect)

from lcsc3d.core.i18n import text as tr, render
from lcsc3d.ui.app_theme import theme_manager

SUMMARY_ROLE = Qt.UserRole + 20
SUMMARY_NOTE_ROLE = Qt.UserRole + 21
SUMMARY_TOOLTIP_WIDTH = 520
SUMMARY_POPUP_MIN_WIDTH = 200
SUMMARY_POPUP_PADDING_X = 16
SUMMARY_POPUP_PADDING_Y = 14
SUMMARY_POPUP_BORDER = 1
SUMMARY_POPUP_SHADOW = 12


def summary_lines(product):
    title = product.get('title') or product.get('part') or product.get('code') or '—'
    if product.get('purchase_status') == 'unavailable':
        title = render(tr('已停售 · ')) + title
    metadata = ' · '.join(str(product[key]) for key in ('manufacturer', 'package', 'category') if product.get(key))
    if product.get('group_name'):
        metadata = (metadata + ' · ' if metadata else '') + str(product['group_name'])
    description = product.get('description') or product.get('name') or ''
    if description == product.get('title'):
        description = ''
    parameters = ' · '.join(f'{key}: {value}' for key, value in (product.get('parameters') or [])[:4] if key and value)
    return str(title), metadata, str(description or render(tr('暂无商品简介'))), parameters


def summary_tooltip(product, note='', width=SUMMARY_TOOLTIP_WIDTH):
    # A fixed-width table makes long CJK descriptions wrap instead of
    # expanding the native tooltip to the full paragraph width.
    title, metadata, description, parameters = summary_lines(product)
    blocks = [f'<p style="margin:0 0 4px 0"><b>{escape(title).replace(chr(10), "<br>")}</b></p>']
    for line in (metadata, description, parameters, note):
        if line:
            blocks.append(f'<p style="margin:0 0 4px 0">{escape(str(line)).replace(chr(10), "<br>")}</p>')
    return ('<html><body><table width="' + str(int(width)) + '" cellspacing="0" cellpadding="0" '
            'border="0"><tr><td>' + ''.join(blocks) + '</td></tr></table></body></html>')


def set_product_summary(item, product, note=''):
    # Retain full data in a role and a plain fallback tooltip; the table
    # delegate shows the styled preview without relying on native QToolTip.
    item.setData(SUMMARY_ROLE, {key: product[key] for key in (
        'title', 'part', 'code', 'manufacturer', 'package', 'category', 'description', 'name',
        'parameters', 'purchase_status', 'group_name') if key in product})
    item.setData(SUMMARY_NOTE_ROLE, str(note))
    item.setToolTip(summary_tooltip(product, note))


class ProductSummaryPopup(QWidget):
    """Styled product preview card with adaptive width up to a fixed maximum."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.ToolTip | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SUMMARY_POPUP_SHADOW, SUMMARY_POPUP_SHADOW,
                                 SUMMARY_POPUP_SHADOW, SUMMARY_POPUP_SHADOW)
        outer.setSpacing(0)
        self.card = QFrame(self)
        self.card.setObjectName('productSummaryPopup')
        self.card.setAttribute(Qt.WA_StyledBackground, True)
        self.shadow = QGraphicsDropShadowEffect(self.card)
        self.shadow.setBlurRadius(24)
        self.shadow.setOffset(0, 6)
        self.card.setGraphicsEffect(self.shadow)
        outer.addWidget(self.card)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(SUMMARY_POPUP_PADDING_X, SUMMARY_POPUP_PADDING_Y,
                                  SUMMARY_POPUP_PADDING_X, SUMMARY_POPUP_PADDING_Y)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(10)
        self.accent = QFrame(self.card)
        self.accent.setObjectName('summaryAccent')
        self.accent.setFixedWidth(3)
        self.accent.setMinimumHeight(18)
        header.addWidget(self.accent)
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(3)
        self.title = QLabel(self.card)
        self.title.setObjectName('summaryTitle')
        self.title.setTextFormat(Qt.PlainText)
        self.title.setWordWrap(True)
        self.meta = QLabel(self.card)
        self.meta.setObjectName('summaryMeta')
        self.meta.setTextFormat(Qt.PlainText)
        self.meta.setWordWrap(True)
        title_column.addWidget(self.title)
        title_column.addWidget(self.meta)
        header.addLayout(title_column, 1)
        layout.addLayout(header)
        self.divider = QFrame(self.card)
        self.divider.setObjectName('summaryDivider')
        self.divider.setFixedHeight(1)
        layout.addWidget(self.divider)
        self.description = QLabel(self.card)
        self.description.setObjectName('summaryDescription')
        self.description.setTextFormat(Qt.PlainText)
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.parameters = QLabel(self.card)
        self.parameters.setObjectName('summaryParameters')
        self.parameters.setTextFormat(Qt.PlainText)
        self.parameters.setWordWrap(True)
        layout.addWidget(self.parameters)
        self.note = QLabel(self.card)
        self.note.setObjectName('summaryNote')
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.hide()

    def _apply_theme(self):
        tokens = theme_manager().tokens
        dark = QColor(tokens['surface']).lightness() < 128
        self.shadow.setColor(QColor(0, 0, 0, 110 if dark else 45))
        title_size = tokens.get('section_font_size', 16)
        small_size = tokens.get('small_font_size', 12)
        body_size = tokens.get('font_size', 13)
        self.setStyleSheet(
            f"QFrame#productSummaryPopup {{ background:{tokens['surface']}; border:1px solid {tokens['border']}; border-radius:12px; }}"
            f"QFrame#summaryAccent {{ background:{tokens['accent']}; border-radius:1px; border:none; }}"
            f"QFrame#summaryDivider {{ background:{tokens['border']}; border:none; }}"
            f"QLabel#summaryTitle {{ color:{tokens['text']}; font-size:{title_size}px; font-weight:600; }}"
            f"QLabel#summaryMeta {{ color:{tokens['muted']}; font-size:{small_size}px; }}"
            f"QLabel#summaryDescription {{ color:{tokens['text']}; font-size:{body_size}px; }}"
            f"QLabel#summaryParameters {{ color:{tokens['muted']}; font-size:{small_size}px; }}"
            f"QLabel#summaryNote {{ color:{tokens['error']}; font-size:{small_size}px; font-weight:500; }}")
        base = QFont(self.font())
        title = QFont(base); title.setPixelSize(title_size); title.setBold(True)
        meta = QFont(base); meta.setPixelSize(small_size)
        body = QFont(base); body.setPixelSize(body_size)
        self.title.setFont(title)
        self.meta.setFont(meta)
        self.description.setFont(body)
        self.parameters.setFont(meta)
        self.note.setFont(meta)
        return title, meta, body

    @staticmethod
    def _natural_width(text, font):
        metrics = QFontMetrics(font)
        return max((metrics.horizontalAdvance(line) for line in str(text).split('\n')), default=0)

    def set_product(self, product, note=''):
        title_font, meta_font, body_font = self._apply_theme()
        title, metadata, description, parameters = summary_lines(product)
        parameter_text = (str(tr('参数')) + ' · ' + parameters) if parameters else ''
        note_text = str(note or '')
        self.title.setText(title)
        self.meta.setText(metadata)
        self.meta.setVisible(bool(metadata))
        self.description.setText(description)
        self.parameters.setText(parameter_text)
        self.parameters.setVisible(bool(parameter_text))
        self.note.setText(note_text)
        self.note.setVisible(bool(note_text))
        self.divider.setVisible(bool(description or parameter_text or note_text))
        content_max = SUMMARY_TOOLTIP_WIDTH - 2 * SUMMARY_POPUP_PADDING_X - 2 * SUMMARY_POPUP_BORDER
        content_min = max(120, SUMMARY_POPUP_MIN_WIDTH - 2 * SUMMARY_POPUP_PADDING_X - 2 * SUMMARY_POPUP_BORDER)
        content_min = min(content_min, content_max)
        desired = max(
            self._natural_width(title, title_font),
            self._natural_width(metadata, meta_font) if metadata else 0,
            self._natural_width(description, body_font),
            self._natural_width(parameter_text, meta_font) if parameter_text else 0,
            self._natural_width(note_text, meta_font) if note_text else 0)
        content_width = max(content_min, min(content_max, desired + 1))
        for label in (self.title, self.meta, self.description, self.parameters, self.note):
            label.setFixedWidth(content_width)
            height = label.heightForWidth(content_width)
            if height < 0:
                height = label.sizeHint().height()
            label.setFixedHeight(max(0, height))
        card_width = content_width + 2 * SUMMARY_POPUP_PADDING_X + 2 * SUMMARY_POPUP_BORDER
        self.card.setFixedWidth(card_width)
        layout = self.card.layout()
        layout.invalidate()
        layout.activate()
        card_height = layout.sizeHint().height()
        self.card.setFixedHeight(card_height)
        self.setFixedSize(card_width + 2 * SUMMARY_POPUP_SHADOW, card_height + 2 * SUMMARY_POPUP_SHADOW)
        return QSize(card_width, card_height)

    def show_product(self, product, note='', global_pos=None):
        self.set_product(product, note)
        if global_pos is not None:
            screen = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
            area = screen.availableGeometry() if screen is not None else None
            x = global_pos.x() + 16
            y = global_pos.y() + 20
            width, height = self.width(), self.height()
            if area is not None:
                if x + width > area.right() - 8:
                    x = global_pos.x() - width - 12
                if y + height > area.bottom() - 8:
                    y = global_pos.y() - height - 16
                x = max(area.left() + 8, min(x, area.right() - width - 8))
                y = max(area.top() + 8, min(y, area.bottom() - height - 8))
            self.move(x, y)
        self.show()
        self.raise_()


class ProductSummaryDelegate(QStyledItemDelegate):
    def __init__(self, table, column=2):
        super().__init__(table)
        self.table = table
        self.column = column
        self.layouts = OrderedDict()
        self.layout_characters = 0
        self.popup = None
        self.shown_index = QPersistentModelIndex()
        table.setItemDelegateForColumn(column, self)
        table.installEventFilter(self)
        table.viewport().installEventFilter(self)
        table.verticalScrollBar().valueChanged.connect(self.hide_popup)
        table.horizontalScrollBar().valueChanged.connect(self.hide_popup)
        self.refresh_rows()

    def eventFilter(self, watched, event):
        try:
            table = self.table
            viewport = table.viewport()
        except RuntimeError:
            return False
        if watched is viewport:
            kind = event.type()
            if self.popup is not None:
                try:
                    visible = self.popup.isVisible()
                    if kind == QEvent.MouseMove and visible:
                        index = table.indexAt(event.position().toPoint())
                        if (not self.shown_index.isValid() or index.row() != self.shown_index.row()
                                or index.column() != self.shown_index.column()):
                            self.hide_popup()
                    elif kind in (QEvent.Leave, QEvent.Hide, QEvent.Wheel, QEvent.MouseButtonPress):
                        self.hide_popup()
                except RuntimeError:
                    self.popup = None
            return False
        if watched is table and event.type() == QEvent.Hide:
            self.hide_popup()
        if event.type() in (QEvent.FontChange, QEvent.ApplicationFontChange, QEvent.StyleChange):
            self.hide_popup()
            self.refresh_rows()
        return super().eventFilter(watched, event)

    def _ensure_popup(self, view):
        if self.popup is not None:
            try:
                if self.popup.parent() is view:
                    return self.popup
                self.popup.hide()
                self.popup.deleteLater()
            except RuntimeError:
                pass
        self.popup = ProductSummaryPopup(view)
        return self.popup

    def hide_popup(self, *_):
        if self.popup is not None:
            try:
                self.popup.hide()
            except RuntimeError:
                self.popup = None
        self.shown_index = QPersistentModelIndex()

    def helpEvent(self, event, view, option, index):
        if event.type() == QEvent.ToolTip:
            product = index.data(SUMMARY_ROLE)
            if product is not None:
                popup = self._ensure_popup(view)
                self.shown_index = QPersistentModelIndex(index)
                popup.show_product(product, index.data(SUMMARY_NOTE_ROLE) or '', event.globalPos())
                event.accept()
                return True
            self.hide_popup()
        return super().helpEvent(event, view, option, index)

    def refresh_rows(self):
        header = self.table.horizontalHeaderItem(self.column)
        self.table.minimum_flexible_width = max(220, self.table.fontMetrics().height() * 15,
            self.table.fontMetrics().horizontalAdvance(header.text()) + 24 if header else 0)
        self.table.column_timer.start(0)
        self.table.verticalHeader().setDefaultSectionSize(self.row_height())
        self.table.viewport().update()

    def row_height(self):
        return max(104, self.table.fontMetrics().lineSpacing() * 5 + 28)

    def sizeHint(self, option, index):
        return QSize(self.table.minimum_flexible_width, self.row_height())

    def text_layout(self, text, width, font, count, device):
        key = (text, width, font.key(), font.styleStrategy().value,
               font.hintingPreference().value, count, device.logicalDpiX(), device.logicalDpiY())
        if key in self.layouts:
            self.layouts.move_to_end(key)
            return self.layouts[key]
        metrics = QFontMetrics(font, device)
        layout = None
        lines = []
        if count > 1:
            layout = QTextLayout(text, font, device)
            layout.setCacheEnabled(True)
            wrap = QTextOption()
            wrap.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(wrap)
            layout.beginLayout()
            for _ in range(count):
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(width)
                lines.append(line)
            layout.endLayout()
        remainder = text
        if len(lines) == count:
            # QTextLine offsets count UTF-16 units; Python indexes code points.
            # Supplementary characters must not eat the next line's prefix.
            remainder = text.encode('utf-16-le', errors='surrogatepass')[lines[-1].textStart() * 2:].decode(
                'utf-16-le', errors='surrogatepass')
        final = metrics.elidedText(remainder, Qt.ElideRight, int(width))
        value = (layout, lines, final, metrics.height(), metrics.lineSpacing())
        # Bound both the entry count and retained source text. Selection and
        # hover change colors only; fonts, widths and contents have distinct keys.
        if len(text) <= 4096:
            self.layouts[key] = value
            self.layout_characters += len(text)
            while len(self.layouts) > 256 or self.layout_characters > 131072:
                removed, _ = self.layouts.popitem(last=False)
                self.layout_characters -= len(removed[0])
        return value

    def draw_lines(self, painter, text, rect, font, color, count=1):
        if not text or rect.width() <= 0:
            return
        painter.setFont(font)
        painter.setPen(color)
        text = ' '.join(text.split())
        layout, lines, final, height, spacing = self.text_layout(text, rect.width(), font, count, painter.device())
        if count == 1:
            painter.drawText(QRectF(rect.x(), rect.y(), rect.width(), height), Qt.AlignLeft | Qt.AlignVCenter, final)
            return
        for index, line in enumerate(lines):
            if index == count - 1:
                painter.drawText(QRectF(rect.x(), rect.y() + index * spacing, rect.width(), height),
                                 Qt.AlignLeft | Qt.AlignVCenter, final)
            else:
                line.draw(painter, QPointF(rect.x(), rect.y() + index * spacing))

    def paint(self, painter, option, index):
        product = index.data(SUMMARY_ROLE)
        if product is None:
            return super().paint(painter, option, index)
        prepared = QStyleOptionViewItem(option)
        self.initStyleOption(prepared, index)
        prepared.text = ''
        style = prepared.widget.style()
        style.drawControl(QStyle.CE_ItemViewItem, prepared, painter, prepared.widget)
        selected = bool(prepared.state & QStyle.State_Selected)
        enabled = bool(prepared.state & QStyle.State_Enabled)
        tokens = theme_manager().tokens
        ink = QColor(tokens['selection_text'] if selected else tokens['text'] if enabled else tokens['disabled'])
        muted = QColor(tokens['selection_muted'] if selected else tokens['muted'] if enabled else tokens['disabled'])
        title, metadata, description, parameters = summary_lines(product)
        painter.save()
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setClipRect(prepared.rect)
        rect = QRectF(prepared.rect).adjusted(10, 10, -10, -8)
        font = QFont(prepared.font)
        bold = QFont(font); bold.setBold(True)
        spacing = QFontMetrics(font).lineSpacing()
        self.draw_lines(painter, title, rect, bold, ink)
        rect.translate(0, spacing + 4)
        self.draw_lines(painter, metadata, rect, font, muted)
        rect.translate(0, spacing + 3)
        self.draw_lines(painter, description, rect, font, ink, 2)
        rect.translate(0, spacing * 2 + 3)
        self.draw_lines(painter, parameters, rect, font, muted)
        painter.restore()

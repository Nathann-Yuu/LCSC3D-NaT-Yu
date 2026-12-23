"""Shared Material surfaces, navigation and scalable line icons."""
from PySide6.QtCore import QByteArray, QEvent, QPointF, QSize, Qt, QRectF, QTimer
from PySide6.QtGui import QCursor, QFont, QFontMetrics, QIcon, QMouseEvent, QPainter, QPixmap, QColor
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QVBoxLayout, QScrollArea, QWidget,
                               QSplitter, QSplitterHandle)
from lcsc3d.ui.localized_widgets import QLabel, QPushButton
from lcsc3d.ui.app_theme import theme_manager


class StableSplitterHandle(QSplitterHandle):
    """Release stale splitter grabs and restore hover-scoped resize cursors."""

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self._dragging = False
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(80)
        self._watchdog.timeout.connect(self._check_drag)
        self.setMouseTracking(True)

    def enterEvent(self, event):
        if not self._dragging:
            self.setCursor(Qt.SplitHCursor)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self._dragging:
            self.unsetCursor()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self.setCursor(Qt.SplitHCursor)
            self._watchdog.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._finish_drag()

    def mouseMoveEvent(self, event):
        if self._dragging and not (event.buttons() & Qt.LeftButton):
            self._check_drag()
            return
        super().mouseMoveEvent(event)

    def hideEvent(self, event):
        self._finish_drag()
        super().hideEvent(event)

    def _check_drag(self):
        if not self._dragging:
            self._watchdog.stop()
            return
        if QApplication.mouseButtons() & Qt.LeftButton:
            return
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()
        release = QMouseEvent(QEvent.MouseButtonRelease, QPointF(self.rect().center()),
                              QPointF(self.mapToGlobal(self.rect().center())),
                              Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        super().mouseReleaseEvent(release)
        self._finish_drag()

    def _finish_drag(self):
        self._dragging = False
        self._watchdog.stop()
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()
        if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            self.setCursor(Qt.SplitHCursor)
        else:
            self.unsetCursor()


class ColumnHandle(StableSplitterHandle):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme_manager().tokens['bg']))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme_manager().tokens['accent_ink' if self.underMouse() else 'border']))
        grip = QRectF((self.width() - 4) / 2, (self.height() - 42) / 2, 4, 42)
        painter.drawRoundedRect(grip, 2, 2)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and hasattr(self.splitter(), 'reset_sizes'):
            self.splitter().reset_sizes()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class ColumnSplitter(QSplitter):
    def __init__(self, default_ratio=None):
        super().__init__(Qt.Horizontal)
        self.setObjectName('productColumns')
        self.setHandleWidth(24)
        self.setChildrenCollapsible(False)
        self.default_ratio = default_ratio
        self._ratio = default_ratio
        self._applying = False
        self.splitterMoved.connect(self._remember_ratio)

    def createHandle(self):
        return ColumnHandle(self.orientation(), self)

    def _remember_ratio(self, *_):
        sizes = self.sizes()
        total = sum(sizes)
        if self.count() == 2 and total > 0:
            self._ratio = max(0.15, min(0.85, sizes[0] / total))
            if self.default_ratio is None:
                self.default_ratio = self._ratio

    def _apply_ratio(self):
        count = self.count()
        if count < 2 or self._ratio is None:
            return
        total = sum(self.sizes()) or max(1, self.width() - self.handleWidth() * (count - 1))
        if count == 2:
            left = max(1, min(total - 1, round(total * self._ratio)))
            sizes = [left, total - left]
        else:
            sizes = [max(1, total // count)] * count
        self._applying = True
        try:
            self.setSizes(sizes)
        finally:
            self._applying = False

    def reset_sizes(self):
        self._ratio = self.default_ratio
        self._apply_ratio()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.count() == 2 and not self._applying:
            sizes = self.sizes()
            total = sum(sizes)
            if total <= 0:
                return
            if self._ratio is None:
                self._ratio = sizes[0] / total
                self.default_ratio = self._ratio
            elif abs(sizes[0] / total - self._ratio) > 0.01:
                self._apply_ratio()


ICON_PATHS = {
    'sidebar': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    'moon': '<path d="M20 15.5A8.5 8.5 0 0 1 8.5 4 8.5 8.5 0 1 0 20 15.5Z"/>',
    'sun': '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    'zoom-in': '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4M8 11h6M11 8v6"/>',
    'zoom-out': '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4M8 11h6"/>',
    'external': '<path d="M14 4h6v6M20 4l-9 9M10 5H5v14h14v-5"/>',
    'save': '<path d="M5 3h11l3 3v15H5z"/><path d="M8 3v6h7V3M8 21v-7h8v7"/>',
    'chevron-left': '<path d="m15 5-7 7 7 7"/>',
    'chevron-right': '<path d="m9 5 7 7-7 7"/>',
    'filter': '<path d="M3 5h18l-7 8v6l-4 2v-8L3 5Z"/>',
    'close': '<path d="M6 6l12 12M18 6 6 18"/>',
    'workspace': '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    'store': '<path d="M3 9h18l-2-6H5L3 9Zm1 0v12h16V9M9 21v-7h6v7M3 9c0 4 6 4 6 0 0 4 6 4 6 0 0 4 6 4 6 0"/>',
    'messages': '<path d="M5 17V9a7 7 0 0 1 14 0v8l2 2H3l2-2ZM9 21h6"/>',
    'settings': '<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3"/><circle cx="15" cy="17" r="3"/>',
    'help': '<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 0 1 6 0c0 2-3 2-3 4m0 3v.5"/>',
    'info': '<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-9v.5"/>',
    'window': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/>',
    'power': '<path d="M12 3v9"/><path d="M6.4 6.4a8 8 0 1 0 11.2 0"/>',
    'user': '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
    'folder': '<path d="M3 6h6l2 2h10v12H3V6Zm0 4h18"/>',
    'download': '<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
    'add': '<path d="M12 4v16M4 12h16"/>',
    'search': '<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
    'refresh': '<path d="M20 7V2m0 5h-5M4 17v5m0-5h5M20 7a9 9 0 0 0-16 2M4 17a9 9 0 0 0 16-2"/>',
    'cube': '<path d="m12 2 9 5v10l-9 5-9-5V7l9-5Zm0 10v10M3 7l9 5 9-5M8 4l9 5"/>',
    'back': '<path d="m11 5-7 7 7 7M4 12h16"/>',
    'forward': '<path d="m13 5 7 7-7 7M4 12h16"/>',
    'parent-folder': '<path d="M12 20V4m-7 7 7-7 7 7"/>',
    'list-view': '<rect x="3" y="4" width="5" height="5" rx="1"/><rect x="3" y="15" width="5" height="5" rx="1"/><path d="M12 6.5h9M12 17.5h9"/>',
    'detail-view': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M3 14h18M14 9v11"/>',
    'eye': '<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
    'eye-off': '<path d="M3 3l18 18M10.6 6.1A10.9 10.9 0 0 1 12 6c6.5 0 10 6 10 6a17 17 0 0 1-3.1 3.7M6.5 6.8A16.7 16.7 0 0 0 2 12s3.5 6 10 6c1.5 0 2.9-.3 4.2-.8"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
    'ai': '<path d="m12 3 1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9Z"/><path d="m19 15 .9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9Z"/>',
}


def icon(name, color, size=20):
    source = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
              f'fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
              + ICON_PATHS[name] + '</svg>')
    # Render at 2x to keep strokes crisp on high DPI monitors.
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.transparent)
    renderer = QSvgRenderer(QByteArray(source.encode()))
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class IconButton(QPushButton):
    def __init__(self, text, symbol, *, role=''):
        super().__init__(text)
        self.symbol = symbol
        self._badge_count = 0
        if role:
            self.setObjectName(role)
        theme_manager().changed.connect(self.refresh_icon)
        self.refresh_icon()

    @property
    def badge_count(self):
        return self._badge_count

    def set_badge(self, count):
        try:
            count = max(0, int(count))
        except (TypeError, ValueError):
            count = 0
        if count != self._badge_count:
            self._badge_count = count
            self.update()

    def refresh_icon(self):
        tokens = theme_manager().tokens
        if self.objectName() == 'navButton':
            size = max(18, round(tokens.get('font_size', 13) * 1.35))
        else:
            size = max(18, round(tokens.get('font_size', 13) * 1.5))
        self.setIconSize(QSize(size, size))
        self.setIcon(icon(self.symbol, tokens['on_accent'] if self.objectName() == 'primary' else tokens['accent_ink'], size))

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._badge_count <= 0:
            return
        label = '99+' if self._badge_count > 99 else str(self._badge_count)
        tokens = theme_manager().tokens
        font = QFont(self.font())
        font.setBold(True)
        font.setPixelSize(max(8, round(tokens.get('font_size', 13) * 0.62)))
        metrics = QFontMetrics(font)
        height = max(14.0, float(metrics.height() + 1))
        width = max(height, float(metrics.horizontalAdvance(label) + 6))
        rect = QRectF(self.width() - width - 1, 1, width, height)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor('#d9303e'))
        painter.drawRoundedRect(rect, height / 2, height / 2)
        painter.setFont(font)
        painter.setPen(QColor('#ffffff'))
        painter.drawText(rect, Qt.AlignCenter, label)
        painter.end()


def title_block(title, subtitle='', *, large=False):
    widget = QWidget()
    if large:
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName('pageTitle')
        heading.setWordWrap(False)
        layout.addWidget(heading, 0, Qt.AlignVCenter)
        if subtitle:
            hint = QLabel(subtitle)
            hint.setObjectName('pageSubtitle')
            hint.setWordWrap(False)
            layout.addWidget(hint, 0, Qt.AlignBottom)
        return widget
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    heading = QLabel(title)
    heading.setObjectName('section')
    heading.setWordWrap(True)
    layout.addWidget(heading)
    if subtitle:
        hint = QLabel(subtitle)
        hint.setObjectName('muted')
        hint.setWordWrap(True)
        layout.addWidget(hint)
    return widget


def action_bar():
    bar = QWidget()
    bar.setObjectName('storeActionBar')
    layout = QHBoxLayout(bar)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    return bar, layout


def surface():
    frame = QFrame()
    frame.setObjectName('card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(12)
    return frame, layout


def scroll_page(content):
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setWidget(content)
    return scroll

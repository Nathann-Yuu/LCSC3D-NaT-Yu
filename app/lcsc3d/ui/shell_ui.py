"""Single-window pages, anchored choices and in-app notifications."""
from PySide6 import QtWidgets as W
from PySide6.QtCore import Qt, QEvent, QPoint, QSize, QRect, QRectF, QTimer, QObject, Signal, QPropertyAnimation, QEasingCurve, QVariantAnimation
from PySide6.QtGui import QAction, QColor, QPainter, QPainterPath, QPen, QBrush, QLinearGradient, QPolygonF, QIcon
from shiboken6 import isValid
from lcsc3d.core.i18n import render, text as ui_text, register
from lcsc3d.ui.pages import page_host, PageMixin, PageDialog, PageHost
from lcsc3d.ui.anchored import (AnchoredPanel, AccountPanel, ComboChoiceDelegate, ComboDropdown,
                                AnchoredComboBox)


NOTIFICATION_TIMEOUT_MS = 4000
NOTIFICATION_WARNING_TIMEOUT_MS = 5000
NOTIFICATION_ACTION_TIMEOUT_MS = 6000
RIBBON_WIDTH = 4.0


def notification_timeout(severity, actions):
    if actions:
        return NOTIFICATION_ACTION_TIMEOUT_MS
    return NOTIFICATION_WARNING_TIMEOUT_MS if severity in ('warning', 'error') else NOTIFICATION_TIMEOUT_MS


class Toast(W.QFrame):
    def __init__(self, center, title, message, severity, actions):
        from lcsc3d.ui.localized_widgets import QLabel, QPushButton
        super().__init__(center.parent(), Qt.Widget)
        self.center, self.severity = center, severity
        self.dismiss_reason = 'closed'
        self.setObjectName('notification')
        self.setProperty('severity', severity)
        self.setWindowTitle(render(title))
        from lcsc3d.ui.app_theme import theme_manager
        self.glow = W.QGraphicsDropShadowEffect(self)
        self.glow.setBlurRadius(26)
        self.glow.setOffset(0, 3)
        self.setGraphicsEffect(self.glow)
        self.update_glow()
        theme_manager().changed.connect(self.update_glow)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(5)
        heading = W.QHBoxLayout()
        heading.setSpacing(6)
        self.title_label = QLabel(title)
        self.title_label.setObjectName('section')
        self.title_label.setWordWrap(True)
        heading.addWidget(self.title_label, 1)
        self.close_button = QPushButton('×')
        self.close_button.setObjectName('notificationClose')
        self.close_button.setAccessibleName(ui_text('关闭'))
        self.close_button.setFixedSize(24, 24)
        self.close_button.setProperty('variant', 'text')
        self.close_button.clicked.connect(lambda: self.dismiss('close_button'))
        heading.addWidget(self.close_button, 0, Qt.AlignTop)
        layout.addLayout(heading)
        self.message_label = QLabel(message)
        self.message_label.setTextFormat(Qt.PlainText)
        self.message_label.setWordWrap(True)
        self.message_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.message_label)
        self.action_buttons = []
        if actions:
            buttons = W.QHBoxLayout()
            buttons.addStretch()
            for index, (text, callback) in enumerate(actions):
                button = QPushButton(text)
                button.clicked.connect(lambda checked=False, fn=callback, i=index: self.run_action(i, fn))
                buttons.addWidget(button)
                self.action_buttons.append(button)
            layout.addLayout(buttons)
        self.animation = QPropertyAnimation(self, b'pos', self)
        self.animation.setDuration(240)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.dismiss('timeout'))
        self._ribbon_progress = 0.0
        self._show_ribbon = False
        self._ribbon_points = []
        self._ribbon_key = None
        self.countdown = QVariantAnimation(self)
        self.countdown.setStartValue(1.0)
        self.countdown.setEndValue(0.0)
        self.countdown.setEasingCurve(QEasingCurve.Linear)
        self.countdown.valueChanged.connect(self.set_ribbon_progress)
        self.countdown.finished.connect(self._countdown_finished)

    @property
    def countdown_progress(self):
        return self._ribbon_progress

    def start_timeout(self, duration):
        duration = max(1, int(duration))
        self._show_ribbon = True
        self.set_ribbon_progress(1.0)
        self.timer.start(duration)
        self.countdown.stop()
        self.countdown.setDuration(duration)
        self.countdown.start()

    def set_ribbon_progress(self, value):
        self._ribbon_progress = max(0.0, min(1.0, float(value)))
        self.update()

    def _countdown_finished(self):
        self.set_ribbon_progress(0.0)

    def _ribbon_geometry_key(self):
        return (self.width(), self.height())

    def _ensure_ribbon_points(self):
        key = self._ribbon_geometry_key()
        if key == self._ribbon_key and self._ribbon_points:
            return
        self._ribbon_key = key
        inset = max(1.5, RIBBON_WIDTH / 2.0)
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        if rect.width() <= 0 or rect.height() <= 0:
            self._ribbon_points = []
            return
        radius = max(0.0, min(9.0, min(rect.width(), rect.height()) / 2.0))
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        length = max(1.0, path.length())
        count = max(32, int(length / 2.0))
        self._ribbon_points = [path.pointAtPercent(i / count) for i in range(count + 1)]

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._show_ribbon or self._ribbon_progress <= 0:
            return
        self._ensure_ribbon_points()
        if len(self._ribbon_points) < 2:
            return
        length = len(self._ribbon_points) - 1
        progress = self._ribbon_progress
        position = min(float(length), progress * length)
        end_index = min(length, int(position))
        points = QPolygonF(self._ribbon_points[:end_index + 1])
        fraction = position - end_index
        if end_index < length and fraction > 0.0:
            # Interpolate the tip so the ribbon shrinks smoothly between samples.
            start = self._ribbon_points[end_index]
            finish = self._ribbon_points[end_index + 1]
            points.append(start + (finish - start) * fraction)
        from lcsc3d.ui.app_theme import theme_manager
        manager = theme_manager()
        tokens = manager.tokens
        severity_token = {'success': 'success', 'warning': 'warning', 'error': 'error'}.get(self.severity, 'accent')
        gradient = QLinearGradient(0, 0, max(1, self.width()), self.height())
        gradient.setColorAt(0.0, QColor(tokens['accent']))
        gradient.setColorAt(0.55, QColor(tokens[severity_token]))
        gradient.setColorAt(1.0, QColor(tokens['accent_hover']))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QBrush(gradient), RIBBON_WIDTH)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPolyline(points)
        painter.end()

    def text(self):
        return self.message_label.text()

    def fit_content(self, available_height):
        for widget in (self, self.title_label, self.message_label, self.close_button):
            widget.ensurePolished()
        margins = self.layout().contentsMargins()
        width = max(80, self.width() - margins.left() - margins.right() - 6)
        title_width = max(40, width - self.close_button.width() - 6)

        def wrapped_height(label, text_width, limit=None):
            height = label.heightForWidth(text_width)
            if height <= 0:
                height = label.sizeHint().height()
            height = max(label.fontMetrics().height(), height)
            return min(height, limit) if limit else height

        self.title_label.setFixedHeight(wrapped_height(self.title_label, title_width))
        limit = max(48, min(200, available_height))
        self.message_label.setFixedHeight(wrapped_height(self.message_label, width, limit))

    def update_glow(self, *args):
        from lcsc3d.ui.app_theme import theme_manager
        manager = theme_manager()
        token = {'success': 'success', 'warning': 'warning', 'error': 'error'}.get(self.severity, 'accent')
        color = QColor(manager.tokens[token])
        color.setAlpha(105 if manager.dark else 80)
        self.glow.setColor(color)

    def icon(self):
        return W.QMessageBox.Warning if self.severity in ('warning', 'error') else W.QMessageBox.Information

    def run_action(self, index, callback):
        from lcsc3d.core.app_logging import log_event, record_error
        log_event('INFO', 'notification.action', message_id=self.message_id, action_index=index)
        self.dismiss('action')
        if callback is not None:
            try:
                callback()
            except Exception as exc:
                record_error(exc, 'notification.action_failed', message_id=self.message_id, action_index=index)
                notify(self.center.parent(), ui_text('操作失败'), ui_text('操作未完成，请查看日志了解原因。'), severity='error')

    def dismiss(self, reason):
        self.dismiss_reason = reason
        self.close()

    def accept(self):
        self.close()

    def closeEvent(self, event):
        from lcsc3d.core.app_logging import log_event
        self.timer.stop()
        self.countdown.stop()
        self.animation.stop()
        super().closeEvent(event)
        self.center.remove(self)
        log_event('DEBUG', 'notification.closed', message_id=self.message_id, reason=self.dismiss_reason)
        self.deleteLater()


class NotificationCenter(QObject):
    def __init__(self, parent, *, top_inset=None):
        super().__init__(parent)
        from lcsc3d.services.notification_history import NotificationHistory
        self.toasts = []
        self.history = NotificationHistory(self)
        self._reflowing = False
        self.top_inset = top_inset
        parent.installEventFilter(self)
        if top_inset is not None:
            top_inset.installEventFilter(self)

    def notify(self, title, message, *, severity='info', actions=(), persistent=False, details=''):
        from lcsc3d.core.app_logging import log_event
        entry = self.history.add(render(title), render(message), severity, render(details))
        if len(self.toasts) >= 3:
            self.toasts[-1].dismiss('overflow')
        toast = Toast(self, title, message, severity, actions)
        toast.message_id = entry['id']
        self.toasts.insert(0, toast)
        self.reflow(new=toast)
        toast.show()
        toast.raise_()
        if not persistent:
            toast.start_timeout(notification_timeout(severity, actions))
        log_event('INFO', 'notification.created', message_id=entry['id'], severity=entry['severity'],
                  title_chars=len(entry['title']), message_chars=len(entry['message']),
                  action_count=len(actions), persistent=persistent, saved=not self.history.save_failed)
        return toast

    def remove(self, toast):
        if toast in self.toasts:
            self.toasts.remove(toast)
            if not self._reflowing:
                self.reflow()

    def reflow(self, *, animate=True, new=None):
        root = self.parent()
        if not self.toasts or not isValid(root):
            return
        y = 16
        if self.top_inset is not None and isValid(self.top_inset):
            y += self.top_inset.mapTo(root, QPoint(0, self.top_inset.height())).y()
        self._reflowing = True
        for toast in list(self.toasts):
            toast.animation.stop()
            toast.setFixedWidth(min(440, max(220, root.width() - 32)))
            toast.fit_content(root.height() - y - 150)
            toast.adjustSize()
            if y + toast.height() > root.height() - 12 and toast is not self.toasts[0]:
                toast.dismiss('overflow')
                continue
            end = QPoint(root.width() - toast.width() - 16, y)
            if toast is new:
                toast.move(root.width(), y)
            if animate and toast.pos() != end:
                toast.animation.setStartValue(toast.pos())
                toast.animation.setEndValue(end)
                toast.animation.start()
            else:
                toast.move(end)
            y += toast.height() + 12
        self._reflowing = False

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            for toast in self.toasts:
                toast.animation.stop()
            self.reflow(animate=False)
        return False


def notify(parent, title, message, **options):
    host = page_host(parent)
    root = host.owner if host is not None else parent.window()
    if not hasattr(root, 'notifications'):
        root.notifications = NotificationCenter(root)
    toast = root.notifications.notify(title, message, **options)
    parent.destroyed.connect(toast.close)
    if options.get('actions') and isinstance(parent, PageMixin):
        parent.finished.connect(toast.close)
    return toast


class ColorPopup(W.QFrame):
    """In-window modal color dialog, keeping navigation on the current page."""
    def __init__(self, color, parent, title, callback):
        root = parent.window()
        super().__init__(root)
        self.callback = callback
        self.setObjectName('modalBackdrop')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.card = W.QFrame(self)
        self.card.setObjectName('colorDialogCard')
        layout = W.QVBoxLayout(self.card)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(10)
        heading = W.QLabel(title, self.card)
        heading.setObjectName('section')
        heading.setWordWrap(True)
        layout.addWidget(heading)
        self.picker = W.QColorDialog(color, self.card)
        self.picker.setOption(W.QColorDialog.DontUseNativeDialog)
        self.picker.setOption(W.QColorDialog.NoEyeDropperButton)
        self.picker.setObjectName('embeddedPicker')
        self.picker.setWindowFlags(Qt.Widget)
        self.picker.setWindowTitle(title)
        layout.addWidget(self.picker, 1)
        self.glow = W.QGraphicsDropShadowEffect(self.card)
        self.glow.setBlurRadius(26)
        self.glow.setOffset(0, 6)
        self.glow.setColor(QColor(15, 23, 42, 95))
        self.card.setGraphicsEffect(self.glow)
        self.picker.accepted.connect(self._accept)
        self.picker.rejected.connect(self._reject)
        root.installEventFilter(self)
        self._recenter()
        self.show()
        self.raise_()
        self.setFocus()

    def _recenter(self):
        root = self.parentWidget()
        if root is None:
            return
        self.setGeometry(root.rect())
        hint = self.card.sizeHint()
        width = min(max(hint.width(), 680), max(420, root.width() - 64))
        height = min(max(hint.height(), 460), max(320, root.height() - 64))
        self.card.resize(width, height)
        self.card.move(max(0, (self.width() - width) // 2), max(0, (self.height() - height) // 2))

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QEvent.Resize, QEvent.Show):
            self._recenter()
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        if not self.card.geometry().contains(event.position().toPoint()):
            self._reject()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._reject()
            return
        super().keyPressEvent(event)

    def _accept(self):
        value = self.picker.currentColor()
        self._close_popup()
        self.callback(value)

    def _reject(self):
        self._close_popup()

    def _close_popup(self):
        root = self.parentWidget()
        if root is not None:
            root.removeEventFilter(self)
        self.hide()
        self.deleteLater()

    def setCurrentColor(self, color):
        self.picker.setCurrentColor(color)

    def accept(self):
        self.picker.accept()

    def reject(self):
        self.picker.reject()


def choose_color(parent, color, title, callback):
    return ColorPopup(color, parent, title, callback)


class CloseConfirmOverlay(W.QFrame):
    """Topmost modal confirmation shown when the user closes the main window."""
    def __init__(self, root, *, heading, state_title, details, note, confirm_text, cancel_text,
                 active, on_confirm, on_cancel, tray_text='', on_tray=None, remember_text=''):
        super().__init__(root, Qt.Dialog | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.on_confirm, self.on_cancel, self.on_tray = on_confirm, on_cancel, on_tray
        self.setWindowModality(Qt.ApplicationModal)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName('modalBackdrop')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.card = W.QFrame(self)
        self.card.setObjectName('closeDialogCard')
        layout = W.QVBoxLayout(self.card)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        overline = W.QLabel(render('退出确认'), self.card)
        overline.setObjectName('closeOverline')
        layout.addWidget(overline)
        self.heading = W.QLabel(render(heading), self.card)
        self.heading.setObjectName('closeHeading')
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)
        self.state_box = None
        self.state_title = None
        self.detail_labels = []
        if active:
            self.state_box = W.QFrame(self.card)
            self.state_box.setObjectName('closeStateBox')
            self.state_box.setProperty('active', True)
            state_layout = W.QVBoxLayout(self.state_box)
            state_layout.setContentsMargins(14, 12, 14, 12)
            state_layout.setSpacing(6)
            self.state_title = W.QLabel(render(state_title), self.state_box)
            self.state_title.setObjectName('closeStateTitle')
            self.state_title.setProperty('active', True)
            self.state_title.setWordWrap(True)
            state_layout.addWidget(self.state_title)
            for line in details:
                item = W.QLabel(render(line), self.state_box)
                item.setObjectName('closeStateItem')
                item.setTextFormat(Qt.PlainText)
                item.setWordWrap(True)
                state_layout.addWidget(item)
                self.detail_labels.append(item)
            layout.addWidget(self.state_box)
        self.note_label = W.QLabel(render(note), self.card)
        self.note_label.setObjectName('closeNote')
        self.note_label.setTextFormat(Qt.PlainText)
        self.note_label.setWordWrap(True)
        layout.addWidget(self.note_label)
        self.remember_box = None
        if remember_text:
            from lcsc3d.ui.localized_widgets import QCheckBox
            self.remember_box = QCheckBox(render(remember_text), self.card)
            self.remember_box.setObjectName('closeRemember')
            self.remember_box.setChecked(False)
            layout.addWidget(self.remember_box, 0, Qt.AlignLeft)
        buttons = W.QHBoxLayout()
        buttons.setContentsMargins(0, 8, 0, 0)
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.cancel_button = W.QPushButton(render(cancel_text), self.card)
        self.cancel_button.setObjectName('closeCancelButton')
        self.cancel_button.setCursor(Qt.PointingHandCursor)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.cancel)
        buttons.addWidget(self.cancel_button)
        self.tray_button = None
        if tray_text and on_tray is not None:
            self.tray_button = W.QPushButton(render(tray_text), self.card)
            self.tray_button.setObjectName('closeTrayButton')
            self.tray_button.setCursor(Qt.PointingHandCursor)
            self.tray_button.setAutoDefault(False)
            self.tray_button.clicked.connect(self.minimize_to_tray)
            buttons.addWidget(self.tray_button)
        self.confirm_button = W.QPushButton(render(confirm_text), self.card)
        self.confirm_button.setObjectName('closeConfirmButton')
        self.confirm_button.setProperty('destructive', bool(active))
        self.confirm_button.setCursor(Qt.PointingHandCursor)
        self.confirm_button.setDefault(True)
        self.confirm_button.clicked.connect(self.confirm)
        buttons.addWidget(self.confirm_button)
        layout.addLayout(buttons)
        self.glow = W.QGraphicsDropShadowEffect(self.card)
        self.glow.setBlurRadius(28)
        self.glow.setOffset(0, 8)
        self.glow.setColor(QColor(15, 23, 42, 110))
        self.card.setGraphicsEffect(self.glow)
        root.installEventFilter(self)
        self._recenter()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.cancel_button.setFocus()

    def _recenter(self):
        root = self.parentWidget()
        if root is None:
            return
        origin = root.mapToGlobal(QPoint(0, 0))
        self.setGeometry(origin.x(), origin.y(), root.width(), root.height())
        hint = self.card.sizeHint()
        width = min(max(hint.width(), 440), 540, max(300, root.width() - 64))
        height = min(max(hint.height(), 260), max(240, root.height() - 64))
        self.card.resize(width, height)
        self.card.move(max(0, (self.width() - width) // 2), max(0, (self.height() - height) // 2))

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (
                QEvent.Resize, QEvent.Move, QEvent.Show, QEvent.WindowStateChange):
            self._recenter()
            self.raise_()
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        # Keep the confirmation pinned; only an explicit button, Esc or the
        # window close path may dismiss it.
        event.accept()

    def closeEvent(self, event):
        event.ignore()
        self.cancel()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancel()
            return
        super().keyPressEvent(event)

    def _remembered(self):
        return bool(self.remember_box is not None and self.remember_box.isChecked())

    def confirm(self):
        remember = self._remembered()
        self._close_popup()
        self.on_confirm(remember)

    def minimize_to_tray(self):
        callback = self.on_tray
        remember = self._remembered()
        self._close_popup()
        if callback is not None:
            callback(remember)

    def cancel(self):
        self._close_popup()
        self.on_cancel()

    def _close_popup(self):
        root = self.parentWidget()
        if root is not None:
            root.removeEventFilter(self)
        self.hide()
        self.deleteLater()


class FilePage(PageMixin, W.QFileDialog):
    def __init__(self, parent, title, path, filter, directory):
        super().__init__(parent, render(title), path, render(filter))
        self._title = title
        self.setObjectName('filePicker')
        self.setOption(W.QFileDialog.DontUseNativeDialog)
        self.setFileMode(W.QFileDialog.Directory if directory else W.QFileDialog.ExistingFile)
        self.setOption(W.QFileDialog.ShowDirsOnly, directory)
        self.setOption(W.QFileDialog.ReadOnly)
        self.setSizeGripEnabled(False)
        self.initialize_page(parent)
        self.setup_material_layout()
        self.dropdowns = [ComboDropdown(combo, intercept=True) for combo in self.findChildren(W.QComboBox)]
        for view in self.findChildren(W.QAbstractItemView):
            view.setContextMenuPolicy(Qt.NoContextMenu)
        for edit in self.findChildren(W.QLineEdit):
            edit.setCompleter(None)
        from lcsc3d.ui.app_theme import theme_manager
        theme_manager().changed.connect(self.refresh_toolbar)
        register(self)
        self.retranslate()
        self.refresh_toolbar()

    def setup_material_layout(self):
        from lcsc3d.ui.ui_components import surface
        # Keep Qt's views, models, buttons and their native navigation signals.
        # Only rehouse them in the same Material surfaces as the other pages.
        self.toolbar_buttons = {name: self.findChild(W.QToolButton, name) for name in
                                ('backButton', 'forwardButton', 'toParentButton', 'listModeButton', 'detailModeButton')}
        self.findChild(W.QToolButton, 'newFolderButton').hide()  # This picker is read-only.
        for button in self.toolbar_buttons.values():
            button.setToolButtonStyle(Qt.ToolButtonIconOnly)
            button.setCursor(Qt.PointingHandCursor)
        for name in ('listModeButton', 'detailModeButton'):
            self.toolbar_buttons[name].setCheckable(True)
            self.toolbar_buttons[name].clicked.connect(self.update_view_buttons)

        grid = self.layout()
        toolbar_layout = self.findChild(W.QHBoxLayout, 'hboxLayout')
        for index in range(grid.count()):
            if grid.itemAt(index).layout() is toolbar_layout:
                toolbar_item = grid.takeAt(index)
                toolbar_layout = toolbar_item.layout()
                toolbar_layout.setParent(None)
                break
        look_in = self.findChild(W.QLabel, 'lookInLabel')
        grid.removeWidget(look_in)
        toolbar, toolbar_box = surface()
        toolbar.setObjectName('fileToolbar')
        toolbar_box.setContentsMargins(14, 10, 14, 10)
        toolbar_layout.insertWidget(0, look_in)
        toolbar_layout.setSpacing(6)
        toolbar_box.addLayout(toolbar_layout)

        self.locations_panel, locations_layout = surface()
        self.locations_panel.setObjectName('fileLocations')
        locations_layout.setContentsMargins(12, 14, 12, 12)
        self.locations_title = W.QLabel()
        self.locations_title.setObjectName('section')
        locations_layout.addWidget(self.locations_title)
        self.file_splitter = self.findChild(W.QSplitter, 'splitter')
        sidebar = self.file_splitter.replaceWidget(0, self.locations_panel)
        locations_layout.addWidget(sidebar, 1)
        self.locations_panel.setMinimumWidth(170)
        self.file_splitter.setChildrenCollapsible(False)
        self.file_splitter.setHandleWidth(22)
        self.file_splitter.setStretchFactor(0, 0)
        self.file_splitter.setStretchFactor(1, 1)
        self.file_splitter.setSizes([210, 800])
        self.listing_panel = self.file_splitter.widget(1)
        self.listing_panel.setObjectName('fileListing')
        self.listing_panel.layout().setContentsMargins(14, 14, 14, 12)
        self.listing_panel.layout().setSpacing(12)
        self.listing_title = W.QLabel()
        self.listing_title.setObjectName('section')
        self.listing_panel.layout().insertWidget(0, self.listing_title)
        tree = self.findChild(W.QTreeView, 'treeView')
        tree.header().setSectionResizeMode(0, W.QHeaderView.Stretch)
        tree.header().setResizeContentsPrecision(100)
        for column in (1, 2, 3):
            tree.header().setSectionResizeMode(column, W.QHeaderView.ResizeToContents)

        footer, footer_box = surface()
        footer.setObjectName('fileSelection')
        footer_box.setContentsMargins(14, 12, 14, 12)
        fields = W.QGridLayout()
        fields.setHorizontalSpacing(12)
        fields.setVerticalSpacing(10)
        for name, kind, row, column, row_span in (
                ('fileNameLabel', W.QLabel, 0, 0, 1), ('fileNameEdit', W.QLineEdit, 0, 1, 1),
                ('fileTypeLabel', W.QLabel, 1, 0, 1), ('fileTypeCombo', W.QComboBox, 1, 1, 1),
                ('buttonBox', W.QDialogButtonBox, 0, 2, 2)):
            widget = self.findChild(kind, name)
            grid.removeWidget(widget)
            fields.addWidget(widget, row, column, row_span, 1)
        fields.setColumnStretch(1, 1)
        buttons = self.findChild(W.QDialogButtonBox, 'buttonBox')
        buttons.setOrientation(Qt.Horizontal)
        buttons.setCenterButtons(False)
        for button in buttons.buttons():
            button.setCursor(Qt.PointingHandCursor)
            role = buttons.buttonRole(button)
            if role == W.QDialogButtonBox.AcceptRole:
                button.setObjectName('primary')
            elif role == W.QDialogButtonBox.RejectRole:
                button.setObjectName('fileCancelButton')
        fields.setAlignment(buttons, Qt.AlignRight | Qt.AlignBottom)
        if self.fileMode() == W.QFileDialog.Directory:
            self.findChild(W.QLabel, 'fileTypeLabel').hide()
            self.findChild(W.QComboBox, 'fileTypeCombo').hide()
        footer_box.addLayout(fields)
        grid.removeWidget(self.file_splitter)
        for row in range(grid.rowCount()):
            grid.setRowStretch(row, 0)
        for column in range(grid.columnCount()):
            grid.setColumnStretch(column, 0)
        grid.setContentsMargins(20, 18, 20, 18)
        grid.setSpacing(14)
        grid.addWidget(toolbar, 0, 0)
        grid.addWidget(self.file_splitter, 1, 0)
        grid.addWidget(footer, 2, 0)
        grid.setRowStretch(1, 1)
        grid.setColumnStretch(0, 1)

    def retranslate(self):
        self.setWindowTitle(render(self._title))
        self.setLabelText(W.QFileDialog.LookIn, render(ui_text('当前位置')))
        self.setLabelText(W.QFileDialog.FileName, render(ui_text('目录') if self.fileMode() == W.QFileDialog.Directory else ui_text('文件名')))
        self.setLabelText(W.QFileDialog.FileType, render(ui_text('文件类型')))
        self.setLabelText(W.QFileDialog.Accept, render(ui_text('选择')))
        self.setLabelText(W.QFileDialog.Reject, render(ui_text('取消')))
        self.locations_title.setText(render(ui_text('常用位置')))
        self.listing_title.setText(render(ui_text('文件夹') if self.fileMode() == W.QFileDialog.Directory else ui_text('文件与文件夹')))
        for name, title in (('backButton', ui_text('后退')), ('forwardButton', ui_text('前进')),
                            ('toParentButton', ui_text('上一级目录')), ('listModeButton', ui_text('列表视图')),
                            ('detailModeButton', ui_text('详细信息视图'))):
            self.toolbar_buttons[name].setToolTip(render(title))
            self.toolbar_buttons[name].setAccessibleName(render(title))

    def refresh_toolbar(self):
        from lcsc3d.ui.app_theme import theme_manager
        from lcsc3d.ui.ui_components import icon
        from PySide6.QtGui import QIcon
        tokens = theme_manager().tokens
        size = max(20, min(22, round(tokens.get('font_size', 13) * 1.5)))
        for name, symbol in (('backButton', 'back'), ('forwardButton', 'forward'),
                             ('toParentButton', 'parent-folder'), ('listModeButton', 'list-view'),
                             ('detailModeButton', 'detail-view')):
            button = self.toolbar_buttons[name]
            image = icon(symbol, tokens['accent_ink'], size)
            disabled = icon(symbol, tokens['disabled'], size)
            image.addPixmap(disabled.pixmap(size * 2, size * 2), QIcon.Disabled)
            button.setIcon(image)
            button.setIconSize(QSize(size, size))
            # Qt's stock file-dialog buttons have a narrow fixed size. Material's
            # default 12px side borders used to consume their entire icon area.
            button.setFixedSize(size + 10, size + 10)
        self.update_view_buttons()

    def update_view_buttons(self):
        self.toolbar_buttons['listModeButton'].setChecked(self.viewMode() == W.QFileDialog.List)
        self.toolbar_buttons['detailModeButton'].setChecked(self.viewMode() == W.QFileDialog.Detail)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange and hasattr(self, 'toolbar_buttons'):
            self.retranslate()

    def showEvent(self, event):
        super().showEvent(event)
        # QFileDialog initializes its native captions again on first display.
        self.retranslate()

    def accept(self):
        from pathlib import Path
        paths = self.selectedFiles()
        try:
            valid = bool(paths) and (Path(paths[0]).is_dir() if self.fileMode() == W.QFileDialog.Directory else Path(paths[0]).is_file())
        except OSError:
            valid = False
        if not valid:
            notify(self, ui_text('请选择有效路径'), ui_text('所选文件或文件夹不存在，请重新选择。'), severity='warning')
            return
        super().accept()


def choose_path(parent, title, path, callback, *, filter='', directory=False):
    page = FilePage(parent, title, path, filter, directory)
    page.accepted.connect(lambda: callback(page.selectedFiles()[0]) if page.selectedFiles() else None)
    page.finished.connect(page.deleteLater)
    page.show()
    return page

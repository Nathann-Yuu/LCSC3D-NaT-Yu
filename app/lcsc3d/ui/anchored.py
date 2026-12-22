"""Anchored dropdown surfaces and combo boxes without page dependencies."""
from PySide6 import QtWidgets as W
from PySide6.QtCore import Qt, QEvent, QPoint, QSize, QRect, QRectF, QObject
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPen
from lcsc3d.core.i18n import render


class AnchoredPanel(W.QFrame):
    """A dropdown that remains a child of the application, never a Qt popup."""
    def __init__(self, anchor):
        super().__init__(anchor.window(), Qt.Widget)
        self.anchor = anchor
        self._filter_installed = False
        self.setObjectName('anchoredPanel')
        self.hide()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._filter_installed:
            W.QApplication.instance().installEventFilter(self)
            self._filter_installed = True

    def hideEvent(self, event):
        if self._filter_installed:
            app = W.QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._filter_installed = False
        super().hideEvent(event)

    def paintEvent(self, event):
        from lcsc3d.ui.app_theme import theme_manager
        from lcsc3d.ui.control_painting import rounded_surface
        c = theme_manager().tokens
        painter = QPainter(self)
        rounded_surface(painter, self.rect(), c['surface'], c['border'], 9)

    def place(self, height, width=None, align=None):
        self.preferred_height = height
        self.preferred_width = width
        if align is not None:
            self.preferred_align = align
        align = getattr(self, 'preferred_align', 'right')
        root = self.parentWidget()
        position = self.anchor.mapTo(root, QPoint(0, self.anchor.height() + 4))
        left = self.anchor.mapTo(root, QPoint(0, 0)).x()
        right = self.anchor.mapTo(root, QPoint(self.anchor.width(), 0)).x()
        width = self.anchor.width() if width is None else width
        width = min(width, max(24, root.width() - 16))
        if align == 'center':
            center = left + self.anchor.width() / 2
            x = int(round(center - width / 2))
        else:
            x = right - width
        x = min(max(8, x), max(8, root.width() - width - 8))
        self.setGeometry(x, position.y(), width,
                         min(height, max(24, root.height() - position.y() - 8)))

    def eventFilter(self, watched, event):
        if not self.isVisible():
            return super().eventFilter(watched, event)
        root = self.parentWidget()
        kind = event.type()
        if kind == QEvent.MouseButtonPress and hasattr(event, 'globalPosition'):
            point = event.globalPosition().toPoint()
            if (not self.rect().contains(self.mapFromGlobal(point))
                    and not self.anchor.rect().contains(self.anchor.mapFromGlobal(point))):
                self.hide()
        elif kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.hide()
            self.anchor.setFocus()
            return True
        elif kind == QEvent.ApplicationDeactivate:
            self.hide()
        elif kind == QEvent.WindowDeactivate and (watched is root or watched is root.windowHandle()):
            self.hide()
        elif watched is root and kind in (QEvent.Resize, QEvent.Hide):
            self.hide()
        elif watched is self.anchor and kind == QEvent.Hide:
            self.hide()
        elif watched is self.anchor and kind in (QEvent.Resize, QEvent.Move):
            self.place(self.preferred_height, self.preferred_width)
        return super().eventFilter(watched, event)


class AccountPanel(AnchoredPanel):
    """Compact account summary popover sized to its content."""
    def __init__(self, anchor):
        super().__init__(anchor)
        self._actions = []
        self.buttons = []
        self.rows = W.QVBoxLayout(self)
        self.rows.setContentsMargins(18, 16, 18, 14)
        self.rows.setSpacing(7)
        self.heading = W.QLabel(render('立创商城账号'))
        self.heading.setObjectName('accountPanelHeading')
        self.name = W.QLabel()
        self.name.setObjectName('accountPanelName')
        self.name.setWordWrap(True)
        self.name.setTextFormat(Qt.PlainText)
        self.name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status = W.QLabel()
        self.status.setObjectName('accountPanelStatus')
        self.status.setWordWrap(False)
        self.status.setSizePolicy(W.QSizePolicy.Maximum, W.QSizePolicy.Fixed)
        self.divider = W.QFrame()
        self.divider.setObjectName('accountPanelDivider')
        self.divider.setFixedHeight(1)
        self.note = W.QLabel()
        self.note.setObjectName('accountPanelNote')
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.PlainText)
        for widget in (self.heading, self.name):
            self.rows.addWidget(widget)
        self.rows.addWidget(self.status, 0, Qt.AlignLeft)
        self.rows.addSpacing(2)
        self.rows.addWidget(self.divider)
        self.rows.addSpacing(2)
        self.status.hide()
        self.note.hide()
        self.rows.addWidget(self.note)
        self.shadow = W.QGraphicsDropShadowEffect(self)
        self.shadow.setBlurRadius(26)
        self.shadow.setOffset(0, 7)
        self.shadow.setColor(QColor(15, 23, 42, 90))
        self.setGraphicsEffect(self.shadow)

    def set_account(self, name, status='', note=''):
        self.name.setText(render(name))
        self.name.setToolTip(render(name))
        self.status.setText(render(status))
        self.status.setVisible(bool(status))
        self.note.setText(render(note))
        self.note.setVisible(bool(note))

    def addAction(self, text, callback=None):
        action = QAction(render(text), self)
        button = W.QPushButton(render(text))
        button.setObjectName('accountPanelAction')
        button.setSizePolicy(W.QSizePolicy.Maximum, W.QSizePolicy.Fixed)
        button.setMinimumWidth(88)
        button.setMinimumHeight(30)
        button.setToolTip(text)
        action.changed.connect(lambda: button.setEnabled(action.isEnabled()))
        button.clicked.connect(lambda: (self.hide(), action.trigger()))
        if callback:
            action.triggered.connect(callback)
        row = W.QWidget()
        row_layout = W.QHBoxLayout(row)
        row_layout.setContentsMargins(0, 4, 0, 0)
        row_layout.setSpacing(0)
        row_layout.addStretch(1)
        row_layout.addWidget(button)
        self.rows.addWidget(row)
        self._actions.append(action)
        self.buttons.append(button)
        return action

    def actions(self):
        return self._actions

    def popup(self, unused=None):
        self.ensurePolished()
        root = self.parentWidget()
        width = min(max(self.anchor.width(), 280), max(240, root.width() - 16))
        if self.rows.hasHeightForWidth():
            height = self.rows.heightForWidth(width)
        else:
            height = self.rows.sizeHint().height()
        height = max(height, self.sizeHint().height())
        self.place(height, width=width)
        self.show()
        self.raise_()


class ComboChoiceDelegate(W.QStyledItemDelegate):
    """Paint the entire row, without stylesheet padding or focus overlays."""
    @staticmethod
    def _row_height(view):
        return max(28, view.fontMetrics().height() + 10)

    def sizeHint(self, option, index):
        return QSize(0, self._row_height(self.parent()))

    def paint(self, painter, option, index):
        from lcsc3d.ui.app_theme import theme_manager
        c = theme_manager().tokens
        view = self.parent()
        prepared = W.QStyleOptionViewItem(option)
        self.initStyleOption(prepared, index)
        selected = bool(prepared.state & W.QStyle.State_Selected)
        enabled = bool(prepared.state & W.QStyle.State_Enabled)
        hovered = bool(prepared.state & W.QStyle.State_MouseOver)
        row = QRect(prepared.rect)
        row.setLeft(3)
        row.setRight(view.viewport().width() - 4)
        row.adjust(0, 2, 0, -2)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(view.viewport().rect()), 7, 7)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setClipPath(clip, Qt.IntersectClip)
        if selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c['accent_soft']))
            painter.drawRoundedRect(QRectF(row), 6, 6)
        elif hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(c['hover']))
            painter.drawRoundedRect(QRectF(row), 6, 6)
        text_rect = row.adjusted(10, 0, -10, 0)
        if not prepared.icon.isNull():
            extent = min(prepared.decorationSize.width(), row.height() - 4)
            rect = QRect(text_rect.left(), row.center().y() - extent // 2, extent, extent)
            prepared.icon.paint(painter, W.QStyle.visualRect(prepared.direction, row, rect),
                                Qt.AlignCenter, QIcon.Normal if enabled else QIcon.Disabled)
            text_rect.adjust(extent + 4, 0, 0, 0)
        painter.setFont(prepared.font)
        painter.setPen(QColor(c['disabled' if not enabled else 'accent_ink' if selected else 'text']))
        text = prepared.fontMetrics.elidedText(prepared.text, Qt.ElideRight, text_rect.width())
        painter.drawText(W.QStyle.visualRect(prepared.direction, row, text_rect),
                         W.QStyle.visualAlignment(prepared.direction, Qt.AlignHCenter) | Qt.AlignVCenter,
                         text)
        painter.restore()


class ComboDropdown(QObject):
    """Shared popup behavior, also used by Qt's embedded file chooser fields."""
    def __init__(self, combo, *, intercept=False):
        super().__init__(combo)
        self.combo = combo
        self.frame = None
        self.view = None
        if intercept:
            combo.installEventFilter(self)

    def show(self):
        combo = self.combo
        if not combo.count():
            return
        if self.frame is not None and self.frame.isVisible():
            self.hide()
            return
        if self.frame is None:
            self.frame = AnchoredPanel(combo)
            combo.destroyed.connect(self.frame.deleteLater)
            layout = W.QVBoxLayout(self.frame)
            layout.setContentsMargins(2, 2, 2, 2)
            layout.setSpacing(0)
            self.view = W.QListView(self.frame)
            self.view.setObjectName('comboChoices')
            self.view.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
            self.view.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
            self.view.setUniformItemSizes(True)
            self.view.setSpacing(0)
            self.view.setMouseTracking(True)
            self.view.setItemDelegate(ComboChoiceDelegate(self.view))
            self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.view.clicked.connect(self.choose_index)
            self.view.installEventFilter(self)
            layout.addWidget(self.view)
        root = combo.window()
        if self.frame.parentWidget() is not root:
            self.frame.setParent(root, Qt.Widget)
        # Bring a field near the bottom of a scrollable page up far enough to
        # fit its list, instead of centering the popup on the selected item.
        ancestor = combo.parentWidget()
        while ancestor is not None:
            if isinstance(ancestor, W.QScrollArea):
                ancestor.ensureWidgetVisible(combo, 0, 240)
                break
            ancestor = ancestor.parentWidget()
        view = self.view
        view.setModel(combo.model())
        view.setModelColumn(combo.modelColumn())
        view.setRootIndex(combo.rootModelIndex())
        row_height = ComboChoiceDelegate._row_height(view)
        view.setStyleSheet(
            f'QListView {{background:transparent;padding:0;margin:0;border:0;outline:0;}} '
            f'QListView::item {{min-height:{row_height}px;padding:0;margin:0;border:0;background:transparent;}}')
        index = combo.model().index(max(0, combo.currentIndex()), combo.modelColumn(), combo.rootModelIndex())
        view.setCurrentIndex(index)
        view.doItemsLayout()
        row_height = max(row_height, view.sizeHintForRow(0))
        self.frame.place(min(6, combo.maxVisibleItems(), combo.count()) * row_height + 4, align='center')
        self.frame.show()
        self.frame.raise_()
        view.scrollTo(index, W.QAbstractItemView.PositionAtCenter)
        view.setFocus(Qt.PopupFocusReason)

    def choose_index(self, index):
        if index.isValid() and index.flags() & Qt.ItemIsEnabled:
            self.combo.setCurrentIndex(index.row())
            self.combo.activated.emit(index.row())
            self.combo.textActivated.emit(self.combo.currentText())
            self.hide()
            self.combo.setFocus()

    def hide(self):
        if self.frame is not None:
            self.frame.hide()

    def eventFilter(self, watched, event):
        if watched is self.combo:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self.show()
                return True
            if event.type() == QEvent.KeyPress and (event.key() in (Qt.Key_Space, Qt.Key_F4)
                    or event.key() == Qt.Key_Down and event.modifiers() & Qt.AltModifier):
                self.show()
                return True
        if watched is self.view and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.choose_index(self.view.currentIndex())
                return True
            if event.key() == Qt.Key_Escape:
                self.hide()
                self.combo.setFocus()
                return True
        return super().eventFilter(watched, event)


def combo_content_width(combo, *, minimum=96, maximum=240, extra=0):
    """Width that fits the widest item without leaving a long empty tail."""
    combo.ensurePolished()
    metrics = combo.fontMetrics()
    icon_width = max(16, combo.iconSize().width()) + 4
    text_width = 0
    for index in range(combo.count()):
        width = metrics.horizontalAdvance(combo.itemText(index))
        if not combo.itemIcon(index).isNull():
            width += icon_width
        if width > text_width:
            text_width = width
    return int(max(minimum, min(maximum, text_width + 48 + extra)))


def fit_combo_group(combos, *, minimum=96, maximum=240, extra=0):
    combos = tuple(combos)
    import weakref
    refs = tuple(weakref.ref(combo) for combo in combos)
    for combo in combos:
        combo._fit_settings = None
        combo._fit_group = (refs, minimum, maximum, extra)
    combos[0]._apply_fit_width()
    return combos[0].width()


class AnchoredComboBox(W.QComboBox):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dropdown = ComboDropdown(self)
        self.setMaxVisibleItems(6)
        self._fit_settings = None
        self._fit_group = None

    def fit_content_width(self, *, minimum=96, maximum=240, extra=0):
        self._fit_group = None
        self._fit_settings = (minimum, maximum, extra)
        self._apply_fit_width()

    def _apply_fit_width(self):
        group = getattr(self, '_fit_group', None)
        if group is not None:
            refs, minimum, maximum, extra = group
            members = [ref() for ref in refs]
            if all(member is not None for member in members):
                width = max(combo_content_width(combo, minimum=minimum, maximum=maximum, extra=extra)
                            for combo in members)
                for combo in members:
                    if combo.minimumWidth() != width or combo.maximumWidth() != width:
                        combo.setFixedWidth(width)
            return
        settings = getattr(self, '_fit_settings', None)
        if settings is None:
            return
        width = combo_content_width(self, minimum=settings[0], maximum=settings[1], extra=settings[2])
        if self.minimumWidth() != width or self.maximumWidth() != width:
            self.setFixedWidth(width)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._apply_fit_width()

    @property
    def popup_frame(self):
        return self.dropdown.frame

    def view(self):
        return self.dropdown.view or super().view()

    def paintEvent(self, event):
        if self.isEditable():
            super().paintEvent(event)
            return
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox
        from lcsc3d.ui.app_theme import theme_manager
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        text = option.currentText
        option.currentText = ''
        painter = QPainter(self)
        style = self.style()
        style.drawComplexControl(QStyle.CC_ComboBox, option, painter, self)
        if text:
            rect = style.subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
            if rect.width() > 0:
                painter.setFont(self.font())
                painter.setPen(QPen(QColor(theme_manager().tokens['text' if self.isEnabled() else 'disabled'])))
                elided = self.fontMetrics().elidedText(text, Qt.ElideRight, max(0, rect.width() - 4))
                painter.drawText(rect, int(Qt.AlignCenter), elided)
        painter.end()

    def showPopup(self):
        self.dropdown.show()

    def hidePopup(self):
        self.dropdown.hide()
        super().hidePopup()

    def wheelEvent(self, event):
        # Wheel input must not change the current item by accident. An open
        # dropdown scrolls its own list; a closed combo lets the page scroll.
        frame = self.dropdown.frame
        if frame is not None and frame.isVisible() and self.dropdown.view is not None:
            bar = self.dropdown.view.verticalScrollBar()
            bar.setValue(bar.value() - event.angleDelta().y() // 2)
            event.accept()
            return
        event.ignore()

    def hideEvent(self, event):
        self.hidePopup()
        super().hideEvent(event)

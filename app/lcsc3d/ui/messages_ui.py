"""Searchable, newest-first notification history with a clear list/detail layout."""
from datetime import datetime

from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (QApplication, QVBoxLayout, QHBoxLayout, QHeaderView,
                               QAbstractItemView, QFrame, QSizePolicy, QStyle,
                               QStyledItemDelegate, QStyleOptionViewItem)

from lcsc3d.core.app_logging import log_event
from lcsc3d.core.i18n import text as ui_text, message as ui_message, register
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.ui.localized_widgets import (QDialog, QLabel, QLineEdit, QComboBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QPlainTextEdit)
from lcsc3d.ui.ui_components import title_block

LEVEL_LABELS = dict(info='信息', success='成功', warning='提醒', error='错误')
ENTRY_ROLE = Qt.UserRole + 1


def _message_card():
    frame = QFrame()
    frame.setObjectName('pageCard')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(8)
    return frame, layout


class MessagePreviewDelegate(QStyledItemDelegate):
    """Keep the title readable and show one muted summary line underneath."""
    def __init__(self, table):
        super().__init__(table)
        self.table = table

    def sizeHint(self, option, index):
        metrics = self.table.fontMetrics()
        return QSize(120, max(54, metrics.lineSpacing() * 2 + 18))

    def paint(self, painter, option, index):
        prepared = QStyleOptionViewItem(option)
        self.initStyleOption(prepared, index)
        entry = index.data(ENTRY_ROLE) or {}
        title = prepared.text
        preview = ' '.join(str(entry.get('message', '')).split())
        prepared.text = ''
        style = prepared.widget.style()
        style.drawControl(QStyle.CE_ItemViewItem, prepared, painter, prepared.widget)
        tokens = theme_manager().tokens
        selected = bool(prepared.state & QStyle.State_Selected)
        ink = QColor(tokens['text'])
        muted = QColor(tokens['muted'])
        rect = QRectF(prepared.rect).adjusted(10, 6, -10, -6)
        painter.save()
        painter.setRenderHint(painter.RenderHint.TextAntialiasing)
        painter.setClipRect(prepared.rect)
        font = QFont(prepared.font)
        bold = QFont(font)
        bold.setBold(True)
        title_metrics = QFontMetrics(bold)
        body_metrics = QFontMetrics(font)
        title_text = title_metrics.elidedText(title, Qt.ElideRight, int(rect.width()))
        painter.setFont(bold)
        painter.setPen(ink)
        painter.drawText(QRectF(rect.x(), rect.y(), rect.width(), title_metrics.height()),
                         Qt.AlignLeft | Qt.AlignVCenter, title_text)
        y = rect.y() + title_metrics.height() + 2
        preview_text = body_metrics.elidedText(preview, Qt.ElideRight, int(rect.width()))
        painter.setFont(font)
        painter.setPen(muted)
        painter.drawText(QRectF(rect.x(), y, rect.width(), body_metrics.height()),
                         Qt.AlignLeft | Qt.AlignVCenter, preview_text)
        painter.restore()


class MessagesPage(QDialog):
    def __init__(self, history, parent):
        super().__init__(parent)
        self.history = history
        self.rows = []
        self.search_texts = {}
        self.setWindowTitle(ui_text('消息'))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 12, 22, 12)
        layout.setSpacing(10)
        layout.addWidget(title_block(ui_text('消息'), ui_text('软件弹出的通知会保存在这里，最新在前'), large=True))

        toolbar = QFrame()
        toolbar.setObjectName('storeToolbar')
        filters = QHBoxLayout(toolbar)
        filters.setContentsMargins(12, 8, 12, 8)
        filters.setSpacing(8)
        self.search = QLineEdit()
        self.search.setObjectName('storeFilter')
        self.search.setPlaceholderText(ui_text('搜索标题或内容'))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(220)
        self.search.setMaximumWidth(520)
        filters.addWidget(self.search, 1)
        self.level = QComboBox()
        self.level.setObjectName('storeSelector')
        self.level.setMinimumWidth(170)
        self.level.addItem(ui_text('全部类型'), '')
        for key, value in LEVEL_LABELS.items():
            self.level.addItem(ui_text(value), key)
        filters.addWidget(self.level)
        self.count_label = QLabel('')
        self.count_label.setObjectName('storeMeta')
        filters.addWidget(self.count_label)
        filters.addStretch()
        self.clear_button = QPushButton(ui_text('清空记录'))
        self.clear_button.setObjectName('compactButton')
        self.clear_button.clicked.connect(self.history.clear)
        filters.addWidget(self.clear_button)
        layout.addWidget(toolbar)

        body = QHBoxLayout()
        body.setSpacing(12)
        list_card, list_layout = _message_card()
        list_head = QHBoxLayout()
        list_head.setSpacing(8)
        list_title = QLabel(ui_text('消息列表'))
        list_title.setObjectName('cardHeading')
        list_head.addWidget(list_title)
        list_head.addStretch()
        list_layout.addLayout(list_head)
        self.table = QTableWidget(0, 3)
        self.table.setObjectName('messagesTable')
        self.table.setHorizontalHeaderLabels([ui_text('时间'), ui_text('类型'), ui_text('标题')])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setWordWrap(False)
        self.table.setFocusPolicy(Qt.StrongFocus)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(56)
        self.table.setMinimumHeight(260)
        self.table.setItemDelegateForColumn(2, MessagePreviewDelegate(self.table))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setStretchLastSection(True)
        list_layout.addWidget(self.table, 1)
        body.addWidget(list_card, 11)

        detail_card, detail_layout = _message_card()
        detail_title = QLabel(ui_text('消息详情'))
        detail_title.setObjectName('cardHeading')
        detail_layout.addWidget(detail_title)
        detail_head = QHBoxLayout()
        detail_head.setSpacing(8)
        self.detail_level = QLabel('')
        self.detail_level.setObjectName('messageBadge')
        self.detail_level.hide()
        self.detail_time = QLabel('')
        self.detail_time.setObjectName('muted')
        detail_head.addWidget(self.detail_level)
        detail_head.addWidget(self.detail_time)
        detail_head.addStretch()
        detail_layout.addLayout(detail_head)
        self.detail_title = QLabel('')
        self.detail_title.setObjectName('messageTitle')
        self.detail_title.setWordWrap(True)
        self.detail_title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail_title.hide()
        detail_layout.addWidget(self.detail_title)
        self.details = QPlainTextEdit()
        self.details.setObjectName('messageBody')
        self.details.setReadOnly(True)
        self.details.setPlaceholderText(ui_text('选择左侧消息查看完整内容'))
        self.details.setMinimumHeight(200)
        self.details.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        detail_layout.addWidget(self.details, 1)
        detail_footer = QHBoxLayout()
        detail_footer.addStretch()
        self.copy_button = QPushButton(ui_text('复制消息'))
        self.copy_button.setObjectName('compactButton')
        self.copy_button.clicked.connect(self.copy_current)
        detail_footer.addWidget(self.copy_button)
        detail_layout.addLayout(detail_footer)
        body.addWidget(detail_card, 9)
        layout.addLayout(body, 1)

        self.status = QLabel('')
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.search.textChanged.connect(self.reload)
        self.level.currentIndexChanged.connect(self.reload)
        self.history.changed.connect(self.reload)
        self.table.currentCellChanged.connect(self.show_current)
        theme_manager().changed.connect(self.refresh_theme)
        register(self)
        self.reload()

    def retranslate(self):
        super().retranslate()
        if hasattr(self, 'table'):
            self.reload()

    def refresh_theme(self):
        if not hasattr(self, 'table'):
            return
        self.table.verticalHeader().setDefaultSectionSize(
            max(54, self.table.fontMetrics().lineSpacing() * 2 + 18))
        self.reload()

    @staticmethod
    def _time_text(entry):
        return datetime.fromisoformat(entry['time']).astimezone().strftime('%Y-%m-%d %H:%M:%S')

    def _severity_color(self, severity):
        tokens = theme_manager().tokens
        return QColor(tokens.get({'success': 'success', 'warning': 'warning', 'error': 'error'}.get(severity, 'accent_ink')))

    def reload(self):
        selected = self.rows[self.table.currentRow()]['id'] if 0 <= self.table.currentRow() < len(self.rows) else None
        query, level = self.search.text().casefold().strip(), self.level.currentData()
        texts = {}
        for entry in self.history.entries:
            source = entry['title'], entry['message'], entry['details']
            previous = self.search_texts.get(entry['id'])
            texts[entry['id']] = previous if previous and previous[0] == source else (source, '\n'.join(source).casefold())
        self.search_texts = texts
        rows = [e for e in self.history.entries if (not level or e['severity'] == level)
                and (not query or query in texts[e['id']][1])]
        self.table.blockSignals(True)
        updating = self.table.updatesEnabled()
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(rows))
            for row, entry in enumerate(rows):
                severity = ui_text(LEVEL_LABELS[entry['severity']])
                for column, value in enumerate((self._time_text(entry), severity, entry['title'])):
                    item = QTableWidgetItem(value)
                    item.setToolTip(entry['message'])
                    if column == 1:
                        item.setForeground(self._severity_color(entry['severity']))
                    if column == 2:
                        item.setData(ENTRY_ROLE, entry)
                    self.table.setItem(row, column, item)
            self.rows = rows
            index = next((i for i, e in enumerate(rows) if e['id'] == selected), 0)
            if rows:
                self.table.selectRow(index)
                self.table.setCurrentCell(index, 0)
            else:
                self.table.setCurrentCell(-1, -1)
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(updating)
        self.count_label.setText(ui_message('共 {0} 条', len(rows)))
        self.status.setText(ui_text('消息保存失败，当前记录仅在本次运行中可用。') if self.history.save_failed else
            ui_message('显示 {0} / {1} 条消息，保留最近 500 条。', len(self.rows), len(self.history.entries)))
        self.clear_button.setEnabled(bool(self.history.entries))
        self.show_current()

    def show_current(self, *args):
        row = self.table.currentRow()
        entry = self.rows[row] if 0 <= row < len(self.rows) else None
        if entry is None:
            self.detail_level.hide()
            self.detail_time.setText('')
            self.detail_title.setText('')
            self.detail_title.hide()
            self.details.setPlainText('')
            self.copy_button.setEnabled(False)
            return
        self.detail_level.setText(ui_text(LEVEL_LABELS[entry['severity']]))
        self.detail_level.setProperty('severity', entry['severity'])
        self.detail_level.style().unpolish(self.detail_level)
        self.detail_level.style().polish(self.detail_level)
        self.detail_level.show()
        self.detail_time.setText(self._time_text(entry))
        self.detail_title.setText(entry['title'])
        self.detail_title.show()
        self.details.setPlainText('\n\n'.join(filter(None, (entry['message'], entry['details']))))
        self.copy_button.setEnabled(True)

    def copy_current(self):
        if self.copy_button.isEnabled():
            row = self.table.currentRow()
            entry = self.rows[row]
            QApplication.clipboard().setText('\n\n'.join(filter(None, (entry['title'], entry['message'], entry['details']))))
            log_event('INFO', 'notification.history_copied', message_id=entry['id'])
"""An order's goods, displayed inside the existing Orders content area."""
from decimal import Decimal

from PySide6.QtCore import Qt, Signal, QSize, QEvent, QTimer
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout
from lcsc3d.ui.table_utils import native_table, table_cell, copy_part_cell, show_cell_tooltip
from lcsc3d.core.i18n import text as tr, message as msg
from lcsc3d.ui.localized_widgets import QLabel, QPushButton, QTableWidgetItem
from lcsc3d.ui.ui_components import surface
from lcsc3d.ui.product_summary import ProductSummaryDelegate, set_product_summary


class OrderDetailPanel(QWidget):
    back_requested = Signal()
    refresh_requested = Signal()
    open_requested = Signal(str)
    download_requested = Signal(object)
    thumbnails_requested = Signal()
    preview_requested = Signal(object)
    part_copied = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.order = None
        self.rows = []
        self.loaded = False
        self.import_enabled = True
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 8, 0, 0); layout.setSpacing(8)
        header = QHBoxLayout(); header.setSpacing(8)
        self.heading = QLabel(tr('订单商品')); self.heading.setObjectName('section')
        self.heading.setTextFormat(Qt.PlainText); self.heading.setWordWrap(True)
        header.addWidget(self.heading, 1)
        self.refresh = QPushButton(tr('刷新明细')); self.refresh.setObjectName('compactButton'); self.refresh.clicked.connect(self.refresh_requested)
        header.addWidget(self.refresh)
        self.details = QPushButton(tr('查看订单详情'))
        self.details.setObjectName('compactButton')
        self.details.setToolTip(str(tr('在外部浏览器查看商城完整订单')))
        self.details.clicked.connect(lambda: self.open_requested.emit(self.order['url']) if self.order else None)
        header.addWidget(self.details)
        self.back = QPushButton(tr('返回订单列表')); self.back.setObjectName('compactButton'); self.back.clicked.connect(self.back_requested)
        header.addWidget(self.back)
        layout.addLayout(header)
        self.hint = QLabel(''); self.hint.setObjectName('storeMeta')
        self.hint.setTextFormat(Qt.PlainText); self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        card, body = surface(); body.setContentsMargins(0, 0, 0, 0)
        self.table = native_table(['', '商品编号', '商品 / 简介', '封装', '购买数量', '单价', '金额', '类别', '图片'], 2, checkable=True)
        self.table.setObjectName('orderDetailProducts')
        self.table.horizontalHeader().setToolTip('')
        self.table.summary_delegate = ProductSummaryDelegate(self.table)
        self.table.hideColumn(3)
        self.table.thumbnail_column = 8
        self.table.thumbnail_channel = 'order-thumbnails'
        self.table.thumbnail_visible_only = True
        self.thumbnail_timer = QTimer(self); self.thumbnail_timer.setSingleShot(True)
        self.thumbnail_timer.timeout.connect(self.thumbnails_requested)
        self.table.setIconSize(QSize(48, 48)); self.table.setColumnWidth(8, 70)
        visual_order = [0, 8, 1, 2, 4, 5, 6, 7, 3]
        header_view = self.table.horizontalHeader()
        for position, logical in enumerate(visual_order):
            current = header_view.visualIndex(logical)
            if current != position:
                header_view.moveSection(current, position)
        self.table.verticalScrollBar().valueChanged.connect(lambda: self.thumbnail_timer.start(0))
        self.table.viewport().installEventFilter(self)
        self.table.cellDoubleClicked.connect(self.preview)
        self.table.cellClicked.connect(self._cell_clicked)
        for column, width in ((0, 34), (1, 135), (3, 130), (4, 120), (5, 120), (6, 130), (7, 100)):
            self.table.setColumnWidth(column, width)
        for column in (1, 4, 5, 6, 7):
            header_item = self.table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setTextAlignment(Qt.AlignCenter)
        self.table.itemChanged.connect(lambda item: self.update_actions() if item.column() == 0 else None)
        self.table.checks_changed.connect(self.update_actions)
        body.addWidget(self.table); layout.addWidget(card, 1)
        footer = QHBoxLayout(); footer.setSpacing(8)
        self.select = QPushButton(tr('全选器件 / 取消')); self.select.setObjectName('compactButton'); self.select.clicked.connect(self.toggle_selection)
        footer.addWidget(self.select)
        self.summary = QLabel(''); self.summary.setTextFormat(Qt.PlainText); self.summary.setWordWrap(True)
        footer.addWidget(self.summary, 1)
        self.download = QPushButton(tr('加入下载列表')); self.download.setObjectName('primary')
        self.download.clicked.connect(lambda: self.download_requested.emit(self.selected_rows()))
        footer.addWidget(self.download); layout.addLayout(footer)
        self.clear()

    def begin(self, order):
        self.clear()
        self.order = dict(order)
        self.heading.setText(msg('订单商品 · {0}', order['code']) + '\n' +
                             ' · '.join(value for value in (order.get('date'), order.get('status'), order.get('payment')) if value))
        self.hint.setText(tr('正在读取订单商品…'))
        self.details.setEnabled(True)

    def show_result(self, result):
        self.rows = result['items']
        self.table.blockSignals(True); self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            choice = QTableWidgetItem()
            flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
            if row['downloadable']:
                flags |= Qt.ItemIsUserCheckable
                choice.setCheckState(Qt.Unchecked)
            choice.setFlags(flags); self.table.setItem(index, 0, choice)
            title = '\n'.join(dict.fromkeys(value for value in (row['title'], row['name']) if value))
            for col, value in ((1, row['code']), (2, title), (3, row['package']),
                               (4, (row['quantity'] + ' ' + row['unit']).strip()), (7, row['kind'])):
                cell = table_cell(self.table, index, col, value or '—', center=col in (1, 4, 7), tooltip=False)
                if col == 1:
                    cell.setToolTip(str(tr('单击复制')))
            self.table.item(index, 1).setData(Qt.UserRole, row)
            set_product_summary(self.table.item(index, 2), row)
            for col, key in ((5, 'price'), (6, 'total')):
                value = row[key]
                if value:
                    value = (format(Decimal(value), '.2f') if key == 'total' else value) + ('/' + row['unit'] if key == 'price' and row['unit'] else '')
                table_cell(self.table, index, col, result['currency'] + value if value else '—', center=True, tooltip=False)
            photo = QTableWidgetItem('…' if row.get('image') or row.get('part') else '—')
            photo.setTextAlignment(Qt.AlignCenter)
            photo.setData(Qt.UserRole, row.get('image') or ('lcsc-part:' + row['part'] if row.get('part') else ''))
            self.table.setItem(index, self.table.thumbnail_column, photo)
        self.table.blockSignals(False)
        self.table.sync_selection_from_checks()
        self.loaded = True
        self.refresh.setEnabled(True)
        self.hint.setText(msg('共 {0} 项 · 勾选器件可加入下载列表。', len(self.rows)) if self.rows else tr('订单暂无商品明细。'))
        amounts = []
        for title, key in (('订单总额', 'total'), ('商品金额', 'goods_total'), ('运费', 'freight')):
            value = format(Decimal(result[key]), '.2f') if result[key] else '—'
            amounts.append(tr(title) + ' ' + (result['currency'] + value if result[key] else value))
        self.summary.setText(tr(' · ').join(amounts))
        self.update_actions()

    def eventFilter(self, watched, event):
        if watched is self.table.viewport() and event.type() in (QEvent.Show, QEvent.Resize):
            self.thumbnail_timer.start(0)
        return super().eventFilter(watched, event)

    def preview(self, index, column):
        if column == self.table.thumbnail_column and 0 <= index < len(self.rows):
            self.preview_requested.emit(self.rows[index])

    def _cell_clicked(self, row, column):
        part = copy_part_cell(self.table, row, column)
        if part:
            show_cell_tooltip(self.table, row, column, str(tr('已复制商品编号')))
            self.part_copied.emit(part)

    def fail(self, error):
        self.loaded = False
        self.hint.setText(str(error)); self.refresh.setEnabled(True)
        self.update_actions()

    def selected_rows(self):
        return [row for index, row in enumerate(self.rows) if row['downloadable']
                and self.table.item(index, 0).checkState() == Qt.Checked]

    def toggle_selection(self):
        rows = [index for index, row in enumerate(self.rows) if row['downloadable']]
        if not rows:
            return
        checked = not all(self.table.is_checked(index) for index in rows)
        self.table.set_checked_rows(rows, checked)

    def update_actions(self):
        self.select.setEnabled(self.loaded and any(row['downloadable'] for row in self.rows))
        self.download.setEnabled(self.loaded and self.import_enabled and bool(self.selected_rows()))

    def clear(self):
        self.order = None; self.rows = []; self.loaded = False
        self.table.setRowCount(0)
        self.heading.setText(tr('订单商品')); self.hint.clear(); self.summary.clear()
        self.refresh.setEnabled(False); self.details.setEnabled(False)
        self.update_actions()

"""Native shopping tables. No web view or intermediate quantity page."""
from PySide6.QtCore import Qt, Signal, QSize, QTimer, QSignalBlocker
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QSizePolicy,
                               QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from lcsc3d.core.i18n import text as tr, message as msg
from lcsc3d.services.commerce import MAX_CART_QUANTITY
from lcsc3d.services.store import decimal_number
from lcsc3d.ui.localized_widgets import (QComboBox, QLabel, QLineEdit, QPushButton,
                                          QTableWidget, QTableWidgetItem)
from lcsc3d.ui.ui_components import IconButton, action_bar, surface
from lcsc3d.ui.table_utils import FlexibleTable, native_table, table_cell, copy_part_cell, show_cell_tooltip
from lcsc3d.ui.pagination import PaginationBar
from lcsc3d.ui.product_summary import ProductSummaryDelegate, set_product_summary


def stock_text(stock):
    return msg('{0:,}', stock) if type(stock) is int else '—'


def unit_price_text(price, symbol='¥'):
    number = decimal_number(price)
    if number is None:
        return '—'
    value = format(number, 'f')
    if '.' in value:
        value = value.rstrip('0').rstrip('.')
    return symbol + value


class QuantityInput(QSpinBox):
    """Commit typed quantities on focus loss; scrolling never changes a purchase."""
    def __init__(self, value=1, minimum=1, parent=None, *, step=1, preserve_initial=False):
        super().__init__(parent)
        self.set_rules(minimum, step)
        if preserve_initial:
            # A pre-existing cart may contain a nonconforming quantity. Display
            # what the server actually has until the user explicitly edits it.
            self.setRange(min(value, self.minimum()), max(value, self.maximum()))
            super().setValue(value)
        else:
            self.setValue(value)
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignCenter)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.setAccessibleName(str(tr('数量')))

    def set_rules(self, minimum=1, step=1):
        step = max(1, min(int(step), MAX_CART_QUANTITY))
        upper = MAX_CART_QUANTITY // step * step
        lower = min(upper, (max(1, minimum) + step - 1) // step * step)
        self.purchase_minimum = lower
        self.setSingleStep(step)
        self.setRange(lower, upper)
        self.setValue(self.value())
        self.setToolTip(str(msg('起订量 {0}，递增量 {1}；输入后向上取整到有效数量。', lower, step)))

    def rounded(self, value):
        step = self.singleStep()
        return min(MAX_CART_QUANTITY // step * step,
                   max(self.purchase_minimum, (value + step - 1) // step * step))

    def setValue(self, value):
        super().setValue(self.rounded(value))

    def valueFromText(self, value):
        return self.rounded(super().valueFromText(value))

    def stepBy(self, steps):
        step = self.singleStep()
        base = (self.value() + (step - 1 if steps < 0 else 0)) // step
        self.setValue((base + steps) * step)

    def wheelEvent(self, event):
        event.ignore()


class PriceTierBox(QComboBox):
    """Display the entered quantity's price; the popup is a tier reference."""
    def __init__(self, product, parent=None):
        super().__init__(parent)
        self.tiers = product.get('price_tiers') or []
        self.actual_index = -1
        self.setMaxVisibleItems(12)
        self.setPlaceholderText('—')
        unit, symbol = product.get('unit') or tr('个'), product.get('currency_symbol', '¥')
        for index, tier in enumerate(self.tiers):
            end = tier.get('end')
            if end is None and index + 1 < len(self.tiers):
                end = self.tiers[index + 1]['quantity'] - 1
            span = f"{tier['quantity']}–{end}" if end is not None else f"{tier['quantity']}+"
            self.addItem(f"{span}  {symbol}{tier['price']}/{unit}", tier['quantity'])
        self.setToolTip(str(tr('单价按输入数量自动匹配；展开查看全部价格区间。')))
        for index in range(self.count()):
            self.setItemData(index, Qt.AlignCenter, Qt.TextAlignmentRole)
        self.activated.connect(lambda _: self.setCurrentIndex(self.actual_index))

    def set_quantity(self, amount):
        self.actual_index = next((index for index in range(len(self.tiers) - 1, -1, -1)
            if amount >= self.tiers[index]['quantity'] and
            (self.tiers[index].get('end') is None or amount <= self.tiers[index]['end'])), -1)
        self.setCurrentIndex(self.actual_index)

    def wheelEvent(self, event):
        event.ignore()


class CartPanel(QWidget):
    refresh_requested = Signal()
    open_cart_requested = Signal()
    remove_requested = Signal()
    download_requested = Signal(object)
    thumbnails_requested = Signal()
    cart_selected = Signal(str)
    part_copied = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thumbnail_timer = QTimer(self); self.thumbnail_timer.setSingleShot(True)
        self.thumbnail_timer.timeout.connect(self.thumbnails_requested)
        self.rows = []
        self.all_rows = []
        self.carts = []
        self.item_groups = []
        self.groups_enabled = True
        self.selected_cart = ''
        self._checked_keys = set()
        self.loaded = False
        self.busy = False
        self.stale = False
        self.uncertain = False
        self.import_enabled = True
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 8, 0, 0); layout.setSpacing(8)

        toolbar = QFrame()
        toolbar.setObjectName('storeToolbar')
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(12, 8, 12, 8)
        toolbar_layout.setSpacing(8)
        self.cart_label = QLabel(tr('购物车'))
        self.cart_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        toolbar_layout.addWidget(self.cart_label)
        self.cart_combo = QComboBox()
        self.cart_combo.setObjectName('storeSelector')
        self.cart_combo.setFixedWidth(180)
        self.cart_combo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.cart_combo.setToolTip(str(tr('切换立创商城的购物车')))
        self.cart_combo.activated.connect(self._cart_activated)
        toolbar_layout.addWidget(self.cart_combo)
        self.group_label = QLabel(tr('分组'))
        self.group_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        toolbar_layout.addWidget(self.group_label)
        self.group_combo = QComboBox()
        self.group_combo.setObjectName('storeSelector')
        self.group_combo.setFixedWidth(180)
        self.group_combo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.group_combo.setToolTip(str(tr('按分组筛选购物车商品')))
        self.group_combo.currentIndexChanged.connect(self._group_filter_changed)
        toolbar_layout.addWidget(self.group_combo)
        toolbar_layout.addStretch(1)
        self.selection_hint = QLabel(tr('Ctrl / Shift 可多选'))
        self.selection_hint.setObjectName('selectionHint')
        self.selection_hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        toolbar_layout.addWidget(self.selection_hint)
        self.refresh = QPushButton(tr('刷新购物车'))
        self.refresh.setObjectName('compactButton')
        self.refresh.clicked.connect(self.refresh_requested)
        toolbar_layout.addWidget(self.refresh)
        layout.addWidget(toolbar)

        card, body = surface()
        body.setContentsMargins(0, 0, 0, 0)
        self.table = native_table(['', '商品编号', '商品 / 简介', '厂商', '封装', '单价', '库存', '状态', '图片'], 2, checkable=True)
        self.table.setObjectName('cartProducts')
        self.table.horizontalHeader().setToolTip('')
        self.table.summary_delegate = ProductSummaryDelegate(self.table)
        self.table.hideColumn(3)
        self.table.hideColumn(4)
        self.table.price_column = 5
        self.table.stock_column = 6
        self.table.status_column = 7
        self.table.thumbnail_column = 8
        self.table.thumbnail_channel = 'cart-thumbnails'
        self.table.thumbnail_visible_only = True
        self.table.setIconSize(QSize(48, 48))
        self.table.setColumnWidth(8, 76)
        self.table.verticalScrollBar().valueChanged.connect(lambda _: self.thumbnails_requested.emit())
        for column, width in ((0, 34), (1, 115), (3, 100), (4, 115), (5, 110), (6, 105), (7, 86)):
            self.table.setColumnWidth(column, width)
        visual_order = [0, 8, 1, 2, 5, 6, 7, 3, 4]
        header = self.table.horizontalHeader()
        for position, logical in enumerate(visual_order):
            current = header.visualIndex(logical)
            if current != position:
                header.moveSection(current, position)
        for column in (1, 5, 6, 7):
            header_item = self.table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setTextAlignment(Qt.AlignCenter)
        self.table.itemChanged.connect(self._row_check_changed)
        self.table.checks_changed.connect(self._checks_changed)
        self.table.cellClicked.connect(self._cell_clicked)
        body.addWidget(self.table)
        layout.addWidget(card, 1)
        self.action_bar, actions = action_bar()
        self.select = QPushButton(tr('全选 / 取消'))
        self.select.setToolTip(str(tr('点击或使用 Ctrl / Shift 多选商品')))
        self.select.clicked.connect(self.toggle_selection)
        actions.addWidget(self.select)
        self.summary = QLabel('')
        self.summary.setObjectName('muted')
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        actions.addWidget(self.summary, 1)
        self.remove = QPushButton(tr('移除所选'))
        self.remove.setProperty('variant', 'danger')
        self.remove.clicked.connect(self.remove_requested)
        actions.addWidget(self.remove)
        self.open_cart = QPushButton(tr('跳转到购物车'))
        self.open_cart.setToolTip(str(tr('在外部浏览器打开商城购物车')))
        self.open_cart.clicked.connect(self.open_cart_requested)
        actions.addWidget(self.open_cart)
        self.download = IconButton(tr('加入下载列表'), 'add', role='primary')
        self.download.clicked.connect(lambda: self.download_requested.emit(self.selected_rows()))
        actions.addWidget(self.download)
        layout.addWidget(self.action_bar)
        self.show_groups([], True)
        self.update_summary()

    # Multi-cart and group selectors -------------------------------------------------
    def _cart_activated(self, index):
        code = self.cart_combo.itemData(index)
        if isinstance(code, str) and code and code != self.selected_cart:
            self.selected_cart = code
            self.cart_selected.emit(code)

    def show_carts(self, carts, selected=''):
        self.carts = [dict(cart) for cart in carts]
        codes = [cart.get('code') for cart in self.carts]
        if selected not in codes:
            selected = next((cart['code'] for cart in self.carts if cart.get('is_default')), '')
            if not selected and self.carts:
                selected = self.carts[0].get('code', '')
        self.selected_cart = selected
        self.cart_combo.blockSignals(True)
        self.cart_combo.clear()
        for cart in self.carts:
            count = cart.get('count')
            label = f"{cart.get('name', '')}" + (
                f" ({count})" if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else '')
            self.cart_combo.addItem(label, cart.get('code'))
        self.cart_combo.setCurrentIndex(max(0, self.cart_combo.findData(selected)))
        self.cart_combo.blockSignals(False)
        self.cart_combo.setEnabled(not self.busy and bool(self.carts))

    def current_cart(self):
        return next((cart for cart in self.carts if cart.get('code') == self.selected_cart), None)

    def show_groups(self, groups, enabled=True):
        self.item_groups = [dict(group) for group in groups or []]
        self.groups_enabled = bool(enabled)
        current = self.group_combo.currentData() if self.group_combo.count() else 'all'
        self.group_combo.blockSignals(True)
        self.group_combo.clear()
        self.group_combo.addItem(tr('全部商品'), 'all')
        known = set()
        for group in self.item_groups:
            group_id = str(group.get('id', ''))
            if not group_id:
                continue
            known.add(group_id)
            count = group.get('count')
            name = group.get('name') or group_id
            label = f"{name}" + (f" ({count})" if isinstance(count, int) else '')
            self.group_combo.addItem(label, 'group:' + group_id)
        if any(not row.get('group_id') or str(row.get('group_id')) not in known for row in self.all_rows):
            self.group_combo.addItem(tr('未分组'), 'ungrouped')
        if self.item_groups:
            known_names = {str(group.get('id')): group.get('name') for group in self.item_groups if group.get('id')}
            for row in self.all_rows:
                group_id = str(row.get('group_id') or '')
                if group_id and group_id not in known_names:
                    group = dict(id=group_id, name=row.get('group_name') or group_id, count=0)
                    self.item_groups.append(group)
                    known_names[group_id] = group['name']
                    self.group_combo.addItem(group['name'], 'group:' + group_id)
        index = self.group_combo.findData(current)
        self.group_combo.setCurrentIndex(index if index >= 0 else 0)
        self.group_combo.blockSignals(False)
        self.group_combo.setEnabled(not self.busy)

    def _group_filter_changed(self, *_):
        self._sync_checked_keys()
        self._render_rows()

    def _filtered_rows(self):
        current = self.group_combo.currentData() if self.group_combo.count() else 'all'
        if not current or current == 'all':
            return list(self.all_rows)
        known = {str(group.get('id')) for group in self.item_groups if group.get('id')}
        if current == 'ungrouped':
            return [row for row in self.all_rows if not row.get('group_id') or str(row.get('group_id')) not in known]
        group_id = current.removeprefix('group:')
        return [row for row in self.all_rows if str(row.get('group_id') or '') == group_id]

    # Rows and selection -------------------------------------------------------------
    def selected_rows(self):
        return [row for index, row in enumerate(self.rows)
                if index < self.table.rowCount() and self.table.item(index, 0) is not None
                and self.table.item(index, 0).checkState() == Qt.Checked]

    def _cell_clicked(self, row, column):
        part = copy_part_cell(self.table, row, column)
        if part:
            show_cell_tooltip(self.table, row, column, str(tr('已复制商品编号')))
            self.part_copied.emit(part)

    def _row_check_changed(self, item):
        if item.column() != 0:
            return
        row = item.row()
        if 0 <= row < len(self.rows):
            key = self.rows[row]['key']
            if item.checkState() == Qt.Checked:
                self._checked_keys.add(key)
            else:
                self._checked_keys.discard(key)
        self.update_summary()

    def _sync_checked_keys(self):
        for index, row in enumerate(self.rows):
            item = self.table.item(index, 0)
            if item is None:
                continue
            if item.checkState() == Qt.Checked:
                self._checked_keys.add(row['key'])
            else:
                self._checked_keys.discard(row['key'])

    def _checks_changed(self):
        self._sync_checked_keys()
        self.update_summary()

    def show_rows(self, rows):
        if not self.loaded:
            self._checked_keys = {row['key'] for row in rows if row.get('checked')}
        self.all_rows = list(rows)
        self._render_rows()

    def _render_rows(self):
        rows = self._filtered_rows()
        self.rows = rows
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                item = QTableWidgetItem()
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                checked = row['key'] in self._checked_keys
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                self.table.setItem(index, 0, item)
                photo = table_cell(self.table, index, self.table.thumbnail_column,
                                   '…' if row.get('image') else '—', tooltip=False)
                photo.setTextAlignment(Qt.AlignCenter)
                photo.setData(Qt.UserRole, row.get('image'))
                for column, key in ((1, 'part'), (2, 'title'), (3, 'package')):
                    cell = table_cell(self.table, index, column, row.get(key, ''), tooltip=False)
                    if column == 1:
                        cell.setToolTip(str(tr('单击复制')))
                self.table.item(index, 1).setTextAlignment(Qt.AlignCenter)
                table_cell(self.table, index, 7, row.get('status', ''), center=True, tooltip=False)
                if row.get('group_name'):
                    summary = dict(row)
                    summary['group_name'] = row['group_name']
                    set_product_summary(self.table.item(index, 2), summary)
                else:
                    set_product_summary(self.table.item(index, 2), row)
                table_cell(self.table, index, 5,
                           unit_price_text(row.get('price'), row.get('currency', '¥')), center=True, tooltip=False)
                table_cell(self.table, index, 6, stock_text(row.get('stock')), center=True, tooltip=False)
        finally:
            self.table.blockSignals(False)
        self.table.sync_selection_from_checks()
        self.loaded = True; self.stale = self.uncertain = False
        self.set_busy(False)

    def toggle_selection(self):
        rows = list(range(self.table.rowCount()))
        if not rows:
            return
        checked = len(self.selected_rows()) != len(self.rows)
        self.table.set_checked_rows(rows, checked)

    def set_busy(self, value):
        self.busy = value
        self.table.setEnabled(not value)
        self.refresh.setEnabled(not value)
        self.cart_combo.setEnabled(not value and bool(self.carts))
        self.group_combo.setEnabled(not value)
        self.update_summary()

    def update_summary(self):
        selected = self.selected_rows()
        self.summary.setText(msg('已选 {0} 项', len(selected)) + ' · ' + tr('Ctrl / Shift 多选'))
        busy = self.busy
        self.remove.setEnabled(bool(selected) and not busy and not self.stale)
        self.download.setEnabled(bool(selected) and not busy and self.import_enabled)
        self.select.setEnabled(not busy and bool(self.rows))

    def clear(self):
        self.rows = []; self.all_rows = []; self.carts = []
        self.item_groups = []; self.selected_cart = ''; self._checked_keys = set()
        self.loaded = False; self.stale = self.uncertain = False
        self.cart_combo.blockSignals(True)
        self.cart_combo.clear()
        self.cart_combo.blockSignals(False)
        self.show_groups([], True)
        self.table.setRowCount(0)
        self.set_busy(False)

    def showEvent(self, event):
        super().showEvent(event)
        self.thumbnail_timer.start(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.thumbnail_timer.start(0)


class OrdersPanel(QWidget):
    read_requested = Signal(int)
    open_requested = Signal(str)
    detail_requested = Signal(object)
    back_requested = Signal()
    download_requested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.loaded = False
        self.page = self.pages = 0
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 8, 0, 0); layout.setSpacing(8)
        toolbar = QFrame()
        toolbar.setObjectName('storeToolbar')
        tools = QHBoxLayout(toolbar)
        tools.setContentsMargins(12, 8, 12, 8)
        tools.setSpacing(8)
        self.keyword = QLineEdit(); self.keyword.setMaxLength(160)
        self.keyword.setObjectName('storeFilter')
        self.keyword.setPlaceholderText(tr('搜索订单号、器件编号或型号'))
        self.keyword.setClearButtonEnabled(True)
        self.keyword.returnPressed.connect(lambda: self.read_requested.emit(1))
        tools.addWidget(self.keyword, 1)
        self.filter = QComboBox()
        self.filter.setObjectName('orderStatusFilter')
        self.filter.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        for label, value in (('全部订单', ''), ('待付款', 'wait'), ('待审核', 'wait_audit'), ('待发货', 'notSend'), ('已发货', 'already_send'), ('已取消', 'canceled')):
            self.filter.addItem(tr(label), value)
        self.filter.currentIndexChanged.connect(lambda: self.read_requested.emit(1))
        tools.addWidget(self.filter)
        self.refresh = QPushButton(tr('查询订单'))
        self.refresh.setObjectName('compactButton')
        self.refresh.setProperty('variant', 'primary')
        self.refresh.clicked.connect(lambda: self.read_requested.emit(1))
        tools.addWidget(self.refresh)
        layout.addWidget(toolbar)
        self.content = QStackedWidget()
        layout.addWidget(self.content, 1)
        self.list_page = QWidget()
        list_layout = QVBoxLayout(self.list_page); list_layout.setContentsMargins(0, 0, 0, 0); list_layout.setSpacing(8)
        self.content.addWidget(self.list_page)
        from lcsc3d.ui.order_details import OrderDetailPanel
        self.detail = OrderDetailPanel()
        self.content.addWidget(self.detail)
        self.detail.back_requested.connect(self.back_requested)
        self.detail.open_requested.connect(self.open_requested)
        self.detail.download_requested.connect(self.download_requested)
        self.detail.refresh_requested.connect(lambda: self.detail_requested.emit(self.detail.order) if self.detail.order else None)
        self.hint = QLabel(tr('登录后读取订单；点击订单可在此查看商品。'))
        self.hint.setObjectName('storeMeta'); self.hint.setWordWrap(True)
        list_layout.addWidget(self.hint)
        card, body = surface(); body.setContentsMargins(0, 0, 0, 0)
        self.table = native_table(['订单号', '下单时间', '商品', '金额', '订单状态', '付款状态'], 2)
        self.table.setObjectName('orderProducts')
        self.table.horizontalHeader().setToolTip('')
        for col, width in ((0, 190), (1, 175), (3, 120), (4, 115), (5, 110)):
            self.table.setColumnWidth(col, width)
        for column in (0, 1, 3, 4, 5):
            header_item = self.table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setTextAlignment(Qt.AlignCenter)
        self.table.cellClicked.connect(self.open_row)
        self.table.cellActivated.connect(self.open_row)
        body.addWidget(self.table)
        list_layout.addWidget(card, 1)
        footer = QHBoxLayout()
        self.pagination = PaginationBar(view='orders')
        self.pagination.page_requested.connect(self.read_requested)
        self.previous = self.pagination.previous
        self.page_label = QLabel(tr('尚未查询')); self.page_label.setObjectName('storeMeta')
        footer.addWidget(self.page_label)
        footer.addWidget(self.pagination, 1)
        self.next = self.pagination.next
        list_layout.addLayout(footer)
        self.set_busy(False)

    def open_row(self, row, column=0):
        item = self.table.item(row, 0) if row >= 0 else None
        if item is not None:
            self.detail_requested.emit(item.data(Qt.UserRole))

    def begin_detail(self, order):
        self.detail.begin(order)
        self.content.setCurrentWidget(self.detail)

    def show_list(self):
        self.content.setCurrentWidget(self.list_page)
        self.detail.clear()

    def show_result(self, result):
        self.table.setRowCount(len(result['items']))
        for index, row in enumerate(result['items']):
            for col, key in enumerate(('code', 'date', 'summary', 'total', 'status', 'payment')):
                value = row['currency'] + row[key] if key == 'total' and row[key] else row[key] or '—'
                table_cell(self.table, index, col, value, center=key != 'summary', tooltip=(key == 'summary'))
            self.table.item(index, 0).setData(Qt.UserRole, row)
        self.page, self.pages = result['page'], result['pages']
        self.loaded = True
        self.page_label.setText(msg('第 {0} / {1} 页 · 共 {2} 个订单', self.page, max(1, self.pages), result['total']))
        self.hint.setText(tr('点击订单查看购买的商品与金额。') if result['items'] else tr('没有符合条件的订单。'))
        self.set_busy(False)

    def set_busy(self, value):
        for widget in (self.refresh, self.keyword, self.filter, self.table):
            widget.setEnabled(not value)
        self.pagination.set_state(self.page, self.pages, value)

    def clear(self):
        self.loaded = False; self.page = self.pages = 0
        self.table.setRowCount(0)
        self.page_label.setText(tr('尚未查询'))
        self.hint.setText(tr('登录后读取订单；点击订单可在此查看商品。'))
        self.show_list()
        self.set_busy(False)
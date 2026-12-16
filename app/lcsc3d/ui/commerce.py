"""Native shopping tables. No web view or intermediate quantity page."""
from decimal import Decimal

from PySide6.QtCore import Qt, Signal, QSize, QTimer, QSignalBlocker
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QSizePolicy,
                               QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from lcsc3d.core.i18n import text as tr, message as msg
from lcsc3d.services.commerce import MAX_CART_QUANTITY
from lcsc3d.ui.localized_widgets import (QCheckBox, QComboBox, QLabel, QLineEdit, QMenu,
                                          QPushButton, QTableWidget, QTableWidgetItem)
from lcsc3d.ui.ui_components import surface
from lcsc3d.ui.table_utils import FlexibleTable, native_table, table_cell
from lcsc3d.ui.pagination import PaginationBar
from lcsc3d.ui.product_summary import ProductSummaryDelegate, set_product_summary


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
        self.setAlignment(Qt.AlignRight)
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
    quantity_changed = Signal(object, int)
    open_cart_requested = Signal()
    remove_requested = Signal()
    download_requested = Signal(object)
    thumbnails_requested = Signal()
    preview_requested = Signal(object)
    cart_selected = Signal(str)
    cart_create_requested = Signal(str)
    cart_rename_requested = Signal(str, str)
    group_create_requested = Signal(str, bool)
    group_rename_requested = Signal(str, str)
    group_delete_requested = Signal(str, bool)
    group_move_requested = Signal(str)
    cart_move_requested = Signal(str)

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
        self._prompt_callback = None
        self.loaded = False
        self.busy = False
        self.stale = False
        self.uncertain = False
        self.import_enabled = True
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 8, 0, 0); layout.setSpacing(8)

        toolbar = QFrame()
        toolbar.setObjectName('storeToolbar')
        toolbar_layout = QVBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(12, 8, 12, 8)
        toolbar_layout.setSpacing(8)
        cart_row = QHBoxLayout(); cart_row.setSpacing(8)
        cart_row.addWidget(QLabel(tr('购物车')))
        self.cart_combo = QComboBox()
        self.cart_combo.setObjectName('storeSelector')
        self.cart_combo.setMinimumWidth(190)
        self.cart_combo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.cart_combo.setToolTip(str(tr('切换立创商城的购物车')))
        self.cart_combo.activated.connect(self._cart_activated)
        cart_row.addWidget(self.cart_combo)
        self.new_cart_button = QPushButton(tr('新建购物车'))
        self.new_cart_button.setObjectName('compactButton')
        self.new_cart_button.clicked.connect(self.prompt_new_cart)
        cart_row.addWidget(self.new_cart_button)
        self.rename_cart_button = QPushButton(tr('重命名'))
        self.rename_cart_button.setObjectName('compactButton')
        self.rename_cart_button.clicked.connect(self.prompt_rename_cart)
        cart_row.addWidget(self.rename_cart_button)
        cart_row.addStretch(1)
        self.refresh = QPushButton(tr('刷新购物车'))
        self.refresh.setObjectName('compactButton')
        self.refresh.clicked.connect(self.refresh_requested)
        cart_row.addWidget(self.refresh)
        toolbar_layout.addLayout(cart_row)

        group_row = QHBoxLayout(); group_row.setSpacing(8)
        self.group_label = QLabel(tr('分组'))
        group_row.addWidget(self.group_label)
        self.group_combo = QComboBox()
        self.group_combo.setObjectName('storeSelector')
        self.group_combo.setMinimumWidth(190)
        self.group_combo.setToolTip(str(tr('按分组筛选购物车商品')))
        self.group_combo.currentIndexChanged.connect(self._group_filter_changed)
        group_row.addWidget(self.group_combo)
        self.new_group_button = QPushButton(tr('新建分组'))
        self.new_group_button.setObjectName('compactButton')
        self.new_group_button.clicked.connect(self.prompt_new_group)
        group_row.addWidget(self.new_group_button)
        self.move_group_button = QPushButton(tr('移入分组'))
        self.move_group_button.setObjectName('compactButton')
        self.move_group_button.setToolTip(str(tr('将所选商品移入已有分组')))
        self.move_group_button.clicked.connect(self.show_move_group_menu)
        group_row.addWidget(self.move_group_button)
        self.manage_group_button = QPushButton(tr('管理分组'))
        self.manage_group_button.setObjectName('compactButton')
        self.manage_group_button.clicked.connect(self.show_manage_group_menu)
        group_row.addWidget(self.manage_group_button)
        group_row.addStretch(1)
        self.selection_hint = QLabel(tr('Ctrl / Shift 可多选'))
        self.selection_hint.setObjectName('selectionHint')
        group_row.addWidget(self.selection_hint)
        toolbar_layout.addLayout(group_row)

        self.prompt_bar = QWidget()
        prompt_row = QHBoxLayout(self.prompt_bar)
        prompt_row.setContentsMargins(0, 0, 0, 0)
        prompt_row.setSpacing(8)
        self.prompt_label = QLabel('')
        self.prompt_label.setObjectName('cardHeading')
        prompt_row.addWidget(self.prompt_label)
        self.prompt_input = QLineEdit()
        self.prompt_input.setObjectName('storeFilter')
        self.prompt_input.setMinimumWidth(220)
        self.prompt_input.setMaximumWidth(520)
        self.prompt_input.returnPressed.connect(self._submit_prompt)
        prompt_row.addWidget(self.prompt_input, 1)
        self.prompt_move = QCheckBox(tr('将已选商品移入'))
        self.prompt_move.hide()
        prompt_row.addWidget(self.prompt_move)
        self.prompt_ok = QPushButton(tr('确定'))
        self.prompt_ok.setObjectName('compactButton')
        self.prompt_ok.setProperty('variant', 'primary')
        self.prompt_ok.clicked.connect(self._submit_prompt)
        prompt_row.addWidget(self.prompt_ok)
        self.prompt_cancel = QPushButton(tr('取消'))
        self.prompt_cancel.setObjectName('compactButton')
        self.prompt_cancel.clicked.connect(self.hide_prompt)
        prompt_row.addWidget(self.prompt_cancel)
        self.prompt_bar.hide()
        toolbar_layout.addWidget(self.prompt_bar)

        self.hint = QLabel(tr('登录后读取购物车，可直接修改数量。'))
        self.hint.setObjectName('storeMeta'); self.hint.setWordWrap(True)
        toolbar_layout.addWidget(self.hint)
        layout.addWidget(toolbar)

        card, body = surface()
        body.setContentsMargins(0, 0, 0, 0)
        self.table = native_table(['', 'C 编号', '商品 / 简介', '封装', '单价', '数量', '小计', '状态', '递增量', '图片'], 2, checkable=True)
        self.table.summary_delegate = ProductSummaryDelegate(self.table)
        self.table.hideColumn(3)
        self.table.thumbnail_column = 9
        self.table.thumbnail_channel = 'cart-thumbnails'
        self.table.thumbnail_visible_only = True
        self.table.setIconSize(QSize(48, 48))
        self.table.setColumnWidth(9, 76)
        self.table.verticalScrollBar().valueChanged.connect(lambda _: self.thumbnails_requested.emit())
        self.table.cellDoubleClicked.connect(lambda row, col: self.preview_requested.emit(self.rows[row])
            if col == self.table.thumbnail_column and 0 <= row < len(self.rows) and self.rows[row]['image'] else None)
        for column, width in ((0, 34), (1, 110), (3, 120), (4, 110), (5, 136), (6, 105), (7, 86), (8, 78)):
            self.table.setColumnWidth(column, width)
        visual_order = [0, 9, 1, 2, 4, 5, 6, 8, 7, 3]
        header = self.table.horizontalHeader()
        for position, logical in enumerate(visual_order):
            current = header.visualIndex(logical)
            if current != position:
                header.moveSection(current, position)
        self.table.itemChanged.connect(self._row_check_changed)
        self.table.checks_changed.connect(self._checks_changed)
        body.addWidget(self.table)
        layout.addWidget(card, 1)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.select = QPushButton(tr('全选 / 取消'))
        self.select.setToolTip(str(tr('点击或使用 Ctrl / Shift 多选商品')))
        self.select.clicked.connect(self.toggle_selection)
        actions.addWidget(self.select)
        self.remove = QPushButton(tr('移除所选'))
        self.remove.setProperty('variant', 'danger')
        self.remove.clicked.connect(self.remove_requested)
        actions.addWidget(self.remove)
        self.download = QPushButton(tr('加入下载列表'))
        self.download.clicked.connect(lambda: self.download_requested.emit(self.selected_rows()))
        actions.addWidget(self.download)
        self.summary = QLabel(''); self.summary.setObjectName('section')
        actions.addWidget(self.summary, 1, Qt.AlignRight)
        self.open_cart = QPushButton(tr('跳转到购物车'))
        self.open_cart.setObjectName('primary')
        self.open_cart.setToolTip(str(tr('在外部浏览器打开商城购物车')))
        self.open_cart.clicked.connect(self.open_cart_requested)
        actions.addWidget(self.open_cart)
        layout.addLayout(actions)
        self.show_groups([], True)
        self.update_summary()

    # Multi-cart and group selectors -------------------------------------------------
    def _cart_activated(self, index):
        code = self.cart_combo.itemData(index)
        if isinstance(code, str) and code and code != self.selected_cart:
            self.selected_cart = code
            self.hide_prompt()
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
            label = f"{cart.get('name', '')}" + (f" ({count})" if isinstance(count, int) and count > 0 else '')
            self.cart_combo.addItem(label, cart.get('code'))
        self.cart_combo.setCurrentIndex(max(0, self.cart_combo.findData(selected)))
        self.cart_combo.blockSignals(False)
        current = self.current_cart()
        can_rename = bool(current and not current.get('is_default'))
        self.rename_cart_button.setEnabled(can_rename and not self.busy)
        self.rename_cart_button.setToolTip('' if can_rename else str(tr('默认购物车不能重命名')))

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
        self.new_group_button.setEnabled(not self.busy)
        self.manage_group_button.setEnabled(not self.busy)
        self._update_group_actions()

    def _group_filter_changed(self, *_):
        self._checked_keys = {row['key'] for row in self.selected_rows()}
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

    # Inline naming prompt (keeps the single-window flow) ----------------------------
    def ask_text(self, label, placeholder, initial, callback, *, max_length=20, move_option=False):
        self.prompt_label.setText(label)
        self.prompt_input.setPlaceholderText(placeholder)
        self.prompt_input.setMaxLength(max_length)
        self.prompt_input.setText(initial)
        self.prompt_move.setVisible(move_option)
        self.prompt_move.setChecked(False)
        self._prompt_callback = callback
        self.prompt_bar.show()
        self.prompt_input.setFocus()
        self.prompt_input.selectAll()

    def hide_prompt(self):
        self._prompt_callback = None
        self.prompt_bar.hide()
        self.prompt_input.clear()

    def _submit_prompt(self):
        callback = self._prompt_callback
        value = self.prompt_input.text().strip()
        if callback is not None:
            callback(value, self.prompt_move.isChecked())
        self.hide_prompt()

    def prompt_new_cart(self):
        if self.busy:
            return
        self.ask_text(tr('新建购物车'), tr('输入 2–15 个字符的名称'), '',
                      lambda name, _move: self.cart_create_requested.emit(name), max_length=15)

    def prompt_rename_cart(self):
        cart = self.current_cart()
        if self.busy or not cart or cart.get('is_default'):
            return
        self.ask_text(tr('重命名购物车'), tr('输入 2–15 个字符的名称'), cart.get('name', ''),
                      lambda name, _move: self.cart_rename_requested.emit(cart['code'], name), max_length=15)

    def prompt_new_group(self):
        if self.busy:
            return
        self.ask_text(tr('新建分组'), tr('输入 1–20 个字符的分组名称'), '',
                      lambda name, move: self.group_create_requested.emit(name, move),
                      max_length=20, move_option=bool(self.selected_rows()))

    def _current_group_id(self):
        data = self.group_combo.currentData() if self.group_combo.count() else ''
        if isinstance(data, str) and data.startswith('group:'):
            return data.removeprefix('group:')
        return ''

    def _custom_groups(self):
        return [group for group in self.item_groups if group.get('id')]

    def _update_group_actions(self):
        selected = len(self.selected_rows())
        groups = self._custom_groups()
        busy = self.busy
        self.move_group_button.setEnabled(not busy and bool(selected) and bool(groups))
        self.move_group_button.setToolTip(str(tr('将所选商品移入已有分组')) if groups else str(tr('请先新建分组')))
        self.new_group_button.setEnabled(not busy)
        self.manage_group_button.setEnabled(not busy)
        self.select.setEnabled(not busy and bool(self.rows))
        self.remove.setEnabled(not busy and not self.stale and bool(selected))
        self.download.setEnabled(not busy and self.import_enabled and bool(selected))

    def show_move_group_menu(self):
        if not self.move_group_button.isEnabled():
            return
        menu = QMenu(self)
        for group in self._custom_groups():
            action = menu.addAction(group.get('name') or group['id'])
            action.triggered.connect(lambda _checked=False, group_id=group['id']: self.group_move_requested.emit(group_id))
        menu.addSeparator()
        action = menu.addAction(tr('新建分组并移入…'))
        action.triggered.connect(self.prompt_new_group)
        try:
            menu.exec(self.move_group_button.mapToGlobal(self.move_group_button.rect().bottomLeft()))
        finally:
            menu.deleteLater()

    def show_manage_group_menu(self):
        if not self.manage_group_button.isEnabled():
            return
        group_id = self._current_group_id()
        menu = QMenu(self)
        rename = menu.addAction(tr('重命名当前分组'))
        rename.setEnabled(bool(group_id))
        group = next((item for item in self._custom_groups() if item['id'] == group_id), None)
        rename.triggered.connect(lambda: self.ask_text(
            tr('重命名分组'), tr('输入 1–20 个字符的分组名称'), (group or {}).get('name', ''),
            lambda name, _move: self.group_rename_requested.emit(group_id, name), max_length=20))
        keep = menu.addAction(tr('删除分组（保留商品）'))
        keep.setEnabled(bool(group_id))
        keep.triggered.connect(lambda: self.group_delete_requested.emit(group_id, False))
        remove = menu.addAction(tr('删除分组并移除其中商品'))
        remove.setEnabled(bool(group_id))
        remove.triggered.connect(lambda: self.group_delete_requested.emit(group_id, True))
        other_carts = [cart for cart in self.carts if cart.get('code') != self.selected_cart]
        if other_carts:
            menu.addSeparator()
            header = menu.addAction(tr('将所选移入其他购物车'))
            header.setEnabled(False)
            has_selection = bool(self.selected_rows())
            for cart in other_carts:
                action = menu.addAction(cart.get('name') or cart.get('code'))
                action.setEnabled(has_selection)
                action.triggered.connect(lambda _checked=False, code=cart.get('code'): self.cart_move_requested.emit(code))
        try:
            menu.exec(self.manage_group_button.mapToGlobal(self.manage_group_button.rect().bottomLeft()))
        finally:
            menu.deleteLater()

    # Rows and selection -------------------------------------------------------------
    def selected_rows(self):
        return [row for index, row in enumerate(self.rows)
                if index < self.table.rowCount() and self.table.item(index, 0) is not None
                and self.table.item(index, 0).checkState() == Qt.Checked]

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
                photo = table_cell(self.table, index, self.table.thumbnail_column, '…' if row.get('image') else '—')
                photo.setTextAlignment(Qt.AlignCenter)
                photo.setData(Qt.UserRole, row.get('image'))
                photo.setToolTip(str(tr('正在加载图片…') if row.get('image') else tr('暂无商品图片')))
                for column, key in ((1, 'part'), (2, 'title'), (3, 'package'), (7, 'status')):
                    table_cell(self.table, index, column, row.get(key, ''))
                if row.get('group_name'):
                    summary = dict(row)
                    summary['group_name'] = row['group_name']
                    set_product_summary(self.table.item(index, 2), summary)
                else:
                    set_product_summary(self.table.item(index, 2), row)
                for column, key in ((4, 'price'), (6, 'total')):
                    amount = format(Decimal(row[key]), '.2f' if key == 'total' else '.6f') if row.get(key) else ''
                    if key == 'price' and amount:
                        amount = amount.rstrip('0').rstrip('.')
                    table_cell(self.table, index, column, row.get('currency', '¥') + amount if amount else '—', True)
                step = row.get('quantity_step', 1)
                table_cell(self.table, index, 8, step, True)
                spin = QuantityInput(row['quantity'], row.get('minimum', 1), step=step, preserve_initial=True)
                spin.ensurePolished()
                spin.valueChanged.connect(lambda amount, data=row: self.quantity_changed.emit(data, amount))
                self.table.setCellWidget(index, 5, spin)
        finally:
            self.table.blockSignals(False)
        self.loaded = True; self.stale = self.uncertain = False
        if rows:
            self.hint.setText(msg('共 {0} 项 · 修改数量自动保存，可跳转到浏览器购物车。', len(self.all_rows)))
        elif self.all_rows:
            self.hint.setText(tr('当前分组暂无商品。'))
        else:
            self.hint.setText(tr('购物车为空，去搜索商品并添加。'))
        self.set_busy(False)

    def toggle_selection(self):
        rows = range(self.table.rowCount())
        checked = len(self.selected_rows()) != len(self.rows)
        with QSignalBlocker(self.table):
            for index in rows:
                item = self.table.item(index, 0)
                if item is not None:
                    item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self._sync_checked_keys()
        self.update_summary()

    def set_busy(self, value):
        self.busy = value
        self.table.setEnabled(not value)
        self.refresh.setEnabled(not value)
        self.cart_combo.setEnabled(not value and bool(self.carts))
        self.new_cart_button.setEnabled(not value and bool(self.carts))
        self.group_combo.setEnabled(not value)
        self._refresh_cart_controls()
        self._update_group_actions()

    def _refresh_cart_controls(self):
        current = self.current_cart()
        can_rename = bool(current and not current.get('is_default'))
        self.rename_cart_button.setEnabled(can_rename and not self.busy)
        self.cart_combo.setEnabled(not self.busy and bool(self.carts))
        self.new_cart_button.setEnabled(not self.busy and bool(self.carts))

    def update_summary(self):
        selected = self.selected_rows()
        totals = {}
        for row in selected:
            if row.get('total'):
                totals[row.get('currency', '¥')] = totals.get(row.get('currency', '¥'), Decimal(0)) + Decimal(row['total'])
        amounts = ' + '.join(symbol + format(amount, '.2f') for symbol, amount in totals.items())
        self.summary.setText(msg('已选 {0} 项', len(selected)) + (' · ' + amounts if amounts else ''))
        busy = self.busy
        self.remove.setEnabled(bool(selected) and not busy and not self.stale)
        self.download.setEnabled(bool(selected) and not busy and self.import_enabled)
        self.select.setEnabled(not busy and bool(self.rows))
        self._update_group_actions()

    def clear(self):
        self.rows = []; self.all_rows = []; self.carts = []
        self.item_groups = []; self.selected_cart = ''; self._checked_keys = set()
        self.loaded = False; self.stale = self.uncertain = False
        self.hide_prompt()
        self.cart_combo.blockSignals(True)
        self.cart_combo.clear()
        self.cart_combo.blockSignals(False)
        self.show_groups([], True)
        self.table.setRowCount(0)
        self.hint.setText(tr('登录后读取购物车，可直接修改数量。'))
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
        self.filter.setObjectName('storeSelector')
        self.filter.setMinimumWidth(170)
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
        for col, width in ((0, 190), (1, 175), (3, 120), (4, 115), (5, 110)):
            self.table.setColumnWidth(col, width)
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
                table_cell(self.table, index, col, value, key == 'total')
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
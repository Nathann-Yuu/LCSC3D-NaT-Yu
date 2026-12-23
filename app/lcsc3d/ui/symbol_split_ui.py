"""Editor for splitting a single-unit official symbol into ordered units."""
from __future__ import annotations

import threading

from PySide6.QtCore import QItemSelectionModel, Qt, QThread, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QInputDialog,
                               QListWidget, QListWidgetItem, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from lcsc3d.core.app_logging import contextual, log_event, new_context, record_error, safe_part
from lcsc3d.core.errors import Cancelled
from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.eda.easyeda_import import parse_component
from lcsc3d.eda.symbol_split import (auto_groups, function_group_name, load_pin_names, natural_key,
                                     save_split_config, split_groups_for, symbol_pins, valid_pin_names)
from lcsc3d.services.backend import NetworkApi
from lcsc3d.ui.localized_widgets import QDialog, QLabel, QPushButton
from lcsc3d.ui.ui_components import surface
from lcsc3d.ui.window_chrome import WindowButton


class SymbolLoadWorker(QThread):
    loaded = Signal(object, str)

    def __init__(self, part, parent=None):
        super().__init__(parent)
        self.part = part
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='symbol_split', part=safe_part(part))

    @contextual
    def run(self):
        try:
            api = NetworkApi(self.cancelled)
            data = api.get_cad_data_of_component(self.part)
            api.check_cancelled()
            component = parse_component(data, self.part, api.check_cancelled, domains=('symbol',))
            self.loaded.emit(component.symbol, '')
        except Cancelled:
            log_event('DEBUG', 'symbol_split.load_cancelled')
        except Exception as exc:
            record_error(exc, 'symbol_split.load_failed')
            self.loaded.emit(None, str(exc))


class _SplitHeader(QFrame):
    def __init__(self, owner):
        super().__init__(owner)
        self.setObjectName('settingsHeader')

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
            event.accept()
            return
        super().mousePressEvent(event)


class SymbolSplitDialog(QDialog):
    def initialize_page(self, owner):
        # Symbol editing stays a standalone popup instead of an embedded page.
        self._page_owner = owner
        self._page_host = None
        self._page_finished = False

    def __init__(self, part, parent=None, *, symbol=None, split_active=True):
        super().__init__(parent)
        self.part = str(part or '').strip().upper()
        self.symbol = None
        self.split_active = bool(split_active)
        self.pins = []
        self.pin_map = {}
        self.original_names = {}
        self.pin_names = {}
        self.groups = []
        self.pending_pins = []
        self._refreshing_pins = False
        self._editing = False
        self.saved = False
        self.worker = None
        self.unit_buttons = []
        self.unit_button_map = {}
        self.pin_buttons = []
        self.dialog_title = ui_message(
            '拆分符号单元 · {0}' if self.split_active else '完整符号单元 · {0}', self.part)
        self.setWindowTitle(self.dialog_title)
        self.setWindowModality(Qt.WindowModal)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName('symbolSplitDialog')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.resize(940, 650)
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(0)
        shell = QFrame()
        shell.setObjectName('settingsSurface')
        root.addWidget(shell)
        outer = QVBoxLayout(shell)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = _SplitHeader(self)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(22, 6, 0, 6)
        header_layout.setSpacing(10)
        self.header_title = QLabel(self.dialog_title)
        self.header_title.setObjectName('settingsTitle')
        header_layout.addWidget(self.header_title)
        header_layout.addStretch(1)
        self.close_button = WindowButton('close', '关闭', header)
        self.close_button.clicked.connect(self.reject)
        header_layout.addWidget(self.close_button)
        outer.addWidget(header)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(14, 10, 14, 12)
        body_layout.setSpacing(10)
        outer.addWidget(body, 1)
        self.hint = QLabel(ui_text('按引脚前缀 / 功能分组；双击单元可重命名，双击引脚名称可追加别名并保留原名；保存后导出的多部件符号使用此分组。'))
        self.hint.setObjectName('muted')
        self.hint.setWordWrap(True)
        body_layout.addWidget(self.hint)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        left_card, left = surface()
        left.setContentsMargins(12, 10, 12, 10)
        left.setSpacing(8)
        units_title = QLabel(ui_text('符号单元'))
        units_title.setObjectName('section')
        left.addWidget(units_title)
        self.units_list = QListWidget()
        self.units_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.units_list.setAlternatingRowColors(True)
        self.units_list.currentRowChanged.connect(self._unit_selection_changed)
        self.units_list.itemSelectionChanged.connect(self._refresh_unit_buttons)
        self.units_list.itemDoubleClicked.connect(self.rename_unit)
        left.addWidget(self.units_list, 1)
        unit_actions = QHBoxLayout()
        unit_actions.setSpacing(6)
        for key, label, handler in (
                ('up', '上移', lambda: self.move_unit(-1)), ('down', '下移', lambda: self.move_unit(1)),
                ('new', '新建单元', self.new_unit), ('merge', '合并所选', self.merge_selected),
                ('delete', '删除单元', self.delete_selected)):
            button = QPushButton(ui_text(label))
            button.setObjectName('compactButton')
            button.clicked.connect(handler)
            self.unit_buttons.append(button)
            self.unit_button_map[key] = button
            unit_actions.addWidget(button, 0, Qt.AlignVCenter)
        left.addLayout(unit_actions)
        splitter.addWidget(left_card)

        right_card, right = surface()
        right.setContentsMargins(12, 10, 12, 10)
        right.setSpacing(8)
        pins_title = QLabel(ui_text('引脚分配'))
        pins_title.setObjectName('section')
        right.addWidget(pins_title)
        self.pin_hint = QLabel(ui_text('选择左侧单元查看对应引脚；双击引脚名称可追加别名并保留原名。'))
        self.pin_hint.setObjectName('muted')
        self.pin_hint.setWordWrap(True)
        right.addWidget(self.pin_hint)
        self.pins_table = QTableWidget(0, 3)
        self.pins_table.setHorizontalHeaderLabels([ui_text('引脚编号'), ui_text('引脚名称'), ui_text('所属单元')])
        self.pins_table.verticalHeader().hide()
        self.pins_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.pins_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.pins_table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.pins_table.setShowGrid(False)
        self.pins_table.setAlternatingRowColors(True)
        self.pins_table.setWordWrap(False)
        header = self.pins_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        self.pins_table.setColumnWidth(0, 88)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        self.pins_table.setColumnWidth(2, 116)
        self.pins_table.itemChanged.connect(self._pin_name_changed)
        self.pins_table.itemSelectionChanged.connect(self._pin_selection_changed)
        right.addWidget(self.pins_table, 1)
        pin_actions = QHBoxLayout()
        pin_actions.setSpacing(6)
        for label, handler in (('移入当前单元', self.move_pins_to_current),
                               ('拆为独立单元', self.split_selected_pins),
                               ('恢复自动分组', self.restore_auto)):
            button = QPushButton(ui_text(label))
            button.setObjectName('compactButton')
            button.clicked.connect(handler)
            self.pin_buttons.append(button)
            pin_actions.addWidget(button, 0, Qt.AlignVCenter)
        pin_actions.addStretch(1)
        right.addLayout(pin_actions)
        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 5)
        splitter.setSizes([300, 590])
        body_layout.addWidget(splitter, 1)
        self.status = QLabel('')
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        body_layout.addWidget(self.status)
        footer = QHBoxLayout()
        footer.addStretch(1)
        self.cancel_button = QPushButton(ui_text('取消'))
        self.cancel_button.setObjectName('compactButton')
        self.cancel_button.clicked.connect(self.reject)
        footer.addWidget(self.cancel_button)
        self.save_button = QPushButton(ui_text('保存并应用'))
        self.save_button.setObjectName('primary')
        self.save_button.clicked.connect(self.save)
        self.save_button.setEnabled(False)
        footer.addWidget(self.save_button)
        body_layout.addLayout(footer)
        self._set_editing(False)
        if symbol is not None:
            self.set_symbol(symbol)
        else:
            self._start_loading()

    def _start_loading(self):
        self.status.setText(ui_text('正在读取官方符号数据…'))
        worker = self.worker = SymbolLoadWorker(self.part, self)
        worker.loaded.connect(self._loaded)
        worker.start()

    def _loaded(self, symbol, error):
        worker, self.worker = self.worker, None
        if worker:
            worker.deleteLater()
        if symbol is None:
            self.status.setText(ui_message('符号读取失败：{0}', error) if error else ui_text('符号读取已取消'))
            return
        self.set_symbol(symbol)

    def _set_editing(self, enabled):
        self._editing = bool(enabled)
        for widget in (self.units_list, self.pins_table, self.save_button,
                       *self.unit_buttons, *self.pin_buttons):
            widget.setEnabled(enabled)
        if enabled:
            self._refresh_unit_buttons()

    def set_symbol(self, symbol):
        self.symbol = symbol
        units = symbol.units if symbol is not None else ()
        if not units:
            self._set_editing(False)
            self.status.setText(ui_text('官方未提供符号数据，无法拆分。'))
            return
        if len(units) != 1:
            self._set_editing(False)
            self.hint.setText(ui_message('官方已提供 {0} 个符号单元，无需拆分；导出时直接使用官方多部件结构。', len(units)))
            self.status.setText(ui_message('官方符号已为 {0} 个单元。', len(units)))
            return
        self.pins = symbol_pins(symbol)
        self.pin_map = {str(pin.number): pin for pin in self.pins}
        self.original_names = {str(pin.number): str(pin.name or '') for pin in self.pins}
        loaded = valid_pin_names(symbol, load_pin_names(self.part))
        self.pin_names = {number: loaded.get(number, original)
                          for number, original in self.original_names.items()}
        if self.split_active:
            self.groups = split_groups_for(self.part, symbol)
        else:
            self.groups = [{'name': '所有IO',
                            'pins': sorted(self.original_names, key=natural_key)}]
        self._set_editing(True)
        self._refresh_title()
        self._refresh_all(select=0)
        log_event('INFO', 'symbol_split.dialog_loaded', part=safe_part(self.part), pins=len(self.pins),
                  units=len(self.groups), pin_names=len(loaded), split_active=self.split_active)

    def _current_index(self):
        item = self.units_list.currentItem()
        if item is None:
            return -1
        value = item.data(Qt.UserRole)
        return value if isinstance(value, int) and 0 <= value < len(self.groups) else -1

    def _group_index_of_item(self, item):
        if item is None:
            return -1
        value = item.data(Qt.UserRole)
        return value if isinstance(value, int) and 0 <= value < len(self.groups) else -1

    def _all_io_selected(self):
        item = self.units_list.currentItem()
        return item is not None and item.data(Qt.UserRole) == -1 and bool(self.pins)

    def _unit_selection_changed(self, *_):
        if self.symbol is not None and (self.groups or self.split_active):
            current = self._selected_pin_numbers()
            if current:
                self.pending_pins = current
            self._refresh_pins()
            self._refresh_status()

    def _refresh_unit_buttons(self, *_):
        if not self._editing:
            return
        selected = self._selected_unit_indexes()
        index = self._current_index()
        merge = self.unit_button_map.get('merge')
        if merge is not None:
            merge.setEnabled(self.split_active and len(selected) >= 2)
        delete = self.unit_button_map.get('delete')
        if delete is not None:
            delete.setEnabled(self.split_active and bool(selected))
        up = self.unit_button_map.get('up')
        if up is not None:
            up.setEnabled(index > 0)
        down = self.unit_button_map.get('down')
        if down is not None:
            down.setEnabled(0 <= index < len(self.groups) - 1)

    def _pin_selection_changed(self):
        if not self._refreshing_pins:
            self.pending_pins = self._selected_pin_numbers()

    def _refresh_title(self):
        complete = not self.split_active or not self.groups
        title = ui_message('完整符号单元 · {0}' if complete else '拆分符号单元 · {0}', self.part)
        self.dialog_title = title
        self.setWindowTitle(title)
        self.header_title.setText(title)

    def _refresh_all(self, select=None, selected_pins=()):
        self._refresh_title()
        self._refresh_units(select)
        self._refresh_pins(selected_pins)
        self._refresh_status()

    def _refresh_units(self, select=None):
        row = self.units_list.currentRow()
        show_all = self.split_active or len(self.groups) > 1
        if select == -1 and show_all:
            select_all = True
            current = 0
        elif select is not None:
            select_all = False
            current = select
        else:
            select_all = row == 0 and show_all
            current = self._current_index()
        if current < 0 and not select_all:
            current = 0
        self.units_list.blockSignals(True)
        try:
            self.units_list.clear()
            if show_all:
                all_item = QListWidgetItem(ui_message('所有IO（{0} 引脚）', len(self.pins)))
                all_item.setData(Qt.UserRole, -1)
                self.units_list.addItem(all_item)
            for index, group in enumerate(self.groups):
                if show_all:
                    label = f"{index + 1}. {ui_text(group['name'])}（{len(group['pins'])} 引脚）"
                else:
                    label = ui_message('{0}（{1} 引脚）', ui_text(group['name']), len(group['pins']))
                item = QListWidgetItem(label)
                item.setToolTip(ui_message('{0} 引脚', len(group['pins'])))
                item.setData(Qt.UserRole, index)
                self.units_list.addItem(item)
            if select_all:
                self.units_list.setCurrentRow(0)
            elif self.groups:
                index = max(0, min(current, len(self.groups) - 1))
                self.units_list.setCurrentRow(index + (1 if show_all else 0))
            else:
                self.units_list.setCurrentRow(0)
        finally:
            self.units_list.blockSignals(False)
        self._refresh_unit_buttons()

    def _pins_for_table(self):
        ordered = []
        index = self._current_index()
        if index >= 0:
            group = self.groups[index]
            for number in group['pins']:
                pin = self.pin_map.get(str(number))
                if pin is not None:
                    ordered.append((pin, group['name']))
            return ordered
        for group in self.groups:
            for number in group['pins']:
                pin = self.pin_map.get(str(number))
                if pin is not None:
                    ordered.append((pin, group['name']))
        seen = {str(pin.number) for pin, _ in ordered}
        for pin in self.pins:
            if str(pin.number) not in seen:
                ordered.append((pin, ''))
        return ordered

    def _refresh_pins(self, selected=()):
        wanted = {str(value) for value in selected}
        self._refreshing_pins = True
        self.pins_table.blockSignals(True)
        try:
            rows = self._pins_for_table()
            self.pins_table.setRowCount(len(rows))
            self.pins_table.clearSelection()
            for row, (pin, unit_name) in enumerate(rows):
                number = str(pin.number)
                display = self.pin_names.get(number, str(pin.name))
                number_item = QTableWidgetItem(number)
                number_item.setData(Qt.UserRole, number)
                number_item.setFlags(number_item.flags() & ~Qt.ItemIsEditable)
                name_item = QTableWidgetItem(display)
                name_item.setFlags(name_item.flags() | Qt.ItemIsEditable)
                name_item.setToolTip(display)
                unit_item = QTableWidgetItem(ui_text(unit_name) if unit_name else '')
                unit_item.setFlags(unit_item.flags() & ~Qt.ItemIsEditable)
                for column, item in enumerate((number_item, name_item, unit_item)):
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter if column == 1 else Qt.AlignCenter)
                    self.pins_table.setItem(row, column, item)
                if number in wanted:
                    index = self.pins_table.model().index(row, 0)
                    self.pins_table.selectionModel().select(
                        index, QItemSelectionModel.Select | QItemSelectionModel.Rows)
            if selected:
                self.pending_pins = [str(value) for value in selected]
        finally:
            self.pins_table.blockSignals(False)
            self._refreshing_pins = False

    def _pin_name_changed(self, item):
        if item is None or item.column() != 1:
            return
        number_item = self.pins_table.item(item.row(), 0)
        if number_item is None:
            return
        number = str(number_item.data(Qt.UserRole) or number_item.text())
        original = self.original_names.get(number)
        if original is None:
            return
        previous = self.pin_names.get(number, original)
        text = item.text().strip()
        if not text.startswith(original):
            self.pins_table.blockSignals(True)
            try:
                item.setText(previous)
            finally:
                self.pins_table.blockSignals(False)
            self.status.setText(ui_text('引脚名称须保留原名称，仅可追加后缀'))
            return
        text = text[:160]
        if text != item.text():
            self.pins_table.blockSignals(True)
            try:
                item.setText(text)
            finally:
                self.pins_table.blockSignals(False)
        self.pin_names[number] = text
        item.setToolTip(text)
        if text == original:
            self.status.setText(ui_text('已恢复原引脚名称'))
        else:
            self.status.setText(ui_message('引脚名称已更新：{0} → {1}', original, text))

    def _refresh_status(self):
        if not self.groups:
            if self.symbol is not None and self.split_active:
                self.status.setText(f"{ui_text('完整符号单元')} · {ui_message('{0} 个引脚', len(self.pins))}")
                self.save_button.setEnabled(bool(self.pins))
                self.pin_hint.setText(ui_text('当前显示所有引脚；双击左侧单元可重命名，双击引脚名称可追加别名。'))
                self._refresh_unit_buttons()
                return
            return
        empty = [group['name'] for group in self.groups if not group['pins']]
        total = sum(len(group['pins']) for group in self.groups)
        message = ui_message('{0} 个单元 · {1} 个引脚', len(self.groups), total)
        if empty:
            message += ' · ' + ui_message('空单元需分配或删除：{0}', '、'.join(empty))
        self.status.setText(message)
        self.save_button.setEnabled(bool(self.symbol) and not empty)
        index = self._current_index()
        if index >= 0:
            group = self.groups[index]
            self.pin_hint.setText(ui_message(
                '当前单元：{0} · {1} 个引脚；双击左侧单元可重命名，双击引脚名称可追加别名。',
                ui_text(group['name']), len(group['pins'])))
        else:
            self.pin_hint.setText(ui_text('当前显示所有引脚；双击左侧单元可重命名，双击引脚名称可追加别名。'))
        self._refresh_unit_buttons()

    def _selected_unit_indexes(self):
        rows = sorted({self._group_index_of_item(item) for item in self.units_list.selectedItems()})
        return [row for row in rows if 0 <= row < len(self.groups)]

    def _selected_pin_numbers(self):
        rows = sorted({index.row() for index in self.pins_table.selectionModel().selectedRows()})
        numbers = []
        for row in rows:
            item = self.pins_table.item(row, 0)
            if item is not None:
                value = str(item.data(Qt.UserRole) or item.text())
                if value:
                    numbers.append(value)
        return numbers

    def move_unit(self, delta):
        index = self._current_index()
        target = index + delta
        if index < 0 or not (0 <= target < len(self.groups)):
            return
        self.groups[index], self.groups[target] = self.groups[target], self.groups[index]
        self._refresh_all(select=target)

    def rename_unit(self, item=None):
        index = self._group_index_of_item(item) if isinstance(item, QListWidgetItem) else self._current_index()
        if index < 0:
            return
        name, ok = QInputDialog.getText(self, ui_text('重命名单元'), ui_text('单元名称'),
                                        text=str(self.groups[index]['name']))
        if ok and str(name).strip():
            self.groups[index]['name'] = str(name).strip()[:32]
            self._refresh_all(select=index)

    def new_unit(self):
        if self.symbol is None:
            return
        self.groups.append({'name': f'新单元{len(self.groups) + 1}', 'pins': []})
        self._refresh_all(select=len(self.groups) - 1)

    def merge_selected(self):
        selected = self._selected_unit_indexes()
        self.pending_pins = []
        if len(selected) < 2:
            self.status.setText(ui_text('请选择至少两个单元进行合并。'))
            return
        keep = selected[0]
        numbers = []
        for index in selected:
            for number in self.groups[index]['pins']:
                if number not in numbers:
                    numbers.append(number)
        for index in reversed(selected[1:]):
            self.groups.pop(index)
        self.groups[keep]['pins'] = numbers
        self._refresh_all(select=keep)

    def delete_selected(self):
        selected = self._selected_unit_indexes()
        self.pending_pins = []
        if not selected or not self.split_active:
            return
        if len(selected) == len(self.groups):
            self.groups = []
            self._refresh_all(select=-1)
            return
        target = next(index for index in range(len(self.groups)) if index not in selected)
        moved = []
        for index in selected:
            moved.extend(self.groups[index]['pins'])
        if moved:
            self.groups[target]['pins'] = [*self.groups[target]['pins'], *moved]
        for index in reversed(selected):
            self.groups.pop(index)
        if target >= len(self.groups):
            target = len(self.groups) - 1
        self._refresh_all(select=max(0, target))

    def move_pins_to_current(self):
        numbers = self._selected_pin_numbers() or list(self.pending_pins)
        index = self._current_index()
        if not numbers or index < 0:
            self.status.setText(ui_text('请选择引脚并指定目标单元。'))
            return
        chosen = set(numbers)
        for group in self.groups:
            group['pins'] = [number for number in group['pins'] if number not in chosen]
        self.groups[index]['pins'].extend(number for number in numbers if number not in self.groups[index]['pins'])
        self._refresh_all(select=index, selected_pins=numbers)

    def split_selected_pins(self):
        numbers = self._selected_pin_numbers() or list(self.pending_pins)
        if not numbers:
            self.status.setText(ui_text('请先选择要拆分的引脚。'))
            return
        chosen = set(numbers)
        for group in self.groups:
            group['pins'] = [number for number in group['pins'] if number not in chosen]
        label = function_group_name(self.pin_map.get(numbers[0]).name if numbers[0] in self.pin_map else '')
        name = label if label else f'独立单元{len(self.groups) + 1}'
        self.groups.append({'name': name, 'pins': list(numbers)})
        self._refresh_all(select=len(self.groups) - 1, selected_pins=numbers)

    def restore_auto(self):
        if self.symbol is None:
            return
        self.pending_pins = []
        self.groups = auto_groups(self.symbol)
        self._refresh_all(select=0)

    def save(self):
        if self.symbol is None:
            return
        if not self.groups and self.split_active:
            groups = [{'name': '所有IO', 'pins': sorted(self.original_names, key=natural_key)}]
        else:
            groups = self.groups
        if not groups or any(not group['pins'] for group in groups):
            self.status.setText(ui_text('至少需要一个非空单元。'))
            return
        payload = [{'name': group['name'], 'pins': list(group['pins'])} for group in groups]
        overrides = {number: name for number, name in self.pin_names.items()
                     if name and name != self.original_names.get(number)}
        try:
            save_split_config(self.part, payload, overrides)
        except (OSError, ValueError) as exc:
            record_error(exc, 'symbol_split.save_failed')
            self.status.setText(ui_text('保存失败，请检查应用数据目录。'))
            return
        self.saved = True
        log_event('INFO', 'symbol_split.dialog_saved', part=safe_part(self.part), units=len(payload),
                  pins=sum(len(group['pins']) for group in payload), pin_names=len(overrides))
        self.accept()

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancelled.set()
            self.worker.wait(1500)
        super().reject()
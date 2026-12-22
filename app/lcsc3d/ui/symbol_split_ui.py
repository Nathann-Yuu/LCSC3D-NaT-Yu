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
from lcsc3d.eda.symbol_split import (auto_groups, function_group_name, save_split_config,
                                     split_groups_for, symbol_pins)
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

    def __init__(self, part, parent=None, *, symbol=None):
        super().__init__(parent)
        self.part = str(part or '').strip().upper()
        self.symbol = None
        self.pins = []
        self.pin_map = {}
        self.groups = []
        self.saved = False
        self.worker = None
        self.unit_buttons = []
        self.pin_buttons = []
        self.setWindowTitle(ui_message('拆分符号单元 · {0}', self.part))
        self.setWindowModality(Qt.WindowModal)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName('symbolSplitDialog')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.resize(920, 640)
        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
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
        self.header_title = QLabel(ui_message('拆分符号单元 · {0}', self.part))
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
        self.hint = QLabel(ui_text('按引脚前缀 / 功能分组；可重命名、合并、拆分引脚与上移 / 下移排序，保存后导出的多部件符号使用此分组。'))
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
        self.units_list.currentRowChanged.connect(lambda _: self._refresh_status())
        left.addWidget(self.units_list, 1)
        unit_actions = QHBoxLayout()
        unit_actions.setSpacing(6)
        for label, handler in (('上移', lambda: self.move_unit(-1)), ('下移', lambda: self.move_unit(1)),
                               ('重命名…', self.rename_unit), ('新建单元', self.new_unit),
                               ('合并所选', self.merge_selected), ('删除单元', self.delete_selected)):
            button = QPushButton(ui_text(label))
            button.setObjectName('compactButton')
            button.clicked.connect(handler)
            self.unit_buttons.append(button)
            unit_actions.addWidget(button, 0, Qt.AlignVCenter)
        left.addLayout(unit_actions)
        splitter.addWidget(left_card)

        right_card, right = surface()
        right.setContentsMargins(12, 10, 12, 10)
        right.setSpacing(8)
        pins_title = QLabel(ui_text('引脚分配'))
        pins_title.setObjectName('section')
        right.addWidget(pins_title)
        self.pin_hint = QLabel(ui_text('选择引脚行后，可移入当前单元或拆为独立单元。'))
        self.pin_hint.setObjectName('muted')
        self.pin_hint.setWordWrap(True)
        right.addWidget(self.pin_hint)
        self.pins_table = QTableWidget(0, 3)
        self.pins_table.setHorizontalHeaderLabels([ui_text('引脚编号'), ui_text('引脚名称'), ui_text('所属单元')])
        self.pins_table.verticalHeader().hide()
        self.pins_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.pins_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.pins_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.pins_table.setShowGrid(False)
        self.pins_table.setAlternatingRowColors(True)
        header = self.pins_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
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
        splitter.setSizes([300, 560])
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
        for widget in (self.units_list, self.pins_table, self.save_button,
                       *self.unit_buttons, *self.pin_buttons):
            widget.setEnabled(enabled)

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
        self.groups = split_groups_for(self.part, symbol)
        self._set_editing(True)
        self._refresh_all()
        log_event('INFO', 'symbol_split.dialog_loaded', part=safe_part(self.part), pins=len(self.pins),
                  units=len(self.groups))

    def _current_index(self):
        row = self.units_list.currentRow()
        if 0 <= row < len(self.groups):
            return row
        return 0 if self.groups else -1

    def _refresh_all(self, select=None, selected_pins=()):
        self._refresh_units(select)
        self._refresh_pins(selected_pins)
        self._refresh_status()

    def _refresh_units(self, select=None):
        current = self._current_index() if select is None else select
        self.units_list.blockSignals(True)
        try:
            self.units_list.clear()
            for index, group in enumerate(self.groups):
                item = QListWidgetItem(f"{index + 1}. {group['name']}（{len(group['pins'])} 引脚）")
                item.setData(Qt.UserRole, index)
                self.units_list.addItem(item)
            if self.groups:
                self.units_list.setCurrentRow(max(0, min(current, len(self.groups) - 1)))
        finally:
            self.units_list.blockSignals(False)

    def _pins_for_table(self):
        ordered = []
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
        self.pins_table.blockSignals(True)
        try:
            rows = self._pins_for_table()
            self.pins_table.setRowCount(len(rows))
            self.pins_table.clearSelection()
            for row, (pin, unit_name) in enumerate(rows):
                number_item = QTableWidgetItem(str(pin.number))
                number_item.setData(Qt.UserRole, str(pin.number))
                name_item = QTableWidgetItem(str(pin.name))
                unit_item = QTableWidgetItem(unit_name)
                for column, item in enumerate((number_item, name_item, unit_item)):
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter if column else Qt.AlignCenter)
                    self.pins_table.setItem(row, column, item)
                if str(pin.number) in wanted:
                    index = self.pins_table.model().index(row, 0)
                    self.pins_table.selectionModel().select(
                        index, QItemSelectionModel.Select | QItemSelectionModel.Rows)
        finally:
            self.pins_table.blockSignals(False)

    def _refresh_status(self):
        if not self.groups:
            return
        empty = [group['name'] for group in self.groups if not group['pins']]
        total = sum(len(group['pins']) for group in self.groups)
        message = ui_message('{0} 个单元 · {1} 个引脚', len(self.groups), total)
        if empty:
            message += ' · ' + ui_message('空单元需分配或删除：{0}', '、'.join(empty))
        self.status.setText(message)
        self.save_button.setEnabled(len(self.groups) >= 2 and not empty and bool(self.symbol))
        self.pin_hint.setText(ui_text('选择引脚行后，可移入当前单元或拆为独立单元。'))

    def _selected_unit_indexes(self):
        rows = sorted({self.units_list.row(item) for item in self.units_list.selectedItems()})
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

    def rename_unit(self):
        index = self._current_index()
        if index < 0:
            return
        name, ok = QInputDialog.getText(self, ui_text('重命名单元'), ui_text('单元名称'),
                                        text=self.groups[index]['name'])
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
        if not selected or len(self.groups) <= 1:
            return
        if len(selected) == len(self.groups):
            selected = selected[1:]
        target = next((index for index in range(len(self.groups)) if index not in selected), selected[0])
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
        numbers = self._selected_pin_numbers()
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
        numbers = self._selected_pin_numbers()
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
        self.groups = auto_groups(self.symbol)
        self._refresh_all(select=0)

    def save(self):
        if self.symbol is None:
            return
        if len(self.groups) < 2 or any(not group['pins'] for group in self.groups):
            self.status.setText(ui_text('至少需要两个非空单元才能保存。'))
            return
        payload = [{'name': group['name'], 'pins': list(group['pins'])} for group in self.groups]
        try:
            save_split_config(self.part, payload)
        except OSError as exc:
            record_error(exc, 'symbol_split.save_failed')
            self.status.setText(ui_text('保存失败，请检查应用数据目录。'))
            return
        self.saved = True
        log_event('INFO', 'symbol_split.dialog_saved', part=safe_part(self.part), units=len(payload),
                  pins=sum(len(group['pins']) for group in payload))
        self.accept()

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancelled.set()
            self.worker.wait(1500)
        super().reject()
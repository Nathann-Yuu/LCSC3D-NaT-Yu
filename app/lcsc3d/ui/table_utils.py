"""Resizable table columns with a flexible default and explicit user overrides."""
from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QWidget, QVBoxLayout
from lcsc3d.ui.localized_widgets import QTableWidget, QTableWidgetItem
from lcsc3d.core.i18n import text as tr


class FlexibleTable(QTableWidget):
    def __init__(self, *args, stretch_column=2, resize_neighbors=True):
        super().__init__(*args)
        self.stretch_column = stretch_column
        self.resize_neighbors = resize_neighbors
        self.minimum_flexible_width = 150
        self.viewport_width = -1
        self.manual_width = False
        self.fitting = False
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setMinimumSectionSize(44)
        header.setToolTip(str(tr('拖动列头分隔线调整宽度；双击分隔线适应内容')))
        self.column_timer = QTimer(self)
        self.column_timer.setSingleShot(True)
        self.column_timer.timeout.connect(self.fit_model_column)
        header.sectionResized.connect(self.column_resized)
        header.sectionHandleDoubleClicked.connect(self.fit_contents)

    def column_resized(self, column, *_):
        if self.fitting:
            return
        if column == self.stretch_column:
            self.manual_width = True
        elif self.resize_neighbors:
            self.column_timer.start(0)

    def fit_contents(self, column):
        self.resizeColumnToContents(column)

    def setCellWidget(self, row, column, widget):
        if widget is None:
            return super().setCellWidget(row, column, None)
        container = QWidget()
        container._table_control = widget
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.addWidget(widget, 0, Qt.AlignVCenter)
        super().setCellWidget(row, column, container)

    def cellWidget(self, row, column):
        container = super().cellWidget(row, column)
        return getattr(container, '_table_control', container)

    def viewportEvent(self, event):
        if event.type() in (QEvent.Resize, QEvent.Show) and hasattr(self, 'column_timer'):
            width = self.viewport().width()
            if width != self.viewport_width:
                self.viewport_width = width
                self.column_timer.start(0)
        return super().viewportEvent(event)

    def fit_model_column(self):
        if self.manual_width:
            return
        other = sum(self.columnWidth(col) for col in range(self.columnCount())
                    if col != self.stretch_column and not self.isColumnHidden(col))
        self.fitting = True
        self.setColumnWidth(self.stretch_column, max(self.minimum_flexible_width, self.viewport().width() - other))
        self.fitting = False


class CheckSelectionTable(FlexibleTable):
    """Row checkboxes plus Ctrl/Shift range selection without noisy per-row updates."""
    checks_changed = Signal()

    def __init__(self, *args, check_column=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.check_column = check_column
        self._check_anchor = -1
        self._updating_checks = False
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setHorizontalHeaderItem(check_column, QTableWidgetItem(''))

    def check_cell(self, row):
        return self.item(row, self.check_column) if 0 <= row < self.rowCount() else None

    def is_checkable(self, row):
        item = self.check_cell(row)
        return item is not None and bool(item.flags() & Qt.ItemIsUserCheckable)

    def is_checked(self, row):
        item = self.check_cell(row)
        return item is not None and item.checkState() == Qt.Checked

    def set_checked_rows(self, rows, checked):
        state = Qt.Checked if checked else Qt.Unchecked
        rows = [row for row in rows if self.is_checkable(row)]
        if not rows:
            return
        self._updating_checks = True
        blocked = self.blockSignals(True)
        try:
            for row in rows:
                self.check_cell(row).setCheckState(state)
        finally:
            self.blockSignals(blocked)
            self._updating_checks = False
        self.checks_changed.emit()

    def _select_row_range(self, rows, *, toggle=False):
        model = self.selectionModel()
        if model is None:
            return
        selection = QItemSelection()
        for row in rows:
            index = self.model().index(row, self.check_column)
            if index.isValid():
                selection.select(index, index)
        if toggle:
            model.select(selection, QItemSelectionModel.Select | QItemSelectionModel.Rows)
        else:
            model.select(selection, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            index = self.indexAt(event.position().toPoint())
            modifiers = event.modifiers()
            if index.isValid() and modifiers & (Qt.ControlModifier | Qt.ShiftModifier) and self.is_checkable(index.row()):
                row = index.row()
                if modifiers & Qt.ShiftModifier and self._check_anchor >= 0:
                    low, high = sorted((self._check_anchor, row))
                    rows = [r for r in range(low, high + 1) if self.is_checkable(r) and not self.isRowHidden(r)]
                    self.set_checked_rows(rows, True)
                    self._select_row_range(rows)
                else:
                    checked = not self.is_checked(row)
                    self.set_checked_rows([row], checked)
                    index = self.model().index(row, self.check_column)
                    flags = (QItemSelectionModel.Select if checked else QItemSelectionModel.Deselect) | QItemSelectionModel.Rows
                    self.selectionModel().select(index, flags)
                    self._check_anchor = row
                event.accept()
                return
            if index.isValid() and modifiers == Qt.NoModifier:
                self._check_anchor = index.row()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space and self.currentRow() >= 0 and self.is_checkable(self.currentRow()):
            row = self.currentRow()
            self.set_checked_rows([row], not self.is_checked(row))
            event.accept()
            return
        if event.matches(QKeySequence.SelectAll):
            rows = [row for row in range(self.rowCount()) if self.is_checkable(row) and not self.isRowHidden(row)]
            self.set_checked_rows(rows, True)
            event.accept()
            return
        super().keyPressEvent(event)


def native_table(headers, stretch, *, checkable=False):
    cls = CheckSelectionTable if checkable else FlexibleTable
    table = cls(0, len(headers), stretch_column=stretch)
    table.setHorizontalHeaderLabels([str(tr(title)) for title in headers])
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.ExtendedSelection if checkable else QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(54)
    table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    return table


def table_cell(table, row, column, value, right=False):
    item = QTableWidgetItem(str(value))
    item.setToolTip(str(value))
    if right:
        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    table.setItem(row, column, item)
    return item

"""Resizable table columns with a flexible default and explicit user overrides."""
from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QCursor, QKeySequence
from PySide6.QtWidgets import QAbstractItemView, QApplication, QHeaderView, QToolTip, QWidget, QVBoxLayout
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
    """Row selection is the source of truth; checkboxes mirror selected rows."""
    checks_changed = Signal()

    def __init__(self, *args, check_column=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.check_column = check_column
        self._updating_checks = False
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setHorizontalHeaderItem(check_column, QTableWidgetItem(''))
        self.itemChanged.connect(self._item_check_changed)
        self.selectionModel().selectionChanged.connect(self._selection_changed)

    def check_cell(self, row):
        return self.item(row, self.check_column) if 0 <= row < self.rowCount() else None

    def is_checkable(self, row):
        item = self.check_cell(row)
        return item is not None and bool(item.flags() & Qt.ItemIsUserCheckable)

    def is_checked(self, row):
        item = self.check_cell(row)
        return item is not None and item.checkState() == Qt.Checked

    def selected_row_indexes(self):
        model = self.selectionModel()
        if model is None:
            return []
        return sorted({index.row() for index in model.selectedIndexes()
                       if index.isValid() and not self.isRowHidden(index.row())})

    def _apply_checks_from_selection(self):
        model = self.selectionModel()
        selected = {index.row() for index in model.selectedIndexes()} if model is not None else set()
        self._updating_checks = True
        blocked = self.blockSignals(True)
        try:
            for row in range(self.rowCount()):
                item = self.check_cell(row)
                if item is None or not self.is_checkable(row):
                    continue
                state = Qt.Checked if row in selected else Qt.Unchecked
                if item.checkState() != state:
                    item.setCheckState(state)
        finally:
            self.blockSignals(blocked)
            self._updating_checks = False

    def sync_selection_from_checks(self):
        model = self.selectionModel()
        if model is None:
            return
        selection = QItemSelection()
        for row in range(self.rowCount()):
            if self.is_checked(row):
                index = self.model().index(row, self.check_column)
                if index.isValid():
                    selection.select(index, index)
        blocked = model.blockSignals(True)
        try:
            model.select(selection, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        finally:
            model.blockSignals(blocked)

    def _selection_changed(self, *args):
        if self._updating_checks:
            return
        self._apply_checks_from_selection()
        self.checks_changed.emit()

    def _item_check_changed(self, item):
        if self._updating_checks or item.column() != self.check_column:
            return
        row = item.row()
        if not self.is_checkable(row):
            return
        model = self.selectionModel()
        if model is None:
            return
        index = self.model().index(row, self.check_column)
        flags = (QItemSelectionModel.Select if item.checkState() == Qt.Checked
                 else QItemSelectionModel.Deselect) | QItemSelectionModel.Rows
        blocked = model.blockSignals(True)
        try:
            model.select(index, flags)
        finally:
            model.blockSignals(blocked)

    def set_checked_rows(self, rows, checked):
        rows = [row for row in rows if self.is_checkable(row)]
        if not rows:
            return
        model = self.selectionModel()
        if model is not None:
            selection = QItemSelection()
            for row in rows:
                index = self.model().index(row, self.check_column)
                if index.isValid():
                    selection.select(index, index)
            model.blockSignals(True)
            try:
                model.select(selection, (QItemSelectionModel.Select if checked
                             else QItemSelectionModel.Deselect) | QItemSelectionModel.Rows)
            finally:
                model.blockSignals(False)
        self._apply_checks_from_selection()
        self.checks_changed.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            index = self.indexAt(event.position().toPoint())
            if index.isValid() and index.column() == self.check_column:
                row = index.row()
                if not self.isRowHidden(row) and self.is_checkable(row):
                    # Checkbox cells toggle independently; Ctrl / Shift range selection
                    # remains available on the rest of the row.
                    self.set_checked_rows([row], not self.is_checked(row))
                    self.setCurrentCell(row, max(self.check_column + 1, 1),
                                        QItemSelectionModel.NoUpdate)
                event.accept()
                return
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


class DownloadTable(QTableWidget):
    """Download queue table using the same row-selection rules as store tables."""
    checks_changed = Signal()

    def __init__(self, *args, check_column=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.check_column = check_column
        self._updating_checks = False
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.itemChanged.connect(self._item_check_changed)
        self.selectionModel().selectionChanged.connect(self._selection_changed)

    def check_cell(self, row):
        return self.item(row, self.check_column) if 0 <= row < self.rowCount() else None

    def is_checkable(self, row):
        item = self.check_cell(row)
        return item is not None and bool(item.flags() & Qt.ItemIsUserCheckable)

    def is_checked(self, row):
        item = self.check_cell(row)
        return item is not None and item.checkState() == Qt.Checked

    def _enabled(self, row):
        item = self.check_cell(row)
        return item is not None and bool(item.flags() & Qt.ItemIsEnabled)

    def _apply_checks_from_selection(self):
        model = self.selectionModel()
        selected = {index.row() for index in model.selectedIndexes()} if model is not None else set()
        self._updating_checks = True
        blocked = self.blockSignals(True)
        try:
            for row in range(self.rowCount()):
                if not self.is_checkable(row) or not self._enabled(row):
                    continue
                item = self.check_cell(row)
                state = Qt.Checked if row in selected else Qt.Unchecked
                if item.checkState() != state:
                    item.setCheckState(state)
        finally:
            self.blockSignals(blocked)
            self._updating_checks = False
        self.checks_changed.emit()

    def sync_selection_from_checks(self):
        model = self.selectionModel()
        if model is None:
            return
        selection = QItemSelection()
        for row in range(self.rowCount()):
            if self.is_checked(row):
                index = self.model().index(row, self.check_column)
                if index.isValid():
                    selection.select(index, index)
        blocked = model.blockSignals(True)
        try:
            model.select(selection, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        finally:
            model.blockSignals(blocked)

    def _selection_changed(self, *args):
        if self._updating_checks:
            return
        self._apply_checks_from_selection()

    def _item_check_changed(self, item):
        if self._updating_checks or item.column() != self.check_column:
            return
        row = item.row()
        if not self.is_checkable(row) or not self._enabled(row):
            return
        model = self.selectionModel()
        if model is None:
            return
        index = self.model().index(row, self.check_column)
        flags = (QItemSelectionModel.Select if item.checkState() == Qt.Checked
                 else QItemSelectionModel.Deselect) | QItemSelectionModel.Rows
        blocked = model.blockSignals(True)
        try:
            model.select(index, flags)
        finally:
            model.blockSignals(blocked)

    def set_checked_rows(self, rows, checked):
        rows = [row for row in rows if self.is_checkable(row)]
        if not rows:
            return
        model = self.selectionModel()
        if model is not None:
            selection = QItemSelection()
            for row in rows:
                index = self.model().index(row, self.check_column)
                if index.isValid():
                    selection.select(index, index)
            model.blockSignals(True)
            try:
                model.select(selection, (QItemSelectionModel.Select if checked
                             else QItemSelectionModel.Deselect) | QItemSelectionModel.Rows)
            finally:
                model.blockSignals(False)
        self._apply_checks_from_selection()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            index = self.indexAt(event.position().toPoint())
            if index.isValid() and index.column() == self.check_column:
                row = index.row()
                if not self.isRowHidden(row) and self.is_checkable(row):
                    # Checkboxes toggle independently; other cells keep the
                    # native ExtendedSelection behavior shared with the store.
                    if self._enabled(row):
                        self.set_checked_rows([row], not self.is_checked(row))
                    self.setCurrentCell(row, max(self.check_column + 1, 1),
                                        QItemSelectionModel.NoUpdate)
                event.accept()
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space and self.currentRow() >= 0:
            row = self.currentRow()
            if self.is_checkable(row) and self._enabled(row):
                self.set_checked_rows([row], not self.is_checked(row))
                event.accept()
                return
        if event.matches(QKeySequence.SelectAll):
            rows = [row for row in range(self.rowCount())
                    if self.is_checkable(row) and self._enabled(row) and not self.isRowHidden(row)]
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


def table_cell(table, row, column, value, right=False, center=False, tooltip=True):
    item = QTableWidgetItem(str(value))
    if tooltip:
        item.setToolTip(str(value))
    if center:
        item.setTextAlignment(Qt.AlignCenter)
    elif right:
        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    table.setItem(row, column, item)
    return item


def copy_part_cell(table, row, column=1):
    if column != 1:
        return ''
    item = table.item(row, column)
    part = item.text().strip() if item is not None else ''
    if not part:
        return ''
    clipboard = QApplication.clipboard()
    if clipboard is not None:
        clipboard.setText(part)
    return part


def show_cell_tooltip(table, row, column, text, msec=1400):
    item = table.item(row, column)
    if item is None or not str(text):
        return
    rect = table.visualItemRect(item)
    pos = QCursor.pos() + QPoint(12, 18)
    if rect.isValid():
        QToolTip.showText(pos, str(text), table.viewport(), rect, msec)
    else:
        QToolTip.showText(pos, str(text), table.viewport())

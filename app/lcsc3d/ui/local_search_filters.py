"""Client-side classification and filtering for already-fetched search results."""
from collections import Counter

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget

from lcsc3d.core.i18n import text as tr
from lcsc3d.ui.localized_widgets import QComboBox, QPushButton

ALL_VALUE = '\x00all'

FILTER_FIELDS = (
    ('category', 'category', '全部分类', '未分类', 120, 220),
    ('brand', 'manufacturer', '全部品牌', '未填写品牌', 96, 180),
    ('package', 'package', '全部封装', '未填写封装', 96, 180),
)


def field_value(product, key):
    value = product.get(key, '') if isinstance(product, dict) else ''
    return str(value or '').strip()


class LocalSearchFilterBar(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.combos = {}
        for name, key, all_label, missing_label, minimum, maximum in FILTER_FIELDS:
            combo = QComboBox()
            combo.setObjectName('storeSelector')
            combo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            combo.fit_content_width(minimum=minimum, maximum=maximum)
            combo.currentIndexChanged.connect(self._selection_changed)
            layout.addWidget(combo)
            self.combos[name] = combo
        self.reset_button = QPushButton(tr('重置'))
        self.reset_button.setObjectName('compactButton')
        self.reset_button.clicked.connect(self.reset)
        layout.addWidget(self.reset_button)
        layout.addStretch(1)
        self.items = []
        self.fields = {name: key for name, key, *_ in FILTER_FIELDS}
        self._updating = False
        self.set_items([])

    def set_items(self, items):
        self.items = list(items or [])
        self._updating = True
        try:
            for name, key, all_label, missing_label, minimum, maximum in FILTER_FIELDS:
                counts = Counter(field_value(product, key) for product in self.items)
                present = sorted(((value, count) for value, count in counts.items() if value),
                                 key=lambda row: (-row[1], row[0].casefold()))
                if counts.get(''):
                    present.append(('', counts['']))
                combo = self.combos[name]
                combo.blockSignals(True)
                combo.clear()
                combo.addItem(f"{tr(all_label)} ({len(self.items)})", ALL_VALUE)
                for value, count in present:
                    label = value or tr(missing_label)
                    combo.addItem(f'{label} ({count})', value)
                combo.setCurrentIndex(0)
                combo.setEnabled(len(present) > 0)
                combo.blockSignals(False)
                combo.fit_content_width(minimum=minimum, maximum=maximum)
            self.reset_button.setEnabled(False)
        finally:
            self._updating = False

    def active_filters(self):
        result = {}
        for name, combo in self.combos.items():
            value = combo.currentData()
            if value != ALL_VALUE:
                result[self.fields[name]] = value
        return result

    def is_active(self):
        return any(combo.currentData() != ALL_VALUE for combo in self.combos.values())

    def matches(self, product):
        for key, wanted in self.active_filters().items():
            if field_value(product, key) != wanted:
                return False
        return True

    def filtered(self, items):
        return [product for product in items if self.matches(product)]

    def reset(self):
        active = self.is_active()
        self._updating = True
        try:
            for combo in self.combos.values():
                combo.blockSignals(True)
                combo.setCurrentIndex(0)
                combo.blockSignals(False)
        finally:
            self._updating = False
        self.reset_button.setEnabled(False)
        if active:
            self.changed.emit()

    def _selection_changed(self, *_):
        if self._updating:
            return
        self.reset_button.setEnabled(self.is_active())
        self.changed.emit()
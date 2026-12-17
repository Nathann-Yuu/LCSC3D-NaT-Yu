"""Unified clickable status chip for preview verification dimensions."""
from __future__ import annotations

from PySide6.QtCore import Signal
from lcsc3d.core.i18n import text as ui_text
from lcsc3d.ui.localized_widgets import QPushButton


class CheckChip(QPushButton):
    """One compact control showing a verification dimension and its state."""

    activated = Signal()

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self._name = name
        self._status = ui_text('未核对')
        self._state = 'unchecked'
        self.busy = False
        self.setObjectName('checkChip')
        self.setAutoDefault(False)
        self.setFixedHeight(26)
        self.clicked.connect(self._activate)
        self._apply('')

    def _apply(self, tooltip):
        message = ui_text('● ') + self._name + ui_text(' · ') + self._status
        self.setText(message)
        self.setAccessibleName(message)
        if tooltip is not None:
            self.setToolTip(tooltip)
        self.setProperty('state', self._state)
        self.style().unpolish(self)
        self.style().polish(self)
        self.updateGeometry()

    def set_status(self, status, state, tooltip='', busy=False):
        self._status = status
        self._state = state
        self.busy = bool(busy)
        self._apply(tooltip)

    def _activate(self):
        if not self.busy:
            self.activated.emit()
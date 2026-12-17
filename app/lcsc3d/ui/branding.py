"""Render the brand vector assets at the current display resolution."""
from pathlib import Path
import sys
from lcsc3d.core.assets import RESOURCE_ROOT
from lcsc3d.core.versions import APP_NAME
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtCore import Qt
from lcsc3d.ui.app_theme import theme_manager

ROOT = RESOURCE_ROOT / 'assets' / 'branding'


class BrandLogo(QSvgWidget):
    def __init__(self, *, compact=False, parent=None):
        super().__init__(parent)
        self.compact = compact
        self.setAccessibleName(APP_NAME)
        self.setFixedSize(24, 24) if compact else self.setFixedSize(240, 78)
        theme_manager().changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        name = 'lc-lib-icon.svg' if self.compact else 'lc-lib-logo-dark.svg' if theme_manager().dark else 'lc-lib-logo.svg'
        self.load(str(ROOT / name))
        self.renderer().setAspectRatioMode(Qt.KeepAspectRatio)

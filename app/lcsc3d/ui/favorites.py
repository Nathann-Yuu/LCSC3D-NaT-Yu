"""Native search, product detail, Account login and account favorite widgets."""
from __future__ import annotations

from lcsc3d.core.i18n import text as ui_text, message as ui_message
import threading
import time
from collections import OrderedDict

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal, Slot, QEvent, QSize, QPersistentModelIndex, QItemSelectionModel
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QPixmap, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QScrollArea, QSizePolicy, QSplitter, QStyledItemDelegate, QVBoxLayout, QWidget)
from lcsc3d.ui.localized_widgets import (QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget)

from lcsc3d.core.errors import Cancelled
from lcsc3d.core.versions import APP_NAME
from lcsc3d.services.store import (FAVORITES_URL, SEARCH_PAGE_SIZES, SEARCH_PAGE_SIZE, StoreClient, StoreError, SessionExpired,
                   CaptchaRequired, is_favorites_url, normalize_items, original_image)
from lcsc3d.services.store_session import SessionVault, MemoryOnlyVault
from lcsc3d.services.international_store import catalog_client, HOME
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.ui.ui_components import IconButton, action_bar, title_block, scroll_page, surface, ColumnSplitter
from lcsc3d.ui.shell_ui import notify
from shiboken6 import isValid
from lcsc3d.ui.store_images import ImageGallery, ProductImage, HoverImagePreview, load_search_thumbnails, fetch_photo, decode_photo
from lcsc3d.services.store_diagnostics import record_request_error
from lcsc3d.core.app_logging import (log_event, new_context, log_context, contextual, record_error, traced, safe_part)
from lcsc3d.ui.commerce_actions import CommerceActions
from lcsc3d.ui.commerce import stock_text, unit_price_text
from lcsc3d.services.commerce import purchase_rules_known
from lcsc3d.ui.table_utils import CheckSelectionTable, copy_part_cell, show_cell_tooltip
from lcsc3d.ui.local_search_filters import LocalSearchFilterBar
from lcsc3d.ui.pagination import PaginationBar
from lcsc3d.ui.product_summary import ProductSummaryDelegate, set_product_summary
from lcsc3d.ui.jobs import Jobs, RequestWorker
from lcsc3d.ui.login_ui import LoginDialog


THUMBNAIL_COLUMN = 8


class ProductTable(CheckSelectionTable):
    """Keep model names readable; scroll horizontally when columns cannot fit."""
    thumbnails_requested = Signal()

    def __init__(self, *args):
        super().__init__(*args, check_column=0)
        self.thumbnail_column = self.columnCount() - 1
        self.part_indexes = {}
        self.thumbnail_visible_only = True
        self.thumbnail_timer = QTimer(self); self.thumbnail_timer.setSingleShot(True)
        self.thumbnail_timer.timeout.connect(self.thumbnails_requested)
        self.model().rowsRemoved.connect(self.prune_indexes)
        self.verticalScrollBar().valueChanged.connect(lambda: self.thumbnail_timer.start(0))

    def prune_indexes(self, *_):
        self.part_indexes = {part: index for part, index in self.part_indexes.items() if index.isValid()}

    def viewportEvent(self, event):
        if event.type() in (QEvent.Resize, QEvent.Show) and hasattr(self, 'thumbnail_timer'):
            self.thumbnail_timer.start(0)
        return super().viewportEvent(event)


class ThumbnailHoverController(QObject):
    """Show a floating product preview when hovering a thumbnail cell."""
    def __init__(self, dialog, table):
        super().__init__(table)
        self.dialog = dialog
        self.table = table
        self.row = -1
        self.url = ''
        self.global_pos = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(220)
        self.timer.timeout.connect(self._show)
        table.viewport().setMouseTracking(True)
        table.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        try:
            table = self.table
            if not isValid(table):
                return False
            if watched is table.viewport():
                kind = event.type()
                if kind == QEvent.MouseMove:
                    if event.buttons() != Qt.NoButton:
                        self._clear()
                    else:
                        self._hover(event.position().toPoint(), event.globalPosition().toPoint())
                elif kind in (QEvent.Leave, QEvent.Hide, QEvent.Wheel):
                    self._clear()
                elif kind == QEvent.MouseButtonPress:
                    self._clear()
        except RuntimeError:
            return False
        return super().eventFilter(watched, event)

    def _hover(self, pos, global_pos):
        index = self.table.indexAt(pos)
        if not index.isValid() or index.column() != self.table.thumbnail_column or self.table.isRowHidden(index.row()):
            self._clear()
            return
        row = index.row()
        cell = self.table.item(row, self.table.thumbnail_column)
        url = cell.data(Qt.UserRole) if cell is not None else ''
        if not url:
            self._clear()
            return
        self.global_pos = global_pos
        if url == self.url and row == self.row:
            if self.dialog.hover_preview.isVisible():
                self.dialog.position_hover_preview(global_pos)
            return
        self.row, self.url = row, url
        self.timer.start()

    def _show(self):
        if self.row < 0 or not self.url or self.global_pos is None:
            return
        if self.dialog.hover_preview.isVisible() and self.dialog.hover_url == self.url:
            return
        self.dialog.show_hover_preview(self.table, self.row, self.url, self.global_pos)

    def _clear(self):
        if self.row < 0 and not self.url:
            return
        self.timer.stop()
        self.row, self.url = -1, ''
        self.dialog.hide_hover_preview()


def plain_label(value='', role=None):
    label = QLabel(value)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if role:
        label.setObjectName(role)
    return label


class DetailLabel(QLabel):
    """Recompute wrapped text height from its actual scroll-area width."""
    def __init__(self, value='', role=None):
        super().__init__(value)
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if role:
            self.setObjectName(role)
        self.reflow = QTimer(self)
        self.reflow.setSingleShot(True)
        self.reflow.timeout.connect(self.fit_text)
        self.reflow.start(0)

    def setText(self, value):
        super().setText(value)
        self.reflow.start(0)

    def clear(self):
        self.setText('')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.reflow.start(0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.ApplicationFontChange, QEvent.StyleChange) and hasattr(self, 'reflow'):
            self.reflow.start(0)

    def fit_text(self):
        height = max(0, self.heightForWidth(self.width())) if self.text() else 0
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)


class ParameterRowDelegate(QStyledItemDelegate):
    """Draw column and row separators inside the shared parameter panel."""
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        model = index.model()
        if model is None:
            return
        painter.save()
        painter.setPen(QColor(theme_manager().tokens['border']))
        rect = option.rect
        if index.column() == 0:
            x = rect.right()
            painter.drawLine(x, rect.top(), x, rect.bottom())
        if index.row() < model.rowCount() - 1:
            y = rect.bottom()
            painter.drawLine(rect.left(), y, rect.right(), y)
        painter.restore()


class ParameterTable(QTableWidget):
    """Wrap every value; the two-column panel scrolls with the details area."""
    def __init__(self):
        super().__init__(0, 2)
        self.panel = None
        self.setObjectName('parameterTable')
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalHeaderLabels([ui_text('属性'), ui_text('参数值')])
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setItemDelegate(ParameterRowDelegate(self))
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideNone)
        self.setShowGrid(False)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setMinimumSectionSize(52)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.reflow = QTimer(self)
        self.reflow.setSingleShot(True)
        self.reflow.timeout.connect(self.fit_rows)
        header.sectionResized.connect(lambda *args: self.reflow.start(0))

    def _fit_columns(self):
        width = self.viewport().width()
        if width <= 0:
            return
        first = max(64, min(round(width * 0.44), max(64, width - 72)))
        if self.columnWidth(0) != first:
            self.setColumnWidth(0, first)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._fit_columns()
            self.reflow.start(0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.ApplicationFontChange, QEvent.StyleChange) and hasattr(self, 'reflow'):
            self.reflow.start(0)

    def fit_rows(self):
        self._fit_columns()
        self.resizeRowsToContents()
        if self.panel is not None:
            self.panel.sync_rows()
        else:
            self.update_fixed_height()

    def update_fixed_height(self):
        height = self.horizontalHeader().height() + self.verticalHeader().length()
        if self.height() != height:
            self.setFixedHeight(height)


class ParameterPanel(QFrame):
    """One framed panel holding the two attribute/value tables side by side."""
    def __init__(self):
        super().__init__()
        self.setObjectName('parameterPanel')
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        self.tables = (ParameterTable(), ParameterTable())
        for table in self.tables:
            table.panel = self
        layout.addWidget(self.tables[0], 1, Qt.AlignTop)
        divider = QFrame()
        divider.setObjectName('parameterDivider')
        divider.setFixedWidth(1)
        layout.addWidget(divider)
        layout.addWidget(self.tables[1], 1, Qt.AlignTop)
        self.values = []

    def sync_rows(self):
        first, second = self.tables
        column_width = max(64, min(round(min(first.viewport().width(), second.viewport().width()) * 0.44),
                                   max(64, min(first.viewport().width(), second.viewport().width()) - 72)))
        for table in self.tables:
            header = table.horizontalHeader()
            header.blockSignals(True)
            try:
                if table.columnWidth(0) != column_width:
                    table.setColumnWidth(0, column_width)
            finally:
                header.blockSignals(False)
            table.resizeRowsToContents()
        for row in range(max(first.rowCount(), second.rowCount())):
            height = max(first.rowHeight(row), second.rowHeight(row))
            if first.rowHeight(row) != height:
                first.setRowHeight(row, height)
            if second.rowHeight(row) != height:
                second.setRowHeight(row, height)
        first.update_fixed_height()
        second.update_fixed_height()

    def set_parameters(self, params):
        self.values = [(str(key), str(value)) for key, value in (params or [])]
        half = (len(self.values) + 1) // 2
        split = (self.values[:half], self.values[half:])
        rows_count = max(len(split[0]), len(split[1]))
        for table, rows in zip(self.tables, split):
            table.setRowCount(rows_count)
            for row in range(rows_count):
                key, value = rows[row] if row < len(rows) else ('', '')
                for column, text in enumerate((key, value)):
                    item = QTableWidgetItem(text)
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignTop)
                    table.setItem(row, column, item)
            table.reflow.start(0)

    def clear_parameters(self):
        self.values = []
        for table in self.tables:
            table.setRowCount(0)
            table.reflow.start(0)

    def rowCount(self):
        return len(self.values)

    def _locate(self, row):
        half = (len(self.values) + 1) // 2
        if row < half:
            return self.tables[0], row
        return self.tables[1], row - half

    def item(self, row, column):
        table, local = self._locate(row)
        return table.item(local, column) if 0 <= local < table.rowCount() else None

    def rowHeight(self, row):
        table, local = self._locate(row)
        return table.rowHeight(local) if 0 <= local < table.rowCount() else 0


class FavoritesDialog(CommerceActions, QDialog):
    """Persistent in-app page for public search and account favorites."""
    import_requested = Signal(object)
    preview_requested = Signal(str)
    activity_finished = Signal()
    account_changed = Signal()

    def __init__(self, parent=None, *, client_factory=None, vault=None, deferred=False):
        super().__init__(parent)
        self.app_window = parent
        if parent is not None:
            self.setWindowIcon(parent.windowIcon())
        self.setWindowModality(Qt.NonModal)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, False)
        self.factory = client_factory or catalog_client
        self.client = self.factory()
        self.catalog = self.factory()
        self.international = getattr(self.client, 'international', False)
        self.vault = MemoryOnlyVault() if vault is False or self.international else vault if vault is not None else SessionVault()
        self.remember_session = True
        self.jobs = Jobs(self)
        self.jobs.idle.connect(self.activity_finished)
        self.login_dialog = None
        self.closing = False
        self.busy = False
        self.import_enabled = True
        self.searching = False
        self.restoring = False
        self.collecting = False
        self.search_total, self.search_pages = 0, 0
        self.search_page = 0
        self.search_page_size = SEARCH_PAGE_SIZE
        self.search_keyword = ''
        self.search_selected = {}
        self.thumbnail_cache = OrderedDict()
        self.thumbnail_sources = OrderedDict()
        self.purchase_quantities = getattr(parent, 'purchase_quantities', {})
        self.purchase_rules = getattr(parent, 'purchase_rules', {})
        self.purchase_rule_sources = getattr(parent, 'purchase_rule_sources', {})
        self.thumbnail_cells = {}
        self.favorite_checked = set()
        self.galleries = []
        self.hover_preview = None
        self.hover_controllers = []
        self.hover_url = ''
        self.hover_source = ''
        self.hover_caption = ''
        self.hover_cache = OrderedDict()
        self.hover_failed = set()
        self.items, self.search_items = {}, []
        self.current_product = None
        self.pending_gallery_part = ''
        self.pages_read = 0
        self.ui_ready = False
        self.account_label = plain_label(ui_text('未登录'), 'muted')
        self.account_label.setParent(self)
        self.status = plain_label(ui_text('输入关键词搜索，或登录后获取账号收藏。'), 'muted')
        self.status.setParent(self)
        if not deferred:
            self.setup_ui()
        if self.vault.exists():
            QTimer.singleShot(0, self.restore_session)

    def setup_ui(self):
        if self.ui_ready:
            return
        self.ui_ready = True
        self.setWindowTitle(ui_text('立创商城 · 选型与采购'))
        self.resize(1420, 860)
        self.setMinimumSize(1100, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 14)
        layout.setSpacing(10)
        account_row = QHBoxLayout()
        account_row.setSpacing(8)
        account_row.addWidget(title_block(ui_text('立创商城'), large=True), 1)
        self.account_label.setObjectName('badge')
        if self._page_host is None:
            account_row.addWidget(self.account_label)
        else:
            self.account_label.setParent(self)
            self.account_label.hide()
        self.login_button = IconButton(ui_text('账号登录'), 'user')
        self.login_button.clicked.connect(lambda: self.clear_session() if self.client.account else self.open_login())
        self.account_changed.connect(self.refresh_account_action)
        if self._page_host is None:
            account_row.addWidget(self.login_button)
        else:
            self.login_button.setParent(self)
            self.login_button.hide()
        layout.addLayout(account_row)
        splitter = self.product_splitter = ColumnSplitter(0.64)
        self.tabs = QTabWidget()
        self.tabs.setObjectName('storeTabs')
        self.tabs.setDocumentMode(True)
        self.tabs.currentChanged.connect(self.tab_changed)
        search_panel = QWidget()
        search_layout = QVBoxLayout(search_panel)
        search_layout.setContentsMargins(0, 8, 0, 0)
        search_layout.setSpacing(8)
        search_toolbar = QFrame()
        search_toolbar.setObjectName('storeToolbar')
        search_toolbar_layout = QVBoxLayout(search_toolbar)
        search_toolbar_layout.setContentsMargins(12, 8, 12, 8)
        search_toolbar_layout.setSpacing(6)
        search_tools = QHBoxLayout(); search_tools.setSpacing(8)
        self.search_input = QLineEdit()
        self.search_input.setObjectName('storeFilter')
        self.search_input.setMinimumWidth(220)
        self.search_input.setMaxLength(160)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setPlaceholderText(ui_text('C 编号、型号或关键词，例如 C2040 / STM32F103C8T6'))
        self.search_input.returnPressed.connect(self.start_search)
        search_tools.addWidget(self.search_input, 1)
        self.search_button = IconButton(ui_text('搜索'), 'search', role='primary')
        self.search_button.clicked.connect(self.start_search)
        search_tools.addWidget(self.search_button)
        self.search_stop_button = QPushButton(ui_text('停止'))
        self.search_stop_button.setObjectName('compactButton')
        self.search_stop_button.setEnabled(False)
        self.search_stop_button.hide()
        self.search_stop_button.clicked.connect(self.stop_search)
        search_tools.addWidget(self.search_stop_button)
        search_toolbar_layout.addLayout(search_tools)
        search_meta = QHBoxLayout(); search_meta.setSpacing(8)
        self.search_hint = plain_label(ui_text('搜索商品无需登录，选中元件查看详情。'), 'muted')
        self.search_hint.setObjectName('storeMeta')
        search_meta.addWidget(self.search_hint, 1)
        search_toolbar_layout.addLayout(search_meta)
        self.local_filters = LocalSearchFilterBar()
        self.local_filters.changed.connect(self.apply_local_filters)
        self.local_filters.hide()
        search_toolbar_layout.addWidget(self.local_filters)
        search_layout.addWidget(search_toolbar)
        self.search_results = QWidget()
        results_layout = QVBoxLayout(self.search_results); results_layout.setContentsMargins(0, 0, 0, 0); results_layout.setSpacing(6)
        search_layout.addWidget(self.search_results, 1)
        self.search_table = self.make_table(search=True)
        search_card, search_body = surface(); search_body.setContentsMargins(0, 0, 0, 0)
        search_body.addWidget(self.search_table)
        results_layout.addWidget(search_card, 1)
        pagination = QHBoxLayout()
        pagination.setSpacing(6)
        self.page_size_label = plain_label(ui_text('每页'), 'storeMeta')
        self.page_size_label.setWordWrap(False)
        pagination.addWidget(self.page_size_label)
        self.page_size_combo = QComboBox()
        self.page_size_combo.setObjectName('pageSizeCombo')
        self.page_size_combo.setFixedWidth(72)
        for size in SEARCH_PAGE_SIZES:
            self.page_size_combo.addItem(str(size), size)
        self.page_size_combo.setCurrentIndex(max(0, self.page_size_combo.findData(self.search_page_size)))
        self.page_size_combo.setToolTip(ui_text('设置每页显示的搜索结果数量'))
        self.page_size_combo.currentIndexChanged.connect(self.change_page_size)
        pagination.addWidget(self.page_size_combo)
        self.page_size_suffix = plain_label(ui_text('个'), 'storeMeta')
        self.page_size_suffix.setWordWrap(False)
        pagination.addWidget(self.page_size_suffix)
        pagination.addSpacing(8)
        self.pagination = PaginationBar()
        self.pagination.page_requested.connect(self.load_search_page)
        self.previous_page_button = self.pagination.previous
        self.next_page_button = self.pagination.next
        pagination.addWidget(self.pagination, 1)
        results_layout.addLayout(pagination)
        self.tabs.addTab(search_panel, ui_text('搜索商品'))
        favorite_panel = QWidget()
        favorite_layout = QVBoxLayout(favorite_panel)
        favorite_layout.setContentsMargins(0, 8, 0, 0)
        favorite_layout.setSpacing(8)
        favorite_toolbar = QFrame()
        favorite_toolbar.setObjectName('storeToolbar')
        favorite_toolbar_layout = QVBoxLayout(favorite_toolbar)
        favorite_toolbar_layout.setContentsMargins(12, 8, 12, 8)
        favorite_toolbar_layout.setSpacing(6)
        favorite_tools = QHBoxLayout(); favorite_tools.setSpacing(8)
        self.read_button = QPushButton(ui_text('获取收藏'))
        self.read_button.setObjectName('primary')
        self.read_button.clicked.connect(self.start_read)
        favorite_tools.addWidget(self.read_button)
        self.stop_button = QPushButton(ui_text('停止'))
        self.stop_button.setObjectName('compactButton')
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        self.stop_button.clicked.connect(self.stop_read)
        favorite_tools.addWidget(self.stop_button)
        self.filter_input = QLineEdit()
        self.filter_input.setObjectName('storeFilter')
        self.filter_input.setMinimumWidth(220)
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.setPlaceholderText(ui_text('筛选已获取的收藏'))
        self.filter_input.textChanged.connect(self.filter_favorites)
        favorite_tools.addWidget(self.filter_input, 1)
        favorite_toolbar_layout.addLayout(favorite_tools)
        self.favorite_hint = plain_label(ui_text('登录后获取商城账号收藏，软件自动读取后续分页。'), 'storeMeta')
        favorite_toolbar_layout.addWidget(self.favorite_hint)
        favorite_layout.addWidget(favorite_toolbar)
        self.favorite_table = self.make_table()
        favorite_card, favorite_body = surface(); favorite_body.setContentsMargins(0, 0, 0, 0)
        favorite_body.addWidget(self.favorite_table)
        favorite_layout.addWidget(favorite_card, 1)
        self.tabs.addTab(favorite_panel, ui_text('我的收藏'))
        self.setup_commerce()
        splitter.addWidget(self.tabs)
        inspector, detail = surface()
        self.inspector = inspector
        inspector.setMinimumWidth(360)
        detail.setContentsMargins(14, 12, 14, 12)
        detail.setSpacing(10)

        self.detail_scroll = QScrollArea()
        self.detail_scroll.setFrameShape(QFrame.NoFrame)
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.detail_body = QVBoxLayout(content)
        self.detail_body.setContentsMargins(0, 0, 0, 0)
        self.detail_body.setSpacing(14)

        hero = QWidget()
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(0, 0, 0, 0)
        hero_layout.setSpacing(12)
        image_column = QWidget()
        image_layout = QVBoxLayout(image_column)
        image_layout.setContentsMargins(0, 0, 0, 0)
        image_layout.setSpacing(8)
        self.image_label = ProductImage()
        self.image_label.clicked.connect(self.open_gallery)
        self.image_label.setFixedSize(168, 168)
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setObjectName('productImage')
        image_layout.addWidget(self.image_label, 0, Qt.AlignHCenter)
        self.gallery_button = QPushButton(ui_text('查看商品原图'))
        self.gallery_button.setObjectName('compactButton')
        self.gallery_button.clicked.connect(self.open_gallery)
        self.gallery_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        image_layout.addWidget(self.gallery_button)
        image_layout.addStretch(1)
        hero_layout.addWidget(image_column, 0, Qt.AlignTop)

        info = QVBoxLayout()
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(8)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        self.product_title = DetailLabel(ui_text('选择一个元件'), 'productTitle')
        self.product_title.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        title_row.addWidget(self.product_title, 1)
        self.status_badge = QLabel('')
        self.status_badge.setObjectName('detailBadge')
        self.status_badge.setTextFormat(Qt.PlainText)
        self.status_badge.hide()
        title_row.addWidget(self.status_badge, 0, Qt.AlignTop)
        info.addLayout(title_row)
        self.product_description = DetailLabel('')

        fields = (
            ('description', ui_text('描述'), self.product_description),
            ('brand', ui_text('品牌名称'), DetailLabel('')),
            ('part', ui_text('商品编号'), DetailLabel('')),
            ('package', ui_text('商品封装'), DetailLabel('')),
            ('category', ui_text('商品类别'), DetailLabel('')),
            ('resources', ui_text('可用资源'), DetailLabel('')),
        )
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnMinimumWidth(0, 58)
        grid.setColumnStretch(1, 1)
        self._info_labels = {}
        for row, (key, label, value_label) in enumerate(fields):
            key_label = plain_label(label, 'detailKey')
            key_label.setWordWrap(False)
            key_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            value_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            grid.addWidget(key_label, row, 0, Qt.AlignTop)
            grid.addWidget(value_label, row, 1)
            self._info_labels[key] = (key_label, value_label)
        info.addLayout(grid)
        info.addStretch(1)
        hero_layout.addLayout(info, 1)
        self.detail_body.addWidget(hero)

        divider = QFrame()
        divider.setObjectName('detailDivider')
        divider.setFixedHeight(1)
        self.detail_body.addWidget(divider)

        self.parameter_title = plain_label(ui_text('商品参数'), 'detailSection')
        self.parameter_title.setWordWrap(False)
        self.detail_body.addWidget(self.parameter_title)
        self.parameters = ParameterPanel()
        self.detail_body.addWidget(self.parameters)
        self.parameter_empty = plain_label(ui_text('暂无商品参数'), 'muted')
        self.detail_body.addWidget(self.parameter_empty)
        self.parameter_empty.hide()
        self.detail_body.addStretch()
        self.detail_scroll.setWidget(content)
        detail.addWidget(self.detail_scroll, 1)
        links = QHBoxLayout()
        self.datasheet_button = QPushButton(ui_text('数据手册'))
        self.datasheet_button.clicked.connect(lambda: self.open_link('datasheet'))
        self.store_button = QPushButton(ui_text('商城商品页'))
        self.store_button.clicked.connect(lambda: self.open_link('store_url'))
        links.addWidget(self.datasheet_button)
        links.addWidget(self.store_button)
        detail.addLayout(links)
        self.collect_button = QPushButton(ui_text('收藏到账号'))
        self.collect_button.clicked.connect(self.collect_selected)
        favorite_actions = QHBoxLayout()
        favorite_actions.addWidget(self.collect_button)
        self.uncollect_button = QPushButton(ui_text('取消收藏'))
        self.uncollect_button.clicked.connect(self.uncollect_selected)
        self.uncollect_button.setProperty('variant', 'danger')
        favorite_actions.addWidget(self.uncollect_button)
        detail.addLayout(favorite_actions)
        self.detail_hint = plain_label(ui_text('资料来自立创商城。'), 'muted')
        detail.addWidget(self.detail_hint)
        splitter.addWidget(inspector)
        self.inspector.installEventFilter(self)
        splitter.setSizes([1000, 560])
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        self.product_actions, actions = action_bar()
        self.select_button = QPushButton(ui_text('全选 / 取消'))
        self.select_button.setToolTip(str(ui_text('点击切换全选；Ctrl / Shift 点击行可多选')))
        self.select_button.clicked.connect(self.toggle_selection)
        actions.addWidget(self.select_button)
        self.count = plain_label(ui_text('已选 0 / 0'), 'muted')
        self.count.setWordWrap(False)
        self.count.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        actions.addWidget(self.count, 1)
        self.preview_button = QPushButton(ui_text('预览选中元件'))
        self.preview_button.clicked.connect(self.preview_selected)
        actions.addWidget(self.preview_button)
        self.favorite_remove_button = QPushButton(ui_text('取消收藏'))
        self.favorite_remove_button.setProperty('variant', 'danger')
        self.favorite_remove_button.clicked.connect(self.uncollect_selected)
        self.favorite_remove_button.hide()
        actions.addWidget(self.favorite_remove_button)
        self.cart_button = QPushButton(ui_text('添加到购物车'))
        self.cart_button.clicked.connect(lambda: self.add_cart_products(self.selected_items()))
        actions.addWidget(self.cart_button)
        self.import_button = IconButton(ui_text('加入下载列表'), 'add', role='primary')
        self.import_button.clicked.connect(self.import_selected)
        actions.addWidget(self.import_button)
        layout.addWidget(self.product_actions)
        layout.addWidget(self.status)
        self.setup_hover_preview()
        self.clear_detail()
        self.update_count()
        theme_manager().changed.connect(self.refresh_appearance)
        self.refresh_appearance()
        if self.international:
            self.setWindowTitle('LCSC International · Search & Products')
            self.account_label.setText('International account: LCSC.com')
            self.favorite_hint.setText('International sign-in and saved favorites are managed on LCSC.com. In-app search is available without signing in.')
            self.read_button.setText('Manage favorites on LCSC.com')
            self.filter_input.setEnabled(False)
            self.status.setText('Search LCSC International. Prices are shown in USD; choose a category for broad keywords.')
        self.refresh_account_action()

        # A download can begin before the deferred storefront is first opened.
        self.set_import_enabled(self.import_enabled)

    def eventFilter(self, watched, event):
        if watched is self.inspector and event.type() == QEvent.Resize:
            self.update_detail_image_size()
        return super().eventFilter(watched, event)

    def update_detail_image_size(self):
        width = max(0, self.inspector.width() - 48)
        size = max(168, min(320, round(width * 0.42)))
        if self.image_label.width() != size or self.image_label.height() != size:
            self.image_label.setFixedSize(size, size)

    def setup_hover_preview(self):
        if self.hover_controllers:
            return
        self.hover_preview = HoverImagePreview(self)
        self.hover_preview.hide()
        self.hover_controllers = [ThumbnailHoverController(self, table)
                                  for table in (self.search_table, self.favorite_table,
                                                self.cart_panel.table, self.orders_panel.detail.table)]

    def show_hover_preview(self, table, row, url, global_pos):
        if self.closing or self.hover_preview is None:
            return
        caption = ''
        cell = table.item(row, 1) if 0 <= row < table.rowCount() else None
        product = cell.data(Qt.UserRole) if cell is not None else None
        if isinstance(product, dict):
            caption = ' · '.join(value for value in (
                product.get('part') or product.get('code'), product.get('title')) if value)
        elif cell is not None:
            caption = cell.text()
        resolved = self.thumbnail_sources.get(url, '') if isinstance(url, str) and url.startswith('lcsc-part:') else url
        source_url = original_image(resolved) if isinstance(resolved, str) and resolved.startswith(('http://', 'https://')) else resolved or ''
        self.hover_url = url
        self.hover_source = source_url
        self.hover_caption = caption
        if not source_url:
            self.hover_preview.set_loading(caption)
            self.position_hover_preview(global_pos)
            self.hover_preview.show()
            self.hover_preview.raise_()
            return
        if source_url in self.hover_cache:
            self.hover_preview.set_pixmap(self.hover_cache[source_url], caption)
            self.position_hover_preview(global_pos)
            self.hover_preview.show()
            self.hover_preview.raise_()
            return
        thumbnail = self.thumbnail_cache.get(url)
        if thumbnail is not None and not thumbnail.isNull():
            self.hover_preview.set_pixmap(QPixmap.fromImage(thumbnail), caption)
        else:
            self.hover_preview.set_loading(caption)
        self.position_hover_preview(global_pos)
        self.hover_preview.show()
        self.hover_preview.raise_()
        if source_url in self.hover_failed:
            return
        factory = self.factory
        self.jobs.start('image-hover', lambda stop, progress: (source_url, fetch_photo(factory(), source_url, stop)),
                        lambda result: self.hover_image_loaded(source_url, result),
                        lambda error: self.hover_image_failed(source_url, error))

    def position_hover_preview(self, global_pos):
        preview = self.hover_preview
        if preview is None:
            return
        local = self.mapFromGlobal(global_pos)
        width, height = preview.width(), preview.height()
        x = local.x() + 18
        y = local.y() + 18
        if x + width > self.width() - 8:
            x = local.x() - width - 18
        if y + height > self.height() - 8:
            y = local.y() - height - 18
        preview.move(max(8, min(x, max(8, self.width() - width - 8))),
                     max(8, min(y, max(8, self.height() - height - 8))))

    def hover_image_loaded(self, source_url, result):
        if source_url != self.hover_source or self.closing:
            return
        photo = decode_photo(result[1] if isinstance(result, tuple) and len(result) > 1 else result)
        if photo.image.isNull():
            self.hover_image_failed(source_url, StoreError(ui_text('图片加载失败')))
            return
        pixmap = QPixmap.fromImage(photo.image)
        self.hover_cache[source_url] = pixmap
        self.hover_cache.move_to_end(source_url)
        while len(self.hover_cache) > 12:
            self.hover_cache.popitem(last=False)
        self.hover_preview.set_pixmap(pixmap)
        self.position_hover_preview(QCursor.pos())
        self.hover_preview.show()
        self.hover_preview.raise_()

    def hover_image_failed(self, source_url, error):
        if source_url != self.hover_source:
            return
        self.hover_failed.add(source_url)
        if len(self.hover_failed) > 128:
            self.hover_failed.pop()
        if self.hover_cache.get(source_url) is None:
            thumbnail = self.thumbnail_cache.get(self.hover_url)
            if thumbnail is not None and not thumbnail.isNull():
                self.hover_preview.set_pixmap(QPixmap.fromImage(thumbnail))
            else:
                self.hover_preview.set_error(self.hover_caption or ui_text('图片加载失败'))

    def hide_hover_preview(self):
        self.hover_url = ''
        self.hover_source = ''
        if self.hover_preview is not None:
            self.hover_preview.hide()
        if hasattr(self, 'jobs'):
            self.jobs.cancel('image-hover')

    def show(self):
        self.setup_ui()
        super().show()

    @property
    def table(self):
        return self.favorite_table if self.tabs.currentIndex() == 1 else self.search_table

    def refresh_account_action(self):
        if not self.ui_ready:
            return
        self.login_button.setEnabled(not self.restoring)
        self.login_button.setText(ui_text('退出登录') if self.client.account else ui_text('账号登录'))

    def refresh_appearance(self):
        scale = theme_manager().tokens.get('font_size', 13) / 13
        for table in (self.search_table, self.favorite_table):
            table.ensurePolished()
            row_height = table.summary_delegate.row_height()
            edge = max(44, min(64, round(48 * scale)))
            table.setIconSize(QSize(edge, edge))
            table.setColumnWidth(table.thumbnail_column, max(edge + 16, table.fontMetrics().horizontalAdvance(ui_text('图片')) + 16))
            row_height = max(row_height, edge + 12)
            table.verticalHeader().setDefaultSectionSize(row_height)
            widths = ((0, 34), (1, 115), (3, 100), (4, 115), (5, 110), (6, 105), (7, 86))
            for column, width in widths:
                if column < table.thumbnail_column:
                    title = table.horizontalHeaderItem(column).text()
                    table.setColumnWidth(column, max(round(width * scale), table.fontMetrics().horizontalAdvance(title) + 28))
            table.column_timer.start(0)

    def make_table(self, search=False):
        labels = ['', ui_text('商品编号'), ui_text('商品 / 简介'), ui_text('厂商'), ui_text('封装'),
                  ui_text('单价'), ui_text('库存'), ui_text('状态'), ui_text('图片')]
        table = ProductTable(0, len(labels))
        table.setHorizontalHeaderLabels(labels)
        table.summary_delegate = ProductSummaryDelegate(table)
        # Brand and package now appear together below the model, leaving room
        # for its introduction without duplicating wide metadata columns.
        table.hideColumn(3)
        table.hideColumn(4)
        table.price_column = 5
        table.stock_column = 6
        table.status_column = 7
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setWordWrap(False)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        table.setColumnWidth(0, 34)
        table.setColumnWidth(1, 115)
        table.setColumnWidth(3, 100)
        table.setColumnWidth(4, 115)
        table.setObjectName('searchProducts' if search else 'favoriteProducts')
        table.horizontalHeader().setToolTip('')
        table.cellClicked.connect(lambda row, column, source=table: self.copy_part_number(source, row, column))
        table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = table.horizontalHeader()
        table.setColumnWidth(5, 110)
        table.setColumnWidth(6, 105)
        table.setColumnWidth(7, 86)
        visual_order = [0, 8, 1, 2, 5, 6, 7, 3, 4]
        for position, logical in enumerate(visual_order):
            current = header.visualIndex(logical)
            if current != position:
                header.moveSection(current, position)
        numeric_columns = (1, 5, 6, 7)
        width_columns = (0, 1, 3, 4, 5, 6, 7)
        table.thumbnails_requested.connect(lambda: self.start_thumbnails(table))
        if self.international:
            for column in width_columns:
                title = table.horizontalHeaderItem(column).text()
                table.setColumnWidth(column, max(table.columnWidth(column), table.fontMetrics().horizontalAdvance(title) + 28))
        for column in numeric_columns:
            header_item = table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setTextAlignment(Qt.AlignCenter)
        table.currentCellChanged.connect(self.selection_changed)
        table.itemChanged.connect(lambda item, source=table: self.checkbox_changed(source, item))
        table.checks_changed.connect(lambda source=table: self.selection_checks_changed(source))
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(lambda position: self.product_context_menu(table, position))
        return table

    def selection_checks_changed(self, table):
        if table is self.search_table:
            for row in range(table.rowCount()):
                item, cell = table.item(row, 0), table.item(row, 1)
                if item is None or cell is None:
                    continue
                product = cell.data(Qt.UserRole) or {'part': cell.text()}
                part = product.get('part') or cell.text()
                if item.checkState() == Qt.Checked:
                    self.search_selected[part] = product
                else:
                    self.search_selected.pop(part, None)
        elif table is self.favorite_table:
            for row in range(table.rowCount()):
                item, cell = table.item(row, 0), table.item(row, 1)
                if item is None or cell is None:
                    continue
                part = cell.text()
                if item.checkState() == Qt.Checked:
                    self.favorite_checked.add(part)
                else:
                    self.favorite_checked.discard(part)
        self.update_count()

    def set_mode(self, mode):
        self.setup_ui()
        self.tabs.setCurrentIndex({'favorites': 1, 'cart': 2, 'orders': 3}.get(mode, 0))

    def tab_changed(self):
        if not hasattr(self, 'product_actions'):
            return
        self.hide_hover_preview()
        self.commerce_tab_changed()
        self.update_count()
        self.selection_changed()
        if self.tabs.currentIndex() == 1 and self.isVisible() and self.client.account and not self.items and not self.busy:
            self.start_read()

    def showEvent(self, event):
        super().showEvent(event)
        if self.tabs.currentIndex() == 1 and self.client.account and not self.items and not self.busy:
            self.start_read()

    def start_search(self):
        keyword = self.search_input.text().strip()
        if not keyword:
            self.search_hint.setText(ui_text('请输入 C 编号、型号或关键词。'))
            return
        self.jobs.cancel('search')
        self.jobs.cancel('thumbnails')
        self.searching = False
        self.search_keyword = keyword
        self.local_filters.set_items([])
        self.local_filters.hide()
        self.search_selected.clear()
        self.search_page = 0
        self.search_total, self.search_pages = 0, 0
        self.search_items = []
        self.search_table.blockSignals(True)
        self.search_table.setRowCount(0)
        self.search_table.blockSignals(False)
        if self.tabs.currentIndex() == 0:
            self.clear_detail()
        self.load_search_page(1)

    def change_page_size(self, *args):
        size = self.page_size_combo.currentData()
        if size not in SEARCH_PAGE_SIZES or size == self.search_page_size:
            return
        if self.searching:
            self.page_size_combo.blockSignals(True)
            self.page_size_combo.setCurrentIndex(max(0, self.page_size_combo.findData(self.search_page_size)))
            self.page_size_combo.blockSignals(False)
            return
        self.search_page_size = size
        log_event('INFO', 'catalog.search_page_size', page_size=size, keyword_length=len(self.search_keyword))
        self.search_page = 0
        self.search_pages = 0
        if self.search_keyword:
            self.load_search_page(1)
        else:
            self.update_pagination()

    def load_search_page(self, page):
        if not self.search_keyword or page < 1 or self.searching:
            return
        if self.search_pages and page > self.search_pages:
            return
        self.searching = True
        self.search_stop_button.setEnabled(True)
        self.search_stop_button.show()
        self.search_hint.setText(ui_message('正在搜索 {0} · 第 {1} 页…', self.search_keyword, page))
        self.update_count()
        self.update_pagination()
        client, keyword = self.catalog, self.search_keyword
        extra = {'page_size': self.search_page_size}
        target = getattr(client, 'search_results_page_with_fallback', client.search_results_page)
        self.jobs.start('search', lambda stop, progress: target(keyword, page, stop, **extra),
                        self.search_loaded, self.search_failed)

    def search_loaded(self, result):
        self.jobs.cancel('thumbnails')
        self.searching = False
        self.search_stop_button.setEnabled(False)
        self.search_stop_button.hide()
        self.search_page, self.search_total, self.search_pages = result['page'], result['total'], result['pages']
        self.search_items = result['items']
        self.search_table.blockSignals(True)
        self.search_table.setRowCount(0)
        for product in self.search_items:
            self.append_row(self.search_table, product)
        self.search_table.blockSignals(False)
        self.search_table.sync_selection_from_checks()
        self.local_filters.set_items(self.search_items)
        self.local_filters.setVisible(bool(self.search_items))
        self.apply_local_filters(announce=False, refresh_selection=False)
        self.start_thumbnails()
        self.update_pagination()
        self.update_count()
        if self.tabs.currentIndex() == 0:
            self.clear_detail()
            if self.search_items:
                self.focus_row(self.search_table, 0)

    def apply_local_filters(self, announce=True, refresh_selection=True):
        if not hasattr(self, 'local_filters'):
            return
        visible = 0
        for row, product in enumerate(self.search_items):
            if row >= self.search_table.rowCount():
                break
            hidden = not self.local_filters.matches(product)
            self.search_table.setRowHidden(row, hidden)
            if not hidden:
                visible += 1
        if not self.search_items:
            self.search_hint.setText(ui_text('没有找到匹配元件，请尝试其他型号或关键词。'))
        elif self.local_filters.is_active():
            self.search_hint.setText(ui_message('共 {0:,} 个搜索结果 · 本页 {1} 个元件 · 筛选后显示 {2} 个。',
                                               self.search_total, len(self.search_items), visible))
        else:
            self.search_hint.setText(ui_message('共 {0:,} 个搜索结果 · 本页 {1} 个元件。',
                                               self.search_total, len(self.search_items)))
        if refresh_selection and self.tabs.currentIndex() == 0:
            selected = self.selected_product()
            if not selected or selected.get('part') != (self.current_product or {}).get('part'):
                self.selection_changed()
        self.search_table.thumbnail_timer.start(0)
        self.update_count()
        if announce:
            active = self.local_filters.active_filters()
            log_event('INFO', 'catalog.local_filter', category=bool(active.get('category')),
                      brand=bool(active.get('brand')), package=bool(active.get('package')),
                      visible=visible, page_total=len(self.search_items), page=self.search_page)

    def focus_row(self, table, row):
        index = table.model().index(row, 1) if table.model() is not None else None
        if index is not None and index.isValid():
            table.selectionModel().setCurrentIndex(index, QItemSelectionModel.NoUpdate)

    def update_pagination(self):
        self.pagination.set_state(self.search_page, self.search_pages, self.searching)
        if hasattr(self, 'page_size_combo'):
            self.page_size_combo.setEnabled(not self.searching)

    def search_failed(self, error):
        self.searching = False
        self.search_stop_button.setEnabled(False)
        self.search_stop_button.hide()
        self.search_hint.setText(str(error) + ui_message(' 已保留 {0:,} 个结果。', len(self.search_items)))
        self.update_pagination()
        self.update_count()

    def stop_search(self, *args):
        self.jobs.cancel('search')
        self.searching = False
        self.search_stop_button.setEnabled(False)
        self.search_stop_button.hide()
        self.search_hint.setText(ui_message('已停止，本页 {0:,} 个元件及跨页勾选保留。', len(self.search_items)))
        self.update_pagination()
        self.update_count()

    def append_row(self, table, product):
        row = table.rowCount()
        was_blocked = table.blockSignals(True)
        table.insertRow(row)
        check = QTableWidgetItem()
        check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
        checked = product['part'] in (self.search_selected if table is self.search_table else self.favorite_checked)
        check.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        table.setItem(row, 0, check)
        for column, key in enumerate(('part', 'title', 'manufacturer', 'package'), 1):
            cell = QTableWidgetItem(product.get(key, ''))
            if column == 1:
                cell.setToolTip(ui_text('单击复制'))
            table.setItem(row, column, cell)
        table.item(row, 1).setTextAlignment(Qt.AlignCenter)
        table.item(row, 1).setData(Qt.UserRole, product)
        table.part_indexes[product['part']] = QPersistentModelIndex(table.model().index(row, 1))
        self.update_commerce_cells(table, row, product)
        minimum, _ = self.set_purchase_rules(product)
        self.set_purchase_quantity(product['part'], self.purchase_quantities.get(product['part'], minimum))
        self.set_thumbnail(table, row, product)
        self.show_purchase_availability(table, row, product)
        table.blockSignals(was_blocked)

    def show_purchase_availability(self, table, row, product):
        stopped = product.get('purchase_status') == 'unavailable'
        title = product.get('title', '')
        table.item(row, 2).setText((ui_text('已停售 · ') if stopped else '') + title)
        set_product_summary(table.item(row, 2), product,
                            note=str(ui_text('商品已停售，无法加购；仍可下载资料或收藏。')) if stopped else '')

    def set_purchase_rules(self, product):
        part = product['part']
        minimum, step = self.purchase_rules.get(part, (1, 1))
        known = purchase_rules_known(product)
        if not known and self.purchase_rule_sources.get(part):
            return minimum, step
        minimum = max(1, min(999999999, int(product.get('min_quantity') or minimum)))
        step = max(1, min(999999999, int(product.get('quantity_step') or step)))
        self.purchase_rules[part] = (minimum, step)
        self.purchase_rule_sources[part] = known
        return minimum, step

    def set_purchase_quantity(self, part, amount):
        minimum, step = self.purchase_rules.get(part, (1, 1))
        amount = min(999999999 // step * step, (max(minimum, amount) + step - 1) // step * step)
        if self.purchase_quantities.get(part) != amount:
            log_event('DEBUG', 'store.purchase_quantity', part=safe_part(part), quantity=amount, increment=step)
        self.purchase_quantities[part] = amount

    def set_thumbnail(self, table, row, product):
        urls = product.get('thumbnails') or product.get('images') or [product.get('image', '')]
        if isinstance(urls, str):
            urls = [urls]
        url = next((value for value in urls if value), '')
        cell = QTableWidgetItem('…' if url else '—')
        cell.setTextAlignment(Qt.AlignCenter)
        cell.setData(Qt.UserRole, url)
        table.setItem(row, table.thumbnail_column, cell)
        if url in self.thumbnail_cache:
            self.thumbnail_loaded(table, row, (url, self.thumbnail_cache[url]))

    def start_thumbnails(self, table=None):
        if self.closing:
            return
        table = self.search_table if table is None else table
        channel = getattr(table, 'thumbnail_channel', 'thumbnails' if table is self.search_table else 'favorite-thumbnails')
        if any(worker.channel == channel and self.jobs.current(worker) for worker in self.jobs.workers):
            return
        requests = {}
        held = self.thumbnail_cells.setdefault(table, OrderedDict())
        for key, (_, index, _) in list(held.items()):
            if not index.isValid():
                held.pop(key)
        for row in self.thumbnail_rows(table):
            cell = table.item(row, table.thumbnail_column)
            if cell is None:
                continue
            url = cell.data(Qt.UserRole)
            if not url:
                continue
            if not cell.icon().isNull():
                if id(cell) in held:
                    held.move_to_end(id(cell))
                continue
            if url in self.thumbnail_cache:
                self.thumbnail_loaded(table, row, (url, self.thumbnail_cache[url]))
            elif not cell.data(Qt.UserRole + 1) and (url in requests or len(requests) < 20):
                # Failed photos remain placeholders instead of retrying forever.
                cell.setData(Qt.UserRole + 1, True)
                requests.setdefault(url, []).append(row)
        if requests:
            factory = self.factory
            worker = self.jobs.start(channel, lambda stop, progress: load_search_thumbnails(requests, factory, stop, progress),
                                     lambda _: None, lambda _: None,
                                     lambda row, result: self.thumbnail_loaded(table, row, result))
            # Subsequent favorite pages can arrive while this batch is loading.
            # Drain newly appended rows after completion without restarting it.
            worker.finished.connect(lambda: self.start_thumbnails(table)
                                    if self.jobs.revisions.get(channel) == worker.revision else None)

    def thumbnail_rows(self, table):
        """Preserve current viewport loading, including sparse filtered rows."""
        if getattr(table, 'thumbnail_visible_only', False):
            if not table.isVisible():
                return []
            first = max(0, table.rowAt(0))
            rows = []
            for row in range(first, table.rowCount()):
                if table.isRowHidden(row):
                    continue
                if table.rowViewportPosition(row) > table.viewport().height() + table.rowHeight(row) * 2 or len(rows) >= 20:
                    break
                rows.append(row)
            return rows
        return [row for row in range(table.rowCount()) if not table.isRowHidden(row)]

    def thumbnail_loaded(self, table, row, result):
        url, image = result[:2]
        if len(result) > 2 and result[2] and url.startswith('lcsc-part:'):
            self.thumbnail_sources[url] = result[2]
            self.thumbnail_sources.move_to_end(url)
            while len(self.thumbnail_sources) > 128:
                self.thumbnail_sources.popitem(last=False)
        if row >= table.rowCount():
            return
        cell = table.item(row, table.thumbnail_column)
        if cell is None or cell.data(Qt.UserRole) != url:
            return
        if table.rowCount() > 128 and row not in self.thumbnail_rows(table):
            cell.setData(Qt.UserRole + 1, False)
            return
        cell.setText('—' if image.isNull() else '')
        if not image.isNull():
            icon = QIcon()
            pixmap = QPixmap.fromImage(image)
            for mode in (QIcon.Normal, QIcon.Active, QIcon.Selected):
                icon.addPixmap(pixmap, mode)
            cell.setIcon(icon)
            held = self.thumbnail_cells.setdefault(table, OrderedDict())
            held[id(cell)] = cell, QPersistentModelIndex(table.indexFromItem(cell)), url
            held.move_to_end(id(cell))
            while len(held) > 128:
                _, (old, index, old_url) = held.popitem(last=False)
                if index.isValid() and old.data(Qt.UserRole) == old_url:
                    old.setIcon(QIcon())
                    old.setText('…')
                    old.setData(Qt.UserRole + 1, False)
            self.thumbnail_cache[url] = image
            self.thumbnail_cache.move_to_end(url)
            while len(self.thumbnail_cache) > 128:
                self.thumbnail_cache.popitem(last=False)

    def update_commerce_cells(self, table, row, product):
        def centered(column, value):
            cell = table.item(row, column)
            if cell is None:
                cell = QTableWidgetItem()
                table.setItem(row, column, cell)
            cell.setText(str(value))
            cell.setTextAlignment(Qt.AlignCenter)
            return cell

        stock = product.get('stock')
        centered(table.stock_column, stock_text(stock))
        tiers = product.get('price_tiers') or []
        price = product.get('price')
        if not price and tiers:
            price = tiers[0].get('price')
        centered(table.price_column, unit_price_text(price, product.get('currency_symbol', '¥')))
        status = product.get('purchase_status')
        status_text = ui_text('已停售') if status == 'unavailable' else ui_text('在售') if status == 'available' else '—'
        centered(table.status_column, status_text)

    def copy_part_number(self, table, row, column):
        part = copy_part_cell(table, row, column)
        if part:
            self.show_part_copied(part, 'search' if table is self.search_table else 'favorites')
            show_cell_tooltip(table, row, column, ui_text('已复制商品编号'))
        return part

    def checkbox_changed(self, table, item):
        if item.column() != 0:
            return
        cell = table.item(item.row(), 1)
        if cell is not None:
            product = cell.data(Qt.UserRole)
            if table is self.search_table:
                if item.checkState() == Qt.Checked:
                    self.search_selected[product['part']] = product
                else:
                    self.search_selected.pop(product['part'], None)
            elif item.checkState() == Qt.Checked:
                self.favorite_checked.add(product['part'])
            else:
                self.favorite_checked.discard(product['part'])
        self.update_count()

    def open_login(self):
        if self.international:
            QDesktopServices.openUrl(QUrl(HOME))
            return
        if self.client.account or self.restoring:
            return
        if self.vault.exists():
            self.restore_session()
            return
        if self.login_dialog is None:
            self.login_dialog = LoginDialog(self, self.factory)
            self.login_dialog.logged_in.connect(self.logged_in)
            self.login_dialog.activity_finished.connect(self.activity_finished)
        self.login_dialog.show()
        self.login_dialog.raise_()
        self.login_dialog.activateWindow()
        self.login_dialog.begin()

    def logged_in(self, client):
        if self.closing:
            return
        self.client = client
        self.reset_commerce()
        self.remember_session = bool(self.login_dialog and self.login_dialog.remember_box.isChecked())
        self.account_label.setText(ui_text('已登录 · ') + client.account['name'])
        self.account_changed.emit()
        if self.remember_session:
            self.save_session()
        else:
            self.vault.delete()
        if self.isVisible() and self.tabs.currentIndex() == 1:
            self.start_read()
        elif self.isVisible() and self.tabs.currentIndex() >= 2:
            self.commerce_tab_changed()

    def save_session(self):
        if not self.remember_session or not self.client.account:
            return
        client, ticket = self.client, self.vault.generation
        self.jobs.start('save', lambda stop, progress: self.vault.save(client, ticket, stop),
                        lambda _: None, lambda error: self.status.setText(str(error)))

    def restore_session(self):
        if self.restoring or self.closing:
            return
        self.restoring = True
        self.account_label.setText(ui_text('正在恢复登录…'))
        self.account_changed.emit()
        client = self.factory()
        def restore(stop, progress):
            if not self.vault.load_into(client):
                raise SessionExpired(ui_text('已保存的登录状态不可用，请重新登录。'))
            account = client.restore_account(stop)
            if stop.is_set():
                raise Cancelled()
            client.account = account
            return client
        self.jobs.start('restore', restore, self.session_restored, self.restore_failed)

    def session_restored(self, client):
        self.client = client
        self.reset_commerce()
        self.restoring = False
        self.remember_session = True
        self.account_label.setText(ui_text('已登录 · ') + client.account['name'])
        self.account_changed.emit()
        self.status.setText(ui_text('已恢复商城登录。'))
        self.save_session()
        if self.isVisible() and self.tabs.currentIndex() == 1 and not self.busy:
            self.start_read()
        elif self.isVisible() and self.tabs.currentIndex() >= 2:
            self.commerce_tab_changed()

    def restore_failed(self, error):
        self.restoring = False
        self.account_label.setText(ui_text('未登录'))
        self.account_changed.emit()
        if isinstance(error, SessionExpired):
            self.vault.delete()
        self.status.setText(str(error))

    def clear_session(self):
        self.setup_ui()
        self.jobs.cancel('cart-add')
        self.cart_busy = False
        self.reset_commerce()
        self.stop_read()
        self.jobs.cancel('favorite-thumbnails')
        self.jobs.cancel('restore')
        self.jobs.cancel('save')
        self.jobs.cancel('collect')
        self.jobs.cancel('uncollect')
        self.restoring = False
        self.collecting = False
        self.vault.delete()
        if self.login_dialog:
            self.login_dialog.reject()
        old = self.client
        self.client = self.factory()
        self.items.clear()
        self.favorite_checked.clear()
        self.favorite_table.setRowCount(0)
        self.pages_read = 0
        self.account_label.setText(ui_text('未登录'))
        self.account_changed.emit()
        self.favorite_hint.setText(ui_text('登录后获取商城账号收藏，软件自动读取后续分页。'))
        if self.tabs.currentIndex() == 1:
            self.clear_detail()
        self.update_count()
        self.update_collect_button()
        self.status.setText(ui_text('已退出登录，账号收藏已清除。'))
        self.jobs.start('logout', lambda stop, progress: old.clear(), lambda _: None, lambda _: None)

    def start_read(self, *args):
        if self.international:
            self.open_login()
            return
        if not self.client.account:
            self.open_login()
            return
        self.jobs.cancel('favorites')
        self.jobs.cancel('favorite-thumbnails')
        self.items.clear()
        self.favorite_table.setRowCount(0)
        if self.tabs.currentIndex() == 1:
            self.clear_detail()
        self.pages_read = 0
        self.busy = True
        self.read_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.favorite_hint.setText(ui_text('正在获取商城账号收藏…'))
        self.status.setText(ui_text('正在后台读取收藏，无需手动翻页。'))
        self.update_count()
        client = self.client
        self.jobs.start('favorites', lambda stop, progress: client.favorites(stop, progress),
                        self.favorites_loaded, self.favorites_failed, self.page_loaded)

    def page_loaded(self, page, items):
        self.pages_read = page
        valid = {item['part'] for item in normalize_items(items)}
        for product in items:
            if not isinstance(product, dict) or product.get('part') not in valid:
                continue
            if product['part'] not in self.items:
                self.items[product['part']] = product
                self.append_row(self.favorite_table, product)
        self.start_thumbnails(self.favorite_table)
        self.favorite_table.sync_selection_from_checks()
        self.favorite_hint.setText(ui_message('已获取 {0} 个元件 · 第 {1} 页', len(self.items), page))
        self.filter_favorites()
        self.update_collect_button()

    def favorites_loaded(self, items):
        self.busy = False
        self.read_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        self.favorite_hint.setText(ui_message('账号收藏：{0} 个元件，共 {1} 页。', len(self.items), self.pages_read)
                                   if self.items else ui_text('该账号还没有收藏元件。'))
        self.status.setText(ui_text('收藏获取完成，选中元件行后加入下载列表。'))
        self.save_session()
        self.update_count()
        self.update_collect_button()
        if self.items and self.tabs.currentIndex() == 1:
            self.focus_row(self.favorite_table, 0)

    def favorites_failed(self, error):
        self.stop_read()
        if isinstance(error, SessionExpired):
            self.clear_session()
        self.status.setText(str(error) + (ui_message(' 已保留 {0} 个元件。', len(self.items)) if self.items else ''))

    def stop_read(self, *args):
        self.jobs.cancel('favorites')
        was_busy = self.busy
        self.busy = False
        self.read_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        if was_busy:
            self.status.setText(ui_message('已停止，保留已获取的 {0} 个元件。', len(self.items)))
        self.update_count()

    def filter_favorites(self):
        keyword = self.filter_input.text().strip().casefold()
        for row in range(self.favorite_table.rowCount()):
            value = ' '.join(self.favorite_table.item(row, c).text() for c in (1, 2, 3, 4)).casefold()
            self.favorite_table.setRowHidden(row, bool(keyword and keyword not in value))
        if self.tabs.currentIndex() == 1:
            selected = self.selected_product()
            if (selected or {}).get('part') != (self.current_product or {}).get('part'):
                self.selection_changed()
        self.update_count()
        self.favorite_table.thumbnail_timer.start(60)

    def selected_items(self):
        if self.tabs.currentIndex() >= 2:
            return []
        if self.tabs.currentIndex() == 0:
            return list(self.search_selected.values())
        return [self.table.item(row, 1).data(Qt.UserRole) for row in range(self.table.rowCount())
                if not self.table.isRowHidden(row) and self.table.item(row, 0).checkState() == Qt.Checked]

    def update_count(self, *args):
        if not hasattr(self, 'import_button'):
            return
        count = len(self.selected_items())
        visible = sum(not self.table.isRowHidden(row) for row in range(self.table.rowCount()))
        hint = ' · ' + ui_text('Ctrl / Shift 多选')
        if self.tabs.currentIndex() == 0:
            page_checked = sum(self.search_table.is_checked(row) for row in range(self.search_table.rowCount()))
            self.count.setText(ui_message('本页已选 {0} / {1} · 跨页共 {2} 个', page_checked, visible, count) + hint)
        else:
            self.count.setText(ui_message('已选 {0} / {1}', count, visible) + hint)
        loading = self.busy if self.tabs.currentIndex() == 1 else self.searching
        self.select_button.setEnabled(True)
        self.import_button.setEnabled(self.import_enabled and bool(count) and not loading)
        self.cart_button.setEnabled(bool(count) and not loading and not self.cart_busy)
        self.import_button.setToolTip(ui_text('请等待当前下载完成。') if not self.import_enabled else ui_text('按 C 编号去重加入下载列表'))
        self.preview_button.setEnabled(bool(self.selected_product()))
        self.update_pagination()

    def set_import_enabled(self, enabled):
        self.import_enabled = enabled
        if not self.ui_ready:
            return
        self.update_count()
        self.cart_panel.import_enabled = enabled
        self.cart_panel.update_summary()
        self.orders_panel.detail.import_enabled = enabled
        self.orders_panel.detail.update_actions()

    def toggle_selection(self):
        rows = [row for row in range(self.table.rowCount()) if not self.table.isRowHidden(row)]
        if not rows:
            return
        checked = not all(self.table.is_checked(row) for row in rows)
        self.table.set_checked_rows(rows, checked)

    def import_selected(self):
        if self.import_button.isEnabled():
            self.import_requested.emit(normalize_items(self.selected_items()))

    def show_import_result(self, success, message):
        self.import_notice = notify(self, ui_text('加入下载列表成功') if success else ui_text('加入下载列表失败'),
                                    message, severity='success' if success else 'warning')

    def selected_product(self):
        if self.tabs.currentIndex() >= 2:
            return None
        row = self.table.currentRow()
        return self.table.item(row, 1).data(Qt.UserRole) if row >= 0 and not self.table.isRowHidden(row) else None

    def clear_detail(self):
        self.jobs.cancel('detail')
        self.jobs.cancel('image')
        self.current_product = None
        self.pending_gallery_part = ''
        self.product_title.setText(ui_text('选择一个元件'))
        self.status_badge.clear()
        self.status_badge.hide()
        for key_label, value_label in self._info_labels.values():
            key_label.hide()
            value_label.clear()
            value_label.hide()
        self.parameters.clear_parameters()
        self.parameters.hide()
        self.parameter_title.hide()
        self.parameter_empty.hide()
        self.detail_scroll.verticalScrollBar().setValue(0)
        self.image_label.clear()
        self.image_label.setText(ui_text('选择元件查看图片'))
        self.datasheet_button.setEnabled(False)
        self.store_button.setEnabled(False)
        self.gallery_button.setEnabled(False)
        self.gallery_button.setText(ui_text('查看商品原图'))
        self.image_label.setCursor(Qt.ArrowCursor)
        self.image_label.setToolTip('')
        self.detail_hint.setText(ui_text('资料来自立创商城。'))
        self.update_collect_button()

    def selection_changed(self, *args):
        if not hasattr(self, 'parameters'):
            return
        self.clear_detail()
        product = self.selected_product()
        self.update_count()
        if not product:
            return
        self.show_detail(product)
        if not product.get('details_complete'):
            self.request_detail(product)

    def request_detail(self, product):
        client = self.factory()
        self.detail_hint.setText(ui_text('正在查询完整商品资料…'))
        self.jobs.start('detail', lambda stop, progress: client.product(product, stop),
                        self.detail_loaded, self.detail_failed)

    def detail_failed(self, error):
        self.pending_gallery_part = ''
        self.detail_hint.setText(str(error))

    def detail_loaded(self, product):
        if not product:
            self.pending_gallery_part = ''
            self.detail_hint.setText(ui_text('商城及元件目录暂无此商品的详细资料。'))
            return
        selected = self.selected_product()
        if not selected or product['part'] != selected['part']:
            return
        selected.update(product)
        if selected['part'] in self.search_selected:
            self.search_selected[selected['part']] = selected
        row = self.table.currentRow()
        self.set_purchase_rules(selected)
        self.set_purchase_quantity(selected['part'], self.purchase_quantities.get(selected['part'], 1))
        self.table.blockSignals(True)
        self.table.item(row, 1).setData(Qt.UserRole, selected)
        self.update_commerce_cells(self.table, row, selected)
        for column, key in ((2, 'title'), (3, 'manufacturer'), (4, 'package')):
            self.table.item(row, column).setText(product.get(key, ''))
        self.show_purchase_availability(self.table, row, selected)
        self.table.blockSignals(False)
        self.show_detail(selected)
        if not self.table.item(row, self.table.thumbnail_column).data(Qt.UserRole):
            self.set_thumbnail(self.table, row, selected)
            self.start_thumbnails(self.table)
        if self.pending_gallery_part == selected['part']:
            self.pending_gallery_part = ''
            self.open_gallery()

    def set_detail_field(self, key, value):
        key_label, value_label = self._info_labels[key]
        text = str(value or '').strip()
        value_label.setText(text)
        key_label.setVisible(bool(text))
        value_label.setVisible(bool(text))

    def show_detail(self, product):
        self.jobs.cancel('image')
        self.current_product = product
        self.product_title.setText(product.get('title') or product['part'])
        stopped = product.get('purchase_status') == 'unavailable'
        self.status_badge.setText(ui_text('已停售') if stopped else '')
        self.status_badge.setVisible(stopped)
        resources = product.get('resources', {})
        available = [label for key, label in (('Symbol', ui_text('符号')), ('Footprint', ui_text('封装')), ('3D Model', ui_text('3D 模型'))) if resources.get(key)]
        self.set_detail_field('description', product.get('description', ''))
        self.set_detail_field('brand', product.get('manufacturer', ''))
        self.set_detail_field('part', product.get('part', ''))
        self.set_detail_field('package', product.get('package', ''))
        self.set_detail_field('category', product.get('category', ''))
        self.set_detail_field('resources', ' / '.join(available))
        params = product.get('parameters', [])
        self.parameters.set_parameters(params)
        self.parameter_title.show()
        self.parameters.setVisible(bool(params))
        self.parameter_empty.setVisible(not params)
        self.datasheet_button.setEnabled(bool(product.get('datasheet')))
        self.store_button.setEnabled(bool(product.get('store_url')))
        images = product.get('images') or ([product['image']] if product.get('image') else [])
        self.gallery_button.setEnabled(bool(images))
        self.gallery_button.setText(ui_message('查看全部原图（{0} 张）', len(images)) if images else ui_text('暂无商品原图'))
        self.image_label.setCursor(Qt.PointingHandCursor if images else Qt.ArrowCursor)
        self.image_label.setToolTip(ui_message('点击查看 {0} 张商品原图，支持放大和平移', len(images)) if images else '')
        self.detail_hint.setText(product.get('detail_warning') or ui_text('资料来自') + product.get('detail_source', ui_text('立创商城')) + '。')
        self.update_collect_button()
        self.image_label.clear()
        self.image_label.setText(ui_text('暂无商品图片'))
        if product.get('image'):
            url, client = product['image'], self.factory()
            self.image_label.setText(ui_text('正在加载图片…'))
            self.jobs.start('image', lambda stop, progress: fetch_photo(client, url, stop),
                            self.image_loaded, lambda _: self.image_label.setText(ui_text('图片加载失败')))

    def image_loaded(self, image):
        photo = decode_photo(image)
        if not photo.image.isNull():
            pixmap = QPixmap.fromImage(photo.image)
            self.image_label.set_image(pixmap)
        else:
            log_event('WARNING', 'image.product_decode_failed', bytes=photo.source_bytes)
            self.image_label.setText(ui_text('暂无商品图片'))

    def open_link(self, key):
        if self.current_product and self.current_product.get(key):
            opened = QDesktopServices.openUrl(QUrl(self.current_product[key]))
            log_event('INFO' if opened else 'WARNING', 'navigation.product_link', opened=opened,
                      kind=key if key in ('datasheet','store_url') else 'product', part=safe_part(self.current_product.get('part')))

    def preview_selected(self):
        product = self.selected_product()
        if product:
            self.preview_requested.emit(product['part'])
            self.status.setText(ui_text('已在主窗口预览 ') + product['part'] + ui_text('，返回商城后可继续选择。'))

    def update_collect_button(self):
        if not hasattr(self, 'collect_button'):
            return
        product = self.current_product
        if self.international:
            self.collect_button.setText('Manage favorite on LCSC.com')
            self.collect_button.setEnabled(bool(product))
            self.collect_button.setToolTip('Open the international product page to manage your account favorite')
            self.uncollect_button.hide()
            self.favorite_remove_button.hide()
            return
        known = bool(self.client.account and product and product['part'] in self.items)
        available = bool(product and product.get('product_id')) and not self.collecting
        self.collect_button.setText(ui_text('正在收藏…') if self.collecting else ui_text('已在账号收藏') if known else ui_text('收藏到账号'))
        self.collect_button.setEnabled(available and not known)
        self.collect_button.setToolTip(ui_text('使用商城账号保存此商品') if self.client.account else ui_text('登录后可加入商城账号收藏'))
        self.uncollect_button.setVisible(self.tabs.currentIndex() == 1 or known)
        self.uncollect_button.setEnabled(known and available and not self.busy)
        self.uncollect_button.setToolTip(ui_text('从商城账号收藏中移除此商品'))
        self.favorite_remove_button.setVisible(self.tabs.currentIndex() == 1)
        self.favorite_remove_button.setEnabled(known and available and not self.busy)
        self.favorite_remove_button.setToolTip(ui_text('从商城账号收藏中移除此商品'))

    def collect_selected(self):
        if self.international:
            self.open_link('store_url')
            return
        product = self.current_product
        if not product or self.collecting:
            return
        if not self.client.account:
            self.status.setText(ui_text('请先登录，登录后点击「收藏到账号」保存此商品。'))
            self.open_login()
            return
        self.collecting = True
        self.update_collect_button()
        client, product = self.client, dict(product)
        self.status.setText(ui_text('正在加入账号收藏：') + product['part'])
        self.jobs.start('collect', lambda stop, progress: client.add_favorite(product, stop),
                        self.favorite_added, self.favorite_add_failed)

    def favorite_added(self, result):
        self.collecting = False
        product = result['product']
        if product['part'] not in self.items:
            self.items[product['part']] = product
            self.append_row(self.favorite_table, product)
        self.start_thumbnails(self.favorite_table)
        self.filter_favorites()
        self.favorite_hint.setText(ui_message('账号收藏已更新 · 已获取 {0} 个元件，可点击「获取收藏」刷新。', len(self.items)))
        self.status.setText(product['part'] + (ui_text(' 已加入商城账号收藏。') if result['added'] else ui_text(' 已在商城账号收藏中。')))
        self.update_collect_button()
        self.save_session()

    def favorite_add_failed(self, error):
        self.collecting = False
        if isinstance(error, SessionExpired):
            self.clear_session()
        self.status.setText(str(error))
        self.update_collect_button()

    def uncollect_selected(self):
        product = self.current_product
        if (not product or self.collecting or self.busy or not self.client.account
                or product['part'] not in self.items or not product.get('product_id')):
            return
        self.collecting = True
        self.update_collect_button()
        client, product = self.client, dict(product)
        self.status.setText(ui_text('正在取消账号收藏：') + product['part'])
        self.jobs.start('uncollect', lambda stop, progress: client.remove_favorite(product, stop),
                        self.favorite_removed, self.favorite_add_failed)

    def favorite_removed(self, result):
        self.collecting = False
        self.jobs.cancel('favorite-thumbnails')
        product = result['product']
        self.items.pop(product['part'], None)
        self.favorite_checked.discard(product['part'])
        for row in range(self.favorite_table.rowCount()):
            if self.favorite_table.item(row, 1).text() == product['part']:
                self.favorite_table.removeRow(row)
                break
        for row in range(self.favorite_table.rowCount()):
            cell = self.favorite_table.item(row, self.favorite_table.thumbnail_column)
            if cell.text() == '…':
                cell.setData(Qt.UserRole + 1, False)
        self.start_thumbnails(self.favorite_table)
        self.favorite_hint.setText(ui_message('账号收藏已更新 · 已获取 {0} 个元件。', len(self.items)))
        self.status.setText(product['part'] + (ui_text(' 已取消账号收藏。') if result['removed'] else ui_text(' 已不在账号收藏中。')))
        self.update_count()
        self.update_collect_button()
        self.save_session()

    def open_gallery(self):
        product = self.current_product
        if not product or not (product.get('images') or product.get('image')):
            return
        if not product.get('details_complete'):
            self.pending_gallery_part = product['part']
            if not any(w.channel == 'detail' and self.jobs.current(w) for w in self.jobs.workers):
                self.request_detail(product)
            self.detail_hint.setText(ui_text('正在读取完整商品图库，加载完成后打开原图…'))
            return
        self.show_product_gallery(product)

    def show_product_gallery(self, product):
        existing = next((g for g in self.galleries if g.part == product['part'] and not g._page_finished), None)
        if existing:
            existing.raise_()
            existing.activateWindow()
            return
        gallery = ImageGallery(self, product, self.factory(), Jobs)
        self.galleries.append(gallery)
        gallery.activity_finished.connect(self.gallery_finished)
        gallery.closed.connect(lambda: QTimer.singleShot(0, self.gallery_finished))
        gallery.show()

    def gallery_finished(self):
        if not isValid(self):
            return
        for gallery in self.galleries[:]:
            if not isValid(gallery):
                self.galleries.remove(gallery)
                continue
            if gallery._page_finished and not gallery.jobs.workers:
                self.galleries.remove(gallery)
                gallery.deleteLater()
        self.activity_finished.emit()

    def has_jobs(self):
        return bool(self.jobs.workers or self.login_dialog and self.login_dialog.jobs.workers
                    or any(g.jobs.workers for g in self.galleries))

    def hideEvent(self, event):
        self.hide_hover_preview()
        super().hideEvent(event)

    def shutdown(self):
        if self.closing:
            return
        self.closing = True
        self.hide_hover_preview()
        self.reset_commerce()
        self.jobs.cancel_all(except_channels=('save',))
        if not any(w.channel == 'save' and self.jobs.current(w) for w in self.jobs.workers):
            self.save_session()
        if self.login_dialog:
            self.login_dialog.reject()
        for gallery in self.galleries[:]:
            gallery.close()

    def closeEvent(self, event):
        if not self.ui_ready:
            self.jobs.cancel_all(except_channels=('save',))
            event.accept()
            return
        self.stop_read()
        if self.searching:
            self.stop_search()
        self.jobs.cancel_all(except_channels=('save',))
        self.pending_gallery_part = ''
        self.searching = False
        self.search_stop_button.setEnabled(False)
        self.collecting = False
        self.update_collect_button()
        if self.login_dialog:
            self.login_dialog.reject()
        for gallery in self.galleries[:]:
            gallery.close()
        event.accept()

"""Preferences, diagnostics and project support in the settings window."""
from lcsc3d.core.i18n import text as ui_text, message as ui_message

from PySide6.QtCore import Qt, QUrl, QThread
from PySide6.QtGui import QColor, QDesktopServices, QPixmap, QIcon, QFontDatabase
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QVBoxLayout, QGridLayout, QWidget, QSpinBox, QAbstractSpinBox, QStackedWidget, QButtonGroup, QSizePolicy)
from lcsc3d.ui.localized_widgets import (QComboBox, QDialog, QFormLayout, QGroupBox, QLabel, QPushButton)

from lcsc3d.core.app_settings import (LOG_LEVELS, PROXY_OPTIONS, Preferences, LANGUAGES,
                          THEME_MODES, ACCENT_COLORS, DEFAULT_ACCENT, DEFAULT_FONT_FAMILY,
                          DEFAULT_FONT_SIZE, MIN_FONT_SIZE, MAX_FONT_SIZE)
from lcsc3d.ui.app_theme import effective_font_family, foreground, ui_font
from lcsc3d.ui.ui_components import IconButton, scroll_page
from lcsc3d.ui.window_chrome import WindowButton
from lcsc3d.ui.shell_ui import choose_color, notify
from shiboken6 import isValid
from lcsc3d.core.app_logging import (get_log_directory, log_event, record_error, logging_health,
                         contextual, new_context)
from lcsc3d.services.log_support import package_logs, clear_logs
from lcsc3d.ui.backup_ui import BackupPanel
from lcsc3d.ui.branding import BrandLogo
from lcsc3d.core.versions import APP_NAME


REPOSITORY_URL = 'https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu'
UPSTREAM_URL = 'https://github.com/Travelerrrrrr/LCSC3D'


class LogPackageWorker(QThread):
    def __init__(self, parent):
        super().__init__(parent)
        self.log_context = new_context(feature='logs')
        self.result = None
        self.error = None

    @contextual
    def run(self):
        try:
            self.result = package_logs()
        except Exception as exc:
            record_error(exc, 'logs.package_failed')
            self.error = type(exc).__name__


class SettingsHeader(QFrame):
    def __init__(self, owner):
        super().__init__(owner)
        self.setObjectName('settingsHeader')

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
            event.accept()
            return
        super().mousePressEvent(event)


class SettingsDialog(QDialog):
    PAGE_META = (
        ('外观', '主题、配色与界面字体'),
        ('网络', '立创商城与更新检查的代理方式'),
        ('日志与诊断', '日志等级与诊断文件'),
        ('关于与支持', '版本、更新与项目反馈'),
        ('备份', '自动备份与恢复'),
    )

    def initialize_page(self, owner):
        # Settings stays a standalone window instead of becoming a page host.
        self._page_owner = owner
        self._page_host = None
        self._page_finished = False

    def __init__(self, preferences, save, parent):
        super().__init__(parent)
        self.save = save
        self.worker = None
        self._positioned = False
        self.setWindowTitle(ui_text('设置'))
        self.setWindowModality(Qt.WindowModal)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName('settingsDialog')
        self.setAttribute(Qt.WA_StyledBackground, True)
        available = (parent.screen() if parent is not None else QApplication.primaryScreen()).availableGeometry()
        self.dialog_width = min(940, max(720, available.width() - 80))
        self.setFixedWidth(self.dialog_width)
        self.setMinimumHeight(380)

        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)
        surface = QFrame()
        surface.setObjectName('settingsSurface')
        inner = QVBoxLayout(surface)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(0)
        root.addWidget(surface)

        self.header = SettingsHeader(self)
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(22, 6, 0, 6)
        header_layout.setSpacing(10)
        self.header_title = QLabel(ui_text('设置'))
        self.header_title.setObjectName('settingsTitle')
        header_layout.addWidget(self.header_title)
        header_layout.addStretch(1)
        self.close_button = WindowButton('close', '关闭', self.header)
        self.close_button.clicked.connect(self.close)
        header_layout.addWidget(self.close_button)
        inner.addWidget(self.header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.navigation_panel = QFrame()
        self.navigation_panel.setObjectName('settingsSidebar')
        self.navigation_panel.setFixedWidth(196)
        self.navigation_panel.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        navigation = QVBoxLayout(self.navigation_panel)
        navigation.setContentsMargins(14, 16, 14, 14)
        navigation.setSpacing(6)
        self.pages = QStackedWidget()
        self.section_buttons = []
        self.section_group = QButtonGroup(self)
        page_layouts = []
        for index, (title, symbol) in enumerate(((ui_text('外观'), 'workspace'), (ui_text('网络'), 'store'),
                                                 (ui_text('日志与诊断'), 'settings'), (ui_text('关于与支持'), 'help'),
                                                 (ui_text('备份'), 'folder'))):
            button = IconButton(title, symbol, role='navButton')
            button.setCheckable(True)
            button.setChecked(index == 0)
            button.clicked.connect(lambda checked=False, page=index: self.pages.setCurrentIndex(page))
            self.section_group.addButton(button)
            self.section_buttons.append(button)
            navigation.addWidget(button)
            content = QWidget()
            sections = QVBoxLayout(content)
            sections.setContentsMargins(0, 0, 8, 0)
            sections.setSpacing(14)
            page = scroll_page(content)
            page.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.pages.addWidget(page)
            page_layouts.append(sections)
            if index == 0:
                self.scroll = page
        navigation.addStretch(1)
        version = QLabel(APP_NAME + ' · v' + QApplication.applicationVersion())
        version.setObjectName('muted')
        navigation.addWidget(version)
        body.addWidget(self.navigation_panel)

        self.content_panel = QWidget()
        content_layout = QVBoxLayout(self.content_panel)
        content_layout.setContentsMargins(28, 20, 28, 16)
        content_layout.setSpacing(12)
        self.page_header = QWidget()
        page_header_layout = QVBoxLayout(self.page_header)
        page_header_layout.setContentsMargins(0, 0, 0, 0)
        page_header_layout.setSpacing(3)
        self.page_title = QLabel('')
        self.page_title.setObjectName('settingsPageTitle')
        self.page_subtitle = QLabel('')
        self.page_subtitle.setObjectName('muted')
        self.page_subtitle.setWordWrap(True)
        page_header_layout.addWidget(self.page_title)
        page_header_layout.addWidget(self.page_subtitle)
        content_layout.addWidget(self.page_header)
        content_layout.addWidget(self.pages, 1)
        self.status = QLabel('')
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.hide()
        content_layout.addWidget(self.status)
        self.footer = QFrame()
        self.footer.setObjectName('settingsFooter')
        footer_layout = QHBoxLayout(self.footer)
        footer_layout.setContentsMargins(0, 12, 0, 0)
        footer_layout.setSpacing(10)
        footer_layout.addStretch(1)
        self.cancel_button = QPushButton(ui_text('取消'))
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        footer_layout.addWidget(self.cancel_button)
        self.save_button = QPushButton(ui_text('保存'))
        self.save_button.setObjectName('primary')
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.save_preferences)
        footer_layout.addWidget(self.save_button)
        content_layout.addWidget(self.footer)
        body.addWidget(self.content_panel, 1)
        inner.addLayout(body, 1)

        theme_group = QGroupBox(ui_text('主题设置'))
        theme_grid = QGridLayout(theme_group)
        theme_grid.setContentsMargins(16, 26, 16, 18)
        theme_grid.setHorizontalSpacing(18)
        theme_grid.setVerticalSpacing(14)
        theme_grid.setColumnStretch(0, 1)
        theme_grid.setColumnStretch(1, 1)

        def field(title, *widgets):
            box = QWidget()
            column = QVBoxLayout(box)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(5)
            caption = QLabel(title)
            caption.setObjectName('muted')
            column.addWidget(caption)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            for widget in widgets:
                row.addWidget(widget)
            row.addStretch(1)
            column.addLayout(row)
            return box

        self.language_combo = QComboBox()
        for title, value in LANGUAGES:
            self.language_combo.addItem(title, value)
        self.language_combo.setFixedWidth(180)
        self.language_combo.setCurrentIndex(self.language_combo.findData(preferences.language))
        self.theme_mode_combo = QComboBox()
        for title, value in THEME_MODES:
            self.theme_mode_combo.addItem(title, value)
        self.theme_mode_combo.setFixedWidth(180)
        self.theme_mode_combo.setCurrentIndex(self.theme_mode_combo.findData(preferences.theme_mode))
        theme_grid.addWidget(field(ui_text('语言 / Language'), self.language_combo), 0, 0)
        theme_grid.addWidget(field(ui_text('明暗模式'), self.theme_mode_combo), 0, 1)

        self.accent_combo = QComboBox()
        for title, value in ACCENT_COLORS:
            swatch = QPixmap(18, 18)
            swatch.fill(QColor(value))
            self.accent_combo.addItem(QIcon(swatch), title, value)
        self.accent_combo.addItem(ui_text('自定义'), preferences.accent_color)
        self.accent_combo.setFixedWidth(180)
        selected = next((i for i, (_, value) in enumerate(ACCENT_COLORS) if value == preferences.accent_color), len(ACCENT_COLORS))
        self.accent_combo.setCurrentIndex(selected)
        self.color_button = QPushButton(ui_text('选择颜色…'))
        self.color_button.setAutoDefault(False)
        self.color_button.clicked.connect(self.choose_accent)

        self.text_color_combo = QComboBox()
        for title, value in ((ui_text('自动'), 'auto'), (ui_text('白色'), '#ffffff'), (ui_text('黑色'), '#000000')):
            self.text_color_combo.addItem(title, value)
        self.text_color_combo.addItem(ui_text('自定义'), preferences.accent_text_color if preferences.accent_text_color != 'auto' else '#ffffff')
        self.text_color_combo.setFixedWidth(180)
        selected = self.text_color_combo.findData(preferences.accent_text_color)
        self.text_color_combo.setCurrentIndex(selected if selected >= 0 else 3)
        self.text_color_button = QPushButton(ui_text('选择颜色…'))
        self.text_color_button.setToolTip(ui_text('选择按钮文字颜色'))
        self.text_color_button.setAutoDefault(False)
        self.text_color_button.clicked.connect(self.choose_text_color)
        theme_grid.addWidget(field(ui_text('APP 配色'), self.accent_combo, self.color_button), 1, 0)
        theme_grid.addWidget(field(ui_text('按钮文字颜色'), self.text_color_combo, self.text_color_button), 1, 1)

        # Keep the full font list compact; the native font picker widens its
        # preview popup and Fusion's menu mode ignores maxVisibleItems.
        self.font_combo = QComboBox()
        self.font_combo.addItem(ui_text('跟随系统字体（默认）'), DEFAULT_FONT_FAMILY)
        for family in QFontDatabase.families():
            self.font_combo.addItem(family, family)
        self.font_combo.setFixedWidth(180)
        self.font_combo.setMaxVisibleItems(8)
        self.font_combo.setStyleSheet('QComboBox { combobox-popup: 0; } '
                                     'QComboBox QAbstractItemView { padding:0; } '
                                     'QComboBox QAbstractItemView::item { min-height:24px; padding:0 4px; margin:0; }')
        self.font_combo.view().setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.font_combo.setCurrentIndex(max(0, self.font_combo.findData(preferences.font_family)))
        self.reset_font_button = QPushButton(ui_text('恢复默认'))
        self.reset_font_button.setAutoDefault(False)
        self.reset_font_button.clicked.connect(lambda: self.font_combo.setCurrentIndex(0))

        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(MIN_FONT_SIZE, MAX_FONT_SIZE)
        self.font_size_spin.setSuffix(' px')
        self.font_size_spin.setValue(preferences.font_size)
        self.font_size_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.font_size_spin.setFixedWidth(84)
        self.smaller_font_button = QPushButton('−')
        self.larger_font_button = QPushButton('+')
        self.smaller_font_button.setToolTip(ui_text('减小字号'))
        self.larger_font_button.setToolTip(ui_text('增大字号'))
        for button in (self.smaller_font_button, self.larger_font_button):
            button.setAutoDefault(False)
        self.smaller_font_button.clicked.connect(self.font_size_spin.stepDown)
        self.larger_font_button.clicked.connect(self.font_size_spin.stepUp)
        self.reset_size_button = QPushButton(ui_text('恢复默认'))
        self.reset_size_button.setAutoDefault(False)
        self.reset_size_button.clicked.connect(lambda: self.font_size_spin.setValue(DEFAULT_FONT_SIZE))
        theme_grid.addWidget(field(ui_text('界面字体'), self.font_combo, self.reset_font_button), 2, 0)
        theme_grid.addWidget(field(ui_text('界面字号'), self.font_size_spin, self.smaller_font_button,
                                   self.larger_font_button, self.reset_size_button), 2, 1)

        self.color_preview = QLabel()
        self.color_preview.setAlignment(Qt.AlignCenter)
        self.color_preview.setWordWrap(True)
        self.color_preview.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.accent_combo.currentIndexChanged.connect(self.update_color_preview)
        self.text_color_combo.currentIndexChanged.connect(self.update_color_preview)
        self.font_combo.currentTextChanged.connect(self.update_color_preview)
        self.font_size_spin.valueChanged.connect(self.update_color_preview)
        self.update_color_preview()
        theme_hint = QLabel(ui_text('保存后立即生效。English 使用 LCSC 国际商城。'))
        theme_hint.setObjectName('muted')
        theme_hint.setWordWrap(True)
        preview_row = QHBoxLayout()
        preview_row.setSpacing(12)
        preview_row.addWidget(self.color_preview)
        preview_row.addWidget(theme_hint, 1)
        theme_grid.addLayout(preview_row, 3, 0, 1, 2)
        page_layouts[0].addWidget(theme_group)

        proxy_group = QGroupBox(ui_text('代理设置'))
        proxy_grid = QGridLayout(proxy_group)
        proxy_grid.setContentsMargins(16, 26, 16, 18)
        proxy_grid.setHorizontalSpacing(18)
        proxy_grid.setVerticalSpacing(12)
        proxy_grid.setColumnStretch(0, 1)
        proxy_grid.setColumnStretch(1, 1)
        self.store_proxy_combo = self.proxy_combo(preferences.store_proxy)
        self.update_proxy_combo = self.proxy_combo(preferences.update_proxy)
        proxy_grid.addWidget(field(ui_text('立创商城'), self.store_proxy_combo), 0, 0)
        proxy_grid.addWidget(field(ui_text('检查更新'), self.update_proxy_combo), 0, 1)
        hint = QLabel(ui_text('两项独立生效，保存后用于后续请求。'))
        hint.setObjectName('muted')
        hint.setWordWrap(True)
        proxy_grid.addWidget(hint, 1, 0, 1, 2)
        page_layouts[1].addWidget(proxy_group)

        log_group = QGroupBox(ui_text('日志'))
        log_grid = QGridLayout(log_group)
        log_grid.setContentsMargins(16, 26, 16, 18)
        log_grid.setHorizontalSpacing(18)
        log_grid.setVerticalSpacing(14)
        log_grid.setColumnStretch(0, 1)
        self.log_level_combo = QComboBox()
        for level in LOG_LEVELS:
            self.log_level_combo.addItem(level.title(), level)
        self.log_level_combo.setFixedWidth(180)
        self.log_level_combo.setCurrentIndex(self.log_level_combo.findData(preferences.log_level))
        log_grid.addWidget(field(ui_text('输出等级'), self.log_level_combo), 0, 0, 1, 2)
        self.open_log_button = QPushButton(ui_text('打开日志'))
        self.package_log_button = QPushButton(ui_text('打包日志'))
        self.clear_log_button = QPushButton(ui_text('清除日志'))
        self.open_log_button.clicked.connect(self.open_log_directory)
        self.package_log_button.clicked.connect(self.start_log_package)
        self.clear_log_button.clicked.connect(self.confirm_clear_logs)
        log_buttons = QHBoxLayout()
        log_buttons.setSpacing(8)
        for button in (self.open_log_button, self.package_log_button, self.clear_log_button):
            button.setAutoDefault(False)
            log_buttons.addWidget(button)
        log_buttons.addStretch(1)
        log_grid.addLayout(log_buttons, 1, 0, 1, 2)
        page_layouts[2].addWidget(log_group)

        update_group = QGroupBox(ui_text('软件更新'))
        update_layout = QHBoxLayout(update_group)
        update_layout.setContentsMargins(16, 26, 16, 18)
        update_layout.setSpacing(16)
        update_layout.addWidget(BrandLogo(), 0, Qt.AlignVCenter)
        version_box = QVBoxLayout()
        version_box.setSpacing(4)
        version_title = QLabel(APP_NAME)
        version_title.setObjectName('section')
        version_label = QLabel(ui_text('当前版本：') + QApplication.applicationVersion())
        version_label.setObjectName('muted')
        version_box.addWidget(version_title)
        version_box.addWidget(version_label)
        version_box.addStretch(1)
        update_layout.addLayout(version_box, 1)
        self.update_button = QPushButton(ui_text('检查更新'))
        self.update_button.setAutoDefault(False)
        self.update_button.setToolTip(ui_text('使用已保存的更新代理设置检查新版本'))
        self.update_button.clicked.connect(parent.check_updates)
        update_layout.addWidget(self.update_button, 0, Qt.AlignVCenter)
        page_layouts[3].addWidget(update_group)

        support_group = QGroupBox(ui_text('项目与支持'))
        support_layout = QHBoxLayout(support_group)
        support_layout.setContentsMargins(16, 26, 16, 18)
        support_layout.setSpacing(10)
        self.star_button = QPushButton(ui_text('⭐点个Star⭐'))
        self.star_button.setToolTip(ui_text('在浏览器中打开 LCSC3D NaT Yu 仓库首页'))
        self.star_button.clicked.connect(self.open_repository)
        self.feedback_button = QPushButton(ui_text('问题反馈'))
        self.feedback_button.setToolTip(ui_text('在浏览器中打开问题反馈页面'))
        self.feedback_button.clicked.connect(self.open_issues)
        for button in (self.star_button, self.feedback_button):
            button.setAutoDefault(False)
            support_layout.addWidget(button)
        support_layout.addStretch(1)
        page_layouts[3].addWidget(support_group)
        credit = QLabel(APP_NAME + ' · AGPL-3.0 · Based on <a href="' + UPSTREAM_URL + '">Travelerrrrrr/LCSC3D</a>'
                        '<br>UI: <a href="https://github.com/UN-GCPDS/qt-material">UN-GCPDS / qt-material</a> · BSD-2-Clause')
        credit.setObjectName('muted')
        credit.setOpenExternalLinks(True)
        credit.setWordWrap(True)
        page_layouts[3].addWidget(credit)

        self.backup_panel = BackupPanel(preferences, self)
        page_layouts[4].addWidget(self.backup_panel)
        for page_layout in page_layouts:
            page_layout.addStretch(1)

        if logging_health():
            self.status.setText(ui_text('日志目前无法写入，请检查应用数据目录的权限或磁盘空间。'))
            self.status.show()
        self.pages.currentChanged.connect(self._page_changed)
        self._page_changed(0)

    def _page_changed(self, index):
        if hasattr(self, 'page_title'):
            title, subtitle = self.PAGE_META[max(0, min(index, len(self.PAGE_META) - 1))]
            self.page_title.setText(ui_text(title))
            self.page_subtitle.setText(ui_text(subtitle))
        self._fit_window()

    def _fit_window(self):
        if not hasattr(self, 'footer'):
            return
        page = self.pages.currentWidget()
        content = page.widget() if hasattr(page, 'widget') else None
        page_height = 0
        if content is not None:
            page_height = max(content.sizeHint().height(), content.minimumSizeHint().height())
            layout = content.layout()
            available_width = self.dialog_width - 2 - self.navigation_panel.width() - 56 - 14
            if layout is not None and layout.hasHeightForWidth():
                page_height = max(page_height, layout.heightForWidth(available_width))
        title_height = self.page_header.sizeHint().height()
        status_height = self.status.sizeHint().height() + 8 if self.status.isVisible() else 0
        height = (self.header.sizeHint().height() + 20 + title_height + 12 + page_height
                  + 12 + status_height + self.footer.sizeHint().height() + 16 + 2)
        screen = self.screen() or QApplication.primaryScreen()
        limit = max(420, screen.availableGeometry().height() - 80)
        self.resize(self.dialog_width, max(420, min(720, height, limit)))

    def _center_on_parent(self):
        parent = self.parentWidget()
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        if parent is not None:
            frame = parent.frameGeometry()
            x = frame.x() + (frame.width() - self.width()) // 2
            y = frame.y() + (frame.height() - self.height()) // 2
        elif area is not None:
            x = area.x() + (area.width() - self.width()) // 2
            y = area.y() + (area.height() - self.height()) // 2
        else:
            x = y = 0
        if area is not None:
            x = max(area.left(), min(x, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)

    def showEvent(self, event):
        if not self._positioned:
            self._fit_window()
            self._center_on_parent()
            self._positioned = True
            self.language_combo.setFocus()
        super().showEvent(event)

    def choose_accent(self):
        def selected(value):
            index = len(ACCENT_COLORS)
            self.accent_combo.setItemData(index, value.name())
            self.accent_combo.setCurrentIndex(index)
            self.update_color_preview()
        self.color_page = choose_color(self, QColor(self.accent_combo.currentData()), ui_text('选择 APP 配色'), selected)

    def choose_text_color(self):
        current = self.text_color_combo.currentData()
        if current == 'auto':
            current = foreground(self.accent_combo.currentData())
        def selected(value):
            self.text_color_combo.setItemData(3, value.name())
            self.text_color_combo.setCurrentIndex(3)
            self.update_color_preview()
        self.color_page = choose_color(self, QColor(current), ui_text('选择按钮文字颜色'), selected)

    def update_color_preview(self, *_):
        value = self.accent_combo.currentData() or DEFAULT_ACCENT
        text_color = self.text_color_combo.currentData()
        if text_color == 'auto':
            text_color = foreground(value)
        selected_family = self.font_combo.currentData() or DEFAULT_FONT_FAMILY
        font = ui_font(effective_font_family(selected_family), self.font_size_spin.value())
        self.color_preview.setFont(font)
        text = ui_text('配色与字体预览 · ') + 'LCSC3D Aa 123 · ' + value.upper()
        self.color_preview.setText(text)
        natural = self.color_preview.fontMetrics().horizontalAdvance(text) + 28
        self.color_preview.setMinimumWidth(min(520, max(280, natural)))
        family = font.family().replace('\\', '\\\\').replace('"', '\\"')
        self.color_preview.setStyleSheet(ui_message('background:{0};color:{1};font-size:{2}px;padding:7px;border-radius:6px;font-family:"{3}";',
                                                    value, text_color, self.font_size_spin.value(), family))

        if hasattr(self, 'footer'):
            self._fit_window()

    def open_repository(self):
        self.open_web(REPOSITORY_URL, 'navigation.repository_opened', 'navigation.repository_open_failed')

    def open_issues(self):
        self.open_web(REPOSITORY_URL + '/issues', 'navigation.issues_opened', 'navigation.issues_open_failed')

    def open_web(self, url, success_event, failure_event):
        if QDesktopServices.openUrl(QUrl(url)):
            log_event('INFO', success_event)
            return
        log_event('WARNING', failure_event)
        self.status.setText(ui_text('无法打开浏览器，请手动访问：') + url)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status.show()

    @staticmethod
    def proxy_combo(value):
        combo = QComboBox()
        combo.setMinimumWidth(160)
        combo.setMaximumWidth(240)
        for title, mode in PROXY_OPTIONS:
            combo.addItem(title, mode)
        combo.setCurrentIndex(combo.findData(value))
        return combo

    def save_preferences(self):
        preferences = Preferences(store_proxy=self.store_proxy_combo.currentData(),
                                  update_proxy=self.update_proxy_combo.currentData(),
                                  log_level=self.log_level_combo.currentData(),
                                  language=self.language_combo.currentData(),
                                  theme_mode=self.theme_mode_combo.currentData(),
                                  accent_color=self.accent_combo.currentData(),
                                  accent_text_color=self.text_color_combo.currentData(),
                                  font_family=self.font_combo.currentData() or DEFAULT_FONT_FAMILY,
                                  font_size=self.font_size_spin.value(),
                                  auto_backup=self.backup_panel.auto_box.isChecked())
        if self.save(preferences):
            self.accept()
        else:
            self.status.setText(ui_text('无法保存设置，请检查本机应用数据目录的写入权限后重试。'))
            self.status.show()

    def open_log_directory(self):
        try:
            directory = get_log_directory()
            directory.mkdir(parents=True, exist_ok=True)
            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
                log_event('INFO', 'navigation.logs_opened')
                return
            log_event('WARNING', 'navigation.logs_open_failed', reason='shell_rejected')
        except OSError as exc:
            record_error(exc, 'navigation.logs_open_failed')
        self.status.setText(ui_text('无法打开日志目录，请检查本机目录权限。'))
        self.status.show()

    def start_log_package(self):
        if self.worker is not None:
            return
        self.set_log_busy(True)
        self.status.setText(ui_text('正在打包日志…'))
        self.status.show()
        self.worker = LogPackageWorker(self)
        self.worker.finished.connect(self.finish_log_package)
        self.worker.start()

    def set_log_busy(self, busy):
        for widget in (self.package_log_button, self.clear_log_button, self.open_log_button,
                       self.save_button, self.cancel_button, self.store_proxy_combo,
                       self.update_proxy_combo, self.log_level_combo, self.language_combo,
                       self.theme_mode_combo, self.accent_combo, self.color_button,
                       self.text_color_combo, self.text_color_button, self.font_combo, self.reset_font_button,
                       self.font_size_spin, self.reset_size_button, self.smaller_font_button, self.larger_font_button):
            widget.setEnabled(not busy)
        self.backup_panel.refresh_buttons()

    def finish_log_package(self):
        worker, self.worker = self.worker, None
        self.set_log_busy(False)
        if worker.result is None:
            self.status.setText(ui_text('打包失败，请检查应用数据目录权限和磁盘空间后重试。'))
        else:
            result = worker.result
            path = result['path']
            prefix = ui_text('日志已打包。')
            if result['issues']:
                prefix = ui_text('打包完成，部分日志未能完整收集，详见 ZIP 内 diagnostics.json。')
            elif not result['log_count']:
                prefix = ui_text('暂无日志文件，已打包当前诊断信息；请复现问题后再次打包。')
            self.status.setText(ui_message('{0}\n{1}\n反馈时请附上操作步骤、发生时间和报错截图。', prefix, path))
            try:
                opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
                log_event('INFO' if opened else 'WARNING', 'navigation.log_package_directory', opened=opened)
                if not opened:
                    self.status.setText(self.status.source_text() + ui_text('\n无法自动打开目录，请按上方路径取出 ZIP。'))
            except OSError as exc:
                record_error(exc, 'navigation.log_package_directory_failed')
                self.status.setText(self.status.source_text() + ui_text('\n无法自动打开目录，请按上方路径取出 ZIP。'))
        self.status.show()
        worker.deleteLater()
        notify(self, ui_text('日志打包'), self.status.source_text(),
               severity='error' if worker.result is None else 'warning' if worker.result['issues'] else 'success')

    def confirm_clear_logs(self):
        if self.worker is not None:
            return
        previous = getattr(self, 'confirmation_notice', None)
        if previous is not None and isValid(previous):
            previous.close()
        self.confirmation_notice = notify(self, ui_text('清除日志'),
            ui_text('将清除当前及历史日志（包括更新、崩溃日志），无法恢复。\n'
            '清除后会继续记录，已打包的 ZIP 会保留。建议先打包需要反馈的日志。'),
            severity='warning', actions=((ui_text('取消'), None), (ui_text('清除日志'), self.clear_confirmed)), persistent=True)

    def clear_confirmed(self):
        if self.worker is not None:
            return
        severity = 'success'
        try:
            result = clear_logs()
            if result['failures']:
                severity = 'warning'
                self.status.setText(ui_message('已清除 {0} 个日志文件；{1} 个文件被占用或无法清除，请关闭其他 LCSC3D 后重试。', len(result["cleared"]), len(result["failures"])))
            else:
                self.status.setText(ui_text('日志已清除，后续操作会继续记录。已打包的 ZIP 保留。'))
        except OSError as exc:
            severity = 'error'
            record_error(exc, 'logs.clear_failed')
            self.status.setText(ui_text('清除失败，请检查日志目录权限后重试。'))
        self.status.show()
        notify(self, ui_text('清除日志'), self.status.source_text(), severity=severity)

    def done(self, result):
        if self.worker is None:
            super().done(result)

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            self._page_finished = True
            super().closeEvent(event)

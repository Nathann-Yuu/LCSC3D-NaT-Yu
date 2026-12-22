"""Preferences, diagnostics and project support in the settings window."""
from lcsc3d.core.i18n import text as ui_text, message as ui_message, render

from PySide6.QtCore import Qt, QUrl, QThread, QEvent, QPoint, QTimer, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPixmap, QIcon, QFontDatabase
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QVBoxLayout, QGridLayout, QWidget, QSpinBox, QAbstractSpinBox, QStackedWidget, QButtonGroup, QSizePolicy)
from lcsc3d.ui.localized_widgets import (QComboBox, QDialog, QFormLayout, QGroupBox, QLabel, QLineEdit, QPushButton)

from lcsc3d.core.app_settings import (LOG_LEVELS, PROXY_OPTIONS, Preferences, LANGUAGES,
                          THEME_MODES, ACCENT_COLORS, DEFAULT_ACCENT, DEFAULT_FONT_FAMILY,
                          DEFAULT_FONT_SIZE, MIN_FONT_SIZE, MAX_FONT_SIZE,
                          AI_SERVICE_TYPES, AI_THINKING_LEVELS, AI_BASE_URL_LIMIT,
                          AI_MODEL_LIMIT, AI_API_KEY_LIMIT)
from lcsc3d.services.ai_service import (AIServiceError, configuration_state, normalize_base_url,
                                        resolve as resolve_ai_service, service_label, test_connection)
from lcsc3d.ui.app_theme import effective_font_family, foreground, ui_font
from lcsc3d.ui.ui_components import IconButton, scroll_page
from lcsc3d.ui.window_chrome import WindowButton
from lcsc3d.ui.shell_ui import choose_color, notify
from shiboken6 import isValid
from lcsc3d.core.app_logging import (get_log_directory, log_event, record_error, logging_health,
                         contextual, new_context)
from lcsc3d.services.log_support import package_logs, clear_logs
from lcsc3d.ui.branding import BrandLogo
from lcsc3d.ui.anchored import AnchoredPanel, fit_combo_group
from lcsc3d.core.assets import RESOURCE_ROOT
from lcsc3d.core.versions import APP_NAME


REPOSITORY_URL = 'https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu'
UPSTREAM_URL = 'https://github.com/Travelerrrrrr/LCSC3D'
SPONSOR_QR_PATH = RESOURCE_ROOT / 'assets' / 'branding' / 'sponsor-qr.png'

HELP_SECTIONS = (
    (ui_text('快速上手'),
     ui_text('输入 C 开头的立创编号，支持换行、空格和中英文逗号分隔。<br>'
             '载入列表后会自动查询型号并预览首个器件；勾选需要下载的器件，选择保存目录和 3D 格式后点击「开始下载」。<br>'
             '删除列表记录只移除列表项，不会删除已下载的文件。')),
    (ui_text('立创商城与账号'),
     ui_text('支持按 C 编号、型号或关键词搜索，并可按分类筛选、收藏和加入购物车；每页可选 10 / 20 / 50 个，翻页保留勾选，新搜索会清空已勾选项目。<br>'
             '收藏、购物车、订单与搜索结果统一为只读表格，可按需勾选加入下载列表；商城内容默认不勾选。<br>'
             '「账号登录」支持微信扫码、账号密码和手机验证码；默认记住登录，取消勾选时仅保留本次会话，「退出登录」会清除已保存会话。')),
    (ui_text('导出与 3D 预览'),
     ui_text('可下载官方 STEP、OBJ 模型，并导出原生 AD SchLib / PcbLib 或 KiCad 符号库、封装库；支持合并、追加、逐器件导出以及追加到 PCB 工程。<br>'
             '「封装关联 3D 模型」默认开启，保留 STEP 原始尺寸并按官方位置和角度放置；模型不可用时跳过模型、保留二维封装并提醒。<br>'
             '可勾选「符号拆分」按引脚前缀 / 功能分组，并在「编辑分组…」中重命名、合并、拆分或调整单元顺序；官方多单元符号保持原样。<br>'
             '预览区按符号、封装、3D 模型、商品图片和数据手册排列并可切换：符号与封装支持缩放、平移；3D 模型拖动旋转、滚轮缩放、右键平移；数据手册支持翻页、缩放、系统打开与保存。<br>点击预览区「合并视图」可并排查看符号、封装与 3D 模型，点击引脚或焊盘联动高亮；合并视图为独立非模态窗口，不置顶且可随时关闭。')),
    (ui_text('封装检查与 AI 服务'),
     ui_text('封装预览与导出时会自动执行确定性几何检查：符号引脚与焊盘编号一致性、焊盘重叠、钻孔与孔环、槽孔、多层焊盘、异常范围与丝印提示。<br>'
             '两脚贴片阻容感按 IPC-7351 标称密度（B）参考焊盘比对焊盘间距、长宽，偏离会分级提醒；原厂数据手册推荐焊盘优先于 IPC 参考值。<br>'
             '封装、3D 与数据手册预览标题栏统一显示「封装校对」「3D 校对」「手册核对」状态胶囊：封装校对基于封装几何与 IPC 标准，3D 校对基于立创 EDA 模型与封装/标称尺寸，手册核对则打开内嵌 PDF 的核对弹窗，从数据手册 PDF 文本提取候选尺寸并由人工对照原文确认后保存。确认后封装焊盘与 3D 本体/中心会与该确认值比对，插件 / 通孔焊盘同时核对外径（或长宽）与内孔直径，焊盘外沿跨距 X/Y 自动匹配坐标轴方向；未核对时显示「手册核对 · 未核对」；多个封装版本的文档不自动填充，需手动填写。该功能为本地规则提取与人工确认，不调用 AI。<br>「设置 → AI 服务」页目前仅为预留占位，AI 功能尚未开发；封装几何检查、IPC 比对、手册核对与 3D 模型校对均不依赖 AI。')),
    (ui_text('更新与诊断'),
     ui_text('启动时会后台检查新版本，也可在「关于与支持」中手动检查；便携 EXE 支持下载、SHA-256 校验并重启更新。<br>'
             '「外观与网络」可设置主题、界面字体、关闭窗口行为与代理；「日志与诊断」可调整日志等级、打开日志目录、打包或清除日志。')),
    (ui_text('来源与许可'),
     ui_text('模型来源：<a href="https://lceda.cn/">JLCEDA</a> / <a href="https://easyeda.com/">EasyEDA 官方库</a>；资源下载与本地 3D 预览由本项目实现。<br>'
             '软件基于 <a href="https://github.com/Travelerrrrrr/LCSC3D">Travelerrrrrr/LCSC3D</a>，遵循 AGPL-3.0-or-later；'
             'UI 使用 <a href="https://github.com/UN-GCPDS/qt-material">UN-GCPDS / qt-material</a>（BSD-2-Clause）。<br>'
             '对应源码、构建脚本与第三方说明随交付提供。')),
)


class SponsorQrPopup(AnchoredPanel):
    """Hover/click QR card anchored to the sponsor button inside settings."""

    IMAGE_WIDTH = 464
    IMAGE_HEIGHT = 252
    dismissed = Signal()
    escape_pressed = Signal()
    _shown = False

    def __init__(self, anchor):
        super().__init__(anchor)
        self.pinned = False
        self._shown = False
        self._has_image = False
        self._missing_logged = False
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        self.image = QLabel()
        self.image.setObjectName('sponsorQrImage')
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setFixedSize(self.IMAGE_WIDTH, self.IMAGE_HEIGHT)
        self.caption = QLabel(ui_text('感谢你支持 LC-Lib Conversion Tools 的开发与维护！'))
        self.caption.setObjectName('muted')
        self.caption.setAlignment(Qt.AlignCenter)
        self.caption.setWordWrap(True)
        self.caption.setFixedWidth(self.IMAGE_WIDTH)
        self.hint = QLabel(ui_text('请将收款二维码图片保存为 assets/branding/sponsor-qr.png'))
        self.hint.setObjectName('muted')
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setWordWrap(True)
        self.hint.setFixedWidth(self.IMAGE_WIDTH)
        for widget in (self.image, self.caption, self.hint):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            layout.addWidget(widget, 0, Qt.AlignHCenter)
        self.hide()

    def refresh_image(self):
        pixmap = QPixmap(str(SPONSOR_QR_PATH)) if SPONSOR_QR_PATH.is_file() else QPixmap()
        if not pixmap.isNull():
            scaled = pixmap.scaled(self.IMAGE_WIDTH - 8, self.IMAGE_HEIGHT - 8,
                                   Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.image.setPixmap(scaled)
            self.hint.hide()
            self._has_image = True
            return
        if SPONSOR_QR_PATH.is_file():
            event, fields = 'support.sponsor_qr_invalid', {'file': SPONSOR_QR_PATH.name}
        else:
            event, fields = 'support.sponsor_qr_missing', {'file': SPONSOR_QR_PATH.name}
        if not self._missing_logged:
            log_event('WARNING', event, **fields)
            self._missing_logged = True
        self.image.clear()
        self.image.setText(ui_text('收款二维码待配置'))
        self.hint.show()
        self._has_image = False

    def place(self, height=None, width=None):
        root = self.parentWidget()
        width = self.IMAGE_WIDTH + 32
        self.setFixedWidth(width)
        self.layout().activate()
        height = self.layout().heightForWidth(width)
        if height <= 0:
            height = self.layout().sizeHint().height()
        height = max(300, height)
        self.setFixedSize(width, height)
        anchor = self.anchor
        corner = anchor.mapTo(root, QPoint(0, 0))
        centered_x = max(12, min(corner.x() + (anchor.width() - width) // 2, root.width() - width - 12))
        centered_y = corner.y() + (anchor.height() - height) // 2
        if corner.y() + anchor.height() + 8 + height <= root.height() - 12:
            x, y = centered_x, corner.y() + anchor.height() + 8
        elif corner.y() - height - 8 >= 12:
            x, y = centered_x, corner.y() - height - 8
        elif corner.x() + anchor.width() + 10 + width <= root.width() - 12:
            x, y = corner.x() + anchor.width() + 10, centered_y
        elif corner.x() - width - 10 >= 12:
            x, y = corner.x() - width - 10, centered_y
        else:
            x, y = centered_x, centered_y
        x = max(12, min(x, root.width() - width - 12))
        y = max(12, min(y, root.height() - height - 12))
        self.move(x, y)

    def show_popup(self, *, pinned, trigger):
        self.pinned = bool(pinned)
        self._shown = True
        self.refresh_image()
        self.place()
        self.show()
        self.raise_()
        log_event('DEBUG', 'navigation.sponsor_qr_shown', trigger=trigger,
                  has_image=self._has_image, pinned=self.pinned)

    def eventFilter(self, watched, event):
        if self.isVisible() and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.escape_pressed.emit()
            self.hide()
            return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        was_shown, self._shown = getattr(self, '_shown', False), False
        self.pinned = False
        super().hideEvent(event)
        if was_shown:
            self.dismissed.emit()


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


class AITestWorker(QThread):
    completed = Signal(object, str)

    def __init__(self, preferences, parent):
        super().__init__(parent)
        self.preferences = preferences
        self.log_context = new_context(feature='ai_service')

    @contextual
    def run(self):
        try:
            result = test_connection(self.preferences)
        except AIServiceError as exc:
            log_event('WARNING', 'ai.test_failed', code=getattr(exc, 'ai_code', 'ai_error'),
                      service=getattr(exc, 'service_kind', ''), model=self.preferences.ai_model)
            self.completed.emit(None, str(exc))
        except Exception as exc:
            record_error(exc, 'ai.test_failed_unexpected')
            self.completed.emit(None, str(ui_text('连接测试失败：') + type(exc).__name__))
        else:
            log_event('INFO', 'ai.test_succeeded', service=result['kind'], model=result['model'],
                      latency_ms=result['latency_ms'], reply_chars=result['reply_chars'])
            self.completed.emit(result, '')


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
        ('外观与网络', '主题、配色、界面字体与代理方式'),
        ('AI 服务', '预留功能，当前未开发'),
        ('日志与诊断', '日志等级与诊断文件'),
        ('帮助', '快速上手与功能说明'),
        ('关于与支持', '版本、更新与项目反馈'),
    )

    def initialize_page(self, owner):
        # Settings stays a standalone window instead of becoming a page host.
        self._page_owner = owner
        self._page_host = None
        self._page_finished = False

    def __init__(self, preferences, save, parent, initial_section=0):
        super().__init__(parent)
        self.save = save
        self.worker = None
        self.ai_worker = None
        self._positioned = False
        self._applying = False
        self._save_error = False
        self._startup_support = False
        self._preferences = Preferences.from_mapping(preferences.to_mapping())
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
        for index, (title, symbol) in enumerate(((ui_text('外观与网络'), 'workspace'),
                                                 (ui_text('AI 服务'), 'ai'),
                                                 (ui_text('日志与诊断'), 'settings'),
                                                 (ui_text('帮助'), 'help'),
                                                 (ui_text('关于与支持'), 'info'))):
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
        self.version_label = QLabel(APP_NAME + '\nv' + QApplication.applicationVersion())
        self.version_label.setObjectName('muted')
        navigation.addWidget(self.version_label)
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
        body.addWidget(self.content_panel, 1)
        inner.addLayout(body, 1)

        theme_group = QGroupBox(ui_text('主题设置'))
        theme_grid = QGridLayout(theme_group)
        theme_grid.setContentsMargins(16, 24, 16, 14)
        theme_grid.setHorizontalSpacing(18)
        theme_grid.setVerticalSpacing(10)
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
        self.language_combo.setCurrentIndex(self.language_combo.findData(preferences.language))
        self.theme_mode_combo = QComboBox()
        for title, value in THEME_MODES:
            self.theme_mode_combo.addItem(title, value)
        self.theme_mode_combo.setCurrentIndex(self.theme_mode_combo.findData(preferences.theme_mode))
        fit_combo_group((self.language_combo, self.theme_mode_combo), minimum=96, maximum=150)
        theme_grid.addWidget(field(ui_text('语言 / Language'), self.language_combo), 0, 0)
        theme_grid.addWidget(field(ui_text('明暗模式'), self.theme_mode_combo), 0, 1)

        self.accent_combo = QComboBox()
        for title, value in ACCENT_COLORS:
            swatch = QPixmap(18, 18)
            swatch.fill(QColor(value))
            self.accent_combo.addItem(QIcon(swatch), title, value)
        self.accent_combo.addItem(ui_text('自定义'), preferences.accent_color)
        selected = next((i for i, (_, value) in enumerate(ACCENT_COLORS) if value == preferences.accent_color), len(ACCENT_COLORS))
        self.accent_combo.setCurrentIndex(selected)
        self.color_button = QPushButton(ui_text('选择颜色…'))
        self.color_button.setAutoDefault(False)
        self.color_button.clicked.connect(self.choose_accent)

        self.text_color_combo = QComboBox()
        for title, value in ((ui_text('自动'), 'auto'), (ui_text('白色'), '#ffffff'), (ui_text('黑色'), '#000000')):
            self.text_color_combo.addItem(title, value)
        self.text_color_combo.addItem(ui_text('自定义'), preferences.accent_text_color if preferences.accent_text_color != 'auto' else '#ffffff')
        selected = self.text_color_combo.findData(preferences.accent_text_color)
        self.text_color_combo.setCurrentIndex(selected if selected >= 0 else 3)
        fit_combo_group((self.accent_combo, self.text_color_combo), minimum=96, maximum=160)
        self.text_color_button = QPushButton(ui_text('选择颜色…'))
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
        self.font_combo.fit_content_width(minimum=120, maximum=176)
        self.font_combo.setMaxVisibleItems(6)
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
        theme_hint = QLabel(ui_text('修改后立即生效。English 使用 LCSC 国际商城。'))
        theme_hint.setObjectName('muted')
        theme_hint.setWordWrap(True)
        preview_row = QHBoxLayout()
        preview_row.setSpacing(12)
        preview_row.addWidget(self.color_preview)
        preview_row.addWidget(theme_hint, 1)
        theme_grid.addLayout(preview_row, 3, 0, 1, 2)
        self.close_action_combo = QComboBox()
        for title, value in (('每次询问', 'ask'), ('最小化到托盘', 'tray'), ('退出程序', 'exit')):
            self.close_action_combo.addItem(render(ui_text(title)), value)
        self.close_action_combo.setCurrentIndex(max(0, self.close_action_combo.findData(preferences.close_action)))
        self.close_action_combo.fit_content_width(minimum=96, maximum=150)
        theme_grid.addWidget(field(ui_text('关闭主窗口时'), self.close_action_combo), 4, 0)
        page_layouts[0].addWidget(theme_group)

        proxy_group = QGroupBox(ui_text('代理设置'))
        proxy_grid = QGridLayout(proxy_group)
        proxy_grid.setContentsMargins(16, 24, 16, 14)
        proxy_grid.setHorizontalSpacing(18)
        proxy_grid.setVerticalSpacing(10)
        proxy_grid.setColumnStretch(0, 1)
        proxy_grid.setColumnStretch(1, 1)
        self.store_proxy_combo = self.proxy_combo(preferences.store_proxy)
        self.update_proxy_combo = self.proxy_combo(preferences.update_proxy)
        proxy_grid.addWidget(field(ui_text('立创商城'), self.store_proxy_combo), 0, 0)
        proxy_grid.addWidget(field(ui_text('检查更新'), self.update_proxy_combo), 0, 1)
        hint = QLabel(ui_text('两项独立生效，修改后用于后续请求。'))
        hint.setObjectName('muted')
        hint.setWordWrap(True)
        proxy_grid.addWidget(hint, 1, 0, 1, 2)
        page_layouts[0].addWidget(proxy_group)

        ai_group = QGroupBox(ui_text('AI 服务（预留）'))
        ai_layout = QVBoxLayout(ai_group)
        ai_layout.setContentsMargins(16, 26, 16, 18)
        ai_layout.setSpacing(10)
        self.ai_reserved_notice = QLabel(ui_text('当前状态：AI 功能尚未开发，本页仅作预留占位；封装检查、IPC 比对与 3D 模型校对均不依赖 AI。'))
        self.ai_reserved_notice.setObjectName('aiReservedNotice')
        self.ai_reserved_notice.setWordWrap(True)
        ai_layout.addWidget(self.ai_reserved_notice)
        self.ai_badge = QLabel('')
        self.ai_badge.setObjectName('aiStatusBadge')
        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        badge_row.addWidget(self.ai_badge, 0, Qt.AlignVCenter)
        badge_row.addStretch(1)
        ai_layout.addLayout(badge_row)

        def ai_field(caption, widget):
            box = QWidget()
            column = QVBoxLayout(box)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(5)
            caption_label = QLabel(caption)
            caption_label.setObjectName('muted')
            column.addWidget(caption_label)
            column.addWidget(widget)
            return box

        self.ai_service_combo = QComboBox()
        for title, value in AI_SERVICE_TYPES:
            self.ai_service_combo.addItem(ui_text(title), value)
        self.ai_service_combo.fit_content_width(minimum=110, maximum=200)
        self.ai_base_url_input = QLineEdit()
        self.ai_base_url_input.setPlaceholderText('https://api.openai.com/v1')
        self.ai_base_url_input.setClearButtonEnabled(True)
        self.ai_base_url_input.setMaxLength(AI_BASE_URL_LIMIT)
        self.ai_model_input = QLineEdit()
        self.ai_model_input.setPlaceholderText(ui_text('例如 gpt-4.1-mini 或 claude-sonnet-4-5'))
        self.ai_model_input.setClearButtonEnabled(True)
        self.ai_model_input.setMaxLength(AI_MODEL_LIMIT)
        self.ai_key_input = QLineEdit()
        self.ai_key_input.setEchoMode(QLineEdit.Password)
        self.ai_key_input.setMaxLength(AI_API_KEY_LIMIT)
        self.ai_key_input.setClearButtonEnabled(True)
        self.ai_thinking_combo = QComboBox()
        for title, value in AI_THINKING_LEVELS:
            self.ai_thinking_combo.addItem(ui_text(title), value)
        self.ai_thinking_combo.fit_content_width(minimum=110, maximum=200)
        for caption, widget in (
                (ui_text('服务类型'), self.ai_service_combo),
                (ui_text('接口地址'), self.ai_base_url_input),
                (ui_text('模型'), self.ai_model_input),
                (ui_text('API Key'), self.ai_key_input),
                (ui_text('思考等级'), self.ai_thinking_combo)):
            ai_layout.addWidget(ai_field(caption, widget))
        self.ai_hint = QLabel('')
        self.ai_hint.setObjectName('muted')
        self.ai_hint.setWordWrap(True)
        ai_layout.addWidget(self.ai_hint)
        ai_buttons = QHBoxLayout()
        ai_buttons.setSpacing(8)
        self.ai_save_button = QPushButton(ui_text('保存配置'))
        self.ai_save_button.setObjectName('primary')
        self.ai_save_button.setAutoDefault(False)
        self.ai_save_button.clicked.connect(self.save_ai_settings)
        self.ai_test_button = QPushButton(ui_text('测试连接'))
        self.ai_test_button.setAutoDefault(False)
        self.ai_test_button.clicked.connect(self.test_ai_connection)
        self.ai_clear_key_button = QPushButton(ui_text('清除已保存的密钥'))
        self.ai_clear_key_button.setProperty('variant', 'danger')
        self.ai_clear_key_button.setAutoDefault(False)
        self.ai_clear_key_button.clicked.connect(self.clear_ai_key)
        ai_buttons.addWidget(self.ai_save_button)
        ai_buttons.addWidget(self.ai_test_button)
        ai_buttons.addStretch(1)
        ai_buttons.addWidget(self.ai_clear_key_button)
        ai_layout.addLayout(ai_buttons)
        page_layouts[1].addWidget(ai_group)
        self._populate_ai(self._preferences)

        log_group = QGroupBox(ui_text('日志'))
        log_grid = QGridLayout(log_group)
        log_grid.setContentsMargins(16, 26, 16, 18)
        log_grid.setHorizontalSpacing(18)
        log_grid.setVerticalSpacing(14)
        log_grid.setColumnStretch(0, 1)
        self.log_level_combo = QComboBox()
        for level in LOG_LEVELS:
            self.log_level_combo.addItem(level.title(), level)
        self.log_level_combo.setCurrentIndex(self.log_level_combo.findData(preferences.log_level))
        self.log_level_combo.fit_content_width(minimum=96, maximum=140)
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

        for title, content in HELP_SECTIONS:
            help_group = QGroupBox(title)
            help_layout = QVBoxLayout(help_group)
            help_layout.setContentsMargins(16, 26, 16, 18)
            help_text = QLabel(content)
            help_text.setObjectName('helpText')
            help_text.setWordWrap(True)
            help_text.setTextFormat(Qt.RichText)
            help_text.setOpenExternalLinks(True)
            help_text.setTextInteractionFlags(Qt.TextBrowserInteraction)
            help_layout.addWidget(help_text)
            page_layouts[3].addWidget(help_group)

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
        self.update_button.clicked.connect(parent.check_updates)
        update_layout.addWidget(self.update_button, 0, Qt.AlignVCenter)
        page_layouts[4].addWidget(update_group)

        support_group = QGroupBox(ui_text('项目与支持'))
        support_layout = QHBoxLayout(support_group)
        support_layout.setContentsMargins(16, 26, 16, 18)
        support_layout.setSpacing(10)
        self.star_button = QPushButton(ui_text('⭐点个Star⭐'))
        self.star_button.clicked.connect(self.open_repository)
        self.feedback_button = QPushButton(ui_text('问题反馈'))
        self.feedback_button.clicked.connect(self.open_issues)
        self.sponsor_button = QPushButton(ui_text('帮作者喂点Token~'))
        self.sponsor_button.clicked.connect(self.toggle_sponsor_qr)
        self.sponsor_button.installEventFilter(self)
        for button in (self.star_button, self.feedback_button, self.sponsor_button):
            button.setAutoDefault(False)
            support_layout.addWidget(button)
        support_layout.addStretch(1)
        page_layouts[4].addWidget(support_group)
        self.sponsor_popup = SponsorQrPopup(self.sponsor_button)
        self.sponsor_popup.dismissed.connect(self._sponsor_dismissed)
        self.sponsor_popup.escape_pressed.connect(self._escape_from_support_popup)
        credit = QLabel(APP_NAME + ' · AGPL-3.0 · Based on <a href="' + UPSTREAM_URL + '">Travelerrrrrr/LCSC3D</a>'
                        '<br>UI: <a href="https://github.com/UN-GCPDS/qt-material">UN-GCPDS / qt-material</a> · BSD-2-Clause')
        credit.setObjectName('muted')
        credit.setOpenExternalLinks(True)
        credit.setWordWrap(True)
        page_layouts[4].addWidget(credit)

        for page_layout in page_layouts:
            page_layout.addStretch(1)

        if logging_health():
            self.status.setText(ui_text('日志目前无法写入，请检查应用数据目录的权限或磁盘空间。'))
            self.status.show()
        self._connect_live_preferences()
        self.pages.currentChanged.connect(self._page_changed)
        self._page_changed(0)
        self.select_section(initial_section)

    def select_section(self, index):
        index = max(0, min(index, len(self.section_buttons) - 1))
        self.section_buttons[index].setChecked(True)
        self.pages.setCurrentIndex(index)

    def restore_preferences(self, preferences):
        """Sync controls when a closed settings window is shown again."""
        self._applying = True
        try:
            self._preferences = Preferences.from_mapping(preferences.to_mapping())
            self.language_combo.setCurrentIndex(self.language_combo.findData(preferences.language))
            self.theme_mode_combo.setCurrentIndex(self.theme_mode_combo.findData(preferences.theme_mode))
            if self.accent_combo.findData(preferences.accent_color) < 0:
                self.accent_combo.setItemData(len(ACCENT_COLORS), preferences.accent_color)
            self.accent_combo.setCurrentIndex(max(0, self.accent_combo.findData(preferences.accent_color)))
            custom_text = preferences.accent_text_color if preferences.accent_text_color != 'auto' else '#ffffff'
            self.text_color_combo.setItemData(3, custom_text)
            selected = self.text_color_combo.findData(preferences.accent_text_color)
            self.text_color_combo.setCurrentIndex(selected if selected >= 0 else 3)
            self.font_combo.setCurrentIndex(max(0, self.font_combo.findData(preferences.font_family)))
            self.font_size_spin.setValue(preferences.font_size)
            self.close_action_combo.setCurrentIndex(max(0, self.close_action_combo.findData(preferences.close_action)))
            self.store_proxy_combo.setCurrentIndex(max(0, self.store_proxy_combo.findData(preferences.store_proxy)))
            self.update_proxy_combo.setCurrentIndex(max(0, self.update_proxy_combo.findData(preferences.update_proxy)))
            self.log_level_combo.setCurrentIndex(max(0, self.log_level_combo.findData(preferences.log_level)))
            self._populate_ai(preferences)
            self._save_error = False
            self.status.hide()
            self.update_color_preview()
        finally:
            self._applying = False

    def _connect_live_preferences(self):
        for signal in (self.language_combo.currentIndexChanged, self.theme_mode_combo.currentIndexChanged,
                       self.accent_combo.currentIndexChanged, self.text_color_combo.currentIndexChanged,
                       self.font_combo.currentIndexChanged, self.font_size_spin.valueChanged,
                       self.close_action_combo.currentIndexChanged, self.store_proxy_combo.currentIndexChanged,
                       self.update_proxy_combo.currentIndexChanged, self.log_level_combo.currentIndexChanged):
            signal.connect(self.apply_live_preferences)

    def _page_changed(self, index):
        if hasattr(self, 'page_title'):
            title, subtitle = self.PAGE_META[max(0, min(index, len(self.PAGE_META) - 1))]
            self.page_title.setText(ui_text(title))
            self.page_subtitle.setText(ui_text(subtitle))
        if hasattr(self, 'sponsor_popup') and self.sponsor_popup.isVisible():
            self.sponsor_popup.hide()
        self._fit_window()

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'sponsor_button', None) and hasattr(self, 'sponsor_popup'):
            if event.type() == QEvent.Enter:
                if not self.sponsor_popup.isVisible():
                    self.sponsor_popup.show_popup(pinned=False, trigger='hover')
            elif event.type() == QEvent.Leave and not self.sponsor_popup.pinned:
                self.sponsor_popup.hide()
        return super().eventFilter(watched, event)

    def toggle_sponsor_qr(self):
        if self.sponsor_popup.isVisible() and self.sponsor_popup.pinned:
            self.sponsor_popup.hide()
            log_event('DEBUG', 'navigation.sponsor_qr_hidden')
            return
        self.sponsor_popup.show_popup(pinned=True, trigger='click' if not self.sponsor_popup.isVisible() else 'pin')

    def show_startup_support(self):
        if not isValid(self) or not self.isVisible():
            return
        self.select_section(4)
        self._startup_support = True
        self.sponsor_popup.show_popup(pinned=True, trigger='startup')
        log_event('INFO', 'navigation.startup_support_shown', has_image=self.sponsor_popup._has_image)

    def _sponsor_dismissed(self):
        if not self._startup_support:
            return
        self._startup_support = False
        log_event('INFO', 'navigation.startup_support_dismissed')

    def _escape_from_support_popup(self):
        log_event('DEBUG', 'navigation.settings_closed_escape')
        if isValid(self) and self.isVisible():
            self.close()

    def _fit_window(self):
        if not hasattr(self, 'content_panel'):
            return
        screen = self.screen() or QApplication.primaryScreen()
        limit = max(420, screen.availableGeometry().height() - 80)
        if getattr(self, '_window_height', None) is None:
            self._window_height = min(680, limit)
            self.setFixedHeight(self._window_height)
        self.resize(self.dialog_width, self._window_height)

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
        text = ui_text('配色与字体预览 · ') + 'LC-Lib Aa 123 · ' + value.upper()
        self.color_preview.setText(text)
        natural = self.color_preview.fontMetrics().horizontalAdvance(text) + 28
        self.color_preview.setMinimumWidth(min(520, max(280, natural)))
        family = font.family().replace('\\', '\\\\').replace('"', '\\"')
        self.color_preview.setStyleSheet(ui_message('background:{0};color:{1};font-size:{2}px;padding:7px;border-radius:6px;font-family:"{3}";',
                                                    value, text_color, self.font_size_spin.value(), family))

        if self._positioned:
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
        for title, mode in PROXY_OPTIONS:
            combo.addItem(title, mode)
        combo.setCurrentIndex(combo.findData(value))
        combo.fit_content_width(minimum=120, maximum=220)
        return combo

    def current_preferences(self):
        return Preferences(store_proxy=self.store_proxy_combo.currentData(),
                           update_proxy=self.update_proxy_combo.currentData(),
                           log_level=self.log_level_combo.currentData(),
                           language=self.language_combo.currentData(),
                           theme_mode=self.theme_mode_combo.currentData(),
                           accent_color=self.accent_combo.currentData(),
                           accent_text_color=self.text_color_combo.currentData(),
                           font_family=self.font_combo.currentData() or DEFAULT_FONT_FAMILY,
                           font_size=self.font_size_spin.value(),
                           auto_backup=self._preferences.auto_backup,
                           close_action=self.close_action_combo.currentData(),
                           ai_service_type=self._preferences.ai_service_type,
                           ai_base_url=self._preferences.ai_base_url,
                           ai_model=self._preferences.ai_model,
                           ai_api_key=self._preferences.ai_api_key,
                           ai_thinking_level=self._preferences.ai_thinking_level)

    def apply_live_preferences(self, *_):
        if self._applying:
            return
        preferences = self.current_preferences()
        if preferences == self._preferences:
            return
        self._applying = True
        try:
            saved = bool(self.save(preferences))
        finally:
            self._applying = False
        if saved:
            self._preferences = preferences
            if self._save_error:
                self._save_error = False
                self.status.hide()
            return
        self._save_error = True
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
                       self.store_proxy_combo, self.update_proxy_combo, self.log_level_combo,
                       self.language_combo, self.theme_mode_combo, self.accent_combo, self.color_button,
                       self.text_color_combo, self.text_color_button, self.font_combo, self.reset_font_button,
                       self.font_size_spin, self.reset_size_button, self.smaller_font_button,
                       self.larger_font_button, self.close_action_combo, self.sponsor_button):
            widget.setEnabled(not busy)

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
                self.status.setText(ui_message('已清除 {0} 个日志文件；{1} 个文件被占用或无法清除，请关闭其他 LC-Lib Conversion Tools 后重试。', len(result["cleared"]), len(result["failures"])))
            else:
                self.status.setText(ui_text('日志已清除，后续操作会继续记录。已打包的 ZIP 保留。'))
        except OSError as exc:
            severity = 'error'
            record_error(exc, 'logs.clear_failed')
            self.status.setText(ui_text('清除失败，请检查日志目录权限后重试。'))
        self.status.show()
        notify(self, ui_text('清除日志'), self.status.source_text(), severity=severity)

    def _populate_ai(self, preferences):
        self.ai_service_combo.setCurrentIndex(max(0, self.ai_service_combo.findData(preferences.ai_service_type)))
        self.ai_base_url_input.setText(preferences.ai_base_url)
        self.ai_model_input.setText(preferences.ai_model)
        self.ai_key_input.clear()
        self.ai_key_input.setPlaceholderText(
            ui_text('已保存密钥，留空保持不变') if preferences.ai_api_key else ui_text('输入 API Key'))
        self.ai_thinking_combo.setCurrentIndex(max(0, self.ai_thinking_combo.findData(preferences.ai_thinking_level)))
        self.refresh_ai_status(preferences)

    def refresh_ai_status(self, preferences):
        configured, kind, auto_detected = configuration_state(preferences)
        if configured:
            self.ai_badge.setText(ui_message('已配置 · {0}', preferences.ai_model))
            state = 'ok'
            if auto_detected:
                hint = ui_message('配置已生效，可用于封装检查结果的 AI 复核；当前按端点判断为 {0}。', service_label(kind))
            else:
                hint = ui_message('配置已生效，可用于封装检查结果的 AI 复核；当前使用 {0} 接口。', service_label(kind))
        elif preferences.ai_base_url or preferences.ai_model or preferences.ai_api_key:
            self.ai_badge.setText(ui_text('配置不完整'))
            state = 'warn'
            hint = ui_text('请完整填写接口地址、模型名称和 API Key 后保存配置；封装几何与 IPC 检查无需 AI 即可运行。')
        else:
            self.ai_badge.setText(ui_text('未配置'))
            state = 'off'
            hint = ui_text('配置后可在封装预览中对检查结果执行 AI 复核；封装几何与 IPC 检查无需 AI 即可运行。API Key 使用 Windows DPAPI 加密保存在本机，不写入日志与诊断包。')
        self.ai_badge.setProperty('state', state)
        self.ai_badge.style().unpolish(self.ai_badge)
        self.ai_badge.style().polish(self.ai_badge)
        self.ai_hint.setText(hint)
        if hasattr(self, 'ai_clear_key_button'):
            self.ai_clear_key_button.setEnabled(bool(preferences.ai_api_key))

    def _with_ai_fields(self, preferences):
        api_key = self.ai_key_input.text().strip() or preferences.ai_api_key
        return Preferences.from_mapping({
            **preferences.to_mapping(),
            'ai_service_type': self.ai_service_combo.currentData(),
            'ai_base_url': self.ai_base_url_input.text().strip(),
            'ai_model': self.ai_model_input.text().strip(),
            'ai_api_key': api_key,
            'ai_thinking_level': self.ai_thinking_combo.currentData()})

    def _ai_feedback(self, message, severity):
        self.status.setText(message)
        self.status.show()
        notify(self, ui_text('AI 服务'), message, severity=severity)

    def set_ai_busy(self, busy):
        for widget in (self.ai_service_combo, self.ai_base_url_input, self.ai_model_input,
                       self.ai_key_input, self.ai_thinking_combo, self.ai_save_button,
                       self.ai_test_button):
            widget.setEnabled(not busy)
        if not busy:
            self.ai_clear_key_button.setEnabled(bool(self._preferences.ai_api_key))

    def save_ai_settings(self):
        if self.ai_worker is not None:
            return
        preferences = self._with_ai_fields(self.current_preferences())
        if preferences.ai_base_url:
            try:
                normalized = normalize_base_url(preferences.ai_base_url)
            except AIServiceError as exc:
                self._ai_feedback(str(exc), 'error')
                return
            if normalized != preferences.ai_base_url:
                preferences = Preferences.from_mapping({**preferences.to_mapping(), 'ai_base_url': normalized})
        if not self.save(preferences):
            self._ai_feedback(ui_text('无法保存设置，请检查本机应用数据目录的写入权限后重试。'), 'error')
            return
        self._preferences = preferences
        self.ai_base_url_input.setText(preferences.ai_base_url)
        self.ai_key_input.clear()
        self.ai_key_input.setPlaceholderText(
            ui_text('已保存密钥，留空保持不变') if preferences.ai_api_key else ui_text('输入 API Key'))
        self.refresh_ai_status(preferences)
        configured, kind, _ = configuration_state(preferences)
        log_event('INFO', 'ai.settings_saved', service=preferences.ai_service_type, configured=configured,
                  kind=kind or '', thinking=preferences.ai_thinking_level)
        self._ai_feedback(ui_text('配置已保存。'), 'success')

    def test_ai_connection(self):
        if self.ai_worker is not None:
            return
        preferences = self._with_ai_fields(self.current_preferences())
        try:
            resolve_ai_service(preferences)
        except AIServiceError as exc:
            self._ai_feedback(str(exc), 'error')
            return
        self.set_ai_busy(True)
        self.status.setText(ui_text('正在测试 AI 连接…'))
        self.status.show()
        log_event('INFO', 'ai.test_started', service=preferences.ai_service_type,
                  model=preferences.ai_model, thinking=preferences.ai_thinking_level)
        worker = AITestWorker(preferences, self)
        self.ai_worker = worker
        worker.completed.connect(self.finish_ai_test)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def finish_ai_test(self, result, error):
        worker, self.ai_worker = self.ai_worker, None
        self.set_ai_busy(False)
        if result is None:
            self._ai_feedback(ui_message('连接失败：{0}', error), 'error')
            return
        self._ai_feedback(ui_message('连接成功：{0} · 模型 {1} · 响应 {2} ms。',
                                     service_label(result['kind']), result['model'], result['latency_ms']), 'success')

    def clear_ai_key(self):
        if self.ai_worker is not None:
            return
        preferences = Preferences.from_mapping({**self.current_preferences().to_mapping(), 'ai_api_key': ''})
        if not self.save(preferences):
            self._ai_feedback(ui_text('无法保存设置，请检查本机应用数据目录的写入权限后重试。'), 'error')
            return
        self._preferences = preferences
        self.ai_key_input.clear()
        self.ai_key_input.setPlaceholderText(ui_text('输入 API Key'))
        self.refresh_ai_status(preferences)
        log_event('INFO', 'ai.key_cleared')
        self._ai_feedback(ui_text('已清除保存的 API Key。'), 'info')

    def done(self, result):
        if self.worker is None and self.ai_worker is None:
            self._page_finished = True
            super().done(result)

    def closeEvent(self, event):
        if self.worker is not None or self.ai_worker is not None:
            if self.ai_worker is not None:
                self.status.setText(ui_text('正在测试 AI 连接，请等待完成后再关闭…'))
                self.status.show()
            event.ignore()
        else:
            self._page_finished = True
            super().closeEvent(event)

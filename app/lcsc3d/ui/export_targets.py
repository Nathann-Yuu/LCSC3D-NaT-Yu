"""Shared append destinations and project integration controls for AD and KiCad."""
from lcsc3d.core.i18n import text as ui_text, message as ui_message
from pathlib import Path
from PySide6.QtCore import Qt, QPoint, Signal
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QVBoxLayout, QWidget)
from lcsc3d.ui.localized_widgets import (QCheckBox, QDialog, QFormLayout, QLabel, QLineEdit, QPushButton)

from lcsc3d.eda.altium_project import read_project
from lcsc3d.services.backend import library_filename
from lcsc3d.eda.library_merge import read_library
from lcsc3d.core.app_logging import log_event, record_error, traced
from lcsc3d.core.errors import DownloadError
from lcsc3d.ui.ui_components import surface, scroll_page
from lcsc3d.ui.shell_ui import choose_path
from lcsc3d.ui.window_chrome import WindowButton


TARGET_PATH_KEYS = ('schlib_target', 'pcblib_target', 'project_path')
PROJECT_OUTPUT_KEYS = ('project_model_directory', 'project_schlib_directory', 'project_schlib_name',
                       'project_pcblib_directory', 'project_pcblib_name')
APPEND_TEXT_KEYS = TARGET_PATH_KEYS + PROJECT_OUTPUT_KEYS + ('individual_directory',)
KICAD_TARGET_PATH_KEYS = ('kicad_symbol_target', 'kicad_footprint_target', 'project_path')
KICAD_PROJECT_OUTPUT_KEYS = ('project_model_directory', 'project_kicad_symbol_directory', 'project_kicad_symbol_name',
                            'project_kicad_footprint_directory', 'project_kicad_footprint_name')
KICAD_APPEND_TEXT_KEYS = KICAD_TARGET_PATH_KEYS + KICAD_PROJECT_OUTPUT_KEYS + ('individual_directory',)


class _AppendHeader(QFrame):
    def __init__(self, owner):
        super().__init__(owner)
        self.setObjectName('settingsHeader')

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
            event.accept()
            return
        super().mousePressEvent(event)


class ExportTargetsDialog(QDialog):
    import_requested = Signal(object)

    def initialize_page(self, owner):
        # Append settings stay a standalone popup instead of an embedded page.
        self._page_owner = owner
        self._page_host = None
        self._page_finished = False

    def __init__(self, values, parent, *, target='ad'):
        super().__init__(parent)
        self.target = target
        self._positioned = False
        self.library_fields = (('kicad_symbol_target', 'kicad_symbol', 'KICAD_SYMBOL', 'kicad_sym'),
                               ('kicad_footprint_target', 'kicad_footprint', 'KICAD_FOOTPRINT', 'pretty')) if target == 'kicad' else (
                               ('schlib_target', 'schlib', 'SCHLIB', 'SchLib'), ('pcblib_target', 'pcblib', 'PCBLIB', 'PcbLib'))
        self.target_path_keys = KICAD_TARGET_PATH_KEYS if target == 'kicad' else TARGET_PATH_KEYS
        self.project_output_keys = KICAD_PROJECT_OUTPUT_KEYS if target == 'kicad' else PROJECT_OUTPUT_KEYS
        self.import_running = False
        self.setWindowTitle(ui_text('追加设置'))
        self.setWindowModality(Qt.WindowModal)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName('appendDialog')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizeGripEnabled(False)
        screen = (parent.screen() if parent is not None and hasattr(parent, 'screen')
                  else QApplication.primaryScreen())
        available = screen.availableGeometry() if screen is not None else None
        width = min(800, max(680, (available.width() if available else 1024) - 80))
        height = min(660, max(460, (available.height() if available else 760) - 100))
        self.resize(width, height)
        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)
        shell = QFrame()
        shell.setObjectName('settingsSurface')
        outer = QVBoxLayout(shell)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        root.addWidget(shell)
        header = _AppendHeader(self)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(22, 6, 0, 6)
        header_layout.setSpacing(10)
        self.header_title = QLabel(ui_text('追加设置'))
        self.header_title.setObjectName('settingsTitle')
        header_layout.addWidget(self.header_title)
        header_layout.addStretch(1)
        self.close_button = WindowButton('close', '关闭', header)
        self.close_button.clicked.connect(self.reject)
        header_layout.addWidget(self.close_button)
        outer.addWidget(header)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 12, 18, 14)
        body_layout.setSpacing(10)
        subtitle = QLabel(ui_text('选择目标文件，配置库与工程的连接方式'))
        subtitle.setObjectName('muted')
        subtitle.setWordWrap(True)
        body_layout.addWidget(subtitle)
        content = self.content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(10)
        self.content_scroll = scroll_page(content)
        body_layout.addWidget(self.content_scroll, 1)
        outer.addWidget(body, 1)

        def compact_panel(title, description=''):
            frame, frame_layout = surface()
            frame_layout.setContentsMargins(14, 12, 14, 12)
            frame_layout.setSpacing(8)
            heading = QLabel(ui_text(title))
            heading.setObjectName('section')
            frame_layout.addWidget(heading)
            if description:
                hint = QLabel(ui_text(description))
                hint.setObjectName('muted')
                hint.setWordWrap(True)
                frame_layout.addWidget(hint)
            return frame, frame_layout

        def control_row():
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            return row

        hint = QLabel(ui_text('已有库可只选 .kicad_sym 或 .pretty，只追加对应格式。\n只指定 PCB 工程时，可分别设置 3D、符号库和封装库的导出目录及库名；同名库存在时继续追加。\n相同封装自动复用，同名不同封装加序号；修改已有库或工程前会保留原文件副本。' if target == 'kicad' else
                            '已有库可只选 SchLib 或 PcbLib，只追加对应格式。\n只指定 PCB 工程时，可分别设置 3D、SchLib 和 PcbLib 的导出目录及库名；同名库存在时继续追加。\n相同封装自动复用，同名不同封装加序号；修改已有库或工程前会保留原文件副本。'))
        hint.setObjectName('muted')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        files, files_layout = compact_panel('目标文件')
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(7)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        files_layout.addLayout(form)
        self.inputs = {}
        fields = ((self.library_fields[0][0], ui_text('已有符号库'), self.library_fields[0][3]),
                  (self.library_fields[1][0], ui_text('已有封装库'), self.library_fields[1][3]),
                  ('project_path', ui_text('PCB 工程'), 'kicad_pro' if target == 'kicad' else 'PrjPcb'))
        for key, title, suffix in fields:
            row = control_row()
            edit = self.inputs[key] = QLineEdit(values.get(key, ''))
            edit.setAccessibleName(title)
            edit.setPlaceholderText(ui_text('选择 .') + suffix + ui_text(' 文件夹' if suffix == 'pretty' else ' 文件'))
            row.addWidget(edit, 1, Qt.AlignVCenter)
            browse = QPushButton(ui_text('选择…'))
            browse.setObjectName('compactButton')
            browse.clicked.connect(lambda checked=False, e=edit, ext=suffix: self.choose(e, ext))
            row.addWidget(browse, 0, Qt.AlignVCenter)
            clear = QPushButton(ui_text('清除'))
            clear.setObjectName('compactButton')
            clear.clicked.connect(edit.clear)
            row.addWidget(clear, 0, Qt.AlignVCenter)
            form.addRow(title, row)
        import_row = control_row()
        self.import_button = QPushButton(ui_text('将指定库导入到PCB工程'))
        self.import_button.clicked.connect(self.request_import)
        import_row.addWidget(self.import_button, 0, Qt.AlignVCenter)
        project_hint = QLabel(ui_text('将上方指定lib导入到指定的PCB工程中。'))
        project_hint.setObjectName('muted')
        project_hint.setWordWrap(True)
        import_row.addWidget(project_hint, 1, Qt.AlignVCenter)
        files_layout.addLayout(import_row)
        layout.addWidget(files)

        self.project_outputs, project_layout = compact_panel('工程配套库与 3D',
                                                             '仅指定 PCB 工程时生效；目录和库名留空时使用默认值。')
        project_form = QFormLayout()
        project_form.setContentsMargins(0, 0, 0, 0)
        project_form.setHorizontalSpacing(10)
        project_form.setVerticalSpacing(7)
        project_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        project_layout.addLayout(project_form)
        self.add_directory(project_form, 'project_model_directory', ui_text('3D 导出目录'), values)
        for key, kind, fmt, label in self.library_fields:
            label = '.' + label if target == 'kicad' else label
            self.add_directory(project_form, f'project_{kind}_directory', ui_message('{0} 导出目录', label), values)
            edit = self.inputs[f'project_{kind}_name'] = QLineEdit(values.get(f'project_{kind}_name', ''))
            edit.setAccessibleName(ui_message('{0} 库名', label))
            project_form.addRow(ui_message('{0} 库名', label), edit)
        project_model_hint = QLabel(ui_text('库默认保存在 PCB 工程目录，名称默认与工程同名。3D 默认集中到“库名_3D”目录；独立导出时按器件分目录，若指定 3D 目录则在该目录下保存。'))
        project_model_hint.setObjectName('muted')
        project_model_hint.setWordWrap(True)
        project_layout.addWidget(project_model_hint)
        layout.addWidget(self.project_outputs)

        behavior, behavior_layout = compact_panel('导出行为')
        self.keep_box = QCheckBox(ui_text('独立导出器件'))
        self.keep_box.setObjectName('optionToggle')
        self.keep_box.setChecked(values.get('keep_individual') is True)
        behavior_layout.addWidget(self.keep_box, 0, Qt.AlignLeft)
        self.individual_row = QWidget()
        individual_form = QFormLayout(self.individual_row)
        individual_form.setContentsMargins(0, 0, 0, 0)
        individual_form.setHorizontalSpacing(10)
        individual_form.setVerticalSpacing(7)
        individual_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.add_directory(individual_form, 'individual_directory', ui_text('器件导出目录'), values)
        behavior_layout.addWidget(self.individual_row)
        model_hint = QLabel(ui_text('勾选后，额外按器件保存独立库与 3D 文件。器件目录留空时使用 PCB 工程所在文件夹；未指定工程时使用已有库所在文件夹。'))
        model_hint.setObjectName('muted')
        model_hint.setWordWrap(True)
        behavior_layout.addWidget(model_hint)
        layout.addWidget(behavior)
        layout.addStretch(1)
        self.status = QLabel('')
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        body_layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(8)
        buttons.addStretch()
        cancel = self.cancel_button = QPushButton(ui_text('取消'))
        cancel.setObjectName('compactButton')
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel, 0, Qt.AlignVCenter)
        save = self.save_button = QPushButton(ui_text('确定'))
        save.setObjectName('primary')
        save.clicked.connect(self.save)
        buttons.addWidget(save, 0, Qt.AlignVCenter)
        body_layout.addLayout(buttons)
        for edit in self.inputs.values():
            edit.textChanged.connect(self.update_controls)
        self.keep_box.toggled.connect(self.update_controls)
        self.update_controls()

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
            self._center_on_parent()
            self._positioned = True
        super().showEvent(event)

    def add_directory(self, form, key, title, values):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        edit = self.inputs[key] = QLineEdit(values.get(key, ''))
        edit.setAccessibleName(title)
        row.addWidget(edit, 1, Qt.AlignVCenter)
        browse = QPushButton(ui_text('选择…'))
        browse.setObjectName('compactButton')
        browse.clicked.connect(lambda: self.choose_directory(edit))
        row.addWidget(browse, 0, Qt.AlignVCenter)
        clear = QPushButton(ui_text('清除'))
        clear.setObjectName('compactButton')
        clear.clicked.connect(edit.clear)
        row.addWidget(clear, 0, Qt.AlignVCenter)
        form.addRow(title, row)

    def update_controls(self):
        has_library = any(self.inputs[key].text().strip() for key, kind, fmt, suffix in self.library_fields)
        project = self.inputs['project_path'].text().strip()
        self.import_button.setEnabled(bool(has_library and project) and not self.import_running)
        project_only = bool(project) and not has_library
        self.project_outputs.setVisible(project_only)
        self.project_outputs.setEnabled(project_only)
        self.individual_row.setEnabled(self.keep_box.isChecked())
        default_directory = str(Path(project).parent) if project else ui_text('PCB 工程所在文件夹')
        for key, kind, fmt, suffix in self.library_fields:
            self.inputs[f'project_{kind}_directory'].setPlaceholderText(default_directory)
            self.inputs[f'project_{kind}_name'].setPlaceholderText(Path(project).stem if project else ui_text('PCB 工程名称'))
        self.inputs['project_model_directory'].setPlaceholderText(ui_text('留空：按库名或器件目录自动保存'))
        primary = next((self.inputs[key].text().strip() for key, kind, fmt, suffix in self.library_fields
                        if self.inputs[key].text().strip()), '')
        self.inputs['individual_directory'].setPlaceholderText(
            default_directory if project else str(Path(primary).parent) if primary else ui_text('已有库所在文件夹'))

    def selected_values(self):
        return {**{key: edit.text().strip() for key, edit in self.inputs.items()},
                'keep_individual': self.keep_box.isChecked()}

    def request_import(self):
        if self.import_button.isEnabled() and not self.import_running:
            self.import_requested.emit({key: self.inputs[key].text().strip() for key in self.target_path_keys})

    def set_import_running(self, running):
        self.import_running = running
        self.content.setEnabled(not running)
        self.save_button.setEnabled(not running)
        self.cancel_button.setEnabled(not running)
        self.update_controls()

    def choose(self, edit, suffix):
        self.file_page = choose_path(self, ui_text('选择 .') + suffix, edit.text(), edit.setText,
                                     directory=suffix == 'pretty',
                                     filter=ui_message('KiCad 文件 (*.{0})' if self.target == 'kicad' else 'AD 文件 (*.{0})', suffix))

    def choose_directory(self, edit):
        target = next((self.inputs[key].text().strip() for key in ('project_path',) + self.target_path_keys[:2]
                       if self.inputs[key].text().strip()), '')
        initial = edit.text() or (str(Path(target).expanduser().parent) if target else '')
        self.file_page = choose_path(self, ui_text('选择导出目录'), initial,
                                     edit.setText, directory=True)

    @traced('export.append_settings')
    def save(self):
        if self.import_running:
            return
        self.values = self.selected_values()
        try:
            if not any(self.values[key] for key in self.target_path_keys):
                raise DownloadError(ui_text('请至少选择一份已有库或一个 PCB 工程'))
            for key, kind, format, suffix in self.library_fields:
                if self.values[key]:
                    if self.target == 'kicad':
                        from lcsc3d.eda.kicad_append import read_target
                        read_target(self.values[key], format)
                    else:
                        read_library(self.values[key], format)
            if self.values['project_path']:
                if self.target == 'kicad':
                    from lcsc3d.eda.kicad_project import read_project as read_kicad_project
                    read_kicad_project(self.values['project_path'])
                else:
                    read_project(self.values['project_path'])
            active_keys = []
            if self.project_outputs.isEnabled():
                active_keys.extend(self.project_output_keys)
                for key, kind, format, suffix in self.library_fields:
                    name = self.values[f'project_{kind}_name'] or Path(self.values['project_path']).stem
                    library_filename(name, format)
            if self.keep_box.isChecked():
                active_keys.append('individual_directory')
            for key in active_keys:
                value = self.values[key]
                if key.endswith('_directory') and value:
                    path = Path(value).expanduser().resolve()
                    if path.exists() and not path.is_dir():
                        raise DownloadError(ui_text('导出目录不能是文件：') + value)
        except Exception as exc:
            record_error(exc, 'export.append_settings_invalid', stage='validate')
            self.status.setText(ui_text('无法使用所选文件：') + str(exc))
            return
        log_event('INFO', 'export.append_settings_saved',
                  target=self.target,
                  existing_formats=[fmt for key, kind, fmt, suffix in self.library_fields
                                    if self.values[key]],
                  project_selected=bool(self.values['project_path']),
                  keep_individual=self.values['keep_individual'])
        self.accept()

    def reject(self):
        if self.import_running:
            return
        log_event('DEBUG', 'export.append_settings_cancelled')
        super().reject()

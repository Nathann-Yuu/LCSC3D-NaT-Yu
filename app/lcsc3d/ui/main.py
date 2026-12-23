"""LCSC3D. Copyright (C) 2026. SPDX-License-Identifier: AGPL-3.0-or-later."""
from __future__ import annotations

from lcsc3d.core.i18n import text as ui_text, message as ui_message
from lcsc3d.core.versions import APP_NAME
import json
import os
import sys
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PySide6.QtCore import (Qt, QThread, QTimer, QUrl, Signal, QEvent, QItemSelectionModel,
                            QPropertyAnimation, QEasingCurve)
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QHeaderView, QMenu, QProgressBar, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget, QAbstractItemView)
from lcsc3d.ui.localized_widgets import (QCheckBox, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidgetItem)
from lcsc3d.ui.table_utils import DownloadTable
from lcsc3d.ui.webview_host import WebViewPage, WebViewProfile, WebViewWidget
from shiboken6 import isValid

from lcsc3d.services.backend import (Cancelled, DownloadError, NetworkApi, Options, Result, download_batch,
                     component_data_for, get_component_metadata, parse_part_numbers, import_existing_libraries)
from lcsc3d.core.output_transaction import BatchCancellation
from lcsc3d.models.model3d import model_reference, read_obj
from lcsc3d.eda.model_check import check_model
from lcsc3d.ui.library_preview import (LibraryPreview, VectorPreview, build_library_preview,
                                       styled_symbol, VectorPreviewView, SYMBOL_BACKGROUND, FOOTPRINT_BACKGROUND)
from lcsc3d.eda.symbol_split import split_groups_for_component, split_preview_symbols
from lcsc3d.ui.symbol_split_ui import SymbolSplitDialog
from lcsc3d.eda.symbol_style import SYMBOL_STYLES, normalize_symbol_style
from lcsc3d.eda.altium import MODEL_LAYERS
from lcsc3d.eda.kicad import ELECTRICAL_TYPES, ELECTRICAL_POLICIES
from lcsc3d.eda.cadence_export import installed_versions as cadence_installed_versions
from lcsc3d.eda.easyeda_import import parse_component
from lcsc3d.eda.footprint_check import check_footprint
from lcsc3d.services.datasheet_baseline import load_baseline
from lcsc3d.ui.check_chip import CheckChip
from lcsc3d.ui.datasheet_baseline_ui import DatasheetReviewDialog
from lcsc3d.ui.merged_view import MergedViewDialog
from lcsc3d.services.ai_service import AIServiceError, chat as ai_chat, configuration_state, review_messages
from lcsc3d.ui.update_ui import UpdateDialog, StartupUpdateCheck
from lcsc3d.services.updater import acknowledge_update, cleanup_updates, launch_update
from lcsc3d.ui.favorites import FavoritesDialog, normalize_items
from lcsc3d.core.app_settings import (Preferences, get_preferences, set_preferences, write_settings, read_settings,
                                      initial_log_level, preferences_from_stored, stored_mapping, diagnostic_mapping)
from lcsc3d.ui.app_theme import theme_manager, colors, stylesheet, ui_font
from lcsc3d.core.i18n import set_language, render
from lcsc3d.core.app_logging import (configure_logging, log_event, set_log_level, record_error, traced,
                         new_context, current_context, log_context, contextual, submit_logged,
                         safe_part, install_exception_hooks, log_runtime)
from lcsc3d.ui.settings_ui import SettingsDialog
from lcsc3d.ui.export_targets import ExportTargetsDialog, APPEND_TEXT_KEYS, KICAD_APPEND_TEXT_KEYS
from lcsc3d.ui.product_preview import ProductPreview
from lcsc3d.ui.pdf_preview import PdfPreview, PdfPreviewWorker
from lcsc3d.ui.ui_components import IconButton, surface, ColumnSplitter, icon
from lcsc3d.ui.shell_ui import PageHost, NotificationCenter, AccountPanel, CloseConfirmOverlay, choose_path, notify
from lcsc3d.ui.window_chrome import FramelessMainWindow, TitleBar
from lcsc3d.ui.branding import BrandLogo
from lcsc3d.services.international_store import storefront_url
from lcsc3d.services.announcements import deliver_author_note
from lcsc3d.core.app_paths import (data_directory, configure_runtime_paths, updates_directory,
                                    default_download_directory, DOWNLOAD_FOLDER_NAME)
from lcsc3d.core.file_io import safe_filename
from lcsc3d.core.assets import SOURCE_APP_DIR, RESOURCE_ROOT
from lcsc3d.ui.progress_ui import SmoothProgressBar
from lcsc3d.ui.messages_ui import MessagesPage

VERSION = '2.13.15'
WELCOME_ABOUT_SHOW_LIMIT = 7
DOWNLOAD_COLUMN, PART_COLUMN, MODEL_COLUMN, BRAND_COLUMN, STOCK_COLUMN, PRICE_COLUMN, RESULT_COLUMN = range(7)
ROOT = RESOURCE_ROOT
APP_DIR = Path(sys.executable).parent if getattr(sys, 'frozen', False) else SOURCE_APP_DIR
SETTINGS_PATH = data_directory() / 'LCSC3D-settings.json'
LEGACY_SETTINGS_PATH = APP_DIR / 'LCSC3D-settings.json'
QUEUE_STATE_FIELDS = ('part', 'status', 'title', 'model', 'message', 'files', 'folder', 'store_url',
                      'pending_formats', 'completed_formats', 'export_errors', 'model_diagnostics',
                      'footprint_report', 'brand', 'package', 'stock', 'price', 'currency_symbol',
                      'description', 'bom_file', 'pdf_status', 'pdf_report', 'pdf_model')
QUEUE_INFO_FIELDS = ('title', 'model', 'brand', 'stock', 'price', 'currency_symbol', 'package', 'description')


def download_queue_path():
    return data_directory() / 'download-queue.json'

STYLES = stylesheet(colors())
DOWNLOAD_SUMMARY_LIMIT = 56


def compact_result_summary(message, limit=DOWNLOAD_SUMMARY_LIMIT):
    text = ' '.join(str(message or '').split())
    if not text:
        return ''
    head = text.split('；', 1)[0].strip()
    if len(head) > limit:
        prefix = head.split('：', 1)[0].strip()
        if len(prefix) >= 4:
            head = prefix
        if len(head) > limit:
            head = head[:limit - 1].rstrip() + '…'
    return head


def download_detail_text(part, message):
    full = ' '.join(str(message or '').split())
    summary = compact_result_summary(full)
    if not summary:
        return '', False
    text = part + ' · ' + ui_text(summary)
    more = full != summary
    if more:
        text += ' · ' + ui_text('详情见「消息」')
    return text, more


def format_stock_value(value):
    if value is None or value == '':
        return '—'
    try:
        number = int(str(value).replace(',', '').strip())
    except (TypeError, ValueError):
        return '—'
    return f'{number:,}' if number >= 0 else '—'


def format_price_value(value, symbol='¥'):
    if value is None or value == '':
        return '—'
    try:
        amount = Decimal(str(value).replace(',', '').strip())
    except (InvalidOperation, TypeError, ValueError):
        return '—'
    if not amount.is_finite() or amount < 0:
        return '—'
    prefix = symbol if isinstance(symbol, str) and symbol else '¥'
    return prefix + format(amount.normalize(), 'f')


def label(text, role=None):
    widget = QLabel(text)
    if role:
        widget.setObjectName(role)
    return widget


def card():
    return surface()


class BatchWorker(QThread):
    phase = Signal(int, str, str)
    progress_changed = Signal(float)
    result = Signal(int, object)
    completed = Signal(object)

    def __init__(self, ids: list[str], options: Options, parent=None, rows=None):
        super().__init__(parent)
        self.ids, self.options = ids, options
        self.rows = list(range(len(ids))) if rows is None else rows
        self.cancelled = BatchCancellation()
        self.log_context = new_context(feature='download')

    @contextual
    def run(self):
        log_event('INFO', 'download.batch_started', count=len(self.ids))
        published = {}
        def publish(index, result):
            published[index] = result
            self.result.emit(self.rows[index], result)
        try:
            results = download_batch(self.ids, self.options, self.cancelled,
                                     lambda index, status, title: self.phase.emit(self.rows[index], status, title),
                                     publish, api=NetworkApi(self.cancelled, use_cache=False),
                                     on_progress=self.progress_changed.emit)
        except Exception as exc:
            cancelled = isinstance(exc, Cancelled)
            if cancelled:
                log_event('INFO', 'download.batch_cancelled')
                message = ui_text('任务已取消；已保存的完整文件保留')
            else:
                record_error(exc, 'download.batch_failed', stage='batch')
                message = ui_message('批次处理失败（{0}）；已保存的完整文件保留，错误详情已记录到日志。', type(exc).__name__)
            results = []
            for index, part in enumerate(self.ids):
                result = published.get(index) or Result(part, '')
                result.status = '部分完成' if result.files else '已取消' if cancelled else '失败'
                result.message = '；'.join(filter(None, (result.message, message)))
                result.pending_formats.clear()
                result.export_errors.append(str(message))
                results.append(result)
                publish(index, result)
        log_event('INFO', 'download.batch_completed', count=len(results), cancelled=self.cancelled.is_set())
        self.completed.emit(results)


class LibraryImportWorker(QThread):
    completed = Signal(object, str)

    def __init__(self, options, parent):
        super().__init__(parent)
        self.options = options
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='library_import')

    @contextual
    def run(self):
        def check_cancelled():
            if self.cancelled.is_set():
                raise Cancelled()
        try:
            result = import_existing_libraries(self.options, check_cancelled)
        except Cancelled:
            self.completed.emit(None, ui_text('导入已取消，已完成的文件保留'))
        except Exception as exc:
            record_error(exc, 'export.existing_import_failed', stage='import')
            self.completed.emit(None, ui_text('导入已有库失败：') + str(exc))
        else:
            self.completed.emit(result, '')


class ComponentInfoWorker(QThread):
    loaded = Signal(int, str, object, str)

    def __init__(self, ids, revision, parent=None):
        super().__init__(parent)
        self.ids, self.revision = ids, revision
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='component_lookup', revision=revision)

    @contextual
    def run(self):
        remaining = iter(self.ids)
        lock = threading.Lock()

        def query_parts():
            api = None
            while not self.cancelled.is_set():
                with lock:
                    part = next(remaining, None)
                if part is None:
                    return
                try:
                    if api is None:
                        api = NetworkApi(self.cancelled)
                    info = get_component_metadata(part, api)
                    if not self.cancelled.is_set():
                        self.loaded.emit(self.revision, part, info, '')
                except Cancelled:
                    return
                except Exception as exc:
                    if not self.cancelled.is_set():
                        record_error(exc, 'component.lookup_failed', part=safe_part(part))
                        self.loaded.emit(self.revision, part, {}, str(exc))

        with ThreadPoolExecutor(max_workers=3, thread_name_prefix='component-info') as pool:
            tasks = [submit_logged(pool, query_parts) for _ in range(min(3, len(self.ids)))]
            for task in tasks:
                task.result()


class PreviewPage(WebViewPage):
    state = Signal(int, str, str)
    scanDismissed = Signal()

    def javaScriptConsoleMessage(self, level, message, line, source):
        if message == 'LCSC3D_SCAN_DISMISSED:3d':
            self.scanDismissed.emit()
        elif message.startswith('LCSC3D_GRAPHICS:'):
            try:
                data = json.loads(message.removeprefix('LCSC3D_GRAPHICS:'))
                with log_context(getattr(self, 'diagnostic_context', {})):
                    log_event('INFO', 'preview.graphics_environment',
                              **{'graphics_' + key: data[key][:160] for key in ('vendor', 'renderer', 'version')
                                 if isinstance(data.get(key), str)})
            except (ValueError, TypeError, AttributeError) as exc:
                record_error(exc, 'preview.graphics_metadata_failed', level='WARNING')
        elif message.startswith('LCSC3D_GRAPHICS_ERROR:'):
            try:
                data = json.loads(message.removeprefix('LCSC3D_GRAPHICS_ERROR:'))
                with log_context(getattr(self, 'diagnostic_context', {})):
                    log_event('ERROR', 'preview.webgl_context_failed', viewer='3d',
                              vendor=str(data.get('vendor', ''))[:16], device=str(data.get('device', ''))[:16],
                              detail=str(data.get('detail', ''))[:120])
            except (ValueError, TypeError, AttributeError) as exc:
                record_error(exc, 'preview.graphics_error_metadata_failed', level='WARNING')
        elif message.startswith('LCSC3D_STATE:'):
            try:
                info = json.loads(message[len('LCSC3D_STATE:'):])
                with log_context(getattr(self, 'diagnostic_context', {})):
                    if info.get('status') == 'error':
                        log_event('ERROR', 'preview.render_failed', viewer='3d',
                                  reason=info.get('diagnostic') if info.get('diagnostic') in
                                  ('webgl_unavailable', 'shader_compile', 'program_link', 'mesh_upload', 'context_lost', 'model_load', 'initialization') else 'renderer_error')
                self.state.emit(int(info['token']), info['status'], info['message'])
            except (ValueError, KeyError) as exc:
                record_error(exc, 'preview.state_parse_failed', viewer='3d')
        elif 'faild to initial webgl' in message.lower():
            log_event('ERROR', 'preview.webgl_initialization_failed', viewer='3d', script_line=line)
            self.state.emit(-1, 'error', ui_text('显卡未能初始化在线预览，可打开商城页面查看'))
        elif getattr(level, 'value', 0) >= 1:
            from lcsc3d.core.app_logging import log_script_error
            with log_context(getattr(self, 'diagnostic_context', {})):
                log_script_error(level, message, line, '3d')


class LibraryPreviewWorker(QThread):
    loaded = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, part, parent=None, *, split_symbols=False):
        super().__init__(parent)
        self.part = part
        self.cancelled = threading.Event()
        self.split_symbols = bool(split_symbols)
        self.log_context = new_context(feature='preview', part=safe_part(part), viewer='library')

    @contextual
    def run(self):
        try:
            log_event('DEBUG', 'preview.library_load_started')
            api = NetworkApi(self.cancelled)
            data = api.get_svg_data_of_component(self.part)
            api.check_cancelled()
            preview = build_library_preview(data, self.part)
            from lcsc3d.eda.symbol_split import (apply_pin_name_overrides, load_pin_names,
                                                 single_symbol_preview)
            pin_names = load_pin_names(self.part)
            if self.split_symbols or pin_names:
                try:
                    cad = api.get_cad_data_of_component(self.part)
                    api.check_cancelled()
                    component = parse_component(cad, self.part, api.check_cancelled, domains=('symbol',))
                    groups = split_groups_for_component(self.part, component) if self.split_symbols else []
                    if pin_names:
                        component = apply_pin_name_overrides(component, pin_names)
                    if groups:
                        units = split_preview_symbols(component, groups)
                    elif pin_names:
                        single = single_symbol_preview(component)
                        units = [(preview.title, single[0], single[1])] if single else []
                    else:
                        units = []
                    if units:
                        preview = LibraryPreview(preview.title,
                                                 tuple(VectorPreview(svg, name or preview.title, count)
                                                       for name, count, svg in units),
                                                 preview.footprint, preview.source_url,
                                                 split_applied=bool(groups))
                        if groups:
                            log_event('INFO', 'preview.symbol_split_applied', units=len(units),
                                      pin_names=len(pin_names))
                        else:
                            log_event('INFO', 'preview.pin_names_applied', pin_names=len(pin_names))
                except Cancelled:
                    raise
                except Exception as exc:
                    record_error(exc, 'preview.symbol_split_failed', level='WARNING')
            api.check_cancelled()
            self.loaded.emit(self.part, preview)
            log_event('DEBUG', 'preview.library_load_completed', symbol_count=len(preview.symbols))
        except Cancelled:
            log_event('INFO', 'preview.library_load_cancelled')
        except Exception as exc:
            record_error(exc, 'preview.library_load_failed')
            self.failed.emit(self.part, str(exc))


class FootprintCheckWorker(QThread):
    loaded = Signal(str, object, str)
    progress = Signal(str, int)

    def __init__(self, part, parent=None):
        super().__init__(parent)
        self.part = part
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='preview', part=safe_part(part), viewer='footprint_check')

    @contextual
    def run(self):
        try:
            log_event('DEBUG', 'footprint.check_started')
            self.progress.emit(self.part, 8)
            api = NetworkApi(self.cancelled)
            data = api.get_cad_data_of_component(self.part)
            self.progress.emit(self.part, 45)
            api.check_cancelled()
            self.progress.emit(self.part, 55)
            component = parse_component(data, self.part, api.check_cancelled, domains=('symbol', 'footprint'))
            self.progress.emit(self.part, 78)
            api.check_cancelled()
            report = check_footprint(component, baseline=load_baseline(self.part))
            self.progress.emit(self.part, 95)
            log_event('INFO' if report.passed else 'WARNING', 'footprint.preview_check_completed',
                      family=report.family, pads=report.pad_count, pins=report.pin_count,
                      errors=report.errors, warnings=report.warnings,
                      codes=[finding.code for finding in report.findings if finding.severity != 'info'])
            self.loaded.emit(self.part, report.to_dict(), '')
        except Cancelled:
            log_event('INFO', 'footprint.check_cancelled')
        except Exception as exc:
            if not self.cancelled.is_set():
                record_error(exc, 'footprint.check_failed')
                self.loaded.emit(self.part, None, str(exc))


class ModelCheckWorker(QThread):
    loaded = Signal(str, object, str)

    def __init__(self, part, refresh=False, parent=None):
        super().__init__(parent)
        self.part, self.refresh = part, refresh
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='preview', part=safe_part(part), viewer='model_check')

    @contextual
    def run(self):
        try:
            log_event('DEBUG', 'model.check_started', refresh=self.refresh)
            api = NetworkApi(self.cancelled, use_cache=not self.refresh)
            data = component_data_for(api, self.part)
            api.check_cancelled()
            component = parse_component(data, self.part, api.check_cancelled, domains=('symbol', 'footprint'))
            api.check_cancelled()
            reference = model_reference(data)
            obj_text, obj_error, model_name = None, '', ''
            if reference is not None:
                model_name = reference.name
                try:
                    obj_text = api.get_raw_3d_model_obj(reference.uuid)
                    api.check_cancelled()
                    if not obj_text:
                        obj_error = ui_text('立创 EDA 库没有可预览的 OBJ 模型')
                except Cancelled:
                    raise
                except Exception as exc:
                    record_error(exc, 'model.obj_fetch_failed', level='WARNING')
                    obj_error = str(exc) if isinstance(exc, DownloadError) else ui_text('立创 EDA 3D 模型获取失败')
            report = check_model(component, obj_text, model_name=model_name, obj_error=obj_error,
                                 baseline=load_baseline(self.part))
            payload = report.to_dict()
            log_event('INFO' if report.passed else 'WARNING', 'model.check_completed',
                      state=report.state, errors=report.errors, warnings=report.warnings,
                      codes=[finding.code for finding in report.findings if finding.severity != 'info'])
            self.loaded.emit(self.part, payload, '')
        except Cancelled:
            log_event('INFO', 'model.check_cancelled')
        except Exception as exc:
            if not self.cancelled.is_set():
                record_error(exc, 'model.check_failed')
                self.loaded.emit(self.part, None, str(exc))


class AIReviewWorker(QThread):
    completed = Signal(str, str, str)

    def __init__(self, part, preferences, messages, parent=None):
        super().__init__(parent)
        self.part, self.preferences, self.messages = part, preferences, messages
        self.log_context = new_context(feature='ai_review', part=safe_part(part))

    @contextual
    def run(self):
        try:
            text = ai_chat(self.preferences, self.messages, max_tokens=1200, timeout=90)
        except AIServiceError as exc:
            kind = getattr(exc, 'service_kind', '')
            log_event('WARNING', 'ai.review_failed', code=getattr(exc, 'ai_code', 'ai_error'),
                      service=kind, model=self.preferences.ai_model)
            self.completed.emit(self.part, '', str(exc))
        except Exception as exc:
            record_error(exc, 'ai.review_failed_unexpected')
            self.completed.emit(self.part, '', str(ui_text('AI 复核失败：') + type(exc).__name__))
        else:
            log_event('INFO', 'ai.review_completed', model=self.preferences.ai_model, chars=len(text))
            self.completed.emit(self.part, text, '')


class ModelPreviewWorker(QThread):
    loaded = Signal(str, int, object)
    failed = Signal(str, int, str)

    def __init__(self, part, revision, refresh=False, parent=None):
        super().__init__(parent)
        self.part, self.revision, self.refresh = part, revision, refresh
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='preview', part=safe_part(part), viewer='3d', revision=revision)

    @contextual
    def run(self):
        try:
            log_event('DEBUG', 'preview.model_load_started', refresh=self.refresh)
            api = NetworkApi(self.cancelled, use_cache=not self.refresh)
            model = model_reference(component_data_for(api, self.part))
            if model is None:
                raise ValueError(ui_text('立创商城未提供该器件的 3D 模型，无法预览或校对'))
            raw = api.get_raw_3d_model_obj(model.uuid)
            if not raw:
                raise ValueError(ui_text('官方库没有可预览的 3D 模型文件'))
            mesh = read_obj(raw, api.check_cancelled, packed=True)
            api.check_cancelled()
            payload = mesh.preview_transfer(api.check_cancelled)
            del mesh, raw
            self.loaded.emit(self.part, self.revision, payload)
            log_event('DEBUG', 'preview.model_load_completed')
        except Cancelled:
            log_event('INFO', 'preview.model_load_cancelled')
        except Exception as exc:
            if not self.cancelled.is_set():
                record_error(exc, 'preview.model_load_failed')
                self.failed.emit(self.part, self.revision, str(exc))


class MainWindow(FramelessMainWindow):
    batch_done = Signal()
    preview_changed = Signal(str)

    def __init__(self, settings_enabled=True, *, update_source=None):
        super().__init__()
        self.update_source = update_source
        self.setWindowTitle(ui_text('LC-Lib Conversion Tools（本地更新测试）') if update_source is not None else APP_NAME)
        self.resize(1380, 880)
        available = self.screen().availableGeometry()
        # A minimum larger than the screen prevents Qt from honoring the
        # native maximized work area. The content remains scrollable below it.
        self.setMinimumSize(min(1060, available.width()), min(740, available.height()))
        self.setWindowIcon(QIcon(str(ROOT / 'assets' / 'app.ico')))
        self.settings_enabled = settings_enabled
        self.preferences = Preferences()
        self.settings_dialog = None
        self.messages_page = None
        self.export_targets = {**dict.fromkeys(APPEND_TEXT_KEYS, ''), 'keep_individual': False}
        self.kicad_export_targets = {**dict.fromkeys(KICAD_APPEND_TEXT_KEYS, ''), 'keep_individual': False}
        self._normal_library_formats = None
        self._normal_kicad_library_formats = None
        self.worker = None
        self.batch_running = False
        self.progress_cancelled = False
        self._splitter_ready = False
        self.batch_ids = []
        self.ids = []
        self.purchase_quantities = {}
        self.purchase_rules = {}
        self.purchase_rule_sources = {}
        self.results = {}
        self.component_info = {}
        self.info_rows = {}
        self.info_revision = 0
        self.info_worker = None
        self.info_pending = None
        self.current_preview = ''
        self.preview_state = 'empty'
        self.preview_mode = 'symbol'
        self.current_3d = ''
        self.web_revision = 0
        self.viewer_started = False
        self.viewer_page_loads = 0
        self.viewer_ready = False
        self.viewer_displayed_revision = None
        self.viewer_mesh_revision = None
        self.web_model = None
        self.web_error = ''
        self.model_worker = None
        self.model_pending = None
        self.web_state = ('empty', '')
        self.library_cache = OrderedDict()
        self.library_worker = None
        self.library_pending = None
        self.footprint_cache = OrderedDict()
        self.footprint_worker = None
        self.footprint_pending = None
        self.footprint_scan_armed = ''
        self.footprint_scan_shown_for = ''
        self.footprint_scan_dismissed_for = ''
        self.footprint_scan_manual = False
        self.footprint_displayed_part = ''
        self.footprint_loading_part = ''
        self.footprint_manual_pending = ''
        self.model_check_cache = OrderedDict()
        self.model_check_worker = None
        self.model_check_pending = None
        self.model_check_ready_for = ''
        self.model_scan_shown_for = ''
        self.model_scan_dismissed_for = ''
        self.model_scan_manual = False
        self.model_scan_request = None
        self.model_scan_result = None
        self.model_scan_shown = False
        self.ai_review_worker = None
        self.datasheet_dialog = None
        self.merge_dialog = None
        self.pdf_worker = None
        self.pdf_pending = None
        self.pdf_revision = 0
        self.symbol_unit_part = ''
        self.symbol_split_multipart = False
        self.symbol_split_dialog = None
        self.web = None
        self.web_profile = WebViewProfile(self)
        self.web_profile.setHttpCacheMaximumSize(8 * 1024 * 1024)
        self.close_when_finished = False
        self.update_dialog = None
        self.startup_update_check = None
        self.startup_update_attempted = False
        self.startup_update_outcome = None
        self.startup_update_timer = QTimer(self)
        self.startup_update_timer.setSingleShot(True)
        self.startup_update_timer.timeout.connect(self.check_startup_update)
        self.export_layout_timer = QTimer(self)
        self.export_layout_timer.setSingleShot(True)
        self.export_layout_timer.timeout.connect(self.adjust_export_layout)
        self.queue_save_timer = QTimer(self)
        self.queue_save_timer.setSingleShot(True)
        self.queue_save_timer.setInterval(250)
        self.queue_save_timer.timeout.connect(self.save_download_queue)
        self.progress_idle_timer = QTimer(self)
        self.progress_idle_timer.setSingleShot(True)
        self.progress_idle_timer.setInterval(1500)
        self.progress_idle_timer.timeout.connect(self.fade_completed_progress)
        self.favorites_dialog = None
        self.retired_stores = []
        self.account_menu = None
        self.close_overlay = None
        self.welcome_about_seen = True
        self.welcome_about_count = 0
        self._welcome_checked = False
        self._cadence_name_auto = True
        self._updating_cadence_name = False
        self.tray_icon = None
        self.tray_menu = None
        self.tray_show_action = None
        self.tray_settings_action = None
        self.tray_quit_action = None
        self._tray_message_shown = False
        self._setup_ui()
        self._setup_preview()
        theme_manager().changed.connect(self.refresh_appearance)
        self.setMinimumHeight(min(available.height(), max(self.minimumHeight(), self.minimumSizeHint().height())))
        self._restore_settings()
        if self.settings_enabled:
            self.restore_download_queue()
            self.deliver_official_announcement()
            QTimer.singleShot(0, lambda: self.ensure_store(deferred=True))

    def _setup_ui(self):
        canvas = QWidget()
        canvas.setObjectName('canvas')
        # Large interface fonts can exceed a small screen; keep every control
        # reachable without forcing the top-level window off screen.
        self.content_scroll = QScrollArea()
        self.content_scroll.setFrameShape(QFrame.NoFrame)
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setWidget(canvas)
        shell = QWidget()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        brand = QWidget()
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(6)
        self.brand_logo = BrandLogo(compact=True)
        self.brand_title = label(APP_NAME, 'titleBrand')
        self.brand_tagline = label('Design By Insight, Not Hindsight', 'titleTagline')
        brand_layout.addWidget(self.brand_logo)
        brand_layout.addWidget(self.brand_title)
        brand_layout.addWidget(self.brand_tagline, 0, Qt.AlignVCenter)
        brand.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.theme_button = IconButton('', 'moon', role='titleIcon')
        self.theme_button.setMinimumSize(28, 28)
        self.theme_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.theme_button.clicked.connect(self.toggle_theme)
        self.account_button = IconButton(ui_text('账号登录'), 'user')
        self.account_button.setProperty('titleAction', True)
        self.account_button.clicked.connect(self.open_account)
        self.title_bar = TitleBar(self, self.account_button,
                                  theme_toggle=self.theme_button, brand=brand)
        self.refresh_theme_toggle()
        shell_layout.addWidget(self.title_bar)
        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        self.navigation = QFrame()
        self.navigation.setObjectName('navigation')
        self.navigation.setFixedWidth(44)
        nav = QVBoxLayout(self.navigation)
        nav.setContentsMargins(4, 8, 4, 10)
        nav.setSpacing(4)

        def nav_button(text, symbol):
            button = IconButton('', symbol, role='navButton')
            button.setProperty('collapsed', True)
            button.setAccessibleName(text)
            button.setToolTip(text)
            return button

        self.workspace_button = nav_button('工作台', 'workspace')
        self.workspace_button.setCheckable(True)
        self.workspace_button.setChecked(True)
        self.workspace_button.clicked.connect(lambda: self._page_host.present(self.content_scroll, navigation=True))
        self.market_button = nav_button('立创商城', 'store')
        self.market_button.clicked.connect(self.open_favorites)
        nav.addWidget(self.workspace_button)
        nav.addWidget(self.market_button)
        self.messages_button = nav_button('消息', 'messages')
        self.messages_button.clicked.connect(self.open_messages)
        self.settings_button = nav_button('设置', 'settings')
        self.settings_button.clicked.connect(self.open_settings)
        nav.addWidget(self.messages_button)
        nav.addWidget(self.settings_button)
        nav.addStretch()
        body_layout.addWidget(self.navigation)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        self._page_host = PageHost(self, self.content_scroll)
        self._page_host.changed.connect(self.page_changed)
        right_layout.addWidget(self._page_host, 1)
        body_layout.addWidget(right, 1)
        shell_layout.addWidget(body, 1)
        self.setCentralWidget(shell)
        self.notifications = NotificationCenter(shell, top_inset=self.title_bar)
        self.notifications.history.changed.connect(self._sync_message_badge)
        for button in (self.workspace_button, self.market_button, self.messages_button, self.settings_button):
            button.setCheckable(True)
        self.page_changed(self.content_scroll)
        self._sync_message_badge()
        layout = QVBoxLayout(canvas)
        layout.setContentsMargins(24, 12, 24, 10)
        layout.setSpacing(12)

        splitter = self.workspace_splitter = ColumnSplitter(0.55)
        # Wrapped preview captions must not force QScrollArea to allocate the
        # splitter's preferred height. Reserve only its actual child minimums.
        splitter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        left_column = QWidget()
        left_layout = QVBoxLayout(left_column)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        input_card, input_layout = card()
        self.input_card = input_card
        input_layout.setContentsMargins(16, 12, 16, 12)
        input_layout.setSpacing(6)
        self.input_header = QWidget()
        input_head = QHBoxLayout(self.input_header)
        input_head.setContentsMargins(0, 0, 0, 0)
        input_head.addWidget(label(ui_text('添加器件'), 'section'))
        self.input_info = label('', 'muted')
        self.input_info.setWordWrap(False)
        self.input_info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.input_info.hide()
        input_head.addWidget(self.input_info, 1)
        input_layout.addWidget(self.input_header)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText(ui_text('例如：C2040, C20197'))
        self.input.setFixedHeight(78)
        self.input.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.input.textChanged.connect(self.input_changed)
        input_row = QHBoxLayout()
        input_row.addWidget(self.input, 1)
        self.clear_button = QPushButton(ui_text('清空输入'))
        self.clear_button.setAutoDefault(False)
        self.clear_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.clear_button.clicked.connect(lambda: self.input.clear())
        self.queue_button = QPushButton(ui_text('载入列表'))
        self.queue_button.setObjectName('primary')
        self.queue_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.queue_button.clicked.connect(self.load_queue)
        input_buttons = QWidget()
        buttons_layout = QVBoxLayout(input_buttons)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(6)
        buttons_layout.addWidget(self.queue_button)
        buttons_layout.addStretch(1)
        buttons_layout.addWidget(self.clear_button)
        input_buttons.setFixedWidth(max(104, self.queue_button.sizeHint().width(), self.clear_button.sizeHint().width()))
        self.input_buttons = input_buttons
        input_row.addWidget(input_buttons, 0, Qt.AlignTop)
        input_layout.addLayout(input_row)
        input_layout.addStretch(1)
        left_layout.addWidget(input_card)

        output_card, output_layout = card()
        output_layout.setContentsMargins(16, 12, 16, 10)
        output_layout.setSpacing(8)
        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        path_row.addWidget(label(ui_text('导出路径'), 'section'))
        self.path_input = QLineEdit()
        self.path_input.setPlaceholderText(ui_text('选择资源保存目录'))
        path_row.addWidget(self.path_input, 1)
        self.browse_button = IconButton(ui_text('选择文件夹…'), 'folder')
        self.browse_button.clicked.connect(self.choose_folder)
        path_row.addWidget(self.browse_button)
        open_button = QPushButton(ui_text('打开目录'))
        open_button.clicked.connect(self.open_output)
        path_row.addWidget(open_button)
        path_row.addSpacing(4)
        self.start_button = IconButton(ui_text('开始下载'), 'download', role='primary')
        self.start_button.setMinimumWidth(112)
        self.start_button.clicked.connect(self.toggle_batch)
        path_row.addWidget(self.start_button)
        output_layout.addLayout(path_row)

        options_grid = QGridLayout()
        options_grid.setContentsMargins(0, 0, 0, 0)
        options_grid.setHorizontalSpacing(10)
        options_grid.setVerticalSpacing(7)
        options_grid.setColumnMinimumWidth(0, 58)
        options_grid.setColumnStretch(1, 1)

        def option_toggle(text, checked=False):
            widget = QCheckBox(text)
            widget.setObjectName('optionToggle')
            widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            widget.setChecked(checked)
            return widget

        def row_layout(spacing=6, parent=None):
            row = QHBoxLayout(parent)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(spacing)
            return row

        self.export_target_box = QComboBox()
        self.export_target_box.setAccessibleName(ui_text('导出到'))
        self.export_target_box.addItem('Altium Designer', 'ad')
        self.export_target_box.addItem('KiCad', 'kicad')
        self.export_target_box.addItem('Cadence', 'cadence')
        self.export_target_box.fit_content_width(minimum=126, maximum=176)
        target_row = row_layout(8)
        target_row.addWidget(self.export_target_box, 0, Qt.AlignVCenter)
        target_row.addSpacing(8)
        self.split_symbol_box = option_toggle(ui_text('符号拆分'))
        target_row.addWidget(self.split_symbol_box, 0, Qt.AlignVCenter)
        self.split_symbol_edit_button = QPushButton(ui_text('编辑分组…'))
        self.split_symbol_edit_button.setObjectName('compactButton')
        self.split_symbol_edit_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.split_symbol_edit_button.clicked.connect(self.edit_symbol_split)
        target_row.addWidget(self.split_symbol_edit_button, 0, Qt.AlignVCenter)
        target_row.addStretch(1)
        options_grid.addWidget(label(ui_text('导出到'), 'exportLabel'), 0, 0, Qt.AlignVCenter)
        options_grid.addLayout(target_row, 0, 1)

        self.step_box = option_toggle('STEP', True)
        self.obj_box = option_toggle('OBJ')
        self.pdf_box = option_toggle(ui_text('PDF 数据手册'))
        self.bom_box = option_toggle(ui_text('BOM（Excel）'))
        self.strip_logo_box = option_toggle(ui_text('去除 STEP Logo'), True)
        content_row = row_layout()
        for widget in (self.step_box, self.obj_box, self.pdf_box, self.bom_box, self.strip_logo_box):
            content_row.addWidget(widget, 0, Qt.AlignVCenter)
        content_row.addStretch(1)
        options_grid.addWidget(label(ui_text('下载内容'), 'exportLabel'), 1, 0, Qt.AlignVCenter)
        options_grid.addLayout(content_row, 1, 1)

        self.ad_format_options = QWidget()
        ad_row = row_layout(parent=self.ad_format_options)
        self.schlib_box = option_toggle('SchLib')
        self.pcblib_box = option_toggle('PcbLib')
        for widget in (self.schlib_box, self.pcblib_box):
            ad_row.addWidget(widget, 0, Qt.AlignVCenter)
        ad_row.addSpacing(6)
        ad_row.addWidget(label(ui_text('库模式'), 'muted'), 0, Qt.AlignVCenter)
        self.lib_merge_box = option_toggle(ui_text('合并'))
        self.lib_append_box = option_toggle(ui_text('追加'))
        ad_row.addWidget(self.lib_merge_box, 0, Qt.AlignVCenter)
        ad_row.addWidget(self.lib_append_box, 0, Qt.AlignVCenter)
        ad_row.addStretch()

        self.kicad_options = QWidget()
        kicad_layout = QVBoxLayout(self.kicad_options)
        kicad_layout.setContentsMargins(0, 0, 0, 0)
        kicad_layout.setSpacing(6)
        kicad_row = row_layout()
        self.kicad_symbol_box = option_toggle(ui_text('符号库'))
        self.kicad_footprint_box = option_toggle(ui_text('封装库'))
        self.kicad_merge_symbol_box = option_toggle(ui_text('合并符号库'))
        self.kicad_merge_footprint_box = option_toggle(ui_text('合并封装库'))
        self.kicad_symbol_name_input = QLineEdit('LC-Lib Conversion Tools')
        self.kicad_footprint_name_input = QLineEdit('LC-Lib Conversion Tools')
        self.keep_kicad_symbol_box = option_toggle(ui_text('独立导出器件'))
        self.keep_kicad_footprint_box = option_toggle(ui_text('独立导出器件'))
        for box in (self.kicad_symbol_box, self.kicad_footprint_box):
            kicad_row.addWidget(box, 0, Qt.AlignVCenter)
            box.toggled.connect(self.update_merge_controls)
        kicad_row.addSpacing(6)
        kicad_row.addWidget(label(ui_text('库模式'), 'muted'), 0, Qt.AlignVCenter)
        self.kicad_lib_merge_box = option_toggle(ui_text('合并'))
        self.kicad_lib_merge_box.toggled.connect(self.change_kicad_merge_mode)
        kicad_row.addWidget(self.kicad_lib_merge_box, 0, Qt.AlignVCenter)
        self.kicad_lib_append_box = option_toggle(ui_text('追加'))
        self.kicad_lib_append_box.toggled.connect(lambda checked: self.change_kicad_library_mode('append', checked))
        self.kicad_lib_append_box.clicked.connect(self.append_clicked)
        kicad_row.addWidget(self.kicad_lib_append_box, 0, Qt.AlignVCenter)
        kicad_row.addSpacing(6)
        kicad_row.addWidget(label(ui_text('引脚电气类型'), 'muted'), 0, Qt.AlignVCenter)
        self.kicad_electrical_box = QComboBox()
        self.kicad_electrical_box.setAccessibleName(ui_text('引脚电气类型'))
        self.kicad_electrical_box.addItem(ui_text('跟随源数据'), 'source')
        for title, value in ELECTRICAL_TYPES:
            self.kicad_electrical_box.addItem(ui_text(title), value)
        self.kicad_electrical_box.fit_content_width(minimum=120, maximum=210)
        kicad_row.addWidget(self.kicad_electrical_box, 0, Qt.AlignVCenter)
        kicad_row.addStretch()
        kicad_layout.addLayout(kicad_row)
        self.kicad_merge_options = QFrame()
        self.kicad_merge_options.setObjectName('secondaryPanel')
        kicad_merge_layout = QVBoxLayout(self.kicad_merge_options)
        kicad_merge_layout.setContentsMargins(10, 8, 10, 8)
        kicad_merge_layout.setSpacing(6)
        for box, name, suffix, keep in (
            (self.kicad_merge_symbol_box, self.kicad_symbol_name_input, '.kicad_sym', self.keep_kicad_symbol_box),
            (self.kicad_merge_footprint_box, self.kicad_footprint_name_input, '.pretty', self.keep_kicad_footprint_box)):
            row = row_layout()
            row.addWidget(box, 0, Qt.AlignVCenter)
            name.setAccessibleName(ui_text('合并 ') + suffix + ui_text(' 名称'))
            name.setPlaceholderText(ui_text('合并库名称'))
            name.setMaximumWidth(260)
            row.addWidget(name, 1, Qt.AlignVCenter)
            row.addWidget(label(suffix, 'muted'), 0, Qt.AlignVCenter)
            row.addWidget(keep, 0, Qt.AlignVCenter)
            row.addStretch()
            kicad_merge_layout.addLayout(row)
            box.toggled.connect(self.update_merge_controls)
        kicad_hint = label(ui_text('未勾选独立导出器件时，3D 文件集中到“符号库名称_3D”文件夹；仅合并封装库时跟随其名称。'), 'muted')
        kicad_hint.setWordWrap(True)
        kicad_merge_layout.addWidget(kicad_hint)
        kicad_layout.addWidget(self.kicad_merge_options)

        self.cadence_options = QWidget()
        cadence_layout = QVBoxLayout(self.cadence_options)
        cadence_layout.setContentsMargins(0, 0, 0, 0)
        cadence_layout.setSpacing(6)
        cadence_row = row_layout()
        self.cadence_symbol_box = option_toggle(ui_text('OrCAD 符号库'))
        self.cadence_footprint_box = option_toggle(ui_text('Allegro 封装库'))
        for box in (self.cadence_symbol_box, self.cadence_footprint_box):
            cadence_row.addWidget(box, 0, Qt.AlignVCenter)
            box.toggled.connect(self.update_merge_controls)
        cadence_row.addStretch()
        cadence_layout.addLayout(cadence_row)
        self.cadence_panel = QFrame()
        self.cadence_panel.setObjectName('secondaryPanel')
        cadence_panel_layout = QVBoxLayout(self.cadence_panel)
        cadence_panel_layout.setContentsMargins(10, 8, 10, 8)
        cadence_panel_layout.setSpacing(6)
        cadence_name_row = row_layout()
        cadence_name_row.addWidget(label(ui_text('库名称'), 'muted'), 0, Qt.AlignVCenter)
        self.cadence_name_input = QLineEdit('LC-Lib Conversion Tools')
        self.cadence_name_input.setAccessibleName(ui_text('Cadence 库名称'))
        self.cadence_name_input.setPlaceholderText(ui_text('Cadence 库名称'))
        self.cadence_name_input.setToolTip(ui_text('默认使用当前物料名称；留空可恢复自动名称'))
        self.cadence_name_input.setMaximumWidth(260)
        self.cadence_name_input.textChanged.connect(self._cadence_name_changed)
        cadence_name_row.addWidget(self.cadence_name_input, 1, Qt.AlignVCenter)
        cadence_name_row.addWidget(label('.olb', 'muted'), 0, Qt.AlignVCenter)
        cadence_name_row.addStretch()
        cadence_panel_layout.addLayout(cadence_name_row)
        cadence_version_row = row_layout()
        cadence_version_row.addWidget(label(ui_text('Cadence 版本'), 'muted'), 0, Qt.AlignVCenter)
        self.cadence_version_box = QComboBox()
        self.cadence_version_box.setAccessibleName(ui_text('Cadence 版本'))
        self.cadence_version_box.addItem(ui_text('自动'), '')
        self.cadence_version_box.fit_content_width(minimum=130, maximum=230)
        cadence_version_row.addWidget(self.cadence_version_box, 0, Qt.AlignVCenter)
        cadence_version_row.addStretch()
        cadence_panel_layout.addLayout(cadence_version_row)
        cadence_layout.addWidget(self.cadence_panel)

        self.model_options = QWidget()
        model_row = row_layout(parent=self.model_options)
        self.bind_3d_box = option_toggle(ui_text('封装关联 3D 模型'), True)
        model_row.addWidget(self.bind_3d_box, 0, Qt.AlignVCenter)
        self.ad_3d_layer_options = QWidget()
        ad_model_row = row_layout(parent=self.ad_3d_layer_options)
        ad_model_row.addWidget(label(ui_text('3D 模型机械层'), 'muted'), 0, Qt.AlignVCenter)
        self.ad_3d_layer_box = QComboBox()
        self.ad_3d_layer_box.setAccessibleName(ui_text('3D 模型机械层'))
        for layer in MODEL_LAYERS:
            self.ad_3d_layer_box.addItem(f'Mechanical {layer}', layer)
        self.ad_3d_layer_box.fit_content_width(minimum=104, maximum=160)
        ad_model_row.addWidget(self.ad_3d_layer_box, 0, Qt.AlignVCenter)
        model_row.addWidget(self.ad_3d_layer_options, 0, Qt.AlignVCenter)
        self.kicad_3d_mode_box = QComboBox()
        self.kicad_3d_mode_box.setAccessibleName(ui_text('KiCad 模型兼容模式'))
        self.kicad_3d_mode_box.addItem(ui_text('KiCad 9/10 · 内嵌模型'), 'embedded')
        self.kicad_3d_mode_box.addItem(ui_text('KiCad 8 · 外部模型'), 'external')
        self.kicad_3d_mode_box.fit_content_width(minimum=120, maximum=220)
        model_row.addWidget(self.kicad_3d_mode_box, 0, Qt.AlignVCenter)
        model_row.addStretch(1)
        self.model_options_label = label(ui_text('模型'), 'exportLabel')
        self.bind_3d_box.toggled.connect(self.update_merge_controls)
        self.export_target_box.currentIndexChanged.connect(self.export_target_changed)

        self.merge_schlib_box = option_toggle(ui_text('合并 .SchLib'))
        self.merge_pcblib_box = option_toggle(ui_text('合并 .PcbLib'))
        self.schlib_name_input = QLineEdit('LC-Lib Conversion Tools')
        self.pcblib_name_input = QLineEdit('LC-Lib Conversion Tools')
        self.keep_schlib_box = option_toggle(ui_text('独立导出器件'))
        self.keep_pcblib_box = option_toggle(ui_text('独立导出器件'))
        self.merge_options = QFrame()
        self.merge_options.setObjectName('secondaryPanel')
        merge_layout = QVBoxLayout(self.merge_options)
        merge_layout.setContentsMargins(10, 8, 10, 8)
        merge_layout.setSpacing(6)
        for box, name, format_box, suffix, keep in (
                (self.merge_schlib_box, self.schlib_name_input, self.schlib_box, '.SchLib', self.keep_schlib_box),
                (self.merge_pcblib_box, self.pcblib_name_input, self.pcblib_box, '.PcbLib', self.keep_pcblib_box)):
            row = row_layout()
            row.addWidget(box, 0, Qt.AlignVCenter)
            name.setPlaceholderText(ui_text('合并库名称'))
            name.setAccessibleName(ui_text('合并 ') + suffix + ui_text(' 名称'))
            name.setMaximumWidth(260)
            row.addWidget(name, 1, Qt.AlignVCenter)
            row.addWidget(label(suffix, 'muted'), 0, Qt.AlignVCenter)
            row.addWidget(keep, 0, Qt.AlignVCenter)
            row.addStretch()
            merge_layout.addLayout(row)
            box.toggled.connect(self.update_merge_controls)
            format_box.toggled.connect(self.update_merge_controls)
        model_hint = label(ui_text('未勾选独立导出器件时，3D 文件集中到“SchLib 名称_3D”文件夹；仅合并 PcbLib 时跟随其名称。'), 'muted')
        model_hint.setWordWrap(True)
        merge_layout.addWidget(model_hint)
        self.append_options = QFrame()
        self.append_options.setObjectName('secondaryPanel')
        targets_row = QHBoxLayout(self.append_options)
        targets_row.setSpacing(8)
        targets_row.setContentsMargins(10, 8, 10, 8)
        self.targets_summary = label('', 'muted')
        self.targets_summary.setWordWrap(True)
        targets_row.addWidget(self.targets_summary, 1, Qt.AlignVCenter)
        self.append_configure_button = QPushButton(ui_text('配置追加…'))
        self.append_configure_button.setObjectName('compactButton')
        self.append_configure_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.append_configure_button.clicked.connect(self.configure_export_targets)
        targets_row.addWidget(self.append_configure_button, 0, Qt.AlignVCenter)
        library_options = QWidget()
        self.library_options = library_options
        library_layout = QVBoxLayout(library_options)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_layout.setSpacing(6)
        # Both target pages stay in the stack so its size hint is the taller
        # of the two: switching export target never resizes the canvas above.
        self.ad_options_page = QWidget()
        ad_page_layout = QVBoxLayout(self.ad_options_page)
        ad_page_layout.setContentsMargins(0, 0, 0, 0)
        ad_page_layout.setSpacing(6)
        ad_page_layout.addWidget(self.ad_format_options)
        ad_page_layout.addWidget(self.merge_options)
        self.kicad_options_page = QWidget()
        kicad_page_layout = QVBoxLayout(self.kicad_options_page)
        kicad_page_layout.setContentsMargins(0, 0, 0, 0)
        kicad_page_layout.setSpacing(6)
        kicad_page_layout.addWidget(self.kicad_options)
        self.cadence_options_page = QWidget()
        cadence_page_layout = QVBoxLayout(self.cadence_options_page)
        cadence_page_layout.setContentsMargins(0, 0, 0, 0)
        cadence_page_layout.setSpacing(6)
        cadence_page_layout.addWidget(self.cadence_options)
        self.target_options_stack = QStackedWidget()
        self.target_options_stack.setObjectName('targetOptionsStack')
        self.target_options_stack.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.target_options_stack.addWidget(self.ad_options_page)
        self.target_options_stack.addWidget(self.kicad_options_page)
        self.target_options_stack.addWidget(self.cadence_options_page)
        library_layout.addWidget(self.target_options_stack)
        library_layout.addWidget(self.append_options)
        # Hidden stack pages are not polished until shown; polish them now so
        # their size hints are accurate before the first target switch.
        for page in (self.ad_options_page, self.kicad_options_page, self.cadence_options_page):
            page.ensurePolished()
            for child in page.findChildren(QWidget):
                child.ensurePolished()
        self.library_label = label(ui_text('元件库'), 'exportLabel')
        options_grid.addWidget(self.library_label, 2, 0, Qt.AlignTop)
        options_grid.addWidget(library_options, 2, 1)
        options_grid.addWidget(self.model_options_label, 3, 0, Qt.AlignVCenter)
        options_grid.addWidget(self.model_options, 3, 1)
        output_layout.addLayout(options_grid)

        self.lib_merge_box.toggled.connect(lambda checked: self.change_library_mode('merge', checked))
        self.lib_append_box.toggled.connect(lambda checked: self.change_library_mode('append', checked))
        self.pdf_box.toggled.connect(self.update_merge_controls)
        self.step_box.toggled.connect(self.update_merge_controls)
        self.obj_box.toggled.connect(self.update_merge_controls)
        self.lib_append_box.clicked.connect(self.append_clicked)
        self.update_merge_controls()
        self.export_card = output_card
        self.split_symbol_box.toggled.connect(self.symbol_split_toggled)

        self.progress_bar = SmoothProgressBar()
        self.progress_bar.setAccessibleName(ui_text('下载进度'))
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(8)
        self.run_status = label(ui_text('准备就绪'), 'muted')
        self.run_status.setWordWrap(True)
        self.progress_panel = QWidget()
        progress_layout = QHBoxLayout(self.progress_panel)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.setSpacing(8)
        self.progress_bar.setMinimumWidth(120)
        progress_layout.addWidget(self.progress_bar, 1)
        self.progress_percent = label('0%', 'muted')
        self.progress_percent.setMinimumWidth(42)
        self.progress_bar.valueChanged.connect(lambda value: self.progress_percent.setText(f'{value/100:.0f}%'))
        progress_layout.addWidget(self.progress_percent)
        self.progress_opacity = QGraphicsOpacityEffect(self.progress_panel)
        self.progress_opacity.setOpacity(0.0)
        self.progress_panel.setGraphicsEffect(self.progress_opacity)
        self.progress_fade = QPropertyAnimation(self.progress_opacity, b'opacity', self)
        self.progress_fade.setDuration(260)
        self.progress_fade.setEasingCurve(QEasingCurve.InOutCubic)
        progress_row = QHBoxLayout()
        progress_row.setSpacing(8)
        progress_row.addWidget(self.run_status, 2)
        progress_row.addWidget(self.progress_panel, 1)
        output_layout.addLayout(progress_row)

        list_card, list_layout = card()
        list_layout.setSpacing(8)
        list_head = QHBoxLayout()
        list_head.addWidget(label(ui_text('下载列表'), 'section'))
        list_head.addStretch()
        self.summary = label(ui_text('0 个器件'), 'badge')
        list_head.addWidget(self.summary)
        list_layout.addLayout(list_head)
        self.table = DownloadTable(0, 7)
        self.table.setObjectName('downloadTable')
        self.table.setHorizontalHeaderLabels([ui_text('下载'), ui_text('器件编号'), ui_text('型号 / 模型'),
                                              ui_text('品牌'), ui_text('库存'), ui_text('单价'), ui_text('结果')])
        for column in range(self.table.columnCount()):
            header_item = self.table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setTextAlignment(Qt.AlignCenter)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setMinimumHeight(180)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setMinimumSectionSize(44)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().sectionHandleDoubleClicked.connect(self.table.resizeColumnToContents)
        self.table.horizontalHeader().setSectionResizeMode(DOWNLOAD_COLUMN, QHeaderView.Fixed)
        self.table.setColumnWidth(DOWNLOAD_COLUMN, 46)
        self.table.setColumnWidth(PART_COLUMN, 84)
        self.table.setColumnWidth(MODEL_COLUMN, 136)
        self.table.setColumnWidth(BRAND_COLUMN, 96)
        self.table.setColumnWidth(STOCK_COLUMN, 64)
        self.table.setColumnWidth(PRICE_COLUMN, 84)
        self.table.setColumnWidth(RESULT_COLUMN, 100)
        self.table.currentCellChanged.connect(self.selection_changed)
        self.table.itemChanged.connect(self.download_selection_changed)
        self.table.checks_changed.connect(self.download_selection_changed)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.download_context_menu)
        list_layout.addWidget(self.table, 1)
        self.detail = label('', 'muted')
        self.detail.setWordWrap(True)
        self.detail.hide()
        list_actions = QHBoxLayout()
        self.select_all_button = QPushButton(ui_text('全选'))
        self.select_all_button.setEnabled(False)
        self.select_all_button.clicked.connect(self.select_all_downloads)
        list_actions.addWidget(self.select_all_button)
        self.invert_selection_button = QPushButton(ui_text('反选'))
        self.invert_selection_button.setEnabled(False)
        self.invert_selection_button.clicked.connect(self.invert_download_selection)
        list_actions.addWidget(self.invert_selection_button)
        self.remove_checked_button = QPushButton(ui_text('删除已勾选器件'))
        self.remove_checked_button.setProperty('variant', 'danger')
        self.remove_checked_button.setEnabled(False)
        self.remove_checked_button.clicked.connect(self.remove_checked_downloads)
        list_actions.addWidget(self.remove_checked_button)
        self.selection_summary = label(ui_text('已勾选 0 / 0'), 'muted')

        list_actions.addStretch()
        self.part_folder_button = QPushButton(ui_text('打开器件目录'))
        self.part_folder_button.clicked.connect(self.open_part_folder)
        self.part_folder_button.setEnabled(False)
        list_layout.insertLayout(1, list_actions)
        list_footer = QHBoxLayout()
        list_notes = QVBoxLayout()
        list_notes.setSpacing(2)
        list_notes.addWidget(self.detail)
        list_notes.addWidget(self.selection_summary)
        list_footer.addLayout(list_notes, 1)
        list_footer.addWidget(self.part_folder_button)
        list_layout.addLayout(list_footer)
        left_layout.addWidget(list_card, 1)
        splitter.addWidget(left_column)

        preview_card, preview_layout = card()
        self.preview_card = preview_card
        preview_layout.setSpacing(6)
        self.preview_header = QWidget()
        preview_header_layout = QVBoxLayout(self.preview_header)
        preview_header_layout.setContentsMargins(0, 0, 0, 0)
        preview_header_layout.setSpacing(4)
        self.preview_top_layout = QVBoxLayout()
        self.preview_top_layout.setSpacing(15)
        self.preview_head_widget = QWidget()
        preview_head = QHBoxLayout(self.preview_head_widget)
        preview_head.setContentsMargins(0, 0, 0, 0)
        preview_head.setSpacing(8)
        self.preview_title = label(ui_text('器件预览'), 'section')
        preview_head.addWidget(self.preview_title)
        preview_head.addStretch(1)
        self.check_panel = QWidget()
        self.check_panel.setObjectName('checkPanel')
        check_panel = QHBoxLayout(self.check_panel)
        check_panel.setContentsMargins(0, 0, 0, 0)
        check_panel.setSpacing(6)
        self.footprint_check_chip = CheckChip(ui_text('封装校对'))
        self.footprint_check_chip.setToolTip(ui_text('重新执行封装几何与 IPC 检查'))
        self.footprint_check_chip.activated.connect(self.recheck_footprint)
        self.footprint_check_chip.setVisible(False)
        check_panel.addWidget(self.footprint_check_chip, 0, Qt.AlignVCenter)
        self.model_check_chip = CheckChip(ui_text('3D 校对'))
        self.model_check_chip.setToolTip(ui_text('重新执行 3D 模型与封装一致性检查'))
        self.model_check_chip.activated.connect(self.recheck_model_check)
        self.model_check_chip.setVisible(False)
        check_panel.addWidget(self.model_check_chip, 0, Qt.AlignVCenter)
        self.datasheet_chip = CheckChip(ui_text('手册核对'))
        self.datasheet_chip.setToolTip(ui_text('打开 PDF 核对窗口并人工确认尺寸'))
        self.datasheet_chip.activated.connect(self.open_datasheet_baseline)
        self.datasheet_chip.setVisible(False)
        check_panel.addWidget(self.datasheet_chip, 0, Qt.AlignVCenter)
        self.ai_review_button = QPushButton(ui_text('AI 复核'))
        self.ai_review_button.setAutoDefault(False)
        self.ai_review_button.clicked.connect(self.start_ai_review)
        self.ai_review_button.hide()
        check_panel.addWidget(self.ai_review_button)
        preview_head.addWidget(self.check_panel, 0, Qt.AlignVCenter)
        self.preview_top_layout.addWidget(self.preview_head_widget)
        preview_modes = QHBoxLayout()
        self.preview_mode_group = QButtonGroup(self)
        self.preview_mode_buttons = {}
        for mode, text in (('symbol', ui_text('符号')), ('footprint', ui_text('封装')), ('3d', ui_text('3D 模型')),
                           ('photo', ui_text('商品图片')), ('pdf', ui_text('数据手册'))):
            button = QPushButton(text)
            button.setObjectName('previewMode')
            button.setCheckable(True)
            button.setChecked(mode == self.preview_mode)
            button.clicked.connect(lambda checked=False, choice=mode: self.set_preview_mode(choice))
            self.preview_mode_group.addButton(button)
            self.preview_mode_buttons[mode] = button
            preview_modes.addWidget(button)

        self.symbol_unit_box = QComboBox()
        self.symbol_unit_box.currentIndexChanged.connect(self.show_symbol_unit)
        self.symbol_unit_box.fit_content_width(minimum=80, maximum=140)
        self.symbol_unit_box.hide()
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(8)
        mode_row.addLayout(preview_modes, 1)
        mode_row.addWidget(self.symbol_unit_box, 0, Qt.AlignVCenter)
        self.merge_view_button = QPushButton(ui_text('合并视图'))
        self.merge_view_button.setObjectName('compactButton')
        self.merge_view_button.setAccessibleName(ui_text('合并视图'))
        self.merge_view_button.setEnabled(False)
        self.merge_view_button.clicked.connect(self.open_merged_view)
        mode_row.addWidget(self.merge_view_button, 0, Qt.AlignVCenter)
        self.preview_top_layout.addLayout(mode_row)
        preview_header_layout.addLayout(self.preview_top_layout)
        self.preview_options = QWidget()
        options_layout = QVBoxLayout(self.preview_options)
        options_layout.setContentsMargins(0, 0, 0, 0)
        options_layout.setSpacing(0)
        self.symbol_style_row = QWidget()
        style_row = QHBoxLayout(self.symbol_style_row)
        style_row.setContentsMargins(0, 0, 0, 0)
        style_row.addWidget(label(ui_text('符号风格'), 'muted'))
        self.symbol_style_box = QComboBox()
        self.symbol_style_box.setObjectName('symbolStyleCombo')
        self.symbol_style_box.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.symbol_style_box.setAccessibleName(ui_text('符号风格'))
        for title, value in SYMBOL_STYLES:
            self.symbol_style_box.addItem(ui_text(title), value)
        self.symbol_style_box.fit_content_width(minimum=96, maximum=160)
        self.symbol_style_box.currentIndexChanged.connect(self.symbol_style_changed)
        style_row.addWidget(self.symbol_style_box)
        style_row.addStretch(1)
        self.symbol_style_row.setVisible(self.preview_mode == 'symbol')
        options_layout.addWidget(self.symbol_style_row, 0, Qt.AlignVCenter)
        self.kicad_style_hint = label(ui_text('KiCad 风格 · 主体背景填充'), 'muted')
        self.kicad_style_hint.hide()
        options_layout.addWidget(self.kicad_style_hint, 0, Qt.AlignVCenter)
        self.preview_legend = label(ui_text('<span style="color:#ff0000">■ 顶层焊盘</span>　'
                                    '<span style="color:#0000ff">■ 底层焊盘</span>　'
                                    '<span style="color:#cc9900">■ 丝印</span>　'
                                    '<span style="color:#c0c0c0">■ 多层</span>'), 'muted')
        self.preview_legend.setWordWrap(False)
        self.preview_legend.setVisible(self.preview_mode == 'footprint')
        options_layout.addWidget(self.preview_legend, 0, Qt.AlignVCenter)
        preview_header_layout.addWidget(self.preview_options)
        self.preview_caption = label('', 'muted')
        self.preview_caption.setWordWrap(False)
        self.preview_caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        preview_header_layout.addWidget(self.preview_caption)
        preview_header_layout.addStretch(1)
        preview_layout.addWidget(self.preview_header)
        self.preview_stack = QStackedWidget()
        self.product_preview = ProductPreview(self)
        self.product_preview.state.connect(self.product_preview_state)
        self.product_preview.jobs.idle.connect(self.store_activity_finished)
        self.preview_stack.addWidget(self.product_preview)
        self.pdf_preview = PdfPreview(self.preview_stack)
        self.pdf_preview.state.connect(self.pdf_preview_state)
        self.pdf_preview.save_requested.connect(self.save_pdf_datasheet)
        self.preview_stack.addWidget(self.pdf_preview)
        empty = QFrame()
        empty.setObjectName('previewEmpty')
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch()
        cube = label('◇')
        cube.setAlignment(Qt.AlignCenter)
        cube.setObjectName('previewCube')
        empty_layout.addWidget(cube)
        hint = label(ui_text('载入列表后开始预览'))
        hint.setAlignment(Qt.AlignCenter)
        hint.setObjectName('previewHint')
        empty_layout.addWidget(hint)
        empty_layout.addStretch()
        self.preview_stack.addWidget(empty)
        self.preview_stack.setCurrentWidget(empty)
        self.preview_empty = empty
        self.preview_hint = hint
        self.symbol_view = VectorPreviewView(SYMBOL_BACKGROUND, profile=self.web_profile)
        self.footprint_view = VectorPreviewView(FOOTPRINT_BACKGROUND, profile=self.web_profile)
        for view in (self.symbol_view, self.footprint_view):
            view.state.connect(lambda status, message, canvas=view: self.on_vector_preview_state(canvas, status, message))
        self.footprint_view.scanDismissed.connect(self.dismiss_footprint_scan)
        self.preview_stack.addWidget(self.symbol_view)
        self.preview_stack.addWidget(self.footprint_view)
        self.preview_stack.setMinimumHeight(180)
        preview_layout.addWidget(self.preview_stack, 1)
        self.preview_status_slot = QWidget()
        status_slot_layout = QVBoxLayout(self.preview_status_slot)
        status_slot_layout.setContentsMargins(0, 0, 0, 0)
        status_slot_layout.setSpacing(0)
        self.preview_status = label('', 'muted')
        self.preview_status.setObjectName('previewStatus')
        self.preview_status.setWordWrap(False)
        self.preview_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.preview_status.hide()
        status_slot_layout.addWidget(self.preview_status, 0, Qt.AlignVCenter)
        preview_layout.addWidget(self.preview_status_slot)
        preview_actions = QHBoxLayout()
        self.reload_button = IconButton(ui_text('重新加载'), 'refresh')
        self.reload_button.setEnabled(False)
        self.reload_button.clicked.connect(lambda: self.show_preview(self.current_preview, reload=True))
        preview_actions.addWidget(self.reload_button)
        self.fit_button = QPushButton(ui_text('适应窗口'))
        self.fit_button.clicked.connect(self.fit_preview)
        self.fit_button.setVisible(self.preview_mode != 'pdf')
        preview_actions.addWidget(self.fit_button)
        self.preview_grid_visible = True
        self.grid_button = IconButton('', 'eye', role='toolIcon')
        self.grid_button.setMinimumSize(28, 28)
        self.grid_button.setAccessibleName(ui_text('隐藏网格'))
        self.grid_button.setToolTip(ui_text('隐藏网格'))
        self.grid_button.clicked.connect(self.toggle_preview_grid)
        self.grid_button.setVisible(self.preview_mode in ('symbol', 'footprint'))
        preview_actions.addWidget(self.grid_button)
        preview_actions.addStretch()
        self.store_button = QPushButton(ui_text('打开商城页面'))
        self.store_button.setEnabled(False)
        self.store_button.clicked.connect(self.open_store)
        preview_actions.addWidget(self.store_button)
        preview_layout.addLayout(preview_actions)
        splitter.addWidget(preview_card)
        splitter.setSizes([550, 450])
        splitter.setStretchFactor(0, 55)
        splitter.setStretchFactor(1, 45)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)
        layout.addWidget(output_card)
        # A splitter does not propagate its children's height-for-width needs.
        # Reflow after captions/results wrap, column drags and format changes.
        for widget in (left_column, preview_card, output_card):
            widget.installEventFilter(self)

        footer = QHBoxLayout()
        footer.addWidget(label(ui_text('官方资源下载 · AGPL-3.0'), 'muted'))
        footer.addStretch()
        source = label(ui_text('数据来源：<a style="color:#638397" href="https://lceda.cn/">JLCEDA</a> / <a style="color:#638397" href="https://easyeda.com/">EasyEDA 官方库</a>'), 'muted')
        source.setOpenExternalLinks(True)
        footer.addWidget(source)
        layout.addLayout(footer)

    def page_changed(self, page):
        key = 'workspace'
        current = page
        while current is not None and current is not self:
            if isinstance(current, FavoritesDialog):
                key = 'store'
                break
            if isinstance(current, (SettingsDialog, UpdateDialog)):
                key = 'settings'
                break
            if isinstance(current, MessagesPage):
                key = 'messages'
                break
            current = getattr(current, '_page_owner', None)
        for name, button in (('workspace', self.workspace_button), ('store', self.market_button),
                             ('messages', self.messages_button), ('settings', self.settings_button)):
            button.setChecked(name == key)
        if self.account_menu is not None:
            self.account_menu.close()

    def _restore_settings(self):
        default = str(default_download_directory())
        self.path_input.setText(default)
        settings = {}
        if self.settings_enabled:
            settings = read_settings(SETTINGS_PATH, LEGACY_SETTINGS_PATH)
        count = settings.get('welcome_about_count')
        if type(count) is not int or count < 0:
            count = 0
        self.welcome_about_count = min(count, WELCOME_ABOUT_SHOW_LIMIT)
        self.welcome_about_seen = (not self.settings_enabled
                                   or self.welcome_about_count >= WELCOME_ABOUT_SHOW_LIMIT)
        destination = settings.get('destination')
        custom = settings.get('destination_custom')
        if isinstance(destination, str) and destination.strip():
            destination = destination.strip()
            if custom is False:
                destination = default
            elif custom is not True:
                try:
                    path = Path(destination).expanduser().resolve()
                    default_like = (path == (data_directory() / 'downloads').resolve()
                                    or path == (data_directory() / DOWNLOAD_FOLDER_NAME).resolve()
                                    or (path.name.lower() == 'downloads'
                                        and path.parent.name.lower() == 'lcsc3d'))
                    if default_like:
                        destination = default
                except OSError:
                    pass
            self.path_input.setText(destination)
        else:
            self.path_input.setText(default)
        self.step_box.setChecked(bool(settings.get('step', True)))
        self.obj_box.setChecked(bool(settings.get('obj')))
        self.pdf_box.setChecked(bool(settings.get('pdf')))
        self.bom_box.setChecked(settings.get('bom') is True)
        self.strip_logo_box.setChecked(settings.get('strip_step_logo', True) is not False)
        self.split_symbol_box.blockSignals(True)
        self.split_symbol_box.setChecked(settings.get('split_symbols') is True)
        self.split_symbol_box.blockSignals(False)
        self.schlib_box.setChecked(bool(settings.get('schlib')))
        self.pcblib_box.setChecked(bool(settings.get('pcblib')))
        self.bind_3d_box.setChecked(settings.get('bind_3d_models', True) is not False)
        model_layer = settings.get('ad_3d_layer', 1)
        self.ad_3d_layer_box.setCurrentIndex(self.ad_3d_layer_box.findData(
            model_layer if type(model_layer) is int and model_layer in MODEL_LAYERS else 1))
        self.kicad_3d_mode_box.setCurrentIndex(self.kicad_3d_mode_box.findData(
            'external' if settings.get('kicad_3d_mode') == 'external' else 'embedded'))
        self.kicad_symbol_box.setChecked(settings.get('kicad_symbol') is True)
        self.kicad_footprint_box.setChecked(settings.get('kicad_footprint') is True)
        self.kicad_merge_symbol_box.setChecked(settings.get('kicad_merge_symbols', settings.get('kicad_merge')) is True)
        self.kicad_merge_footprint_box.setChecked(settings.get('kicad_merge_footprints', settings.get('kicad_merge')) is True)
        policy = settings.get('kicad_electrical_policy', 'source')
        self.kicad_electrical_box.setCurrentIndex(self.kicad_electrical_box.findData(
            policy if isinstance(policy, str) and policy in ELECTRICAL_POLICIES else 'unspecified'))
        for key, widget in (('kicad_symbol_name', self.kicad_symbol_name_input),
                            ('kicad_footprint_name', self.kicad_footprint_name_input)):
            value = settings.get(key, settings.get('kicad_library_name'))
            widget.setText(value if isinstance(value, str) and value else 'LC-Lib Conversion Tools')
        self.keep_kicad_symbol_box.setChecked(settings.get('keep_kicad_symbols') is True)
        self.keep_kicad_footprint_box.setChecked(settings.get('keep_kicad_footprints') is True)
        self.cadence_symbol_box.setChecked(settings.get('cadence_symbol') is True)
        self.cadence_footprint_box.setChecked(settings.get('cadence_footprint') is True)
        cadence_name = settings.get('cadence_library_name')
        cadence_custom = settings.get('cadence_library_name_custom')
        if cadence_custom is True:
            self._cadence_name_auto = False
        elif cadence_custom is False:
            self._cadence_name_auto = True
        else:
            self._cadence_name_auto = not (isinstance(cadence_name, str) and cadence_name.strip()
                                            and cadence_name.strip() != 'LC-Lib Conversion Tools')
        self._updating_cadence_name = True
        try:
            self.cadence_name_input.setText(
                cadence_name if not self._cadence_name_auto and isinstance(cadence_name, str) and cadence_name.strip()
                else 'LC-Lib Conversion Tools')
        finally:
            self._updating_cadence_name = False
        self._refresh_cadence_library_name()
        cadence_version = settings.get('cadence_version')
        self._refresh_cadence_versions(cadence_version if isinstance(cadence_version, str) else '')
        self.kicad_lib_merge_box.blockSignals(True)
        mode = settings.get('kicad_library_mode')
        self.kicad_lib_merge_box.setChecked(mode == 'merge' if mode in ('individual', 'merge', 'append') else
            self.kicad_merge_symbol_box.isChecked() or self.kicad_merge_footprint_box.isChecked())
        self.kicad_lib_merge_box.blockSignals(False)
        self.merge_schlib_box.setChecked(settings.get('merge_schlib') is True)
        self.merge_pcblib_box.setChecked(settings.get('merge_pcblib') is True)
        self.keep_schlib_box.setChecked(settings.get('keep_schlib') is True)
        self.keep_pcblib_box.setChecked(settings.get('keep_pcblib') is True)
        self.symbol_style_box.blockSignals(True)
        self.symbol_style_box.setCurrentIndex(self.symbol_style_box.findData(
            normalize_symbol_style(settings.get('symbol_style'))))
        self.symbol_style_box.blockSignals(False)
        self.set_preview_grid_visible(settings.get('preview_grid') is not False)
        self.export_targets = {key: settings[key] if isinstance(settings.get(key), str) else ''
                               for key in APPEND_TEXT_KEYS}
        legacy_append = any(self.export_targets[key] for key in ('schlib_target', 'pcblib_target', 'project_path'))
        self.export_targets['keep_individual'] = settings.get('keep_individual',
            settings.get('keep_schlib') is True or settings.get('keep_pcblib') is True) is True
        kicad_targets = settings.get('kicad_append_targets')
        kicad_targets = kicad_targets if isinstance(kicad_targets, dict) else {}
        self.kicad_export_targets = {key: kicad_targets[key] if isinstance(kicad_targets.get(key), str) else ''
                                     for key in KICAD_APPEND_TEXT_KEYS}
        self.kicad_export_targets['keep_individual'] = kicad_targets.get('keep_individual') is True
        self.kicad_lib_append_box.setChecked(settings.get('kicad_library_mode') == 'append')
        for key, widget in (('schlib_name', self.schlib_name_input), ('pcblib_name', self.pcblib_name_input)):
            value = settings.get(key)
            widget.setText(value if isinstance(value, str) else 'LC-Lib Conversion Tools')
        mode = settings.get('library_mode')
        if mode not in ('individual', 'merge', 'append'):
            mode = 'append' if legacy_append else 'merge' if (
                self.merge_schlib_box.isChecked() or self.merge_pcblib_box.isChecked()) else 'individual'
        self.lib_merge_box.setChecked(mode == 'merge')
        self.lib_append_box.setChecked(mode == 'append')
        target = settings.get('export_target')
        if target not in ('ad', 'kicad', 'cadence'):
            target = 'kicad' if mode != 'append' and (self.kicad_symbol_box.isChecked() or
                self.kicad_footprint_box.isChecked()) and not (self.schlib_box.isChecked() or self.pcblib_box.isChecked()) else 'ad'
        self.export_target_box.blockSignals(True)
        self.export_target_box.setCurrentIndex(self.export_target_box.findData(target))
        self.export_target_box.blockSignals(False)
        self.update_merge_controls()
        self.update_symbol_style_controls()
        # Migrate removed library/WRL-only selections to the default model format.
        if not self.selected_formats() and not self.bom_box.isChecked():
            self.step_box.setChecked(True)
        self.preferences = preferences_from_stored(settings)
        set_preferences(self.preferences)
        set_log_level(self.preferences.log_level)
        set_language(self.preferences.language)
        theme_manager().apply(self.preferences)

    @staticmethod
    def _queue_scalar(value):
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, Decimal):
            return str(value)
        return None

    @staticmethod
    def _queue_nested(value):
        if isinstance(value, (list, dict)):
            try:
                return json.loads(json.dumps(value, ensure_ascii=False, default=str))
            except (TypeError, ValueError, RecursionError):
                return [] if isinstance(value, list) else {}
        return None

    def queue_payload(self):
        checked = [self.ids[row] for row in self.checked_rows()]
        results = {}
        for part in self.ids:
            result = self.results.get(part)
            if result is None:
                continue
            values = {}
            for field in QUEUE_STATE_FIELDS:
                value = getattr(result, field, None)
                if field in ('files', 'pending_formats', 'completed_formats', 'export_errors'):
                    values[field] = [str(item) for item in value] if isinstance(value, list) else []
                elif field in ('model_diagnostics', 'footprint_report'):
                    values[field] = self._queue_nested(value)
                else:
                    values[field] = self._queue_scalar(value)
            values['part'] = part
            results[part] = values
        info = {}
        for part in self.ids:
            entry = self.component_info.get(part)
            if not isinstance(entry, dict):
                continue
            values = {}
            for key in QUEUE_INFO_FIELDS:
                if key not in entry:
                    continue
                scalar = self._queue_scalar(entry[key])
                if scalar is not None or entry[key] is None:
                    values[key] = scalar
            if values:
                info[part] = values
        return {'version': 1, 'ids': list(self.ids), 'checked': checked,
                'component_info': info, 'results': results}

    def save_download_queue(self):
        if not self.settings_enabled:
            return True
        self.queue_save_timer.stop()
        payload = self.queue_payload()
        try:
            write_settings(download_queue_path(), payload)
        except (OSError, TypeError, ValueError) as exc:
            record_error(exc, 'queue.save_failed', level='WARNING')
            return False
        log_event('DEBUG', 'queue.saved', count=len(payload['ids']))
        return True

    def schedule_queue_save(self):
        if self.settings_enabled:
            self.queue_save_timer.start()

    def _queue_result(self, part, payload):
        if not isinstance(payload, dict):
            return None
        values = {}
        for field in QUEUE_STATE_FIELDS:
            if field not in payload or field == 'part':
                continue
            value = payload[field]
            if field in ('files', 'pending_formats', 'completed_formats', 'export_errors'):
                if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                    continue
            elif field in ('model_diagnostics', 'footprint_report'):
                if not isinstance(value, (list, dict)):
                    continue
            elif field in ('stock', 'price'):
                if value is not None and not isinstance(value, (str, int, float, bool)):
                    continue
            elif not (isinstance(value, str) or value is None):
                continue
            values[field] = value
        status = values.get('status')
        if not isinstance(status, str) or not status.strip():
            return None
        try:
            values['status'] = ui_text(status.strip())
            values['part'] = part
            return Result(**values)
        except (TypeError, ValueError):
            return None

    def restore_download_queue(self):
        if not self.settings_enabled:
            return False
        path = download_queue_path()
        if not path.is_file():
            return False
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError, RecursionError) as exc:
            record_error(exc, 'queue.restore_failed', level='WARNING')
            return False
        if not isinstance(data, dict) or not isinstance(data.get('ids'), list):
            return False
        candidates = [part.strip().upper() for part in data['ids'] if isinstance(part, str) and part.strip()]
        ids, _, _ = parse_part_numbers('\n'.join(candidates))
        if not ids:
            return False
        saved_info = data.get('component_info') if isinstance(data.get('component_info'), dict) else {}
        saved_results = data.get('results') if isinstance(data.get('results'), dict) else {}
        checked_raw = data.get('checked')
        checked = set(str(part).strip().upper() for part in checked_raw) if isinstance(checked_raw, list) else None
        self.component_info = {}
        for part in ids:
            entry = saved_info.get(part)
            if isinstance(entry, dict):
                self.component_info[part] = {
                    key: entry[key] for key in QUEUE_INFO_FIELDS
                    if key in entry and (isinstance(entry[key], (str, int, float, bool)) or entry[key] is None)}
        self.table.blockSignals(True)
        try:
            self._append_queue_rows(ids)
            for row, part in enumerate(ids):
                item = self.table.item(row, DOWNLOAD_COLUMN)
                if checked is not None:
                    item.setCheckState(Qt.Checked if part in checked else Qt.Unchecked)
            self.table.sync_selection_from_checks()
        finally:
            self.table.blockSignals(False)
        self.input.setPlainText('\n'.join(ids))
        self.batch_ids = []
        for row, part in enumerate(ids):
            result = self._queue_result(part, saved_results.get(part))
            if result is not None:
                self.results[part] = result
                self.update_result(row, result)
        self.summary.setText(ui_message('{0} 个器件', len(self.ids)))
        self.reset_idle_progress(force=True)
        self.download_selection_changed()
        self.run_status.setText(ui_message('已恢复下载列表，共 {0} 个器件', len(self.ids)))
        if self.table.currentRow() < 0:
            self.table.setCurrentCell(0, PART_COLUMN, QItemSelectionModel.NoUpdate)
        log_event('INFO', 'queue.restored', count=len(self.ids), results=len(self.results))
        return True

    def save_settings(self, preferences=None):
        if not self.settings_enabled:
            return True
        preferences = preferences or self.preferences
        destination = self.path_input.text().strip()
        destination_custom = bool(destination)
        if destination_custom:
            try:
                destination_custom = (Path(destination).expanduser().resolve()
                                      != Path(default_download_directory()).resolve())
            except OSError:
                destination_custom = True
        try:
            write_settings(SETTINGS_PATH, {'destination': destination,
                'destination_custom': destination_custom,
                'bom': self.bom_box.isChecked(),
                'strip_step_logo': self.strip_logo_box.isChecked(),
                'split_symbols': self.split_symbol_box.isChecked(), 'step': self.step_box.isChecked(),
                'obj': self.obj_box.isChecked(), 'pdf': self.pdf_box.isChecked(), 'schlib': self.schlib_box.isChecked(),
                'pcblib': self.pcblib_box.isChecked(),
                'bind_3d_models': self.bind_3d_box.isChecked(),
                'ad_3d_layer': self.ad_3d_layer_box.currentData(),
                'kicad_3d_mode': self.kicad_3d_mode_box.currentData(),
                'kicad_symbol': self.kicad_symbol_box.isChecked(),
                'kicad_footprint': self.kicad_footprint_box.isChecked(),
                'export_target': self.export_target_box.currentData(),
                'kicad_merge_symbols': self.kicad_merge_symbol_box.isChecked(),
                'kicad_merge_footprints': self.kicad_merge_footprint_box.isChecked(),
                'kicad_electrical_policy': self.kicad_electrical_box.currentData(),
                'kicad_symbol_name': self.kicad_symbol_name_input.text(),
                'kicad_footprint_name': self.kicad_footprint_name_input.text(),
                'keep_kicad_symbols': self.keep_kicad_symbol_box.isChecked(),
                'keep_kicad_footprints': self.keep_kicad_footprint_box.isChecked(),
                'kicad_library_mode': self.library_mode('kicad'),
                'kicad_append_targets': self.kicad_export_targets,
                'cadence_symbol': self.cadence_symbol_box.isChecked(),
                'cadence_footprint': self.cadence_footprint_box.isChecked(),
                'cadence_library_name': self.cadence_name_input.text(),
                'cadence_library_name_custom': not self._cadence_name_auto,
                'cadence_version': self.cadence_version_box.currentData() or '',
                'merge_schlib': self.merge_schlib_box.isChecked(), 'merge_pcblib': self.merge_pcblib_box.isChecked(),
                'schlib_name': self.schlib_name_input.text(), 'pcblib_name': self.pcblib_name_input.text(),
                'keep_schlib': self.keep_schlib_box.isChecked(), 'keep_pcblib': self.keep_pcblib_box.isChecked(),
                'library_mode': self.library_mode('ad'),
                'symbol_style': self.symbol_style_box.currentData(),
                'preview_grid': self.preview_grid_visible is True,
                'welcome_about_seen': self.welcome_about_seen is True,
                'welcome_about_count': self.welcome_about_count,
                **self.export_targets,
                **stored_mapping(preferences)})
            return True
        except OSError as exc:
            record_error(exc, 'settings.save_failed', level='WARNING')
            return False

    @traced('settings.apply')
    def apply_preferences(self, preferences):
        if not self.save_settings(preferences):
            return False
        region_changed = self.preferences.language != preferences.language
        self.preferences = preferences
        set_preferences(preferences)
        set_log_level(preferences.log_level)
        set_language(preferences.language)
        theme_manager().apply(preferences)
        if self.preview_mode == 'footprint' and self.current_preview:
            self.update_footprint_check_ui(self.current_preview)
        if region_changed:
            if self.favorites_dialog is not None:
                dialog, self.favorites_dialog = self.favorites_dialog, None
                dialog.shutdown()
                dialog.close()
                self.retired_stores.append(dialog)
            self.product_preview.clear()
            if self.preview_mode == 'photo' and self.current_preview:
                self.product_preview.select(self.current_preview)
            self.refresh_store_account()
            self.store_activity_finished()
        log_event('INFO', 'settings.saved', **diagnostic_mapping(preferences))
        return True

    def refresh_theme_toggle(self):
        dark = theme_manager().dark
        self.theme_button.symbol = 'sun' if dark else 'moon'
        self.theme_button.refresh_icon()
        caption = ui_text('切换到浅色模式') if dark else ui_text('切换到深色模式')
        self.theme_button.setAccessibleName(caption)
        self.theme_button.setToolTip(caption)

    @traced('settings.theme_toggle')
    def toggle_theme(self):
        mode = 'light' if theme_manager().dark else 'dark'
        if not self.apply_preferences(replace(self.preferences, theme_mode=mode)):
            return False
        log_event('INFO', 'settings.theme_toggled', theme_mode=mode)
        return True

    def refresh_appearance(self):
        tokens = theme_manager().tokens
        scale = tokens['font_size'] / 13
        for button in (self.queue_button, self.clear_button, self.symbol_style_box,
                       self.ai_review_button, self.reload_button, self.fit_button,
                       self.grid_button, self.store_button):
            button.ensurePolished()
        for widget in (self.preview_caption, self.preview_status, self.preview_legend,
                       self.preview_options, self.symbol_style_row, self.preview_head_widget,
                       self.footprint_check_chip, self.model_check_chip, self.datasheet_chip):
            widget.ensurePolished()
        button_height = max(self.queue_button.sizeHint().height(), self.clear_button.sizeHint().height())
        for button in (self.reload_button, self.fit_button, self.grid_button, self.store_button):
            button.setFixedHeight(button_height)
        self.symbol_style_box.setFixedHeight(button_height)
        self.symbol_style_row.setFixedHeight(button_height)
        self.input.setFixedHeight(max(78, self.input.fontMetrics().lineSpacing() * 3 + 24,
                                      button_height * 2 + 6))
        self.input_buttons.setFixedHeight(self.input.height())
        option_height = max(30, self.symbol_style_row.minimumSizeHint().height(),
                           self.preview_legend.fontMetrics().height() + 4)
        self.preview_options.setFixedHeight(option_height)
        self.preview_caption.setFixedHeight(self.preview_caption.fontMetrics().height())
        self.preview_status_slot.setFixedHeight(self.preview_status.fontMetrics().height() + 2)
        self.input_header.setMinimumHeight(self.queue_button.sizeHint().height())
        head_height = max(self.preview_title.sizeHint().height(), self.queue_button.sizeHint().height())
        self.preview_head_widget.setFixedHeight(head_height)
        self.preview_top_layout.setSpacing(max(2, 2 + self.queue_button.sizeHint().height() - head_height))
        part = self.current_preview
        if part:
            self.update_datasheet_badge(part)
            if self.preview_mode == 'footprint':
                self.update_footprint_check_ui(part)
            elif self.preview_mode == '3d':
                self.update_model_check_ui(part)
        self.input_buttons.setFixedWidth(max(104, self.queue_button.sizeHint().width(),
                                             self.clear_button.sizeHint().width()))
        row_height = max(round(36 * scale), self.table.fontMetrics().height() + 14)
        self.table.verticalHeader().setDefaultSectionSize(row_height)
        self.table.setMinimumHeight(self.table.horizontalHeader().sizeHint().height() + 4 * row_height + 2)
        self.table.verticalScrollBar().setSingleStep(max(16, row_height // 2))
        for row, part in enumerate(self.ids):
            item = self.table.item(row, RESULT_COLUMN)
            if item is not None:
                status = self.results[part].status if part in self.results else ''
                role = {ui_text('成功'): 'success', ui_text('部分完成'): 'warning', ui_text('失败'): 'error',
                        ui_text('无模型'): 'warning', ui_text('已取消'): 'muted'}.get(status, 'text')
                item.setForeground(QColor(tokens[role]))
        self.table.setColumnWidth(DOWNLOAD_COLUMN, round((72 if self.preferences.language == 'en_US' else 46) * scale))
        self.table.setColumnWidth(PART_COLUMN, round(84 * scale))
        self.table.setColumnWidth(BRAND_COLUMN, round(96 * scale))
        self.table.setColumnWidth(STOCK_COLUMN, round(64 * scale))
        self.table.setColumnWidth(PRICE_COLUMN, round(84 * scale))
        self.table.setColumnWidth(RESULT_COLUMN, round((112 if self.preferences.language == 'en_US' else 100) * scale))
        if self.web is not None:
            self.web.page().setBackgroundColor(QColor(tokens['field']))
            self.update_viewer_appearance()
        self._invalidate_target_layouts(update_geometry=True)
        self.export_layout_timer.start(0)
        self.page_changed(self._page_host.current_page())
        self.notifications.reflow(animate=False)
        self.refresh_theme_toggle()
        self.update()

    def deliver_official_announcement(self):
        if not self.settings_enabled:
            return None
        return deliver_author_note(self.notifications.history)

    def _cadence_material_name(self, part):
        result = self.results.get(part)
        info = self.component_info.get(part, {})
        value = ((result.title if result else '') or info.get('title') or info.get('model')
                 or (result.model if result else '') or part)
        return safe_filename(str(value)).strip(' .') or str(part)

    def _refresh_cadence_library_name(self):
        if not hasattr(self, 'cadence_name_input') or not self._cadence_name_auto:
            return
        parts = [self.ids[row] for row in self.checked_rows()] if self.ids else []
        if len(parts) != 1:
            parts = self.ids if len(self.ids) == 1 else []
        name = self._cadence_material_name(parts[0]) if parts else 'LC-Lib Conversion Tools'
        if self.cadence_name_input.text() != name:
            self._updating_cadence_name = True
            try:
                self.cadence_name_input.setText(name)
            finally:
                self._updating_cadence_name = False

    def _cadence_name_changed(self, text):
        if self._updating_cadence_name:
            return
        self._cadence_name_auto = not str(text).strip()
        if self._cadence_name_auto:
            self._refresh_cadence_library_name()

    def _sync_message_badge(self):
        history = self.notifications.history
        if (self.messages_page is not None and self._page_host.current_page() is self.messages_page
                and history.unread_count):
            history.mark_all_read()
        self.messages_button.set_badge(history.unread_count)

    def open_messages(self):
        marked_read = self.notifications.history.mark_all_read()
        if self.messages_page is None:
            self.messages_page = MessagesPage(self.notifications.history, self)
        self.messages_page._page_finished = False
        self._page_host.present(self.messages_page, navigation=True)
        log_event('INFO', 'notification.history_opened', count=len(self.notifications.history.entries),
                  marked_read=marked_read)

    def update_viewer_appearance(self):
        if self.web is not None:
            appearance = dict(theme_manager().tokens, language=self.preferences.language)
            self.web.page().runJavaScript('window.setAppearance && window.setAppearance(' + json.dumps(appearance) + ')')

    @traced('settings.open')
    def open_settings(self, initial_section=0):
        if self.settings_dialog is not None and not isValid(self.settings_dialog):
            self.settings_dialog = None
        if self.update_dialog is not None and not isValid(self.update_dialog):
            self.update_dialog = None
        if self.settings_dialog is not None and not self.settings_dialog._page_finished:
            if initial_section:
                self.settings_dialog.select_section(initial_section)
            self.settings_dialog.raise_()
            self.settings_dialog.activateWindow()
            return
        if self.settings_dialog is not None:
            if (self.update_dialog is not None and self.update_dialog._page_owner is self.settings_dialog
                    and self.update_dialog._page_finished and self.update_dialog.worker is None):
                self.update_dialog.deleteLater()
                self.update_dialog = None
            self.settings_dialog.restore_preferences(self.preferences)
            self.settings_dialog.select_section(initial_section)
            self.settings_dialog.show()
            self.settings_dialog.raise_()
            self.settings_dialog.activateWindow()
            self.page_changed(self.settings_dialog)
            return
        self.settings_dialog = SettingsDialog(self.preferences, self.apply_preferences, self, initial_section=initial_section)
        self.settings_dialog.finished.connect(self.settings_closed)
        self.settings_dialog.show()
        self.page_changed(self.settings_dialog)

    def settings_closed(self, result=0):
        if self.settings_dialog is None or not isValid(self.settings_dialog) or not self.settings_dialog.isVisible():
            self.page_changed(self._page_host.current_page())

    def showEvent(self, event):
        super().showEvent(event)
        # The window stylesheet is applied right before this event; refresh the
        # hidden export-target page hints so its stacked height is already final.
        self._invalidate_target_layouts(update_geometry=True)
        self.export_layout_timer.start(0)
        if self.settings_enabled and not self._welcome_checked:
            self._welcome_checked = True
            if not self.welcome_about_seen:
                QTimer.singleShot(0, self.show_welcome_about)

    def show_welcome_about(self):
        if (not isValid(self) or not isValid(self.path_input) or self.close_when_finished
                or self.welcome_about_seen or self.welcome_about_count >= WELCOME_ABOUT_SHOW_LIMIT):
            return
        self.welcome_about_seen = True
        self.welcome_about_count += 1
        self.save_settings()
        log_event('INFO', 'navigation.welcome_about_shown', count=self.welcome_about_count,
                  limit=WELCOME_ABOUT_SHOW_LIMIT)
        self.open_settings(initial_section=4)
        QTimer.singleShot(0, self.show_startup_support)

    def show_startup_support(self):
        dialog = self.settings_dialog
        if dialog is not None and isValid(dialog) and dialog.isVisible():
            dialog.show_startup_support()

    def input_changed(self):
        self.update_start_button()
        ids, invalid, duplicates = parse_part_numbers(self.input.toPlainText())
        if not ids and not duplicates and not invalid:
            self.input_info.clear()
            self.input_info.hide()
            return
        text = ui_message('已识别 {0} 个器件', len(ids))
        if duplicates:
            text += ui_message(' · 合并 {0} 个重复编号', duplicates)
        if invalid:
            text += ui_text(' · 请修正：') + ', '.join(invalid[:4]) + ('…' if len(invalid) > 4 else '')
        self.input_info.setText(text)
        self.input_info.show()

    def _append_queue_rows(self, parts, titles=None):
        titles = titles or {}
        self.table.blockSignals(True)
        try:
            for part in parts:
                row = self.table.rowCount()
                self.table.insertRow(row)
                check = QTableWidgetItem()
                check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                check.setCheckState(Qt.Checked)
                check.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, DOWNLOAD_COLUMN, check)
                part_item = QTableWidgetItem(part)
                part_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, PART_COLUMN, part_item)
                if part in titles:
                    self.component_info[part] = {'title': titles[part]}
                info = self.component_info.get(part, {})
                model_item = QTableWidgetItem(titles.get(part) or info.get('title') or info.get('model') or ui_text('查询中…'))
                model_item.setToolTip(self.component_tooltip(info))
                model_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, MODEL_COLUMN, model_item)
                for column in (BRAND_COLUMN, STOCK_COLUMN, PRICE_COLUMN):
                    cell = QTableWidgetItem('—')
                    cell.setTextAlignment(Qt.AlignCenter)
                    self.table.setItem(row, column, cell)
                self._update_metadata_items(row, info)
                result_item = QTableWidgetItem(ui_text('等待下载'))
                result_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, RESULT_COLUMN, result_item)
        finally:
            self.table.blockSignals(False)
        self.table.sync_selection_from_checks()
        self.ids.extend(parts)
        self.info_rows = {part: row for row, part in enumerate(self.ids)}

    @traced('queue.load', level='INFO')
    def load_queue(self):
        if self.batch_running:
            return False
        ids, invalid, duplicates = parse_part_numbers(self.input.toPlainText())
        if invalid:
            log_event('WARNING', 'queue.input_rejected', reason='invalid_part_numbers', count=len(invalid))
            self.run_status.setText(ui_text('请先修正输入中无法识别的内容：') + ', '.join(invalid[:6]))
            notify(self, ui_text('输入需要修正'), self.run_status.source_text(), severity='warning')
            return False
        if not ids:
            log_event('DEBUG', 'queue.input_rejected', reason='empty')
            self.run_status.setText(ui_text('请先输入 C 开头的立创器件编号'))
            notify(self, ui_text('输入需要修正'), self.run_status.source_text(), severity='warning')
            return False
        existing = set(self.ids)
        new_parts = [part for part in ids if part not in existing]
        skipped = len(ids) - len(new_parts)
        was_empty = not self.ids
        self.info_revision += 1
        self.component_info = {part: self.component_info[part] for part in self.ids + new_parts if part in self.component_info}
        self._append_queue_rows(new_parts)
        self.batch_ids = []
        self.input.setPlainText('\n'.join(self.ids))
        self.summary.setText(ui_message('{0} 个器件', len(self.ids)))
        log_event('INFO', 'queue.loaded', count=len(self.ids), added=len(new_parts), duplicate_count=duplicates)
        self.download_selection_changed()
        self.reset_idle_progress(force=True)
        if was_empty:
            self.run_status.setText(ui_text('列表已载入，请勾选需要下载的器件；单击器件行自动预览'))
        else:
            self.run_status.setText(ui_message('已添加 {0} 个器件，跳过 {1} 个已有器件；列表共 {2} 个。',
                                               len(new_parts), skipped, len(self.ids)))
        if was_empty or self.table.currentRow() < 0:
            self.table.setCurrentCell(0, PART_COLUMN, QItemSelectionModel.NoUpdate)
        self.request_component_info()
        return True

    def bind_store(self, dialog):
        self.favorites_dialog = dialog
        dialog.import_requested.connect(self.import_store_selection)
        dialog.preview_requested.connect(self.preview_store_product)
        dialog.activity_finished.connect(self.store_activity_finished)
        dialog.account_changed.connect(self.refresh_store_account)
        self.refresh_store_account()
        return dialog

    def ensure_store(self, *, deferred=False):
        if self.favorites_dialog is None:
            self.bind_store(FavoritesDialog(self, vault=None if self.settings_enabled else False, deferred=deferred))
        elif not deferred:
            self.favorites_dialog.setup_ui()
        return self.favorites_dialog

    def download_context_menu(self, position):
        row = self.table.rowAt(position.y())
        if row < 0:
            return
        self.table.setCurrentCell(row, PART_COLUMN)
        parts = [self.ids[r] for r in self.checked_rows()] if self.table.item(row, DOWNLOAD_COLUMN).checkState() == Qt.Checked else [self.ids[row]]
        products = [{'part': part, 'title': self.component_info.get(part, {}).get('title', ''),
                     'purchase_quantity': self.purchase_quantities.get(part, 1)} for part in parts]
        store = self.ensure_store()
        store.set_import_enabled(not self.batch_running)
        menu = store.make_product_menu(products, self.table)
        try:
            menu.exec(self.table.viewport().mapToGlobal(position))
        finally:
            menu.deleteLater()

    def refresh_store_account(self):
        if self.preferences.language == 'en_US':
            self.account_button.setEnabled(True)
            self.account_button.setText('LCSC account')
            if self.account_menu:
                self.account_menu.close()
            return
        dialog = self.favorites_dialog
        account = dialog.client.account if dialog else None
        restoring = bool(dialog and dialog.restoring)
        self.account_button.setEnabled(not restoring)
        name = account['name'] if account else ''
        self.account_button.setText(ui_text('恢复登录…') if restoring else ui_text('账号：') + name[:12] if account else ui_text('账号登录'))
        if self.account_menu:
            self.account_menu.close()

    @traced('login.open')
    def open_account(self):
        dialog = self.ensure_store()
        if dialog.client.account:
            if self.account_menu is not None:
                if self.account_menu.isVisible():
                    self.account_menu.close()
                    return
                self.account_menu.deleteLater()
            self.account_menu = AccountPanel(self.account_button)
            remembered = dialog.vault.exists()
            self.account_menu.set_account(
                dialog.client.account['name'],
                ui_text('已记住登录状态') if remembered else ui_text('临时登录会话'),
                ui_text('登录凭证经系统加密保存在本机；不会保存密码与验证码。') if remembered
                else ui_text('关闭软件后需重新登录；不会保存密码与验证码。'))
            self.account_menu.addAction(ui_text('退出登录'), dialog.clear_session)
            self.account_menu.popup(self.account_button.mapToGlobal(self.account_button.rect().bottomLeft()))
        else:
            dialog.open_login()

    def preview_store_product(self, part):
        self.show_preview(part)
        self._page_host.present(self.content_scroll, navigation=True)

    @traced('store.open')
    def open_favorites(self, mode=None):
        self.ensure_store()
        if isinstance(mode, str):
            self.favorites_dialog.set_mode(mode)
        self.favorites_dialog.set_import_enabled(not self.batch_running)
        self.favorites_dialog.show()
        self.favorites_dialog.raise_()
        self.favorites_dialog.activateWindow()

    def store_activity_finished(self):
        for dialog in self.retired_stores[:]:
            if not dialog.has_jobs():
                self.retired_stores.remove(dialog)
                dialog.deleteLater()
        if self.close_when_finished:
            self.close()

    @traced('queue.import', lambda self, items: {'count': len(items)}, level='INFO')
    def import_favorites(self, items):
        """Append catalog/favorite products and preserve existing queue state."""
        def status(message, success=False):
            self.import_result = (success, message)
            self.run_status.setText(message)
            if self.favorites_dialog:
                self.favorites_dialog.status.setText(message)

        if self.batch_running or self.close_when_finished:
            status(ui_text('请等待当前下载任务完成后再导入元件。'))
            return 0
        items = normalize_items(items)
        if not items:
            status(ui_text('没有可导入的有效 C 编号。'))
            return 0
        pending, invalid, _ = parse_part_numbers(self.input.toPlainText())
        if invalid:
            status(ui_text('请先修正主窗口输入框中的无效内容，再导入元件：') + ', '.join(invalid[:4]))
            return 0
        existing = set(self.ids)
        merged = list(dict.fromkeys(self.ids + pending + [item['part'] for item in items]))
        new_parts = [part for part in merged if part not in existing]
        titles = {item['part']: item['title'] for item in items if item['title']}
        self._append_queue_rows(new_parts, titles)
        self.input.setPlainText('\n'.join(self.ids))
        self.summary.setText(ui_message('{0} 个器件', len(self.ids)))
        self.download_selection_changed()
        if new_parts:
            self.info_revision += 1
            self.request_component_info()
            if self.table.currentRow() < 0:
                self.table.setCurrentCell(0, PART_COLUMN, QItemSelectionModel.NoUpdate)
        added = sum(item['part'] not in existing for item in items)
        status(ui_message('元件导入完成：新增 {0} 个，跳过 {1} 个已有元件；下载列表共 {2} 个。', added, len(items) - added, len(self.ids)), success=True)
        return added

    def import_store_selection(self, items):
        try:
            self.import_favorites(items)
            success, message = self.import_result
        except Exception as exc:
            record_error(exc, 'queue.import_failed')
            success, message = False, ui_text('导入失败，请重试。错误详情已记录到日志。')
        if self.favorites_dialog:
            self.favorites_dialog.show_import_result(success, message)

    @staticmethod
    def component_tooltip(info):
        values = {'title': info.get('title', ''), 'model': info.get('model', ''),
                  'brand': info.get('brand', ''), 'stock': format_stock_value(info.get('stock')) if info.get('stock') not in (None, '') else '',
                  'price': format_price_value(info.get('price'), info.get('currency_symbol') or '¥') if info.get('price') not in (None, '') else ''}
        return '\n'.join(ui_message('{0}：{1}', label, values[key])
                          for key, label in (('title', ui_text('型号')), ('model', ui_text('模型')),
                                             ('brand', ui_text('品牌')), ('stock', ui_text('库存')),
                                             ('price', ui_text('单价'))) if values[key])

    def _update_metadata_items(self, row, info):
        price_symbol = info.get('currency_symbol') or '¥'
        for column, key, formatter in ((BRAND_COLUMN, 'brand', lambda value: str(value).strip() if value not in (None, '') else '—'),
                                       (STOCK_COLUMN, 'stock', format_stock_value),
                                       (PRICE_COLUMN, 'price', lambda value: format_price_value(value, price_symbol))):
            item = self.table.item(row, column)
            if item is None:
                continue
            value = formatter(info.get(key))
            item.setText(value or '—')
            item.setToolTip('' if value in ('', '—') else value)

    def request_component_info(self):
        if self.close_when_finished:
            return
        self.info_pending = (self.ids[:], self.info_revision)
        if self.info_worker is not None:
            self.info_worker.cancelled.set()
            return
        ids, revision = self.info_pending
        self.info_pending = None
        worker = ComponentInfoWorker(ids, revision, self)
        self.info_worker = worker
        worker.loaded.connect(self.update_component_info)
        worker.finished.connect(self.component_info_finished)
        worker.start()

    def update_component_info(self, revision, part, info, error):
        if revision != self.info_revision or self.close_when_finished or part not in self.info_rows:
            return
        item = self.table.item(self.info_rows[part], MODEL_COLUMN)
        result = self.results.get(part)
        if error:
            if part not in self.component_info and not (result and (result.title or result.model)):
                item.setText(ui_text('查询失败'))
                item.setToolTip(error + ui_text('\n点击「载入列表」重试；仍可勾选下载'))
            self._refresh_cadence_library_name()
            return
        previous = self.component_info.get(part, {})
        def first_value(*values):
            return next((value for value in values if value not in (None, '')), '')
        if result:
            display_info = dict(previous)
            display_info.update(title=result.title or previous.get('title', ''),
                                model=result.model or previous.get('model', ''))
            candidates = {key: first_value(info.get(key), previous.get(key),
                                           result.brand if key == 'brand' else '')
                          for key in ('brand', 'stock', 'price', 'package', 'currency_symbol', 'description')}
        else:
            display_info = dict(info)
            candidates = {key: first_value(info.get(key), previous.get(key))
                          for key in ('brand', 'stock', 'price', 'package', 'currency_symbol', 'description')}
        for key, value in candidates.items():
            if value not in (None, ''):
                display_info[key] = value
            else:
                display_info.pop(key, None)
        self.component_info[part] = display_info
        item.setText(display_info.get('title') or display_info.get('model') or ui_text('未提供型号'))
        item.setToolTip(self.component_tooltip(display_info))
        self._update_metadata_items(self.info_rows[part], display_info)
        self._refresh_cadence_library_name()

    def component_info_finished(self):
        worker, self.info_worker = self.info_worker, None
        if worker:
            worker.deleteLater()
        if self.close_when_finished:
            self.close()
        elif self.info_pending is not None:
            self.request_component_info()

    def checked_rows(self):
        return [row for row in range(len(self.ids))
                if self.table.item(row, DOWNLOAD_COLUMN).checkState() == Qt.Checked]

    def download_selection_changed(self, item=None):
        if item is not None and item.column() != DOWNLOAD_COLUMN:
            return
        self.selection_summary.setText(ui_message('已勾选 {0} / {1}', len(self.checked_rows()), len(self.ids)))
        enabled = bool(self.ids) and not self.batch_running
        self.select_all_button.setEnabled(enabled)
        self.invert_selection_button.setEnabled(enabled)
        self.remove_checked_button.setEnabled(enabled and bool(self.checked_rows()) and not self.close_when_finished)
        self.update_start_button()
        self._refresh_cadence_library_name()
        self.schedule_queue_save()

    def update_start_button(self):
        running = self.batch_running
        self.start_button.setText(ui_text('取消') if running else ui_text('开始下载'))
        symbol = 'close' if running else 'download'
        if self.start_button.symbol != symbol:
            self.start_button.symbol = symbol
            self.start_button.refresh_icon()
        self.start_button.setEnabled(not (running and self.progress_cancelled))

    def toggle_batch(self):
        if self.batch_running:
            self.stop_batch()
        else:
            self.start_batch()

    @traced('queue.delete_checked', level='INFO')
    def remove_checked_downloads(self):
        if self.batch_running or self.close_when_finished or self.worker and self.worker.isRunning():
            return 0
        rows = self.checked_rows()
        if not rows:
            return 0
        removed = {self.ids[row] for row in rows}
        old_row, selected = self.table.currentRow(), self.selected_part()
        pending, invalid, _ = parse_part_numbers(self.input.toPlainText())
        self.info_revision += 1
        self.info_pending = None
        if self.info_worker:
            self.info_worker.cancelled.set()
        self.table.blockSignals(True)
        try:
            for row in reversed(rows):
                self.table.removeRow(row)
            self.ids = [part for part in self.ids if part not in removed]
            self.results = {part: result for part, result in self.results.items() if part not in removed}
            self.component_info = {part: info for part, info in self.component_info.items() if part not in removed}
            self.info_rows = {part: row for row, part in enumerate(self.ids)}
            self.batch_ids = []
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
            if self.ids:
                target = self.ids.index(selected) if selected in self.ids else min(max(old_row, 0), len(self.ids) - 1)
                self.table.setCurrentCell(target, PART_COLUMN, QItemSelectionModel.NoUpdate)
            self.table.sync_selection_from_checks()
        finally:
            self.table.blockSignals(False)
        extra = [part for part in pending if part not in removed and part not in self.ids]
        self.input.setPlainText('\n'.join(self.ids + extra + invalid))
        if self.ids:
            self.update_download_detail(self.selected_part())
            if self.current_preview in removed:
                self.show_preview(self.selected_part())
        elif self.current_preview in removed:
            self.clear_preview()
        if not self.ids:
            self.detail.clear()
            self.detail.hide()
            self.detail.setToolTip('')
            self.part_folder_button.setEnabled(False)
        self.summary.setText(ui_message('{0} 个器件', len(self.ids)))
        if not self.progress_cancelled:
            self.reset_idle_progress()
        self.download_selection_changed()
        self.run_status.setText(ui_message('已从下载列表删除 {0} 个器件，剩余 {1} 个。已下载文件保留。', len(removed), len(self.ids)))
        log_event('INFO', 'queue.deleted', count=len(removed), remaining=len(self.ids))
        if self.ids:
            self.request_component_info()
        return len(removed)

    def clear_preview(self):
        self.product_preview.clear()
        self.current_preview = self.current_3d = ''
        self.web_revision += 1
        self.model_pending = self.library_pending = self.pdf_pending = None
        self.footprint_pending = None
        for worker in (self.model_worker, self.library_worker, self.pdf_worker, self.footprint_worker):
            if worker:
                worker.cancelled.set()
        self.footprint_check_chip.setVisible(False)
        self.footprint_scan_armed = ''
        self.footprint_scan_shown_for = ''
        self.footprint_scan_dismissed_for = ''
        self.footprint_scan_manual = False
        self.footprint_displayed_part = ''
        self.footprint_loading_part = ''
        self.footprint_manual_pending = ''
        self.footprint_view.stop_scan()
        self.model_check_chip.setVisible(False)
        self.model_check_pending = None
        self.model_check_ready_for = ''
        self.model_scan_dismissed_for = ''
        self.model_scan_manual = False
        self._reset_model_scan()
        if self.model_check_worker:
            self.model_check_worker.cancelled.set()
        self.ai_review_button.hide()
        self.datasheet_chip.setVisible(False)
        self.pdf_preview.clear()
        self.web_model, self.web_error = None, ''
        self.web_state = ('empty', '')
        self.preview_stack.setCurrentWidget(self.preview_empty)
        self.set_preview_caption('')
        self.preview_hint.setText(ui_text('载入列表后开始预览'))
        self.symbol_unit_box.hide()
        self.symbol_unit_box.clear()
        self.symbol_unit_part = ''
        if self.symbol_split_multipart:
            self.symbol_split_multipart = False
            self.update_merge_controls()
        self.reload_button.setEnabled(False)
        self.fit_button.setEnabled(False)
        self.store_button.setEnabled(False)
        self.on_preview_state(*self.web_state)

    def select_all_downloads(self):
        self.change_download_selection()

    def invert_download_selection(self):
        self.change_download_selection(invert=True)

    def change_download_selection(self, invert=False):
        log_event('DEBUG', 'queue.selection_changed', action='invert' if invert else 'select_all')
        if self.batch_running:
            return
        self.table.blockSignals(True)
        try:
            for row in range(len(self.ids)):
                item = self.table.item(row, DOWNLOAD_COLUMN)
                item.setCheckState(Qt.Unchecked if invert and item.checkState() == Qt.Checked else Qt.Checked)
        finally:
            self.table.blockSignals(False)
        self.table.sync_selection_from_checks()
        self.download_selection_changed()

    @traced('settings.choose_export_folder')
    def choose_folder(self):
        def selected(folder):
            self.path_input.setText(folder)
            self.save_settings()
            log_event('INFO', 'settings.export_folder_changed')
        self.folder_page = choose_path(self, ui_text('选择模型保存目录'), self.path_input.text(), selected, directory=True)

    def open_output(self):
        try:
            path = self.export_options().output_root()
        except DownloadError as exc:
            self.run_status.setText(str(exc))
            return
        if path.is_dir():
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))
            log_event('INFO' if opened else 'WARNING', 'navigation.output_folder', opened=opened)
        else:
            log_event('WARNING', 'navigation.output_folder', opened=False, reason='not_created')
            self.run_status.setText(ui_text('目录尚未创建，开始下载时会自动创建'))

    def set_running(self, running):
        self.batch_running = running
        self.symbol_style_box.setEnabled(not running)
        if self.favorites_dialog:
            self.favorites_dialog.set_import_enabled(not running)
        for widget in (self.input, self.clear_button, self.path_input, self.browse_button, self.queue_button,
                       self.step_box, self.obj_box, self.pdf_box, self.bom_box, self.strip_logo_box,
                       self.schlib_box, self.pcblib_box):
            widget.setEnabled(not running)
        self.update_merge_controls()
        self.table.blockSignals(True)
        try:
            for row in range(len(self.ids)):
                item = self.table.item(row, DOWNLOAD_COLUMN)
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled if running else item.flags() | Qt.ItemIsEnabled)
        finally:
            self.table.blockSignals(False)
        self.table.sync_selection_from_checks()
        self.download_selection_changed()

    def library_mode(self, target=None):
        target = target or self.export_target_box.currentData()
        if target == 'cadence':
            return 'individual'
        if target == 'kicad':
            return 'append' if self.kicad_lib_append_box.isChecked() else 'merge' if self.kicad_lib_merge_box.isChecked() else 'individual'
        return 'append' if self.lib_append_box.isChecked() else 'merge' if self.lib_merge_box.isChecked() else 'individual'

    def change_kicad_merge_mode(self, checked):
        self.change_kicad_library_mode('merge', checked)

    def change_kicad_library_mode(self, mode, checked):
        other = self.kicad_lib_append_box if mode == 'merge' else self.kicad_lib_merge_box
        if checked:
            other.setChecked(False)
        if mode == 'append':
            if checked and self._normal_kicad_library_formats is None:
                self._normal_kicad_library_formats = (self.kicad_symbol_box.isChecked(), self.kicad_footprint_box.isChecked())
            elif not checked and self._normal_kicad_library_formats is not None:
                values, self._normal_kicad_library_formats = self._normal_kicad_library_formats, None
                for box, value in zip((self.kicad_symbol_box, self.kicad_footprint_box), values):
                    box.blockSignals(True)
                    box.setChecked(value)
                    box.blockSignals(False)
        if mode == 'merge' and checked and not any(box.isChecked() for box in (self.kicad_merge_symbol_box, self.kicad_merge_footprint_box)):
            self.kicad_merge_symbol_box.setChecked(True)
            self.kicad_merge_footprint_box.setChecked(True)
        self.update_merge_controls()
        log_event('INFO', 'export.mode_changed', target='kicad', mode=self.library_mode('kicad'))

    def change_library_mode(self, mode, checked):
        other = self.lib_append_box if mode == 'merge' else self.lib_merge_box
        if checked:
            other.setChecked(False)
        if mode == 'append':
            if checked and self._normal_library_formats is None:
                self._normal_library_formats = (self.schlib_box.isChecked(), self.pcblib_box.isChecked())
            elif not checked and self._normal_library_formats is not None:
                values, self._normal_library_formats = self._normal_library_formats, None
                for box, value in zip((self.schlib_box, self.pcblib_box), values):
                    box.blockSignals(True)
                    box.setChecked(value)
                    box.blockSignals(False)
        if mode == 'merge' and checked and not any(box.isChecked() for box in (self.merge_schlib_box, self.merge_pcblib_box)):
            self.merge_schlib_box.setChecked(True)
            self.merge_pcblib_box.setChecked(True)
        self.update_merge_controls()
        log_event('INFO', 'export.mode_changed', target='ad', mode=self.library_mode('ad'))

    def append_clicked(self, checked):
        if checked:
            self.configure_export_targets()

    def update_merge_controls(self):
        export_card = getattr(self, 'export_card', None)
        if export_card is not None:
            export_card.setUpdatesEnabled(False)
        try:
            self._apply_merge_controls()
        finally:
            if export_card is not None:
                export_card.setUpdatesEnabled(True)

    def _apply_merge_controls(self):
        target = self.export_target_box.currentData()
        ad, kicad, cadence = target == 'ad', target == 'kicad', target == 'cadence'
        append = self.library_mode() == 'append' and self.selected_formats() != ('PDF',) and not cadence
        values = self.export_targets if ad else self.kicad_export_targets if kicad else {}
        target_keys = ('schlib_target', 'pcblib_target') if ad else ('kicad_symbol_target', 'kicad_footprint_target')
        merging = ad and self.lib_merge_box.isChecked()
        self.export_target_box.setEnabled(not self.batch_running)
        self.target_options_stack.setCurrentIndex(2 if cadence else 1 if kicad else 0)
        self.bind_3d_box.setEnabled(not self.batch_running)
        if ad:
            model_visible = self.pcblib_box.isChecked()
        elif kicad:
            model_visible = self.kicad_footprint_box.isChecked()
        else:
            model_visible = self.cadence_footprint_box.isChecked()
        self.model_options.setVisible(model_visible)
        self.model_options_label.setVisible(model_visible)
        logo_eligible = self.step_box.isChecked() or (model_visible and self.bind_3d_box.isChecked())
        split_locked = bool(getattr(self, 'symbol_split_multipart', False))
        split_enabled = not self.batch_running and not split_locked
        self.split_symbol_box.setEnabled(split_enabled)
        self.split_symbol_edit_button.setEnabled(split_enabled)
        split_tip = ui_text('官方已提供多单元符号，无需拆分；导出时直接使用官方多部件结构。') if split_locked else ''
        self.split_symbol_box.setToolTip(split_tip)
        self.split_symbol_edit_button.setToolTip(split_tip)
        self.strip_logo_box.setEnabled(not self.batch_running and logo_eligible)
        if not logo_eligible and self.strip_logo_box.isChecked():
            self.strip_logo_box.setChecked(False)
        self.ad_3d_layer_options.setVisible(ad)
        self.ad_3d_layer_box.setEnabled(not self.batch_running and ad and self.bind_3d_box.isChecked())
        self.kicad_3d_mode_box.setVisible(kicad)
        self.kicad_3d_mode_box.setEnabled(not self.batch_running and kicad and self.bind_3d_box.isChecked())
        for widget in (self.kicad_symbol_box, self.kicad_footprint_box):
            widget.setEnabled(not self.batch_running and kicad)
        kicad_enabled = not self.batch_running and kicad
        self.kicad_lib_merge_box.setEnabled(kicad_enabled)
        self.kicad_lib_append_box.setEnabled(kicad_enabled)
        self.kicad_merge_options.setVisible(kicad and self.kicad_lib_merge_box.isChecked())
        for box, name, format_box, keep in (
            (self.kicad_merge_symbol_box, self.kicad_symbol_name_input, self.kicad_symbol_box, self.keep_kicad_symbol_box),
            (self.kicad_merge_footprint_box, self.kicad_footprint_name_input, self.kicad_footprint_box, self.keep_kicad_footprint_box)):
            enabled = kicad_enabled and self.kicad_lib_merge_box.isChecked() and format_box.isChecked()
            box.setEnabled(enabled)
            name.setEnabled(enabled and box.isChecked())
            keep.setEnabled(enabled and box.isChecked())
        self.kicad_electrical_box.setEnabled(kicad_enabled and self.kicad_symbol_box.isChecked())
        cadence_enabled = not self.batch_running and cadence
        for widget in (self.cadence_symbol_box, self.cadence_footprint_box):
            widget.setEnabled(cadence_enabled)
        self.cadence_name_input.setEnabled(cadence_enabled and (self.cadence_symbol_box.isChecked()
                                                                 or self.cadence_footprint_box.isChecked()))
        self.cadence_version_box.setEnabled(cadence_enabled and (self.cadence_symbol_box.isChecked() or self.cadence_footprint_box.isChecked()))
        self.cadence_panel.setVisible(cadence and (self.cadence_symbol_box.isChecked() or self.cadence_footprint_box.isChecked()))
        self.merge_options.setVisible(merging)
        self.append_options.setVisible(append)
        for widget in (self.lib_merge_box, self.lib_append_box):
            widget.setEnabled(not self.batch_running and ad)
        self.append_configure_button.setEnabled(not self.batch_running)
        for widget in (self.path_input, self.browse_button):
            widget.setEnabled(not self.batch_running and not append)
        targeted = append and any(values.get(key) for key in target_keys)
        for key, format_box in (('schlib_target', self.schlib_box), ('pcblib_target', self.pcblib_box)):
            if targeted and ad:
                format_box.blockSignals(True)
                format_box.setChecked(bool(values.get(key)))
                format_box.blockSignals(False)
            format_box.setEnabled(not self.batch_running and ad and not targeted)
        for key, format_box in (('kicad_symbol_target', self.kicad_symbol_box), ('kicad_footprint_target', self.kicad_footprint_box)):
            if targeted and kicad:
                format_box.blockSignals(True)
                format_box.setChecked(bool(values.get(key)))
                format_box.blockSignals(False)
            format_box.setEnabled(kicad_enabled and not targeted)
        for box, name, format_box, keep in (
                (self.merge_schlib_box, self.schlib_name_input, self.schlib_box, self.keep_schlib_box),
                (self.merge_pcblib_box, self.pcblib_name_input, self.pcblib_box, self.keep_pcblib_box)):
            enabled = not self.batch_running and merging and format_box.isChecked()
            box.setEnabled(enabled)
            keep.setEnabled(enabled and box.isChecked())
            name.setEnabled(enabled and box.isChecked())
        targets = [values[key] for key in target_keys if values.get(key)]
        summary = [ui_message('追加到 {0} 份已有库', len(targets))] if targets else []
        if values.get('project_path') and not targets:
            summary.append(ui_text('下载后加入 PCB 工程'))
        if values.get('keep_individual'):
            summary.append(ui_text('独立导出器件'))
        self.targets_summary.setText(' · '.join(summary) or ui_text('请配置已有库或 PCB 工程'))
        self.update_start_button()
        if hasattr(self, 'export_card'):
            # Invalidate the nested KiCad row hint only when controls change;
            # doing this in the queued resize handler would schedule itself.
            self._invalidate_target_layouts(update_geometry=True)
            for widget in (self.kicad_options, self.cadence_options, self.ad_options_page,
                           self.kicad_options_page, self.cadence_options_page,
                           self.target_options_stack, self.library_options):
                widget.updateGeometry()
            self.export_card.layout().invalidate()
            self.library_options.layout().activate()
            self.export_card.layout().activate()
            self.adjust_export_layout()

    def align_top_sections(self):
        def needed_height(widget):
            layout = widget.layout()
            height = widget.sizeHint().height()
            if layout is not None and layout.hasHeightForWidth():
                height = max(height, layout.heightForWidth(max(widget.width(), widget.minimumWidth())))
            return height
        top_margin = self.preview_card.layout().contentsMargins().top()
        input_height = needed_height(self.input_card)
        header_height = max(input_height - top_margin, needed_height(self.preview_header))
        if self.input_card.minimumHeight() != input_height or self.input_card.maximumHeight() != input_height:
            self.input_card.setFixedHeight(input_height)
        if self.preview_header.minimumHeight() != header_height or self.preview_header.maximumHeight() != header_height:
            self.preview_header.setFixedHeight(header_height)

    def _invalidate_target_layouts(self, *, update_geometry=False):
        """Clear nested layout caches (including hidden stack pages).

        Hidden pages keep stale inner row hints until invalidated, which would
        otherwise make the stacked options change height on the first switch.
        """
        def invalidate(layout):
            for index in range(layout.count()):
                child = layout.itemAt(index).layout()
                if child is not None:
                    invalidate(child)
            layout.invalidate()

        for widget in (self.ad_format_options, self.merge_options, self.kicad_options,
                       self.cadence_options, self.cadence_panel,
                       self.ad_options_page, self.kicad_options_page, self.cadence_options_page,
                       self.target_options_stack, self.library_options, self.export_card):
            if widget.layout() is not None:
                invalidate(widget.layout())
            if update_geometry:
                widget.updateGeometry()

    def adjust_export_layout(self):
        def minimum_height(widget):
            margins = widget.contentsMargins()
            layout = widget.layout()
            wrapped = layout.minimumHeightForWidth(widget.contentsRect().width()) if layout else -1
            return max(widget.minimumSizeHint().height(), wrapped + margins.top() + margins.bottom())
        # Finish card, canvas and scrollbar geometry before painting a new mode.
        # A queued minimum-height update used to paint a compressed intermediate
        # layout, then jump again when QScrollArea resized its canvas.
        canvas = self.content_scroll.widget()
        enabled = self.content_scroll.updatesEnabled()
        self.content_scroll.setUpdatesEnabled(False)
        try:
            label_height = max(self.library_label.sizeHint().height(),
                               self.export_target_box.sizeHint().height())
            if self.library_label.minimumHeight() != label_height or self.library_label.maximumHeight() != label_height:
                self.library_label.setFixedHeight(label_height)
            for _ in range(3):  # A scrollbar can change the width and wrapped height.
                self.align_top_sections()
                before = (canvas.size(), self.workspace_splitter.minimumHeight(), self.export_card.minimumHeight())
                height = max(minimum_height(self.workspace_splitter.widget(i)) for i in range(self.workspace_splitter.count()))
                self.workspace_splitter.setMinimumHeight(height)
                self.export_card.setMinimumHeight(minimum_height(self.export_card))
                canvas.layout().activate()
                height = max(self.content_scroll.viewport().height(), minimum_height(canvas))
                width = max(self.content_scroll.viewport().width(), canvas.minimumSizeHint().width(), canvas.minimumWidth())
                canvas.resize(width, height)
                canvas.layout().activate()
                QApplication.sendEvent(self.content_scroll, QEvent(QEvent.LayoutRequest))
                if before == (canvas.size(), self.workspace_splitter.minimumHeight(), self.export_card.minimumHeight()):
                    break
        finally:
            self.content_scroll.setUpdatesEnabled(enabled)
        if not self._splitter_ready and self.workspace_splitter.width() > 200:
            self._splitter_ready = True
            self.workspace_splitter.reset_sizes()
        available = self.screen().availableGeometry()
        self.setMinimumSize(min(1060, available.width()), min(740, available.height()))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.LayoutRequest, QEvent.Resize) and not self.export_layout_timer.isActive():
            self.export_layout_timer.start(0)
        return super().eventFilter(watched, event)

    def configure_export_targets(self):
        target = self.export_target_box.currentData()
        if target == 'cadence':
            return
        values = self.export_targets if target == 'ad' else self.kicad_export_targets
        target_keys = ('schlib_target', 'pcblib_target') if target == 'ad' else ('kicad_symbol_target', 'kicad_footprint_target')
        format_boxes = (self.schlib_box, self.pcblib_box) if target == 'ad' else (self.kicad_symbol_box, self.kicad_footprint_box)
        append_box = self.lib_append_box if target == 'ad' else self.kicad_lib_append_box
        current = getattr(self, 'export_dialog', None)
        if current is not None and not current._page_finished:
            if current.target == target:
                current.show()
                current.raise_()
                current.activateWindow()
                return
            current.reject()
        if current is not None:
            current.deleteLater()
        dialog = self.export_dialog = ExportTargetsDialog(values, self, target=target)
        dialog.import_requested.connect(lambda values: self.start_existing_library_import(values, dialog))
        def completed(result):
            if result == dialog.DialogCode.Accepted:
                if target == 'ad':
                    self.export_targets = dialog.values
                else:
                    self.kicad_export_targets = dialog.values
                if not any(dialog.values[key] for key in target_keys) and not any(box.isChecked() for box in format_boxes):
                    for box in format_boxes:
                        box.setChecked(True)
                self.update_merge_controls()
                self.save_settings()
            elif not any(values.get(key) for key in target_keys + ('project_path',)):
                append_box.setChecked(False)
        dialog.finished.connect(completed)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def selected_formats(self):
        choices = [('STEP', self.step_box), ('OBJ', self.obj_box), ('PDF', self.pdf_box)]
        target = self.export_target_box.currentData()
        if target == 'kicad':
            choices += [('KICAD_SYMBOL', self.kicad_symbol_box), ('KICAD_FOOTPRINT', self.kicad_footprint_box)]
        elif target == 'cadence':
            choices += [('ORCAD_OLB', self.cadence_symbol_box), ('ALLEGRO_PCB', self.cadence_footprint_box)]
        else:
            choices += [('SCHLIB', self.schlib_box), ('PCBLIB', self.pcblib_box)]
        return tuple(name for name, box in choices if box.isChecked())

    def symbol_split_toggled(self, checked=False):
        self.save_settings()
        if not self.current_preview or not hasattr(self, 'library_cache'):
            return
        self.library_cache.clear()
        if self.preview_mode in ('symbol', 'footprint'):
            self.show_library_preview(self.current_preview, reload=True)

    def edit_symbol_split(self):
        part = self.current_preview or self.selected_part()
        if not part:
            notify(self, ui_text('编辑符号分组'), ui_text('请先载入并预览一个器件'), severity='warning')
            return
        if getattr(self, 'symbol_split_multipart', False):
            notify(self, ui_text('符号拆分'),
                   ui_text('官方已提供多单元符号，无需拆分；导出时直接使用官方多部件结构。'),
                   severity='warning')
            return
        log_event('INFO', 'symbol_split.dialog_opened', part=safe_part(part))
        was_split = self.split_symbol_box.isChecked()
        dialog = SymbolSplitDialog(part, self, split_active=was_split)
        self.symbol_split_dialog = dialog
        saved = bool(dialog.exec())
        self.symbol_split_dialog = None
        split_ready = bool(dialog.groups) and len(dialog.groups) >= 2 and all(
            group.get('pins') for group in dialog.groups)
        dialog.deleteLater()
        if not saved:
            return
        self.split_symbol_box.blockSignals(True)
        self.split_symbol_box.setChecked(split_ready)
        self.split_symbol_box.blockSignals(False)
        self.save_settings()
        self.library_cache.clear()
        if self.preview_mode in ('symbol', 'footprint') and self.current_preview:
            self.show_library_preview(self.current_preview, reload=True)

    def export_options(self):
        formats = self.selected_formats()
        common = dict(bom=self.bom_box.isChecked(),
                      strip_step_logo=self.strip_logo_box.isChecked(),
                      split_symbols=self.split_symbol_box.isChecked(),
                      bom_metadata={part: dict(info) for part, info in self.component_info.items()
                                    if isinstance(info, dict)})
        if formats == ('PDF',):
            return Options(Path(self.path_input.text().strip()).expanduser().resolve(), formats,
                           bind_3d_models=False, **common)
        target = self.export_target_box.currentData()
        ad, kicad, cadence = target == 'ad', target == 'kicad', target == 'cadence'
        merge = ad and self.lib_merge_box.isChecked()
        append = self.library_mode() == 'append' and (bool(formats) or not common['bom']) and not cadence
        kicad_merge = kicad and self.kicad_lib_merge_box.isChecked()
        return Options(Path(self.path_input.text().strip()).expanduser().resolve(), formats,
                       merge and self.merge_schlib_box.isChecked(), merge and self.merge_pcblib_box.isChecked(),
                       self.schlib_name_input.text(), self.pcblib_name_input.text(),
                       merge and self.keep_schlib_box.isChecked(), merge and self.keep_pcblib_box.isChecked(),
                       append_mode=append,
                       export_target=target,
                       symbol_style=self.symbol_style_box.currentData(),
                       kicad_merge_symbols=kicad_merge and self.kicad_symbol_box.isChecked() and self.kicad_merge_symbol_box.isChecked(),
                       kicad_merge_footprints=kicad_merge and self.kicad_footprint_box.isChecked() and self.kicad_merge_footprint_box.isChecked(),
                       kicad_electrical_policy=self.kicad_electrical_box.currentData(),
                       bind_3d_models=self.bind_3d_box.isChecked(),
                       ad_3d_layer=self.ad_3d_layer_box.currentData(),
                       kicad_3d_mode=self.kicad_3d_mode_box.currentData(),
                       kicad_symbol_name=self.kicad_symbol_name_input.text().strip() if kicad_merge and self.kicad_merge_symbol_box.isChecked() else '',
                       kicad_footprint_name=self.kicad_footprint_name_input.text().strip() if kicad_merge and self.kicad_merge_footprint_box.isChecked() else '',
                       keep_kicad_symbols=kicad_merge and self.keep_kicad_symbol_box.isChecked(),
                       keep_kicad_footprints=kicad_merge and self.keep_kicad_footprint_box.isChecked(),
                       cadence_library_name=self.cadence_name_input.text().strip() if cadence else 'LC-Lib Conversion Tools',
                       cadence_version=(self.cadence_version_box.currentData() or '') if cadence else '',
                       **((self.export_targets if ad else self.kicad_export_targets) if append else {}),
                       **common)

    def start_batch(self):
        try:
            self._start_batch()
        except Exception as exc:
            record_error(exc, 'download.start_failed', stage='start')
            if self.worker and self.worker.isRunning():
                self.worker.cancelled.set()
            else:
                self.set_running(False)
            self.run_status.setText(ui_text('下载启动失败，请重试。错误详情已记录到日志。'))
            notify(self, ui_text('无法开始下载'), self.run_status.source_text(), severity='error')

    def _start_batch(self):
        if self.batch_running or self.worker and self.worker.isRunning():
            return
        formats = self.selected_formats()
        if not formats and not self.bom_box.isChecked():
            self.run_status.setText(ui_text('请至少选择一种模型、PDF、AD 或 KiCad 元件库格式，或勾选 BOM（Excel）'))
            notify(self, ui_text('无法开始下载'), self.run_status.source_text(), severity='warning')
            return
        if (formats == ('PDF',) or not formats or self.library_mode() != 'append') and not self.path_input.text().strip():
            self.run_status.setText(ui_text('请选择保存目录'))
            notify(self, ui_text('无法开始下载'), self.run_status.source_text(), severity='warning')
            return
        ids, invalid, _ = parse_part_numbers(self.input.toPlainText())
        if invalid or not ids or ids != self.ids:
            if not self.load_queue():
                return
        rows = self.checked_rows()
        if not rows:
            self.run_status.setText(ui_text('请至少勾选一个要下载的器件'))
            notify(self, ui_text('无法开始下载'), self.run_status.source_text(), severity='warning')
            return
        try:
            options = self.export_options()
            destination = options.output_root()
            options.merged_paths()
            options.validate_targets()
        except (DownloadError, OSError, UnicodeError) as exc:
            record_error(exc, 'export.validation_failed', mode=self.library_mode(), stage='validate')
            self.run_status.setText(str(exc))
            notify(self, ui_text('无法开始下载'), self.run_status.source_text(), severity='error')
            return
        try:
            destination.mkdir(parents=True, exist_ok=True)
            if not os.access(destination, os.W_OK):
                raise PermissionError(ui_text('下载目录不可写'))
        except OSError as exc:
            record_error(exc, 'download.destination_unwritable')
            self.run_status.setText(ui_text('保存目录不可写：') + str(exc))
            notify(self, ui_text('无法开始下载'), self.run_status.source_text(), severity='error')
            return
        self.batch_ids = [self.ids[row] for row in rows]
        self.progress_cancelled = False
        self.progress_idle_timer.stop()
        self.progress_fade.stop()
        self.progress_opacity.setOpacity(0.0)
        for row in rows:
            self.results.pop(self.ids[row], None)
            item = self.table.item(row, RESULT_COLUMN)
            item.setText(ui_text('等待下载'))
            item.setToolTip('')
            item.setForeground(QColor(theme_manager().tokens['text']))
        self.progress_bar.setFraction(0, immediate=True)
        self.progress_opacity.setOpacity(1.0)
        self.summary.setText(ui_message('{0} 个器件', len(self.ids)))
        if not options.append_mode:
            self.path_input.setText(str(destination))
        self.save_settings()
        self.set_running(True)
        self.run_status.setText(ui_message('开始下载，共勾选 {0} 个器件…', len(rows)))
        worker = BatchWorker(self.batch_ids[:], options, self, rows=rows)
        self.worker = worker
        worker.phase.connect(self.update_phase)
        worker.progress_changed.connect(self.update_batch_progress)
        worker.result.connect(self.update_result)
        worker.completed.connect(self.complete_batch)
        worker.finished.connect(self.worker_finished)
        worker.start()

    def start_existing_library_import(self, values, dialog):
        if self.batch_running or self.worker and self.worker.isRunning():
            return
        try:
            options = Options(default_download_directory(), (), append_mode=True, export_target=dialog.target, **values)
            has_targets = bool(options.existing_targets() and options.project_path)
        except (DownloadError, ValueError, OSError) as exc:
            record_error(exc, 'export.existing_import_rejected', stage='validate')
            dialog.status.setText(ui_text('无法使用所选文件：') + str(exc))
            return
        if not has_targets:
            dialog.status.setText(ui_text('请在“追加”中指定已有库和 PCB 工程'))
            log_event('WARNING', 'export.existing_import_rejected', reason='missing_targets_or_project_link')
            return
        self.set_running(True)
        dialog.set_import_running(True)
        self.run_status.setText(ui_text('正在将指定库加入 PCB 工程…'))
        dialog.status.setText(self.run_status.text())
        worker = LibraryImportWorker(options, self)
        self.worker = worker
        worker.completed.connect(self.complete_existing_library_import)
        worker.completed.connect(lambda result, error: dialog.status.setText(self.run_status.text()))
        worker.finished.connect(lambda: dialog.set_import_running(False))
        worker.finished.connect(self.worker_finished)
        worker.start()

    def complete_existing_library_import(self, result, error):
        self.run_status.setText(error if error else
            ui_message('工程导入完成：新增 {0} 份库，跳过 {1} 份已有引用。', result['added'], result['skipped']))
        notify(self, ui_text('工程库导入'), self.run_status.source_text(), severity='error' if error else 'success')
        self.batch_done.emit()

    def update_phase(self, row, status, title):
        result = self.results.get(self.ids[row])
        if result is not None and result.status != ui_text('等待合并'):
            return
        self.table.item(row, RESULT_COLUMN).setText(status)
        if title:
            self.table.item(row, MODEL_COLUMN).setText(title)
        batch_ids = self.batch_ids or self.ids
        completed = sum(part in self.results and self.results[part].status != ui_text('等待合并') for part in batch_ids)
        self.run_status.setText(ui_message('已完成 {0} / {1} · {2} · {3}', completed, len(batch_ids), self.ids[row], ui_text(status)))

    def update_batch_progress(self, fraction):
        sender = self.sender()
        if isinstance(sender, BatchWorker) and sender is not self.worker:
            return
        if self.batch_running and not self.progress_cancelled:
            self.progress_bar.setFraction(fraction)

    def update_result(self, row, result):
        sender = self.sender()
        if isinstance(sender, BatchWorker) and sender is not self.worker:
            return
        self.results[result.part] = result
        item = self.table.item(row, RESULT_COLUMN)
        item.setText(result.status)
        summary = compact_result_summary(result.message)
        if summary:
            more = ' '.join(str(result.message).split()) != summary
            item.setToolTip(ui_text(summary) + ('\n' + ui_text('完整说明见「消息」') if more else ''))
        else:
            item.setToolTip('')
        role = {ui_text('成功'): 'success', ui_text('部分完成'): 'warning', ui_text('失败'): 'error', ui_text('无模型'): 'warning', ui_text('无数据手册'): 'warning', ui_text('已取消'): 'muted'}.get(result.status, 'text')
        item.setForeground(QColor(theme_manager().tokens[role]))
        if result.model_diagnostics and any(d.get('severity') == 'warning' for d in result.model_diagnostics):
            item.setForeground(QColor(theme_manager().tokens['warning']))
        if isinstance(result.footprint_report, dict) and (result.footprint_report.get('errors') or result.footprint_report.get('warnings')):
            item.setForeground(QColor(theme_manager().tokens['warning']))
        info = self.component_info.get(result.part, {})
        title = result.title or info.get('title', '')
        model = result.model or info.get('model', '')
        model_item = self.table.item(row, MODEL_COLUMN)
        if title or model:
            updated = {**info, 'title': title, 'model': model}
            for key in ('brand', 'package', 'stock', 'price', 'currency_symbol', 'description'):
                value = getattr(result, key, '')
                if value not in (None, '') and updated.get(key) in (None, ''):
                    updated[key] = value
            self.component_info[result.part] = updated
            model_item.setText(title or model)
            model_item.setToolTip(self.component_tooltip(updated))
            self._update_metadata_items(row, updated)
        self.selection_changed()
        self._refresh_cadence_library_name()
        self.schedule_queue_save()

    def complete_batch(self, results):
        ok = sum(r.status == ui_text('成功') for r in results)
        partial = sum(r.status == ui_text('部分完成') for r in results)
        failed = sum(r.status in (ui_text('失败'), ui_text('无模型'), ui_text('无数据手册')) for r in results)
        cancelled = sum(r.status == ui_text('已取消') for r in results)
        self.run_status.setText(ui_message('完成 · 成功 {0} · 部分完成 {1} · 失败或无资料 {2} · 取消 {3}', ok, partial, failed, cancelled))
        self.summary.setText(ui_message('{0} / {1} 成功', ok, len(results)))
        stopped = bool(cancelled or self.worker and self.worker.cancelled.is_set())
        self.progress_idle_timer.stop()
        self.progress_fade.stop()
        self.progress_opacity.setOpacity(1.0)
        if stopped:
            self.reset_cancelled_progress()
        else:
            self.progress_bar.setFraction(1)
        self.progress_idle_timer.start()
        if stopped:
            title = ui_text('下载已停止')
        elif not ok and not partial and failed:
            title = ui_text('下载失败')
        elif not ok and partial:
            title = ui_text('下载部分完成')
        else:
            title = ui_text('下载完成')
        notify(self, title, self.run_status.source_text(),
               severity='warning' if partial or failed or stopped else 'success',
               details='\n'.join(r.part + ' · ' + r.status + ' · ' + r.message for r in results))
        missing = [r for r in results if r.pdf_status == 'missing']
        if missing and not stopped:
            report = next((r.pdf_report for r in missing if r.pdf_report), '')
            notify(self, ui_text('PDF 数据手册缺失'),
                   ui_message('立创商城未提供 {0} 个元件的数据手册，型号和品牌已写入 PDF/缺少pdf元件型号.txt。', len(missing))
                   if report else ui_text('缺失 PDF 清单保存失败，请在器件结果中查看错误。'), severity='warning',
                   details='\n'.join(r.part + ' · ' + (r.pdf_model or r.title) + ' · ' + (r.brand or ui_text('未提供')) for r in missing)
                           + ('\n' + report if report else ''))
        affected = [r for r in results if any(d.get('severity') in ('warning', 'error') for d in r.model_diagnostics)]
        if affected:
            details = '\n'.join(r.part + ' · ' + '；'.join(
                ui_text(d['message']) for d in r.model_diagnostics if d.get('severity') in ('warning', 'error')) for r in affected)
            numbers = '\n'.join(r.part for r in affected)
            self._model_toast = notify(self, ui_text('3D 模型提醒'),
                ui_message('本批 {0} 个元件需要核对 3D 模型，具体原因见器件结果。', len(affected)),
                severity='warning', actions=((ui_text('复制元件编号'), lambda: QApplication.clipboard().setText(numbers)),
                                            (ui_text('复制详情'), lambda: QApplication.clipboard().setText(details))), details=details)
        flagged_footprints = [r for r in results if isinstance(r.footprint_report, dict)
                              and (r.footprint_report.get('errors') or r.footprint_report.get('warnings'))]
        if flagged_footprints:
            details = '\n'.join(r.part + ' · ' + str(r.footprint_report.get('summary', '')) for r in flagged_footprints)
            numbers = '\n'.join(r.part for r in flagged_footprints)
            self._footprint_toast = notify(self, ui_text('封装检查提醒'),
                ui_message('本批 {0} 个元件的封装检查发现需要核对的项目，已在器件结果中标出。', len(flagged_footprints)),
                severity='warning', actions=((ui_text('复制元件编号'), lambda value=numbers: QApplication.clipboard().setText(value)),
                                            (ui_text('复制详情'), lambda value=details: QApplication.clipboard().setText(value))),
                details=details)
        bom_file = next((r.bom_file for r in results if r.bom_file and not stopped), '')
        if bom_file:
            notify(self, ui_text('BOM 清单已生成'), ui_message('已保存到 {0}', bom_file), severity='success')
        elif self.bom_box.isChecked() and not stopped:
            bom_errors = [r for r in results if any('BOM 清单生成失败' in error for error in r.export_errors)]
            if bom_errors:
                notify(self, ui_text('BOM 清单生成失败'),
                       ui_message('批量已执行，但 {0} 个器件对应的 BOM 清单未能写入，请在结果中查看错误。', len(bom_errors)),
                       severity='error', details='\n'.join(bom_errors[0].export_errors))
        self.save_download_queue()
        self.batch_done.emit()

    def worker_finished(self):
        self.set_running(False)
        if self.close_when_finished:
            self.close()

    def reset_idle_progress(self, *, force=False):
        if self.batch_running:
            return
        self.progress_idle_timer.stop()
        self.progress_fade.stop()
        if force or not self.progress_cancelled:
            self.progress_opacity.setOpacity(0.0)
            self.progress_bar.setFraction(0, immediate=True)

    def fade_completed_progress(self):
        if self.batch_running:
            return
        log_event('DEBUG', 'download.progress_idle', from_percent=round(self.progress_bar.value() / 100, 2))
        self.progress_fade.stop()
        self.progress_fade.setStartValue(self.progress_opacity.opacity())
        self.progress_fade.setEndValue(0.0)
        self.progress_fade.start()

    def reset_cancelled_progress(self):
        if not self.progress_cancelled:
            self.progress_cancelled = True
            log_event('INFO', 'download.progress_reset', reason='cancelled',
                      from_percent=round(self.progress_bar.value() / 100, 2), target_percent=0)
            self.progress_bar.resetAnimated()

    @traced('download.stop_requested', level='INFO')
    def stop_batch(self):
        if self.worker:
            if self.worker.cancelled.set() is False:
                return
            self.reset_cancelled_progress()
            self.start_button.setEnabled(False)
            self.run_status.setText(ui_text('正在停止并清理本次下载的文件，请等待当前请求结束…'))

    def selected_part(self):
        row = self.table.currentRow()
        return self.ids[row] if 0 <= row < len(self.ids) else ''

    def selection_changed(self):
        part = self.selected_part()
        self.update_download_detail(part)
        self._refresh_cadence_library_name()
        if part and part != self.current_preview:
            self.show_preview(part)

    def set_preview_caption(self, text):
        self.preview_caption.setText(text)
        if hasattr(self, 'export_layout_timer'):
            self.export_layout_timer.start(0)

    def update_download_detail(self, part):
        self.store_button.setEnabled(bool(part or self.current_preview))
        result = self.results.get(part)
        self.part_folder_button.setEnabled(bool(result and result.folder and Path(result.folder).is_dir()))
        text, more = download_detail_text(part, result.message) if result else ('', False)
        if text:
            self.detail.setText(text)
            self.detail.setToolTip(ui_text('完整说明见「消息」') if more else '')
            self.detail.show()
        else:
            self.detail.clear()
            self.detail.setToolTip('')
            self.detail.hide()

    def _setup_preview(self):
        self.web = WebViewWidget(self.preview_stack)
        page = PreviewPage(self.web_profile, self.web)
        page.state.connect(self.on_web_preview_state)
        page.scanDismissed.connect(self.dismiss_model_scan)
        self.web.setPage(page)
        self.web.loadFinished.connect(self.on_viewer_page_loaded)
        page.renderProcessTerminated.connect(self.on_viewer_terminated)
        self.web.setContextMenuPolicy(Qt.NoContextMenu)
        self.preview_stack.addWidget(self.web)

    def set_preview_mode(self, mode):
        self.preview_mode = mode
        self.update_symbol_style_controls()
        self.preview_mode_buttons[mode].setChecked(True)
        self.fit_button.setVisible(mode != 'pdf')
        self.grid_button.setVisible(mode in ('symbol', 'footprint'))
        self.preview_legend.setVisible(mode == 'footprint')
        if mode != '3d':
            self.model_check_chip.setVisible(False)
            self.model_check_ready_for = ''
            self._reset_model_scan()
        if mode != 'footprint':
            self.footprint_check_chip.setVisible(False)
            self.ai_review_button.hide()
            self.footprint_scan_armed = ''
            self.footprint_scan_shown_for = ''
            self.footprint_displayed_part = ''
            self.footprint_loading_part = ''
            self.footprint_manual_pending = ''
            self.footprint_view.stop_scan()
        self.symbol_unit_box.setVisible(mode == 'symbol' and self.symbol_unit_box.count() > 1)
        part = self.current_preview or self.selected_part()
        self.merge_view_button.setEnabled(bool(part))
        if part:
            self.show_preview(part)
        else:
            self.preview_hint.setText(ui_text('选择器件后开始预览'))
            self.preview_stack.setCurrentWidget(self.preview_empty)
            self.set_preview_caption('')
            self.on_preview_state('empty', '')
            self.footprint_check_chip.setVisible(False)
            self.model_check_chip.setVisible(False)
            self.datasheet_chip.setVisible(False)

    @traced('preview.select', lambda self, part, *a, **kw: {'part': safe_part(part)})
    def show_preview(self, part, reload=False):
        if not part or self.close_when_finished:
            return
        self.current_preview = part
        if hasattr(self, 'merge_view_button'):
            self.merge_view_button.setEnabled(True)
        self.update_datasheet_badge(part)
        self.preview_diagnostic_context = current_context()
        if self.web is not None:
            self.web.page().diagnostic_context = self.preview_diagnostic_context
        self.reload_button.setEnabled(True)
        self.store_button.setEnabled(True)
        if self.preview_mode == 'photo':
            self.library_pending = self.model_pending = None
            self.symbol_unit_box.hide()
            self.set_preview_caption(part + ui_text(' · 商品图片'))
            self.preview_stack.setCurrentWidget(self.product_preview)
            self.product_preview.select(part, refresh=reload)
            return
        if self.preview_mode == 'pdf':
            self.library_pending = self.model_pending = None
            self.symbol_unit_box.hide()
            self.set_preview_caption(part + ui_text(' · 数据手册'))
            self.preview_stack.setCurrentWidget(self.pdf_preview)
            self.show_pdf_preview(part, reload)
            return
        if self.preview_mode != '3d':
            self.show_library_preview(part, reload)
            return
        self.library_pending = None
        self.symbol_unit_box.hide()
        self.set_preview_caption(part + ui_text(' · 3D 模型'))
        self.preview_stack.setCurrentWidget(self.web)
        if part == self.current_3d and self.viewer_started and not reload:
            if self._model_display_ready(part):
                self.request_model_check(part, refresh=reload, manual=False)
            else:
                self.update_model_check_ui(part)
            self.fit_button.setEnabled(self.web_state[0] == 'ready')
            self.on_preview_state(*self.web_state)
            return
        self._reset_model_scan()
        self.model_scan_dismissed_for = ''
        self.model_check_pending = None
        self.model_check_ready_for = ''
        self.current_3d = part
        self.web_revision += 1
        self.web_model = None
        self.web_error = ''
        self.web_state = ('loading', ui_text('正在获取立创 EDA 3D 模型…'))
        self.on_preview_state(*self.web_state)
        self.update_datasheet_badge(part)
        self.update_model_check_ui(part)
        self.fit_button.setEnabled(False)
        if not self.viewer_started or reload:
            self.viewer_started = True
            self.viewer_ready = False
            self.viewer_page_loads += 1
            html = (ROOT / 'viewer.html').read_text(encoding='utf-8').replace('__PART_JSON__', json.dumps(part))
            html = html.replace('__REVISION_JSON__', str(self.web_revision))
            self.web.setHtml(html)
        else:
            self.update_viewer_part()
        self.request_model_preview(part, self.web_revision, reload)

    def update_viewer_part(self):
        if not self.viewer_ready or self.viewer_displayed_revision == self.web_revision:
            return
        args = json.dumps(self.current_3d) + ',' + str(self.web_revision)
        self.web.page().runJavaScript(ui_message('window.loadLcscPart && window.loadLcscPart({0})', args))
        if self.web_model is not None:
            payload = self.web_model if isinstance(self.web_model, str) else json.dumps(self.web_model, separators=(',', ':'))
            self.viewer_mesh_revision = self.web_revision
            self.web.page().runJavaScript(ui_message('window.showMesh && window.showMesh({0},{1})', payload, args))
        elif self.web_error:
            message = json.dumps(self.web_error)
            self.web.page().runJavaScript(ui_message('window.modelError && window.modelError({0},{1})', args, message))

    def on_viewer_page_loaded(self, ok):
        self.viewer_ready = ok
        if ok and self.viewer_started:
            self.update_viewer_appearance()
            self.update_viewer_part()
            self._flush_model_scan()
        elif self.viewer_started:
            self.on_web_preview_state(self.web_revision, 'error', ui_text('3D 画布加载失败，请重新加载'))

    def request_model_preview(self, part, revision, refresh=False):
        self.model_pending = (part, revision, refresh)
        if self.model_worker is not None:
            self.model_worker.cancelled.set()
            return
        pending, self.model_pending = self.model_pending, None
        with log_context(getattr(self, 'preview_diagnostic_context', {})):
            worker = ModelPreviewWorker(*pending, parent=self)
        self.model_worker = worker
        worker.loaded.connect(self.model_preview_loaded)
        worker.failed.connect(self.model_preview_failed)
        worker.finished.connect(self.model_preview_finished)
        worker.start()

    def model_preview_loaded(self, part, revision, payload):
        if self.close_when_finished or revision != self.web_revision or part != self.current_3d:
            log_event('DEBUG', 'preview.stale_result_ignored', part=safe_part(part), revision=revision)
            return
        self.web_model = payload
        self.viewer_displayed_revision = None
        self.update_viewer_part()

    def model_preview_failed(self, part, revision, message):
        if self.close_when_finished or revision != self.web_revision or part != self.current_3d:
            return
        self.web_error = message
        self.model_check_pending = None
        missing = message in (ui_text('立创商城未提供该器件的 3D 模型，无法预览或校对'),
                              ui_text('官方库没有可预览的 3D 模型文件'))
        self.model_check_cache[part] = {
            'report': None, 'error': message,
            'missing' if missing else 'load_failed': True}
        self.model_check_ready_for = part
        self._reset_model_scan()
        self.update_model_check_ui(part)
        self.on_web_preview_state(revision, 'error', message)
        args = ','.join(json.dumps(value) for value in (part, revision, message))
        self.web.page().runJavaScript(ui_message('window.modelError && window.modelError({0})', args))

    def model_preview_finished(self):
        worker, self.model_worker = self.model_worker, None
        if worker:
            worker.deleteLater()
        pending, self.model_pending = self.model_pending, None
        if self.close_when_finished:
            self.close()
        elif pending and pending[1] == self.web_revision:
            self.request_model_preview(*pending)

    def on_viewer_terminated(self, *args):
        log_event('ERROR', 'preview.renderer_terminated', viewer='3d', part=safe_part(self.current_3d),
                  termination_status=getattr(args[0], 'value', None) if args else None,
                  exit_code=args[1] if len(args) > 1 else None, revision=self.web_revision)
        self.viewer_started = False
        self.on_web_preview_state(self.web_revision, 'error', ui_text('3D 查看器已停止，请重新加载'))

    def on_web_preview_state(self, token, status, message):
        if token not in (-1, self.web_revision):
            return
        if status == 'ready' and token == self.web_revision and self.viewer_mesh_revision == token:
            self.viewer_displayed_revision = token
            self.web_model = None  # The GPU now owns the mesh; discard transfer data.
        self.web_state = (status, message)
        if self.preview_mode == '3d':
            self.fit_button.setEnabled(status == 'ready')
            self.on_preview_state(status, message)
            if (token == self.web_revision and self.current_preview
                    and self.current_preview == self.current_3d):
                if status == 'ready' and self._model_display_ready(self.current_preview):
                    pending = self.model_check_pending
                    refresh = manual = False
                    if pending and pending[0] == self.current_preview:
                        refresh, manual = bool(pending[1]), bool(pending[2])
                        self.model_check_pending = None
                    self.request_model_check(self.current_preview, refresh=refresh, manual=manual)
                else:
                    if status == 'error':
                        self.model_check_pending = None
                    self._present_model_check_result(self.current_preview)

    @traced('preview.pdf_select', lambda self, part, *a, **kw: {'part': safe_part(part)})
    def show_pdf_preview(self, part, reload=False):
        self.preview_diagnostic_context = current_context()
        self.set_preview_caption(part + ui_text(' · 数据手册'))
        if (not reload and self.pdf_preview.part == part and self.pdf_preview.files
                and self.pdf_preview.load_state[0] == 'ready'):
            self.pdf_preview.set_state(*self.pdf_preview.load_state)
            return
        worker = self.pdf_worker
        if worker is not None and not worker.cancelled.is_set():
            if worker.part == part:
                # A refresh click during an active fetch must not restart the network work.
                log_event('DEBUG', 'preview.pdf_reload_coalesced', part=safe_part(part))
                return
            else:
                self.pdf_revision += 1
                self.pdf_pending = (part, self.pdf_revision, reload)
                self.fit_button.setEnabled(False)
                if self.pdf_preview.part != part:
                    self.pdf_preview.begin_part(part)
                worker.cancelled.set()
                return
        self.pdf_revision += 1
        revision = self.pdf_revision
        self.fit_button.setEnabled(False)
        if reload and self.pdf_preview.part == part and self.pdf_preview.document is not None:
            self.pdf_preview.begin_refresh(part)
        else:
            self.pdf_preview.begin_part(part)
        self.start_pdf_preview(part, revision, reload)

    def start_pdf_preview(self, part, revision, refresh):
        with log_context(getattr(self, 'preview_diagnostic_context', {})):
            worker = PdfPreviewWorker(part, revision, refresh, self)
        self.pdf_worker = worker
        worker.loaded.connect(self.pdf_preview_loaded)
        worker.failed.connect(self.pdf_preview_failed)
        worker.progress.connect(self.pdf_preview_progress)
        worker.finished.connect(self.pdf_preview_finished)
        worker.start()

    def pdf_preview_progress(self, part, percent):
        if self.preview_mode != 'pdf' or part != self.current_preview:
            return
        self.preview_status.setText(ui_message('正在下载数据手册… {0}%', percent))

    def pdf_preview_loaded(self, part, revision, result):
        if (self.close_when_finished or revision != self.pdf_revision
                or part != self.current_preview or self.preview_mode != 'pdf'):
            log_event('DEBUG', 'preview.pdf_stale_result_ignored', part=safe_part(part), revision=revision)
            return
        title = result.get('title') or ''
        if title and title != part:
            self.set_preview_caption(part + ui_text(' · 数据手册') + ' · ' + title)
        if not self.pdf_preview.show_result(part, result):
            log_event('WARNING', 'preview.pdf_show_failed', part=safe_part(part))

    def pdf_preview_failed(self, part, revision, message):
        if (self.close_when_finished or revision != self.pdf_revision
                or part != self.current_preview or self.preview_mode != 'pdf'):
            return
        self.pdf_preview.show_error(ui_text(message))

    def pdf_preview_finished(self):
        worker, self.pdf_worker = self.pdf_worker, None
        if worker:
            worker.deleteLater()
        pending, self.pdf_pending = self.pdf_pending, None
        if self.close_when_finished:
            self.close()
        elif pending and pending[1] == self.pdf_revision and self.preview_mode == 'pdf':
            self.start_pdf_preview(*pending)

    def pdf_preview_state(self, status, message):
        if self.preview_mode != 'pdf':
            return
        self.fit_button.setEnabled(status == 'ready')
        self.on_preview_state(status, message)

    @traced('preview.pdf_save')
    def save_pdf_datasheet(self):
        source = self.pdf_preview.current_path()
        if not source:
            return False
        root_text = self.path_input.text().strip()
        if not root_text:
            notify(self, ui_text('数据手册保存失败'), ui_text('请先选择导出目录'), severity='warning')
            return False
        from lcsc3d.core.file_io import atomic_write, safe_filename
        title = self.pdf_preview.title or self.pdf_preview.part
        part = self.pdf_preview.part
        stem = part + ('_' + title if title and title != part else '')
        try:
            destination = Path(root_text) / 'PDF' / (safe_filename(stem) + '.pdf')
            payload = Path(source).read_bytes()
            atomic_write(destination, payload)
        except Exception as exc:
            record_error(exc, 'preview.pdf_save_failed', stage='write')
            notify(self, ui_text('数据手册保存失败'), str(exc), severity='error')
            return False
        log_event('INFO', 'preview.pdf_saved', part=safe_part(part), bytes=len(payload))
        notify(self, ui_text('数据手册已保存'), ui_message('已保存到 {0}', str(destination)), severity='success')
        return True

    @traced('preview.library_select', lambda self, part, *a, **kw: {'part': safe_part(part)})
    def show_library_preview(self, part, reload=False):
        self.preview_diagnostic_context = current_context()
        if reload:
            self.library_cache.pop(part, None)
            self.footprint_cache.pop(part, None)
        if self.preview_mode == 'footprint':
            if reload or self.footprint_displayed_part != part:
                self.footprint_scan_dismissed_for = ''
            if reload:
                self.footprint_scan_armed = part
                self.footprint_scan_shown_for = ''
                self.footprint_view.stop_scan()
            self.footprint_loading_part = part
            self.footprint_manual_pending = ''
            self.update_footprint_check_ui(part)
        if part in self.library_cache:
            self.library_cache.move_to_end(part)
            self.display_library_preview(part, self.library_cache[part])
            return
        self.set_preview_caption(part + ' · ' + (ui_text('符号') if self.preview_mode == 'symbol' else ui_text('封装')))
        self.symbol_unit_box.hide()
        self.preview_hint.setText(ui_text('正在加载器件预览…'))
        self.preview_stack.setCurrentWidget(self.preview_empty)
        self.fit_button.setEnabled(False)
        self.on_preview_state('loading', ui_text('正在获取商城官方符号和封装 SVG…'))
        if self.library_worker is not None:
            if self.library_worker.part != part or self.library_worker.cancelled.is_set() or reload:
                self.library_pending = part
                self.library_worker.cancelled.set()
            return
        self.start_library_preview(part)

    def start_library_preview(self, part):
        with log_context(getattr(self, 'preview_diagnostic_context', {})):
            worker = LibraryPreviewWorker(part, self, split_symbols=self.split_symbol_box.isChecked())
        self.library_worker = worker
        worker.loaded.connect(self.library_preview_loaded)
        worker.failed.connect(self.library_preview_failed)
        worker.finished.connect(self.library_preview_finished)
        worker.start()

    def library_preview_loaded(self, part, preview):
        if self.library_worker and self.library_worker.cancelled.is_set():
            return
        self.library_cache[part] = preview
        self.library_cache.move_to_end(part)
        while len(self.library_cache) > 32:
            self.library_cache.popitem(last=False)
        if self.preview_mode in ('symbol', 'footprint') and part == self.current_preview:
            self.display_library_preview(part, preview)

    def library_preview_failed(self, part, message):
        if self.library_worker and self.library_worker.cancelled.is_set():
            return
        if self.preview_mode in ('symbol', 'footprint') and part == self.current_preview:
            self.footprint_loading_part = ''
            if self.preview_mode == 'footprint':
                friendly = message or ui_text('封装预览加载失败，请稍后重试')
                self.footprint_cache[part] = {'report': None, 'error': friendly, 'load_failed': True}
                self.footprint_view.stop_scan()
                self.footprint_scan_armed = ''
                self.footprint_scan_shown_for = ''
                self.update_footprint_check_ui(part)
            self.preview_hint.setText(ui_text('预览加载失败\n可点击「重新加载」重试'))
            self.on_preview_state('error', message)

    def library_preview_finished(self):
        worker, self.library_worker = self.library_worker, None
        if worker:
            worker.deleteLater()
        pending, self.library_pending = self.library_pending, None
        if self.close_when_finished:
            self.close()
        elif pending and self.preview_mode in ('symbol', 'footprint') and pending == self.current_preview:
            if pending in self.library_cache:
                self.display_library_preview(pending, self.library_cache[pending])
            else:
                self.start_library_preview(pending)

    def display_library_preview(self, part, preview):
        multipart = bool(getattr(preview, 'official_multipart', False))
        if multipart != self.symbol_split_multipart:
            self.symbol_split_multipart = multipart
            self.update_merge_controls()
        if self.preview_mode == 'symbol':
            if self.symbol_unit_part != part or self.symbol_unit_box.count() != len(preview.symbols):
                self.symbol_unit_box.blockSignals(True)
                self.symbol_unit_box.clear()
                self.symbol_unit_box.addItems([ui_message('单元 {0}', index + 1) for index in range(len(preview.symbols))])
                self.symbol_unit_box.blockSignals(False)
                self.symbol_unit_box.fit_content_width(minimum=80, maximum=140)
                self.symbol_unit_part = part
            self.symbol_unit_box.setVisible(len(preview.symbols) > 1)
            document = preview.symbols[max(0, self.symbol_unit_box.currentIndex())]
            target = self.export_target_box.currentData()
            document = styled_symbol(document, 'kicad' if target == 'kicad'
                                     else 'jlc' if target == 'cadence'
                                     else self.symbol_style_box.currentData())
            view, label = self.symbol_view, ui_text('符号')
        else:
            self.symbol_unit_box.hide()
            self.update_footprint_check_ui(part)
            document = preview.footprint
            view, label = self.footprint_view, ui_text('封装')
        self.set_preview_caption(part + ' · ' + label + (' · ' + document.name if document.name else ''))
        with log_context(getattr(self, 'preview_diagnostic_context', {})):
            displayed = not document.error and view.show_document(document)
        if not displayed:
            self.fit_button.setEnabled(False)
            not_drawn = self._is_not_drawn_error(document.error)
            if self.preview_mode == 'footprint':
                self.footprint_loading_part = ''
                message = self._friendly_footprint_error(document.error)
                missing = self._is_missing_footprint_error(document.error)
                self.footprint_cache[part] = {
                    'report': None, 'error': message,
                    'missing': missing or not_drawn,
                    'not_drawn': not_drawn,
                    'load_failed': False if (missing or not_drawn) else True}
                self.footprint_view.stop_scan()
                self.footprint_scan_armed = ''
                self.footprint_scan_shown_for = ''
                self.update_footprint_check_ui(part)
                self.preview_hint.setText(message)
                self.preview_stack.setCurrentWidget(self.preview_empty)
                self.on_preview_state('empty' if not_drawn else 'error', '' if not_drawn else message)
                return
            self.preview_hint.setText(document.error or ui_text('此器件预览暂不可用'))
            self.preview_stack.setCurrentWidget(self.preview_empty)
            if not_drawn:
                self.symbol_unit_box.hide()
                self.on_preview_state('empty', '')
            else:
                self.on_preview_state('error', document.error or ui_text('预览图形无法显示'))
            return
        self.preview_stack.setCurrentWidget(view)
        if self.preview_mode == 'symbol':
            self.footprint_displayed_part = ''
            self.footprint_loading_part = ''
            self.footprint_view.stop_scan()
            self.on_vector_preview_state(view, *view.load_state)
            return
        if self.footprint_displayed_part and self.footprint_displayed_part != part:
            self.footprint_scan_dismissed_for = ''
        self.footprint_displayed_part = part
        self.on_vector_preview_state(view, *view.load_state)

    def on_vector_preview_state(self, view, status, message):
        if self.preview_mode not in ('symbol', 'footprint') or self.preview_stack.currentWidget() is not view:
            return
        self.fit_button.setEnabled(status == 'ready')
        if status == 'ready':
            label, unit = (ui_text('符号'), ui_text('引脚')) if self.preview_mode == 'symbol' else (ui_text('封装'), ui_text('焊盘'))
            message = ui_message('商城官方 SVG · {0} · {1} 个{2} · 滚轮缩放，拖动平移', label, view.document.count, unit)
            if self.preview_mode == 'symbol':
                message = ui_message('{0} · {1} 个引脚 · 滚轮缩放，拖动平移',
                                     ui_text({'ad': 'AD 风格', 'kicad': 'KiCad 风格'}.get(view.document.symbol_style, '嘉立创风格')),
                                     view.document.count)
        self.on_preview_state(status, message)
        if (status == 'ready' and view is self.footprint_view and self.preview_mode == 'footprint'
                and self.current_preview):
            self._footprint_loaded(self.current_preview)

    def _footprint_loaded(self, part):
        if not self._footprint_ready(part):
            return
        self.footprint_loading_part = ''
        manual = self.footprint_manual_pending == part
        if manual:
            self.footprint_manual_pending = ''
            self.request_footprint_check(part, manual=True)
            return
        entry = self.footprint_cache.get(part)
        if self.footprint_scan_armed == part:
            if self.footprint_scan_shown_for != part:
                self._start_footprint_scan(part)
            if entry is not None:
                self._finish_footprint_scan(part, entry)
                self.footprint_scan_armed = ''
        elif entry is not None:
            report = entry.get('report') if isinstance(entry, dict) else None
            state = ('error' if entry and entry.get('error') else
                     'error' if report and report.get('errors') else
                     'warning' if report and report.get('warnings') else 'ok')
            if (state in ('warning', 'error')
                    and self.footprint_scan_dismissed_for != part):
                if self.footprint_scan_shown_for != part:
                    self._start_footprint_scan(part)
                self._finish_footprint_scan(part, entry, persist=True)
            elif self.footprint_scan_shown_for != part:
                self.footprint_view.stop_scan()
        if part not in self.footprint_cache:
            self.request_footprint_check(part)

    def footprint_scan_stages(self):
        return [
            {'label': ui_text('读取封装数据'), 'detail': ui_text('解析焊盘与丝印')},
            {'label': ui_text('识别焊盘轮廓'), 'detail': ui_text('铜箔轮廓与孔环')},
            {'label': ui_text('几何关系检查'), 'detail': ui_text('引脚映射、重叠与间距')},
            {'label': ui_text('IPC-7351 比对'), 'detail': ui_text('标称焊盘尺寸复核')},
        ]

    def footprint_scan_payload(self, part, entry=None, persist=False, manual=False):
        stages = self.footprint_scan_stages()
        common = {'title': part, 'part': part, 'stages': stages, 'closeLabel': ui_text('关闭校对'),
                  'disclaimer': ui_text('校对不能确保一定准确，投产使用前请务必再次核对'),
                  'manual': bool(manual)}
        if entry is None:
            return {**common, 'state': 'scanning', 'metrics': [], 'findings': [],
                    'persist': bool(persist or manual)}
        report = entry.get('report') if isinstance(entry, dict) else None
        error = entry.get('error') if isinstance(entry, dict) else ''
        if error or not report:
            message = str(error) if error else ui_text('封装检查暂不可用')
            return {**common, 'state': 'error', 'summary': ui_text('封装检查暂不可用'),
                    'stages': stages, 'metrics': [],
                    'persist': True,
                    'findings': [{'severity': 'error', 'message': message}]}
        findings = [item for item in (report.get('findings') or []) if item.get('severity') != 'info']
        errors = sum(item.get('severity') == 'error' for item in findings)
        warnings = sum(item.get('severity') == 'warning' for item in findings)
        manual_findings = [item for item in findings if str(item.get('code', '')).startswith('datasheet_')]
        manual_errors = sum(item.get('severity') == 'error' for item in manual_findings)
        manual_warnings = sum(item.get('severity') == 'warning' for item in manual_findings)
        state = 'error' if errors else 'warning' if warnings else 'ok'
        ipc = report.get('ipc') if isinstance(report.get('ipc'), dict) else None
        stages[0]['detail'] = str(report.get('package') or part)[:24]
        stages[1]['detail'] = ui_message('{0} 个焊盘 · {1} 个引脚',
                                         int(report.get('pad_count', 0)), int(report.get('pin_count', 0)))
        stages[2]['detail'] = ui_message('{0} 项需要关注', len(findings)) if findings else ui_text('未发现重叠或映射问题')
        stages[3]['detail'] = (ui_message('标称 {0}', ipc.get('label') or ipc.get('size') or '')
                               if ipc else ui_text('非阻容感封装，跳过标称比对'))
        metrics = [
            {'label': ui_text('焊盘'), 'value': str(int(report.get('pad_count', 0)))},
            {'label': ui_text('引脚'), 'value': str(int(report.get('pin_count', 0)))},
        ]
        if ipc:
            metrics.append({'label': ui_text('IPC 标称'), 'value': str(ipc.get('label') or ipc.get('size') or '')})
        metrics.append(self._scan_issue_metric(findings, errors, warnings))
        summary = str(report.get('summary') or '').strip()
        if not summary:
            summary = ui_text('封装检查通过') if state == 'ok' else ui_text('封装检查完成')
        if manual_findings:
            native = self._footprint_issue_summary(errors - manual_errors, warnings - manual_warnings)
            summary = str(ui_message('{0} · {1}', native,
                                     self._manual_issue_summary(manual_errors, manual_warnings)))
        return {**common, 'state': state, 'summary': summary, 'stages': stages, 'metrics': metrics,
                'persist': bool(persist or manual or state in ('warning', 'error')),
                'findings': [{'severity': item.get('severity', 'warning'), 'message': str(item.get('message', ''))}
                             for item in findings[:6]]}

    def _start_footprint_scan(self, part):
        self.footprint_scan_shown_for = part
        self.footprint_view.start_scan(self.footprint_scan_payload(
            part, persist=self.footprint_scan_manual, manual=self.footprint_scan_manual))
        log_event('INFO', 'footprint.scan_started', part=safe_part(part),
                  manual=bool(self.footprint_scan_manual))

    def _finish_footprint_scan(self, part, entry, persist=False):
        payload = self.footprint_scan_payload(
            part, entry, persist=persist, manual=self.footprint_scan_manual)
        self.footprint_scan_shown_for = part
        self.footprint_view.update_scan(payload)
        report = entry.get('report') if isinstance(entry, dict) else None
        findings = [item for item in ((report or {}).get('findings') or [])
                    if item.get('severity') != 'info']
        log_event('INFO', 'footprint.scan_finished', part=safe_part(part), state=payload['state'],
                  findings=len(findings),
                  errors=sum(item.get('severity') == 'error' for item in findings),
                  warnings=sum(item.get('severity') == 'warning' for item in findings),
                  manual_findings=sum(str(item.get('code', '')).startswith('datasheet_')
                                      for item in findings),
                  persisted=bool(payload.get('persist')))

    def dismiss_footprint_scan(self):
        part = self.current_preview
        self.footprint_scan_armed = ''
        self.footprint_scan_shown_for = ''
        if part:
            self.footprint_scan_dismissed_for = part
        log_event('INFO', 'footprint.scan_dismissed', part=safe_part(part))

    def request_footprint_check(self, part, manual=False):
        self.footprint_scan_manual = manual
        if manual:
            self.footprint_scan_dismissed_for = ''
            self.footprint_cache.pop(part, None)
        if self.footprint_loading_part == part and not manual:
            self.footprint_pending = part
            self.footprint_scan_armed = part
            self.update_footprint_check_ui(part)
            return
        if part in self.footprint_cache and not manual:
            self.footprint_pending = None
            if self.footprint_scan_armed != part:
                self.footprint_scan_armed = ''
            self.update_footprint_check_ui(part)
            return
        self.footprint_pending = part
        self.footprint_scan_armed = part
        self.update_footprint_check_ui(part)
        if self.footprint_worker is not None:
            if self.footprint_worker.part != part:
                self.footprint_worker.cancelled.set()
            return
        self.start_footprint_check(part)

    def start_footprint_check(self, part):
        with log_context(getattr(self, 'preview_diagnostic_context', {})):
            worker = FootprintCheckWorker(part, self)
        self.footprint_worker = worker
        worker.loaded.connect(self.footprint_check_loaded)
        worker.finished.connect(self.footprint_check_finished)
        if (part == self.current_preview and self.preview_mode == 'footprint'
                and self._footprint_ready(part) and self.footprint_scan_shown_for != part):
            self._start_footprint_scan(part)
        worker.start()

    def recheck_footprint(self):
        part = self.current_preview
        if not part or self.preview_mode != 'footprint':
            return
        self.footprint_scan_dismissed_for = ''
        self.footprint_scan_shown_for = ''
        self.footprint_view.stop_scan()
        self.footprint_cache.pop(part, None)
        self.footprint_scan_armed = part
        if self.footprint_loading_part == part or (
                self.footprint_view.document is not None and not self._footprint_ready(part)):
            self.footprint_manual_pending = part
            self.update_footprint_check_ui(part)
            log_event('INFO', 'footprint.check_waiting_for_load', part=safe_part(part))
            return
        log_event('INFO', 'footprint.check_requested', part=safe_part(part))
        self.request_footprint_check(part, manual=True)

    def footprint_check_loaded(self, part, report, error):
        worker = self.footprint_worker
        if worker is not None and worker.cancelled.is_set():
            return
        self.footprint_cache[part] = {'report': report, 'error': error}
        self.footprint_cache.move_to_end(part)
        while len(self.footprint_cache) > 32:
            self.footprint_cache.popitem(last=False)
        if self.preview_mode == 'footprint' and part == self.current_preview:
            self.update_footprint_check_ui(part)
            if self.footprint_scan_armed == part and self._footprint_ready(part):
                if self.footprint_scan_shown_for != part:
                    self._start_footprint_scan(part)
                self._finish_footprint_scan(part, self.footprint_cache[part])
                self.footprint_scan_armed = ''
            elif self.footprint_scan_shown_for == part and self.footprint_displayed_part != part:
                self.footprint_view.stop_scan()
                self.footprint_scan_shown_for = ''

    def footprint_check_finished(self):
        worker, self.footprint_worker = self.footprint_worker, None
        if worker:
            worker.deleteLater()
        pending, self.footprint_pending = self.footprint_pending, None
        if self.close_when_finished:
            self.close()
            return
        if pending and self.preview_mode == 'footprint' and pending == self.current_preview:
            if pending in self.footprint_cache:
                self.update_footprint_check_ui(pending)
            else:
                self.start_footprint_check(pending)

    def update_footprint_check_ui(self, part, loading=False):
        if self.preview_mode != 'footprint' or not part:
            self.footprint_check_chip.setVisible(False)
            self.ai_review_button.hide()
            return
        self.update_datasheet_badge(part)
        self.footprint_check_chip.setVisible(True)
        entry = self.footprint_cache.get(part)
        report = entry.get('report') if entry else None
        error = entry.get('error') if entry else ''
        flagged = False
        if entry is None:
            waiting = self.footprint_loading_part == part and not self._footprint_ready(part)
            self.footprint_check_chip.set_status(
                ui_text('核对中'), 'pending',
                ui_text('正在等待封装加载完成…') if waiting else ui_text('正在校对封装几何与 IPC 规则…'),
                busy=True)
            self.ai_review_button.hide()
            return
        if entry.get('not_drawn'):
            status_text, state = ui_text('暂未绘制'), 'warning'
            tooltip = ui_text('暂未绘制…')
        elif entry.get('missing'):
            status_text, state = ui_text('缺失'), 'warning'
            tooltip = ui_text(error or '立创商城未提供该器件的封装数据')
        elif entry.get('load_failed'):
            status_text, state = ui_text('不可用'), 'warning'
            tooltip = ui_message('封装预览加载失败，无法执行校对：{0}', error) if error else ui_text('封装预览加载失败，无法执行校对')
        elif error or not report:
            status_text, state = ui_text('异常'), 'error'
            tooltip = ui_message('封装检查暂不可用：{0}', error) if error else ui_text('封装检查暂不可用')
        else:
            findings = report.get('findings') or []
            manual = [item for item in findings
                      if str(item.get('code', '')).startswith('datasheet_')]
            manual_errors = sum(item.get('severity') == 'error' for item in manual)
            manual_warnings = sum(item.get('severity') == 'warning' for item in manual)
            native_errors = max(0, int(report.get('errors', 0)) - manual_errors)
            native_warnings = max(0, int(report.get('warnings', 0)) - manual_warnings)
            native_findings = [item for item in findings
                               if not str(item.get('code', '')).startswith('datasheet_')]
            flagged = bool(report.get('errors') or report.get('warnings'))
            if native_errors:
                status_text, state = ui_text('异常') + ' ' + str(native_errors), 'error'
            elif native_warnings:
                status_text, state = ui_text('存疑') + ' ' + str(native_warnings), 'warning'
            else:
                status_text, state = ui_text('通过'), 'ok'
            native_messages = [str(item.get('message', '')) for item in native_findings
                               if item.get('message') and item.get('severity') != 'info']
            tooltip = '\n'.join(native_messages) or ui_text('封装几何与 IPC 检查通过')
        self.footprint_check_chip.set_status(status_text, state, render(tooltip) if tooltip else '', busy=False)
        configured = configuration_state()[0]
        busy = self.ai_review_worker is not None
        self.ai_review_button.setVisible(bool(report) and flagged)
        self.ai_review_button.setEnabled(bool(report) and flagged and configured and not busy)
        self.ai_review_button.setText(ui_text('AI 复核中…') if busy else ui_text('AI 复核'))
        self.ai_review_button.setToolTip(
            ui_text('使用已配置的 AI 服务解读封装检查结果') if configured
            else ui_text('请先在「设置 → AI 服务」中配置接口地址、模型和 API Key'))

    def model_scan_stages(self):
        return [
            {'label': ui_text('读取元件数据'), 'detail': ui_text('解析封装与放置参数')},
            {'label': ui_text('获取立创模型'), 'detail': ui_text('立创 EDA OBJ 包络')},
            {'label': ui_text('放置变换对齐'), 'detail': ui_text('锚点、位置与 ZXY 旋转')},
            {'label': ui_text('尺寸与标称比对'), 'detail': ui_text('焊盘范围与 L/W/H 复核')},
        ]

    @staticmethod
    def _model_mm(value):
        text = f'{float(value):.2f}'.rstrip('0').rstrip('.')
        return text if text not in ('', '-0') else '0'

    @staticmethod
    def _footprint_issue_summary(errors, warnings):
        if errors and warnings:
            return ui_message('封装检查：{0} 项错误、{1} 项提醒', errors, warnings)
        if errors:
            return ui_message('封装检查：{0} 项错误', errors)
        if warnings:
            return ui_message('封装检查：{0} 项提醒', warnings)
        return ui_text('封装检查通过')

    @staticmethod
    def _model_issue_summary(errors, warnings):
        if errors and warnings:
            return ui_message('3D 模型校对：{0} 项异常、{1} 项提醒', errors, warnings)
        if errors:
            return ui_message('3D 模型校对：{0} 项异常', errors)
        if warnings:
            return ui_message('3D 模型校对：{0} 项提醒', warnings)
        return ui_text('当前 3D 模型与封装及名称标注范围相符')

    @staticmethod
    def _manual_issue_summary(errors, warnings):
        if errors and warnings:
            return ui_message('手册核对：{0} 项错误、{1} 项提醒', errors, warnings)
        if errors:
            return ui_message('手册核对：{0} 项错误', errors)
        return ui_message('手册核对：{0} 项提醒', warnings)

    @staticmethod
    def _scan_issue_metric(findings, errors, warnings):
        if errors and warnings:
            return {'label': ui_text('异常') + ' / ' + ui_text('提醒'), 'value': f'{errors} / {warnings}'}
        if errors:
            return {'label': ui_text('异常'), 'value': str(errors)}
        return {'label': ui_text('提醒'), 'value': str(warnings)}

    def _model_entry_state(self, entry):
        report = entry.get('report') if isinstance(entry, dict) else None
        error = entry.get('error') if isinstance(entry, dict) else ''
        if error or not report:
            return 'error'
        state = report.get('state')
        if state in ('ok', 'warning', 'error'):
            return state
        return 'error' if report.get('errors') else 'warning' if report.get('warnings') else 'ok'

    def model_scan_payload(self, part, entry=None, persist=False, manual=False):
        stages = self.model_scan_stages()
        common = {'title': part, 'part': part, 'stages': stages, 'closeLabel': ui_text('关闭校对'),
                  'disclaimer': ui_text('校对不能确保一定准确，投产使用前请务必再次核对'),
                  'manual': bool(manual)}
        if entry is None:
            return {**common, 'state': 'scanning', 'metrics': [], 'findings': [], 'diagram': None,
                    'persist': bool(persist or manual)}
        report = entry.get('report') if isinstance(entry, dict) else None
        error = entry.get('error') if isinstance(entry, dict) else ''
        if error or not report:
            message = str(error) if error else ui_text('3D 模型校对暂不可用')
            return {**common, 'state': 'error', 'summary': ui_text('3D 模型校对暂不可用'),
                    'stages': stages, 'metrics': [], 'persist': True, 'diagram': None,
                    'findings': [{'severity': 'error', 'message': message, 'code': 'model_check_failed'}]}
        findings = [item for item in (report.get('findings') or []) if item.get('severity') != 'info']
        errors = sum(item.get('severity') == 'error' for item in findings)
        warnings = sum(item.get('severity') == 'warning' for item in findings)
        manual_findings = [item for item in findings if str(item.get('code', '')).startswith('datasheet_')]
        manual_errors = sum(item.get('severity') == 'error' for item in manual_findings)
        manual_warnings = sum(item.get('severity') == 'warning' for item in manual_findings)
        state = report.get('state') if report.get('state') in ('ok', 'warning', 'error') else (
            'error' if errors else 'warning' if warnings else 'ok')
        model_bounds = report.get('model_bounds')
        placed = report.get('placed_bounds')
        footprint = report.get('footprint_bounds')
        nominal = report.get('nominal') if isinstance(report.get('nominal'), dict) else None
        dims = placed or model_bounds
        stages[0]['detail'] = str(report.get('model_name') or part)[:28]
        stages[1]['detail'] = (ui_text('已获取模型包络')
                               if model_bounds else ui_text('未获取到模型'))
        stages[2]['detail'] = (ui_text('已按放置参数变换')
                               if placed else ui_text('使用原始模型包络'))
        if nominal:
            stages[3]['detail'] = ui_text('标称 ') + ' · '.join(
                f'{axis} {self._model_mm(value)}' for axis, value in nominal.items()
                if axis in ('L', 'W', 'H', 'LS'))
        elif footprint:
            stages[3]['detail'] = ui_text('按焊盘范围复核')
        else:
            stages[3]['detail'] = ui_text('未提供标称尺寸')
        metrics = []
        if dims:
            metrics.append({'label': ui_text('模型'),
                            'value': f'{self._model_mm(dims[0])}×{self._model_mm(dims[1])} mm'})
        if footprint:
            fw, fh = float(footprint[2]) - float(footprint[0]), float(footprint[3]) - float(footprint[1])
            metrics.append({'label': ui_text('焊盘'),
                            'value': f'{self._model_mm(fw)}×{self._model_mm(fh)} mm'})
        if nominal:
            metrics.append({'label': ui_text('标称'), 'value': ' '.join(
                f'{axis}{self._model_mm(value)}' for axis, value in nominal.items()
                if axis in ('L', 'W', 'H', 'LS'))})
        metrics.append(self._scan_issue_metric(findings, errors, warnings))
        summary = str(report.get('summary') or '').strip()
        if not summary:
            summary = ui_text('当前 3D 模型与封装及名称标注范围相符') if state == 'ok' else ui_text('3D 模型校对完成')
        if manual_findings:
            native = self._model_issue_summary(errors - manual_errors, warnings - manual_warnings)
            summary = str(ui_message('{0} · {1}', native,
                                     self._manual_issue_summary(manual_errors, manual_warnings)))
        diagram = {
            'model': list(placed) if placed else list(model_bounds) if model_bounds else None,
            'model_bounds': list(model_bounds) if model_bounds else None,
            'footprint': list(footprint) if footprint else None,
            'nominal': nominal or {},
            'codes': [str(item.get('code') or '') for item in findings],
        }
        return {**common, 'state': state, 'summary': summary, 'stages': stages, 'metrics': metrics,
                'persist': bool(persist or manual or state in ('warning', 'error')),
                'findings': [{'severity': item.get('severity', 'warning'),
                              'message': str(item.get('message', '')),
                              'code': str(item.get('code') or '')} for item in findings[:6]],
                'diagram': diagram}

    def _run_model_scan_js(self, name, config):
        if self.web is None:
            return
        self.web.page().runJavaScript(
            f'window.{name} && window.{name}({json.dumps(config, ensure_ascii=False)})')

    def _flush_model_scan(self):
        if self.web is None or self.preview_mode != '3d' or not self.viewer_ready:
            return
        if self.model_scan_request is not None and not self.model_scan_shown:
            self._run_model_scan_js('startModelScan', self.model_scan_request)
            self.model_scan_shown = True
            self.model_scan_shown_for = self.model_scan_request.get('part', '') or self.model_scan_shown_for
        if self.model_scan_result is not None:
            result, self.model_scan_result = self.model_scan_result, None
            self.model_scan_shown_for = result.get('part', '') or self.model_scan_shown_for
            self._run_model_scan_js('updateModelScan', result)

    def _reset_model_scan(self):
        had = (self.model_scan_request is not None or self.model_scan_result is not None
               or self.model_scan_shown)
        self.model_scan_request = None
        self.model_scan_result = None
        self.model_scan_shown = False
        self.model_scan_shown_for = ''
        if had and self.web is not None and self.viewer_ready:
            self.web.page().runJavaScript('window.stopModelScan && window.stopModelScan()')

    def _start_model_scan(self, part):
        self.model_scan_request = self.model_scan_payload(
            part, None, persist=self.model_scan_manual, manual=self.model_scan_manual)
        self.model_scan_result = None
        self.model_scan_shown = False
        self.model_scan_shown_for = part
        self._flush_model_scan()
        log_event('INFO', 'model.scan_started', part=safe_part(part),
                  manual=bool(self.model_scan_manual))

    def _finish_model_scan(self, part, entry, manual=False):
        payload = self.model_scan_payload(part, entry, persist=manual or self.model_scan_manual,
                                          manual=manual)
        self.model_scan_result = payload
        self.model_scan_shown_for = part
        self._flush_model_scan()
        report = entry.get('report') if isinstance(entry, dict) else None
        findings = [item for item in ((report or {}).get('findings') or [])
                    if item.get('severity') != 'info']
        log_event('INFO', 'model.scan_finished', part=safe_part(part), state=payload['state'],
                  findings=len(findings),
                  errors=sum(item.get('severity') == 'error' for item in findings),
                  warnings=sum(item.get('severity') == 'warning' for item in findings),
                  manual_findings=sum(str(item.get('code', '')).startswith('datasheet_')
                                      for item in findings),
                  manual=bool(manual), persisted=bool(payload.get('persist')))

    def dismiss_model_scan(self):
        part = self.current_preview
        self.model_scan_request = None
        self.model_scan_result = None
        self.model_scan_shown = False
        self.model_scan_shown_for = ''
        if part:
            self.model_scan_dismissed_for = part
        log_event('INFO', 'model.scan_dismissed', part=safe_part(part))

    def request_model_check(self, part, refresh=False, manual=False):
        if not part:
            return
        if manual:
            self.model_scan_dismissed_for = ''
        if self.viewer_started and not self._model_display_ready(part):
            if self.preview_mode == '3d' and part == self.current_preview:
                if self.web_state and self.web_state[0] == 'error':
                    self.update_model_check_ui(part)
                    return
                self.model_check_pending = (part, refresh, manual)
                self.update_model_check_ui(part)
            return
        self.model_scan_manual = manual
        if not refresh and part in self.model_check_cache:
            self.model_check_pending = None
            self.model_check_ready_for = part
            self._present_model_check_result(part)
            return
        self.model_check_pending = (part, refresh, manual)
        self.update_model_check_ui(part)
        worker = self.model_check_worker
        if worker is not None and not worker.cancelled.is_set():
            if worker.part != part or refresh:
                worker.cancelled.set()
            return
        # A cancelled worker is still finishing; the pending request restarts when it ends.
        if worker is not None and worker.part == part and not refresh:
            return
        self.start_model_check(part, refresh, manual)

    def _model_view_settled(self, part):
        if self.preview_mode != '3d' or part != self.current_preview or part != self.current_3d:
            return False
        status = self.web_state[0] if self.web_state else ''
        return status in ('ready', 'error')

    def _model_display_ready(self, part):
        return (self.preview_mode == '3d' and bool(part)
                and part == self.current_preview and part == self.current_3d
                and bool(self.web_state) and self.web_state[0] == 'ready'
                and self.viewer_displayed_revision == self.web_revision
                and self.viewer_mesh_revision == self.web_revision)

    def _footprint_ready(self, part):
        view = self.footprint_view
        return (self.preview_mode == 'footprint' and bool(part) and part == self.current_preview
                and self.footprint_displayed_part == part
                and self.preview_stack.currentWidget() is view
                and view.document is not None and not view.document.error
                and view.load_state[0] == 'ready')

    @staticmethod
    def _is_not_drawn_error(text):
        value = str(text or '')
        return any(token in value for token in ('暂未绘制', 'not drawn'))

    @staticmethod
    def _is_missing_footprint_error(text):
        value = str(text or '')
        return any(token in value.lower() for token in (
            '没有封装 svg', '缺少封装', '未提供该器件的封装', 'no footprint svg', 'no footprint data',
            'no footprint preview', '暂未绘制', 'not drawn'))

    def _friendly_footprint_error(self, error):
        text = str(error or '').strip()
        if self._is_not_drawn_error(text):
            return ui_text('暂未绘制…')
        if not text or self._is_missing_footprint_error(text):
            return ui_text('立创商城未提供该器件的封装数据，无法显示封装预览或执行校对')
        return text

    def _present_model_check_result(self, part):
        if self.preview_mode != '3d' or part != self.current_preview:
            return
        if self.model_check_ready_for != part or part not in self.model_check_cache:
            return
        entry = self.model_check_cache[part]
        if entry.get('missing') or entry.get('load_failed'):
            self._reset_model_scan()
            self.update_model_check_ui(part)
            return
        if not self._model_view_settled(part):
            self.update_datasheet_badge(part)
            self.model_check_chip.setVisible(True)
            self.model_check_chip.set_status(
                ui_text('核对中'), 'pending', ui_text('正在等待 3D 模型加载完成…'), busy=True)
            return
        self.update_model_check_ui(part)
        pending = self.model_check_pending
        manual = bool(pending[2]) if pending and pending[0] == part else self.model_scan_manual
        if self.model_scan_request is not None or self.model_scan_shown_for == part:
            self._finish_model_scan(part, entry, manual)
            return
        state = self._model_entry_state(entry)
        if (state in ('warning', 'error') and self.model_scan_dismissed_for != part
                and self.model_scan_shown_for != part):
            self.model_scan_request = None
            self.model_scan_result = self.model_scan_payload(part, entry, persist=True)
            self.model_scan_shown = False
            self._flush_model_scan()
            log_event('INFO', 'model.scan_restored', part=safe_part(part), state=state)

    def start_model_check(self, part, refresh=False, manual=False):
        self.model_scan_manual = manual
        self.model_check_ready_for = ''
        with log_context(getattr(self, 'preview_diagnostic_context', {})):
            worker = ModelCheckWorker(part, refresh, self)
        self.model_check_worker = worker
        worker.loaded.connect(self.model_check_loaded)
        worker.finished.connect(self.model_check_finished)
        if (part == self.current_preview and self.preview_mode == '3d'
                and (self._model_display_ready(part) or not self.viewer_started)):
            self.update_model_check_ui(part)
            if self.model_scan_shown_for != part:
                self._start_model_scan(part)
        worker.start()

    def model_check_loaded(self, part, report, error):
        worker = self.model_check_worker
        if worker is not None and worker.cancelled.is_set():
            return
        self.model_check_cache[part] = {'report': report, 'error': error}
        self.model_check_cache.move_to_end(part)
        while len(self.model_check_cache) > 32:
            self.model_check_cache.popitem(last=False)
        self.model_check_ready_for = part
        if self.preview_mode == '3d' and part == self.current_preview:
            self._present_model_check_result(part)

    def model_check_finished(self):
        worker, self.model_check_worker = self.model_check_worker, None
        if worker:
            worker.deleteLater()
        pending, self.model_check_pending = self.model_check_pending, None
        if self.close_when_finished:
            self.close()
            return
        if pending and self.preview_mode == '3d' and pending[0] == self.current_preview:
            if pending[0] in self.model_check_cache and not pending[1]:
                self.request_model_check(pending[0], refresh=False, manual=bool(pending[2]))
            else:
                self.start_model_check(*pending)

    def recheck_model_check(self):
        part = self.current_preview
        if not part or self.preview_mode != '3d':
            return
        self.model_scan_dismissed_for = ''
        self.model_scan_shown_for = ''
        self.model_check_ready_for = ''
        self.model_check_cache.pop(part, None)
        self._reset_model_scan()
        if self.viewer_started and not self._model_display_ready(part):
            if self.web_state and self.web_state[0] == 'error':
                self.update_model_check_ui(part)
                message = self.web_state[1] or ui_text('3D 模型尚未成功加载，无法执行校对')
                notify(self, ui_text('3D 校对'), message, severity='warning')
                log_event('INFO', 'model.check_waiting_for_model', part=safe_part(part), state='error')
                return
            self.model_check_pending = (part, True, True)
            self.update_model_check_ui(part)
            log_event('INFO', 'model.check_waiting_for_model', part=safe_part(part), state='loading')
            return
        log_event('INFO', 'model.check_requested', part=safe_part(part))
        self.request_model_check(part, refresh=True, manual=True)

    def update_model_check_ui(self, part, loading=False):
        if self.preview_mode != '3d' or not part:
            self.model_check_chip.setVisible(False)
            return
        self.update_datasheet_badge(part)
        self.model_check_chip.setVisible(True)
        entry = self.model_check_cache.get(part)
        report = entry.get('report') if entry else None
        error = entry.get('error') if entry else ''
        if entry and entry.get('missing'):
            self.model_check_chip.set_status(ui_text('无模型'), 'warning',
                                             render(error) if error else ui_text('官方库没有关联 3D 模型'), busy=False)
            return
        if entry and entry.get('load_failed'):
            self.model_check_chip.set_status(ui_text('不可用'), 'warning',
                                             render(ui_message('3D 模型加载失败，无法执行校对：{0}', error))
                                             if error else ui_text('3D 模型加载失败，无法执行校对'), busy=False)
            return
        if self.viewer_started and not self._model_display_ready(part):
            self.model_check_chip.set_status(ui_text('核对中'), 'pending',
                                             ui_text('正在等待 3D 模型加载完成…'), busy=True)
            return
        if entry is None:
            self.model_check_chip.set_status(ui_text('核对中'), 'pending',
                                             ui_text('正在校验 3D 模型尺寸、位置与封装几何…'), busy=True)
            return
        if error or not report:
            status_text, state = ui_text('异常'), 'error'
            tooltip = ui_message('3D 模型校对暂不可用：{0}', error) if error else ui_text('3D 模型校对暂不可用')
        else:
            warnings, errors = int(report.get('warnings', 0)), int(report.get('errors', 0))
            findings = report.get('findings') or []
            manual = [item for item in findings
                      if str(item.get('code', '')).startswith('datasheet_')]
            manual_errors = sum(item.get('severity') == 'error' for item in manual)
            manual_warnings = sum(item.get('severity') == 'warning' for item in manual)
            native_errors = max(0, errors - manual_errors)
            native_warnings = max(0, warnings - manual_warnings)
            native_findings = [item for item in findings
                               if not str(item.get('code', '')).startswith('datasheet_')]
            if native_errors:
                status_text, state = ui_text('异常') + ' ' + str(native_errors), 'error'
            elif native_warnings:
                status_text, state = ui_text('存疑') + ' ' + str(native_warnings), 'warning'
            else:
                status_text, state = ui_text('通过'), 'ok'
            native_messages = [str(item.get('message', '')) for item in native_findings
                               if item.get('message') and item.get('severity') != 'info']
            tooltip = '\n'.join(native_messages) or ui_text('当前 3D 模型与封装及名称标注范围相符')
        self.model_check_chip.set_status(status_text, state, render(tooltip) if tooltip else '', busy=False)

    def update_datasheet_badge(self, part=None):
        part = (part if part is not None else self.current_preview) or ''
        if not part or self.preview_mode not in ('footprint', '3d', 'pdf'):
            self.datasheet_chip.setVisible(False)
            return
        self.datasheet_chip.setVisible(True)
        baseline = load_baseline(part)
        if baseline is None:
            self.datasheet_chip.set_status(ui_text('未核对'), 'unchecked',
                                           ui_text('尚未进行手册核对；点击打开 PDF 核对并人工确认'))
            return
        report = None
        if self.preview_mode == 'footprint':
            report = (self.footprint_cache.get(part) or {}).get('report')
        elif self.preview_mode == '3d':
            report = (self.model_check_cache.get(part) or {}).get('report')
        flags = []
        if isinstance(report, dict):
            flags = [item for item in (report.get('findings') or [])
                     if isinstance(item, dict) and str(item.get('code', '')).startswith('datasheet_')
                     and item.get('severity') in ('warning', 'error')]
        errors = [item for item in flags if item.get('severity') == 'error']
        warnings = [item for item in flags if item.get('severity') == 'warning']
        compared = isinstance(report, dict) and bool(report)
        if errors:
            status_text, state = ui_text('异常') + ' ' + str(len(errors)), 'error'
        elif warnings:
            status_text, state = ui_text('存疑') + ' ' + str(len(warnings)), 'warning'
        elif self.preview_mode == 'pdf' or not compared:
            status_text, state = ui_text('已确认'), 'ok'
        else:
            status_text, state = ui_text('通过'), 'ok'
        lines = [ui_text('手册核对已确认（本地规则提取，人工确认，不依赖 AI）')]
        if baseline.source_file:
            lines.append(ui_message('来源文件：{0}', baseline.source_file))
        if baseline.source_pages:
            lines.append(ui_message('来源页：{0}', '、'.join(str(page) for page in baseline.source_pages)))
        lines.append(ui_message('判定容差 ±{0} mm', baseline.tolerance))
        lines.extend(str(item.get('message', '')) for item in flags if item.get('message'))
        self.datasheet_chip.set_status(status_text, state, '\n'.join(lines))

    def open_datasheet_baseline(self):
        part = self.current_preview
        if not part:
            return None
        if self.datasheet_dialog is not None and isValid(self.datasheet_dialog):
            self.datasheet_dialog.raise_()
            self.datasheet_dialog.activateWindow()
            return self.datasheet_dialog
        entry = self.footprint_cache.get(part)
        report = entry.get('report') if isinstance(entry, dict) else None
        package = str(report.get('package') or '') if isinstance(report, dict) else ''
        if not package:
            package = str(self.component_info.get(part, {}).get('package') or '')
        dialog = DatasheetReviewDialog(part, self, package=package)
        dialog.saved.connect(self.datasheet_baseline_saved)
        dialog.cleared.connect(self.datasheet_baseline_cleared)
        dialog.finished.connect(lambda result, d=dialog: self._datasheet_dialog_finished(d))
        self.datasheet_dialog = dialog
        log_event('INFO', 'datasheet.baseline_dialog_opened', part=safe_part(part))
        dialog.open()
        return dialog

    def _datasheet_dialog_finished(self, dialog):
        if self.datasheet_dialog is dialog:
            self.datasheet_dialog = None
        dialog.deleteLater()

    @traced('preview.merged_open', lambda self, *a, **kw: {'part': safe_part(self.current_preview or self.selected_part() or '')})
    def open_merged_view(self):
        part = self.current_preview or self.selected_part()
        if not part:
            return None
        if self.merge_dialog is not None and isValid(self.merge_dialog):
            if self.merge_dialog.part == part:
                self.merge_dialog.show()
                self.merge_dialog.raise_()
                self.merge_dialog.activateWindow()
                return self.merge_dialog
            self.merge_dialog.force_close()
            self.merge_dialog = None
        initial_preview = self.library_cache.get(part)
        initial_model = self.web_model if part == self.current_3d and self.web_model is not None else None
        dialog = MergedViewDialog(part, self, profile=self.web_profile,
                                  initial_preview=initial_preview, initial_model=initial_model)
        dialog.finished.connect(lambda result=0, d=dialog: self._merged_view_finished(d))
        self.merge_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _merged_view_finished(self, dialog):
        if self.merge_dialog is dialog:
            self.merge_dialog = None
        if not isValid(dialog):
            return
        if dialog.worker_running():
            dialog.worker.finished.connect(dialog.deleteLater)
        else:
            dialog.deleteLater()

    def datasheet_baseline_saved(self, part, baseline):
        if part:
            log_event('INFO', 'datasheet.baseline_confirmed', part=safe_part(part),
                      fields=getattr(baseline, 'field_count', 0))
        self.refresh_datasheet_checks(part)

    def datasheet_baseline_cleared(self, part):
        if part:
            log_event('INFO', 'datasheet.baseline_removed', part=safe_part(part))
        self.refresh_datasheet_checks(part)

    def refresh_datasheet_checks(self, part):
        part = part or self.current_preview
        if not part:
            return
        self.footprint_cache.pop(part, None)
        self.model_check_cache.pop(part, None)
        self.update_datasheet_badge(part)
        if part == self.current_preview and self.preview_mode == 'footprint':
            self.recheck_footprint()
        elif part == self.current_preview and self.preview_mode == '3d':
            self.recheck_model_check()
        else:
            self.update_footprint_check_ui(part)
            self.update_model_check_ui(part)

    def start_ai_review(self):
        if self.ai_review_worker is not None:
            return
        part = self.current_preview
        entry = self.footprint_cache.get(part)
        report = entry.get('report') if entry else None
        if not report:
            return
        preferences = get_preferences()
        if not configuration_state(preferences)[0]:
            notify(self, ui_text('AI 服务'), ui_text('请先在「设置 → AI 服务」中配置接口地址、模型和 API Key。'), severity='warning')
            return
        info = self.component_info.get(part, {})
        findings = report.get('findings', [])
        context = {'part': part, 'title': str(info.get('title') or ''), 'model': str(info.get('model') or ''),
                   'package': report.get('package', ''), 'summary': report.get('summary', ''),
                   'ipc': report.get('ipc'),
                   'findings': [f for f in findings if f.get('severity') != 'info'] or findings[:6]}
        worker = AIReviewWorker(part, preferences, review_messages(part, context), self)
        self.ai_review_worker = worker
        worker.completed.connect(self.ai_review_completed)
        worker.finished.connect(self.ai_review_finished)
        log_event('INFO', 'ai.review_started', model=preferences.ai_model)
        self.update_footprint_check_ui(part)
        worker.start()

    def ai_review_completed(self, part, text, error):
        if error:
            notify(self, ui_text('AI 复核'), ui_message('AI 复核失败：{0}', error), severity='error')
            return
        summary = ' '.join(text.split())
        preview = summary if len(summary) <= 160 else summary[:160] + '…'
        notify(self, ui_text('AI 封装复核建议'), preview, severity='info', details=text,
               actions=((ui_text('复制建议'), lambda value=text: QApplication.clipboard().setText(value)),))

    def ai_review_finished(self):
        worker, self.ai_review_worker = self.ai_review_worker, None
        if worker:
            worker.deleteLater()
        if self.close_when_finished:
            self.close()
        elif self.preview_mode == 'footprint' and self.current_preview:
            self.update_footprint_check_ui(self.current_preview)

    def update_symbol_style_controls(self):
        target = self.export_target_box.currentData()
        visible = self.preview_mode == 'symbol'
        self.symbol_style_row.setVisible(visible and target == 'ad')
        self.kicad_style_hint.setVisible(visible and target == 'kicad')
        if hasattr(self, 'export_layout_timer'):
            self.export_layout_timer.start(0)

    def _refresh_cadence_versions(self, selected=''):
        versions = cadence_installed_versions()
        current = selected or (self.cadence_version_box.currentData() or '')
        box = self.cadence_version_box
        box.blockSignals(True)
        box.clear()
        if versions:
            box.addItem(ui_message('自动（本机最高：{0}）', versions[0]), '')
            box.setToolTip(ui_text('自动匹配已安装的 Cadence 版本；未安装 OrCAD 时符号库降级为 EDIF。'))
        else:
            box.addItem(ui_text('未检测到 Cadence 安装'), '')
            box.setToolTip(ui_text('本机未检测到 Cadence：OrCAD 符号库将降级为 EDIF，Allegro 封装库需要本机安装及许可证。'))
        for version in versions:
            box.addItem(version, version)
        if current and current not in versions:
            box.addItem(current + ui_text('（未检测到）'), current)
        box.setCurrentIndex(max(0, box.findData(current)))
        box.blockSignals(False)
        box.fit_content_width(minimum=130, maximum=230)

    def export_target_changed(self, index):
        if self.export_target_box.currentData() == 'cadence':
            self._refresh_cadence_versions()
        self.update_merge_controls()
        self.update_symbol_style_controls()
        if self.preview_mode == 'symbol' and self.current_preview in self.library_cache:
            self.display_library_preview(self.current_preview, self.library_cache[self.current_preview])
        self.save_settings()

    def symbol_style_changed(self, index):
        if self.preview_mode == 'symbol' and self.current_preview in self.library_cache:
            self.display_library_preview(self.current_preview, self.library_cache[self.current_preview])
        self.save_settings()
        log_event('INFO', 'preview.symbol_style_changed', symbol_style=self.symbol_style_box.currentData())

    def show_symbol_unit(self, index):
        if self.preview_mode == 'symbol' and self.current_preview in self.library_cache:
            self.display_library_preview(self.current_preview, self.library_cache[self.current_preview])

    def set_preview_grid_visible(self, visible, *, save=False, log=False):
        visible = bool(visible)
        self.preview_grid_visible = visible
        for view in (self.symbol_view, self.footprint_view):
            view.set_grid_visible(visible)
        self.grid_button.symbol = 'eye' if visible else 'eye-off'
        self.grid_button.refresh_icon()
        caption = ui_text('隐藏网格') if visible else ui_text('显示网格')
        self.grid_button.setAccessibleName(caption)
        self.grid_button.setToolTip(caption)
        if save:
            self.save_settings()
        if log:
            log_event('INFO', 'preview.grid_visibility_changed', visible=visible)

    def toggle_preview_grid(self):
        self.set_preview_grid_visible(not self.preview_grid_visible, save=True, log=True)

    @traced('preview.fit')
    def fit_preview(self):
        if self.preview_mode == '3d':
            self.web.page().runJavaScript('window.fitModel && window.fitModel()')
        elif self.preview_mode == 'symbol':
            self.symbol_view.fit_content()
        elif self.preview_mode == 'footprint':
            self.footprint_view.fit_content()
        elif self.preview_mode == 'photo':
            self.product_preview.view.fit_photo()
        elif self.preview_mode == 'pdf':
            self.pdf_preview.fit_page()

    def product_preview_state(self, state, message):
        if self.preview_mode == 'photo' and self.product_preview.part == self.current_preview:
            self.fit_button.setEnabled(state == 'ready')
            self.on_preview_state(state, message)

    def on_preview_state(self, status, message):
        with log_context(getattr(self, 'preview_diagnostic_context', {})):
            log_event('ERROR' if status == 'error' else 'DEBUG', 'preview.display_state',
                      viewer=self.preview_mode, part=safe_part(self.current_preview),
                      state=status if status in ('empty', 'loading', 'ready', 'error') else 'unknown',
                      revision=self.web_revision)
        self.preview_state = status
        text = message or ''
        self.preview_status.setText(text)
        self.preview_status.setVisible(status != 'empty' and bool(text))
        self.preview_status.setProperty('state', status)
        self.preview_status.style().unpolish(self.preview_status)
        self.preview_status.style().polish(self.preview_status)
        self.preview_changed.emit(status)

    @traced('navigation.store')
    def open_store(self):
        part = self.current_preview or self.selected_part()
        if part:
            result = self.results.get(part)
            url = storefront_url(part, result.store_url if result else '')
            opened = QDesktopServices.openUrl(QUrl(url))
            log_event('INFO' if opened else 'WARNING', 'navigation.store_result', opened=opened, part=safe_part(part))

    @traced('navigation.export_folder')
    def open_part_folder(self):
        result = self.results.get(self.selected_part())
        if result and result.folder:
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(result.folder))
            log_event('INFO' if opened else 'WARNING', 'navigation.export_folder_result', opened=opened)

    def schedule_startup_update_check(self):
        if not self.startup_update_attempted and not self.close_when_finished:
            self.startup_update_timer.start(1500)

    def check_startup_update(self):
        if self.startup_update_attempted or self.close_when_finished:
            return
        self.startup_update_attempted = True
        self.startup_update_timer.stop()
        check = StartupUpdateCheck(VERSION, self, source=self.update_source)
        self.startup_update_check = check
        check.completed.connect(self.startup_update_completed)
        check.start()

    def cancel_startup_update(self):
        self.startup_update_timer.stop()
        self.startup_update_attempted = True
        notice = getattr(self, 'update_notice', None)
        if notice is not None and isValid(notice):
            notice.close()
        self.update_notice = None
        check, self.startup_update_check = self.startup_update_check, None
        if check is not None:
            check.cancel()
            check.deleteLater()
            self.startup_update_outcome = 'cancelled'
            log_event('INFO', 'update.startup_notification_cancelled')

    def startup_update_completed(self, result):
        check, self.startup_update_check = self.startup_update_check, None
        if check is None:
            return
        check.deleteLater()
        self.startup_update_outcome = result['outcome']
        if self.close_when_finished or not self.isVisible() or result['release'] is None:
            return
        if self.update_dialog is not None and self.update_dialog.isVisible():
            return
        release = result['release']
        def show_update():
            self.update_dialog = UpdateDialog(VERSION, self, source=self.update_source, release=release, controller=self)
            self.update_dialog.show()
        self.update_notice = notify(self, ui_text('软件更新'), ui_message('发现新版本 {0}', release.version),
                                    actions=((ui_text('查看更新'), show_update),), persistent=True)
        log_event('INFO', 'update.startup_notification_shown', target_version=release.version)

    def check_updates(self):
        self.cancel_startup_update()
        if self.update_dialog is not None and not isValid(self.update_dialog):
            self.update_dialog = None
        if self.update_dialog is not None and not self.update_dialog._page_finished:
            self.update_dialog.raise_()
            self.update_dialog.activateWindow()
            return
        if self.update_dialog is not None:
            self.update_dialog.deleteLater()
        owner = self.settings_dialog if self.settings_dialog is not None and self.settings_dialog.isVisible() else self
        self.update_dialog = UpdateDialog(VERSION, owner, source=self.update_source, controller=self)
        self.update_dialog.show()

    def begin_update(self, manifest):
        self.save_settings()
        launch_update(manifest)
        self.close_when_finished = True
        QTimer.singleShot(0, self.close)

    def shutdown_activity(self):
        lines = []
        active = False
        if self.batch_running or ((worker := self.worker) is not None and worker.isRunning()):
            active = True
            total = len(self.ids) or len(self.batch_ids)
            done = sum(part in self.results for part in (self.ids or self.batch_ids))
            if self.progress_cancelled:
                lines.append(ui_message('元件下载正在取消（已完成 {0}/{1}）', done, total))
            else:
                lines.append(ui_message('正在下载元件（已完成 {0}/{1}）', done, total))
        preview_jobs = getattr(self.product_preview, 'jobs', None)
        if preview_jobs is not None and preview_jobs.workers:
            active = True
            lines.append(ui_text('元件预览资源仍在加载'))
        workers = [worker for worker in (self.info_worker, self.model_worker, self.library_worker, self.pdf_worker,
                                         self.footprint_worker, self.ai_review_worker)
                   if worker is not None and worker.isRunning()]
        if workers:
            active = True
            lines.append(ui_text('正在读取器件信息或加载预览资源'))
        store_dialogs = [d for d in ([self.favorites_dialog] if self.favorites_dialog else []) + list(self.retired_stores)
                         if d is not None]
        if any(getattr(d, 'restoring', False) for d in store_dialogs):
            active = True
            lines.append(ui_text('正在恢复立创商城登录'))
        elif any(d.has_jobs() for d in store_dialogs):
            active = True
            lines.append(ui_text('立创商城仍有后台任务（搜索、收藏、购物车或订单）'))
        update_worker = getattr(self.update_dialog, 'worker', None) if self.update_dialog is not None else None
        if update_worker is not None:
            active = True
            lines.append(ui_text('软件更新下载或校验仍在进行'))
        log_worker = getattr(self.settings_dialog, 'worker', None) if self.settings_dialog is not None else None
        if log_worker is not None:
            active = True
            lines.append(ui_text('日志收集或诊断打包仍在进行'))
        ai_worker = getattr(self.settings_dialog, 'ai_worker', None) if self.settings_dialog is not None else None
        if ai_worker is not None:
            active = True
            lines.append(ui_text('AI 连接测试仍在进行'))
        return active, lines

    def ensure_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return False
        if self.tray_icon is None:
            icon = self.windowIcon()
            if icon.isNull():
                icon = QIcon(str(ROOT / 'assets' / 'app.ico'))
            self.tray_icon = QSystemTrayIcon(icon, self)
            self.tray_icon.setToolTip(APP_NAME + ui_text(' · 双击恢复，右键菜单'))
            self.tray_menu = QMenu(self)
            self.tray_menu.setObjectName('trayMenu')
            self.tray_show_action = self.tray_menu.addAction(ui_text('显示主窗口'))
            show_font = self.tray_show_action.font()
            show_font.setBold(True)
            self.tray_show_action.setFont(show_font)
            self.tray_show_action.triggered.connect(self.show_from_tray)
            self.tray_settings_action = self.tray_menu.addAction(ui_text('打开设置'))
            self.tray_settings_action.triggered.connect(self.open_settings_from_tray)
            self.tray_menu.addSeparator()
            self.tray_quit_action = self.tray_menu.addAction(ui_text('退出程序'))
            self.tray_quit_action.triggered.connect(self.quit_from_tray)
            self.tray_menu.aboutToShow.connect(self.refresh_tray_menu)
            self.refresh_tray_menu()
            self.tray_icon.setContextMenu(self.tray_menu)
            self.tray_icon.activated.connect(self._tray_activated)
        return True

    def refresh_tray_menu(self):
        if self.tray_menu is None:
            return
        tokens = theme_manager().tokens
        self.tray_show_action.setText(render(ui_text('显示主窗口')))
        self.tray_show_action.setIcon(icon('window', tokens['accent_ink'], 16))
        self.tray_settings_action.setText(render(ui_text('打开设置')))
        self.tray_settings_action.setIcon(icon('settings', tokens['text'], 16))
        self.tray_quit_action.setText(render(ui_text('退出程序')))
        self.tray_quit_action.setIcon(icon('power', tokens['error'], 16))

    def remember_close_action(self, action):
        if action not in ('tray', 'exit') or self.preferences.close_action == action:
            return
        self.preferences = replace(self.preferences, close_action=action)
        set_preferences(self.preferences)
        self.save_settings()
        log_event('INFO', 'window.close_remembered', action=action)

    def minimize_to_tray(self, remember=False):
        if not self.ensure_tray():
            return
        if remember:
            self.remember_close_action('tray')
        self.close_overlay = None
        log_event('INFO', 'window.minimized_to_tray')
        self.hide()
        self.tray_icon.show()
        if not self._tray_message_shown and QSystemTrayIcon.supportsMessages():
            self._tray_message_shown = True
            self.tray_icon.showMessage(APP_NAME, ui_text('程序已最小化到系统托盘，双击图标恢复窗口，右键可显示菜单。'),
                                       QSystemTrayIcon.Information, 3000)

    def show_from_tray(self):
        if self.tray_menu is not None and self.tray_menu.isVisible():
            self.tray_menu.hide()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        was_hidden = not self.isVisible()
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        if was_hidden:
            log_event('INFO', 'window.restored_from_tray')

    def show_tray_menu(self):
        if self.tray_menu is None or self.tray_menu.isVisible():
            return
        self.refresh_tray_menu()
        self.tray_menu.popup(QCursor.pos())
        log_event('DEBUG', 'window.tray_menu_opened')

    def open_settings_from_tray(self):
        was_hidden = not self.isVisible()
        self.show_from_tray()
        self.open_settings()
        if was_hidden:
            log_event('INFO', 'window.tray_settings_opened')

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.Context:
            QTimer.singleShot(0, self.show_tray_menu)
        elif reason == QSystemTrayIcon.DoubleClick:
            self.show_from_tray()

    def quit_from_tray(self):
        self.show_from_tray()
        self.request_close(from_tray=True)

    def request_close(self, from_tray=False):
        if self.close_when_finished:
            return
        if self.close_overlay is not None and isValid(self.close_overlay):
            self.close_overlay._recenter()
            self.close_overlay.show()
            self.close_overlay.raise_()
            self.close_overlay.activateWindow()
            return
        active, lines = self.shutdown_activity()
        tray_available = self.ensure_tray()
        remembered = self.preferences.close_action
        if not from_tray and remembered == 'tray' and tray_available:
            log_event('INFO', 'window.close_requested', active=active, tasks=len(lines))
            self.minimize_to_tray()
            return
        if not from_tray and remembered == 'exit' and not active:
            log_event('INFO', 'window.close_requested', active=active, tasks=len(lines))
            self.confirm_close()
            return
        note = (ui_text('继续退出会取消这些任务；已经写入磁盘的文件会保留。') if active
                else ui_text('退出后将保存设置并关闭主窗口，未保存的界面状态不会保留。'))
        if tray_available:
            note += ' ' + ui_text('选择「最小化到托盘」可在后台继续运行。')
        log_event('INFO', 'window.close_requested', active=active, tasks=len(lines))
        self.close_overlay = CloseConfirmOverlay(
            self,
            heading=ui_text('确定要退出 LC-Lib Conversion Tools 吗？'),
            state_title=ui_text('有任务正在进行') if active else '',
            details=lines,
            note=note,
            confirm_text=ui_text('停止任务并退出') if active else ui_text('退出程序'),
            cancel_text=ui_text('取消'),
            active=active,
            on_confirm=self.confirm_close,
            on_cancel=self.cancel_close,
            tray_text=ui_text('最小化到托盘') if tray_available else '',
            on_tray=self.minimize_to_tray if tray_available else None,
            remember_text=ui_text('记住我的选择，下次不再询问'))

    def confirm_close(self, remember=False):
        if remember:
            self.remember_close_action('exit')
        self.close_overlay = None
        log_event('INFO', 'window.close_confirmed')
        self.close()

    def cancel_close(self):
        self.close_overlay = None
        log_event('INFO', 'window.close_cancelled')

    def closeEvent(self, event):
        if self.close_overlay is not None and isValid(self.close_overlay):
            overlay, self.close_overlay = self.close_overlay, None
            self.removeEventFilter(overlay)
            overlay.hide()
            overlay.deleteLater()
        self.cancel_startup_update()
        if self.datasheet_dialog is not None and isValid(self.datasheet_dialog):
            self.datasheet_dialog.force_close()
        merge_dialog = self.merge_dialog if self.merge_dialog is not None and isValid(self.merge_dialog) else None
        merge_worker = merge_dialog.worker if merge_dialog is not None else None
        self.product_preview.jobs.cancel_all()
        if self.favorites_dialog:
            self.favorites_dialog.shutdown()
            self.favorites_dialog.close()
        store_running = (self.favorites_dialog and self.favorites_dialog.has_jobs()) or any(d.has_jobs() for d in self.retired_stores)
        update_worker = self.update_dialog.worker if self.update_dialog else None
        log_worker = self.settings_dialog.worker if self.settings_dialog else None
        ai_test_worker = getattr(self.settings_dialog, 'ai_worker', None) if self.settings_dialog else None
        if (self.product_preview.jobs.workers or store_running or update_worker is not None or log_worker is not None
                or ai_test_worker is not None or self.model_worker is not None or self.library_worker is not None
                or self.pdf_worker is not None or self.info_worker is not None or self.footprint_worker is not None
                or self.model_check_worker is not None
                or (merge_worker is not None and merge_worker.isRunning())
                or self.ai_review_worker is not None or self.worker and self.worker.isRunning()):
            if update_worker is not None and not self.close_when_finished:
                self.update_dialog.closing = True
                update_worker.cancelled.set()
                update_worker.finished.connect(self.close)
            if log_worker is not None and not self.close_when_finished:
                log_worker.finished.connect(self.close)
            if ai_test_worker is not None and not self.close_when_finished:
                ai_test_worker.finished.connect(self.close)
            if self.ai_review_worker is not None and not self.close_when_finished:
                self.ai_review_worker.finished.connect(self.close)
            if merge_worker is not None and merge_worker.isRunning() and not self.close_when_finished:
                merge_worker.cancelled.set()
                merge_worker.finished.connect(self.close)
            self.close_when_finished = True
            self.info_pending = None
            self.library_pending = None
            self.model_pending = None
            self.pdf_pending = None
            self.footprint_pending = None
            self.model_check_pending = None
            for worker in (self.info_worker, self.library_worker, self.model_worker, self.pdf_worker,
                           self.footprint_worker, self.model_check_worker):
                if worker is not None:
                    worker.cancelled.set()
            self.setEnabled(False)
            if self.worker and self.worker.isRunning():
                self.stop_batch()
            self.run_status.setText(ui_text('正在关闭，等待后台任务结束…'))
            event.ignore()
            return
        self.save_download_queue()
        self.save_settings()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self.pdf_preview.clear()
        if merge_dialog is not None:
            merge_dialog.force_close()
            if self.merge_dialog is merge_dialog:
                self.merge_dialog = None
            merge_dialog.deleteLater()
        for view in (self.web, self.symbol_view, self.footprint_view):
            if view is not None:
                view.shutdown()
        log_event('INFO', 'application.closed')
        event.accept()

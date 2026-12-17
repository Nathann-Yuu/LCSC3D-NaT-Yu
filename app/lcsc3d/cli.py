"""Composition root: application startup, argument parsing and acceptance entry points."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from lcsc3d.core.app_logging import (configure_logging, install_exception_hooks, log_event, log_runtime)
from lcsc3d.core.app_paths import configure_runtime_paths, updates_directory
from lcsc3d.core.app_settings import initial_log_level, diagnostic_mapping
from lcsc3d.core.i18n import text as ui_text
from lcsc3d.core.versions import APP_NAME
from lcsc3d.services.backend import parse_part_numbers
from lcsc3d.services.updater import acknowledge_update, cleanup_updates
from lcsc3d.ui.app_theme import ui_font
from lcsc3d.ui.localized_widgets import QPushButton
from lcsc3d.ui.main import (DOWNLOAD_COLUMN, MODEL_COLUMN, MainWindow, SETTINGS_PATH, STYLES, VERSION)

WEBENGINE_GRAPHICS_FLAGS = ('--ignore-gpu-blocklist', '--enable-unsafe-swiftshader')


def configure_webengine_graphics(environment=None):
    # Chromium blocklists virtual and remote-desktop GPUs (VMware SVGA, RDP
    # adapters), which leaves canvas.getContext('webgl') returning null. Allow
    # those adapters and the SwiftShader fallback before QApplication starts.
    environment = os.environ if environment is None else environment
    flags = environment.get('QTWEBENGINE_CHROMIUM_FLAGS', '').split()
    for flag in WEBENGINE_GRAPHICS_FLAGS:
        if flag not in flags:
            flags.append(flag)
    environment['QTWEBENGINE_CHROMIUM_FLAGS'] = ' '.join(flags)


def main():
    configure_runtime_paths()
    parser = argparse.ArgumentParser()
    parser.add_argument('--self-test', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-ad', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-ad-parts', default='C2765186', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-symbol-style', choices=('jlc', 'ad'), default='jlc', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-ad-merge', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-ad-integrate', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-store', '--self-test-favorites', dest='self_test_favorites', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-store-live', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-catalog-live', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-settings', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-backups', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-export', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-resources', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-kicad', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-models', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-progress', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-pdf', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-commerce', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--capture-docs', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-material', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--update-ack', metavar='PLAN', help=argparse.SUPPRESS)
    parser.add_argument('--local-update-source', metavar='URL', help=ui_text('仅测试：本机 HTTP 更新源（http://127.0.0.1:端口）'))
    parser.add_argument('--local-update-current-version', metavar='VERSION', help=ui_text('仅测试：模拟版本比较的当前版本'))
    parser.add_argument('--self-test-local-update', metavar='FOLDER', help=argparse.SUPPRESS)
    parser.add_argument('--self-test-startup-update', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    from lcsc3d.services.updater import LocalUpdateSource, UpdateError
    if (args.local_update_current_version or args.self_test_local_update) and not args.local_update_source:
        parser.error(ui_text('本地更新测试参数必须同时提供 --local-update-source'))
    if args.self_test_startup_update and not args.self_test_local_update:
        parser.error('--self-test-startup-update requires --self-test-local-update')
    try:
        update_source = LocalUpdateSource(args.local_update_source, args.local_update_current_version) if args.local_update_source else None
    except UpdateError as exc:
        parser.error(str(exc))
    ad_test_parts, ad_invalid_parts, _ = parse_part_numbers(args.self_test_ad_parts)
    if args.self_test_ad and (not ad_test_parts or ad_invalid_parts):
        parser.error('--self-test-ad-parts requires valid C numbers')
    if args.self_test_ad_integrate and not args.self_test_ad:
        parser.error('--self-test-ad-integrate requires --self-test-ad')
    configure_webengine_graphics()
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setStyle('Fusion')
    app.setFont(ui_font())
    app.setStyleSheet(STYLES)
    logging.getLogger().setLevel(logging.ERROR)
    test_destination = next((value for value in (args.self_test, args.self_test_ad, args.self_test_favorites,
                                                  args.self_test_store_live, args.self_test_catalog_live, args.self_test_settings, args.self_test_backups,
                                                  args.self_test_export, args.self_test_resources, args.self_test_kicad, args.self_test_models,
                                                  args.capture_docs, args.self_test_material, args.self_test_progress, args.self_test_pdf, args.self_test_commerce) if value), None)
    configure_logging('DEBUG' if test_destination else initial_log_level(SETTINGS_PATH), version=VERSION,
                      directory=Path(test_destination) / 'logs' if test_destination else None)
    install_exception_hooks()
    log_runtime()
    log_event('INFO', 'preview.graphics_flags', webengine_flags=os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', ''))
    from lcsc3d.core.app_logging import install_qt_logging, start_crash_capture
    install_qt_logging()
    start_crash_capture()
    from lcsc3d.ui.garbage_collection import install_gui_garbage_collector
    install_gui_garbage_collector(app)
    window = MainWindow(settings_enabled=not bool(test_destination), update_source=update_source)
    if test_destination:
        window.symbol_style_box.setCurrentIndex(window.symbol_style_box.findData(args.self_test_symbol_style))
    log_event('INFO', 'application.started', **diagnostic_mapping(window.preferences))
    window.show()
    if args.self_test_local_update:
        from lcsc3d.selftests.update_selftest import start
        start(window, args.self_test_local_update, startup=args.self_test_startup_update)
    if not test_destination and (not args.self_test_local_update or args.self_test_startup_update):
        window.schedule_startup_update_check()
    if args.self_test_settings:
        from lcsc3d.selftests.settings_selftest import start
        start(window, args.self_test_settings)
        return app.exec()
    if args.self_test_progress:
        from lcsc3d.selftests.progress_selftest import start
        start(window, args.self_test_progress)
        return app.exec()
    if args.self_test_pdf:
        from lcsc3d.selftests.pdf_selftest import start
        start(window, args.self_test_pdf)
        return app.exec()
    if args.self_test_commerce:
        from lcsc3d.selftests.commerce_selftest import start
        start(window, args.self_test_commerce)
        return app.exec()
    if args.self_test_backups:
        from lcsc3d.selftests.backup_selftest import start
        start(window, args.self_test_backups)
        return app.exec()
    if args.self_test_material:
        from lcsc3d.selftests.material_selftest import start
        start(window, args.self_test_material)
        return app.exec()
    if args.self_test_export:
        from lcsc3d.selftests.export_selftest import start
        start(window, args.self_test_export)
        return app.exec()
    if args.self_test_resources:
        from lcsc3d.selftests.resource_selftest import start
        start(window, args.self_test_resources)
        return app.exec()
    if args.self_test_kicad:
        from lcsc3d.selftests.kicad_selftest import start
        start(window, args.self_test_kicad)
        return app.exec()
    if args.self_test_models:
        from lcsc3d.selftests.model_selftest import start
        start(window, args.self_test_models)
        return app.exec()
    if args.capture_docs:
        from lcsc3d.selftests.docs_capture import start
        start(window, args.capture_docs)
        return app.exec()
    if args.self_test_favorites:
        from lcsc3d.selftests.favorites_selftest import start
        start(window, args.self_test_favorites)
        return app.exec()
    if args.self_test_store_live:
        from lcsc3d.selftests.favorites_selftest import start_live
        start_live(window, args.self_test_store_live)
        return app.exec()
    if args.self_test_catalog_live:
        from lcsc3d.selftests.catalog_live_selftest import start
        start(window, args.self_test_catalog_live)
        return app.exec()
    if args.update_ack:
        QTimer.singleShot(250, lambda: acknowledge_update(args.update_ack))
    if getattr(sys, 'frozen', False) and not (args.self_test or args.self_test_ad or update_source is not None):
        QTimer.singleShot(8000, lambda: threading.Thread(target=cleanup_updates, args=(updates_directory(),), daemon=True).start())
    if args.self_test_ad:
        destination = Path(args.self_test_ad).resolve()
        destination.mkdir(parents=True, exist_ok=True)
        window.path_input.setText(str(destination / ui_text('AD 元件库')))
        window.step_box.setChecked(False)
        window.obj_box.setChecked(False)
        window.schlib_box.setChecked(True)
        window.pcblib_box.setChecked(True)
        if args.self_test_ad_merge or args.self_test_ad_integrate:
            window.lib_merge_box.setChecked(True)
            window.merge_schlib_box.setChecked(True)
            window.merge_pcblib_box.setChecked(True)
            window.schlib_name_input.setText(ui_text('项目符号.SchLib'))
            window.pcblib_name_input.setText(ui_text('项目封装'))
        if args.self_test_ad_integrate:
            window.keep_schlib_box.setChecked(True)
            window.keep_pcblib_box.setChecked(True)
            window.export_targets = {'schlib_target': str(destination/ui_text('已有库.SchLib')),
                                     'pcblib_target': str(destination/ui_text('已有库.PcbLib')),
                                     'project_path': str(destination/ui_text('测试工程.PrjPcb')),
                                     'keep_individual': True, 'import_existing_to_project': True}
            window.lib_append_box.setChecked(True)
            window.update_merge_controls()
        window.set_preview_mode('symbol')
        window.input.setPlainText('\n'.join(ad_test_parts))
        window.load_queue()
        state = {'done': False, 'batch_done': False}

        def finish_ad_test(force=False):
            if state['done'] or not (force or state['batch_done'] and window.preview_state in ('ready', 'error')):
                return
            state['done'] = True
            results = list(window.results.values())
            ok = (set(window.results) == set(ad_test_parts)
                  and all(result.status == ui_text('成功')
                          and {Path(file).suffix for file in result.files} == {'.SchLib', '.PcbLib'}
                          for result in results))
            window.grab().save(str(destination / ui_text('AD导出界面.png')))
            (destination / 'verification.json').write_text(json.dumps({
                'version': VERSION, 'frozen': bool(getattr(sys, 'frozen', False)), 'success': ok,
                'symbol_style': window.symbol_style_box.currentData(),
                'parts': ad_test_parts,
                'merged': args.self_test_ad_merge,
                'integrated': args.self_test_ad_integrate,
                'export_targets': window.export_targets,
                'formats': {'step': window.step_box.isChecked(), 'obj': window.obj_box.isChecked(),
                            'schlib': window.schlib_box.isChecked(), 'pcblib': window.pcblib_box.isChecked()},
                'results': [vars(result) for result in results], 'preview': window.preview_state,
            }, ensure_ascii=False, indent=2), encoding='utf-8')
            if window.worker:
                window.worker.cancelled.set()
            window.close()
            QTimer.singleShot(1000, lambda: app.exit(0 if ok else 1))

        def ad_batch_done(results):
            state['batch_done'] = True
            QTimer.singleShot(300, finish_ad_test)

        def start_ad_test():
            window.start_batch()
            if window.worker:
                window.worker.completed.connect(ad_batch_done)

        window.preview_changed.connect(lambda status: finish_ad_test())
        QTimer.singleShot(500, start_ad_test)
        QTimer.singleShot(60000, lambda: finish_ad_test(True))
        return app.exec()
    if args.self_test:
        from PySide6.QtCore import QEvent, QObject

        class PreviewWindowProbe(QObject):
            def __init__(self):
                super().__init__(window)
                self.initial_id = int(window.winId())
                self.events = []
                window.installEventFilter(self)

            def eventFilter(self, watched, event):
                if event.type() in (QEvent.Hide, QEvent.WinIdChange):
                    self.events.append(event.type().name)
                return False

        preview_probe = PreviewWindowProbe()
        destination = Path(args.self_test).resolve()
        destination.mkdir(parents=True, exist_ok=True)
        window.path_input.setText(str(destination / ui_text('批量下载测试')))
        window.input.setPlainText('C2040\nc20197, C2040\nC163691\nC999999999999')
        window.obj_box.setChecked(True)
        state = {'batch': False, 'preview': False, 'initial_3d_done': False, 'library': False, 'library_started': False,
                 'capture_pending': False, 'step': 0, 'done': False,
                 'titles_before_download': {},
                 'second_3d_started': False, 'second_3d_done': False, 'second_3d_ready': False}
        preview_timings = {}
        preview_started = time.perf_counter()
        library_steps = [('symbol', 0), ('footprint', 0), ('symbol', 1), ('footprint', 1)]

        def finish_if_ready(force=False):
            if state['done'] or not (force or state['batch'] and state['preview'] and state['library']):
                return
            state['done'] = True
            window.grab().save(str(destination / ui_text('软件界面.png')))
            report = {
                'application_name': app.applicationName(), 'window_title': window.windowTitle(),
                'automatic_preview': not any(button.text() == ui_text('在线预览') for button in window.findChildren(QPushButton))
                                     and window.current_preview == window.selected_part(),
                'viewer_page_loads': window.viewer_page_loads,
                'preview_timings': preview_timings,
                'second_3d_ready': state['second_3d_ready'],
                'version': VERSION, 'frozen': bool(getattr(sys, 'frozen', False)),
                'symbol_style': window.symbol_style_box.currentData(),
                'ids': window.ids, 'preview': window.preview_state,
                'titles_before_download': state['titles_before_download'],
                'download_selection': {
                    'checked_ids': [window.ids[row] for row in window.checked_rows()],
                    'unchecked_ids': [part for row, part in enumerate(window.ids) if row not in window.checked_rows()],
                    'selected_only': set(window.results) == set(window.batch_ids),
                },
                'preview_message': window.preview_status.text(),
                'preview_window': {
                    'hwnd_preserved': preview_probe.initial_id == int(window.winId()),
                    'events': preview_probe.events,
                },
                'results': [vars(window.results[part]) for part in window.ids if part in window.results],
                'csv_files': [str(path) for path in Path(window.path_input.text()).rglob('*.csv')],
                'non_model_exports': [str(path) for path in Path(window.path_input.text()).rglob('*')
                                      if path.is_file() and path.suffix.lower() not in ('.step', '.obj')],
                'library_previews': {
                    part: {'symbol_pins': [unit.count for unit in preview.symbols],
                           'footprint_pads': preview.footprint.count,
                           'source_url': preview.source_url,
                           'errors': [unit.error for unit in preview.symbols if unit.error]
                                     + ([preview.footprint.error] if preview.footprint.error else [])}
                    for part, preview in window.library_cache.items()
                },
            }
            (destination / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            if window.worker and window.worker.isRunning():
                window.worker.cancelled.set()
                window.worker.wait(45000)
            if window.library_worker is not None:
                window.library_pending = None
                window.library_worker.cancelled.set()
                window.library_worker.wait(45000)
            if window.info_worker is not None:
                window.info_worker.cancelled.set()
                window.info_worker.wait(45000)
            if window.model_worker is not None:
                window.model_pending = None
                window.model_worker.cancelled.set()
                window.model_worker.wait(45000)
            passed = (window.preview_state == 'ready'
                      and state['second_3d_ready']
                      and state['library']
                      and report['preview_window']['hwnd_preserved']
                      and not preview_probe.events
                      and not report['csv_files']
                      and not report['non_model_exports']
                      and report['titles_before_download'].get('C2040') == 'RP2040'
                      and report['titles_before_download'].get('C20197') == '4D03WGJ0102T5E'
                      and report['titles_before_download'].get('C163691', '') not in
                          ('', '—', ui_text('查询中…'), ui_text('查询失败'), ui_text('未提供型号'))
                      and report['download_selection'] == {
                          'checked_ids': ['C2040', 'C20197', 'C999999999999'],
                          'unchecked_ids': ['C163691'], 'selected_only': True}
                      and sum(result.status == ui_text('成功') for result in window.results.values()) == 2
                      and all({Path(file).suffix for file in result.files} == {'.step', '.obj'}
                              for result in window.results.values() if result.part in ('C2040', 'C20197')))
            app.exit(0 if passed else 1)

        def batch_done():
            state['batch'] = True
            start_library_checks()

        def start_library_checks():
            nonlocal preview_started
            if state['batch'] and state['initial_3d_done'] and not state['second_3d_started']:
                state['second_3d_started'] = True
                preview_started = time.perf_counter()
                window.table.selectRow(1)
                if (window.current_preview == window.ids[1] and window.preview_mode == '3d'
                        and window.preview_state in ('ready', 'error')):
                    preview_done(window.preview_state)
            elif state['batch'] and state['second_3d_done'] and not state['library_started']:
                state['library_started'] = True
                advance_library_check()

        def advance_library_check():
            if state['step'] == len(library_steps):
                state['library'] = True
                window.table.selectRow(0)
                window.set_preview_mode('3d')
                QTimer.singleShot(2500, lambda: finish_if_ready(True))
                return
            mode, row = library_steps[state['step']]
            window.table.selectRow(row)
            window.set_preview_mode(mode)

        def capture_library_check():
            mode, row = library_steps[state['step']]
            name = (ui_text('符号') if mode == 'symbol' else ui_text('封装')) + '_'+ window.ids[row] + '.png'
            window.grab().save(str(destination / name))
            state['capture_pending'] = False
            state['step'] += 1
            QTimer.singleShot(100, advance_library_check)

        def preview_done(status):
            if state['done']:
                return
            if window.preview_mode == '3d':
                if status in ('ready', 'error'):
                    if not state['initial_3d_done']:
                        state['initial_3d_done'] = True
                        state['preview'] = status == 'ready'
                        preview_timings['first_model_seconds'] = round(time.perf_counter() - preview_started, 3)
                        start_library_checks()
                    elif state['second_3d_started'] and not state['second_3d_done'] and window.current_3d == window.ids[1]:
                        state['second_3d_done'] = True
                        state['second_3d_ready'] = status == 'ready'
                        preview_timings['switch_model_seconds'] = round(time.perf_counter() - preview_started, 3)
                        start_library_checks()
                return
            if status == 'ready' and state['library_started'] and state['step'] < len(library_steps) and not state['capture_pending']:
                mode, row = library_steps[state['step']]
                if window.preview_mode == mode and window.current_preview == window.ids[row]:
                    state['capture_pending'] = True
                    QTimer.singleShot(400, capture_library_check)

        window.batch_done.connect(batch_done)
        window.preview_changed.connect(preview_done)
        window.load_queue()
        assert window.checked_rows() == [0, 1, 2, 3]
        window.invert_selection_button.click()
        assert not window.checked_rows()
        window.select_all_button.click()
        assert window.checked_rows() == [0, 1, 2, 3]
        window.table.item(2, DOWNLOAD_COLUMN).setCheckState(Qt.Unchecked)

        def start_download_check():
            if state['done']:
                return
            if window.info_worker is not None:
                QTimer.singleShot(50, start_download_check)
                return
            state['titles_before_download'] = {
                part: window.table.item(row, MODEL_COLUMN).text() for row, part in enumerate(window.ids)}
            window.grab().save(str(destination / ui_text('型号查询.png')))
            window.start_batch()

        QTimer.singleShot(800, start_download_check)
        QTimer.singleShot(110000, lambda: finish_if_ready(True))
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())

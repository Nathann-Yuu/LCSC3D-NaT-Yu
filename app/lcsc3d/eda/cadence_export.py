"""Batch orchestration for Cadence OrCAD Capture and Allegro PCB exports."""
from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from lcsc3d.core import file_io
from lcsc3d.core.app_logging import log_event, record_error, safe_part, traced
from lcsc3d.core.app_paths import temporary_directory
from lcsc3d.core.errors import Cancelled, DownloadError
from lcsc3d.eda.cadence_allegro import allegro_package_names, build_allegro_library
from lcsc3d.eda.cadence_env import discover_installations, select_installation
from lcsc3d.eda.cadence_orcad import build_orcad_library


FORMATS = ('ORCAD_OLB', 'ALLEGRO_PCB')
FORMAT_LABELS = {'ORCAD_OLB': 'OrCAD .olb 符号库', 'ALLEGRO_PCB': 'Allegro 封装库'}
_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAME = re.compile(r'(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])', re.IGNORECASE)


def cadence_library_stem(name):
    stem = str(name or '').strip() or 'LC-Lib Conversion Tools'
    if stem.lower().endswith('.olb'):
        stem = stem[:-4]
    if (not stem or stem.endswith((' ', '.')) or len(stem.encode('utf-16le')) > 230
            or _INVALID_NAME.search(stem)
            or _RESERVED_NAME.fullmatch(stem.split('.')[0].rstrip(' '))):
        raise DownloadError('请填写有效的 Cadence .olb 库文件名（不含路径或 Windows 禁用字符）')
    return stem


def cadence_library_filename(name):
    return cadence_library_stem(name) + '.olb'


def installed_versions():
    """Return installed Cadence versions newest first without raising."""
    try:
        versions = []
        for install in discover_installations():
            if install.version and install.version not in versions:
                versions.append(install.version)
        return versions
    except Exception:
        return []


def _join_message(row, text):
    row.message = '；'.join(filter(None, (row.message, text)))


def _commit_output(stage_dir, target_dir, source, root=None):
    source = Path(source)
    if not source.is_file():
        return None
    base = Path(root) if root is not None else Path(stage_dir)
    try:
        relative = source.resolve().relative_to(base.resolve())
    except ValueError:
        relative = Path(source.name)
    destination = Path(target_dir) / relative
    file_io.atomic_write(destination, source.read_bytes())
    return destination


@traced('export.cadence_batch', lambda results, entries, options, *a, **kw: {
    'target': 'cadence', 'count': len(entries), 'formats': options.formats}, level='INFO')
def export_batch(results, entries, options, check=lambda: None, *, on_progress=None):
    requested = [fmt for fmt in FORMATS if fmt in options.formats]
    rows = [row for row in results if row.part in entries]
    if not requested or not rows:
        return
    check()
    requested_version = str(getattr(options, 'cadence_version', '') or '').strip()
    install = None
    try:
        install = select_installation(requested_version)
        if requested_version and install is None:
            log_event('WARNING', 'export.cadence_version_missing', requested=requested_version[:32])
            install = select_installation()
    except Exception as exc:
        record_error(exc, 'export.cadence_detection_failed', stage='detect')
    log_event('INFO', 'export.cadence_environment', requested=requested_version[:32],
              detected=str(install.version) if install else '',
              legacy_166=bool(install and install.legacy_166),
              has_orcad=bool(install and install.tclsh_exe and install.db_dll),
              has_allegro=bool(install and install.allegro_exe))
    output_root = options.library_directory()
    library_stem = cadence_library_stem(getattr(options, 'cadence_library_name', ''))
    cadence_dir = output_root / library_stem
    package_names = allegro_package_names([entries[row.part][0] for row in rows])
    try:
        output_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        record_error(exc, 'export.cadence_prepare_failed', stage='write')
        message = '无法创建 Cadence 导出目录：' + str(exc)
        for row in rows:
            for fmt in requested:
                if fmt in row.pending_formats:
                    row.export_errors.append(FORMAT_LABELS[fmt] + '：' + message)
                    _join_message(row, FORMAT_LABELS[fmt] + '：' + message)
        return

    if 'ORCAD_OLB' in requested:
        orcad_rows = [row for row in rows if 'ORCAD_OLB' in row.pending_formats]
        if orcad_rows:
            stage = None
            try:
                check()
                stem = library_stem
                stage = Path(tempfile.mkdtemp(prefix='cadence-orcad-', dir=str(temporary_directory())))
                target = stage / (stem + '.olb')
                if on_progress:
                    for row in orcad_rows:
                        on_progress(row.part, .85)
                components = [entries[row.part][0] for row in orcad_rows]
                built = build_orcad_library(components, stem, target, install=install,
                                            append=False, check=check,
                                            footprint_names=package_names)
                check()
                if not built.success or built.library_path is None:
                    raise DownloadError(built.error or 'OrCAD 符号库导出失败')
                committed = [path for path in (_commit_output(stage, cadence_dir, source, root=stage)
                                               for source in built.files) if path is not None]
                if not committed:
                    raise DownloadError('OrCAD 符号库未生成可保存的文件')
                check()
                label = 'OrCAD 符号库' if built.mode == 'olb' else 'EDIF 符号库（Cadence 降级）'
                note = '已导出 ' + label + ' → ' + committed[0].name
                if built.warnings:
                    note += '；' + '；'.join(str(item) for item in built.warnings)
                for row in orcad_rows:
                    row.files.extend(str(path) for path in committed)
                    row.folder = str(cadence_dir)
                    if 'ORCAD_OLB' not in row.completed_formats:
                        row.completed_formats.append('ORCAD_OLB')
                    _join_message(row, note)
                total_bytes = sum(path.stat().st_size for path in committed)
                log_event('INFO' if built.mode == 'olb' else 'WARNING', 'export.cadence_orcad_completed',
                          mode=built.mode, count=len(orcad_rows), files=len(committed),
                          bytes=total_bytes, warnings=len(built.warnings))
                if built.mode == 'edif':
                    log_event('WARNING', 'export.cadence_orcad_fallback', reason='cadence_unavailable',
                              count=len(orcad_rows))
            except Cancelled:
                log_event('INFO', 'export.cadence_orcad_cancelled')
                raise
            except Exception as exc:
                record_error(exc, 'export.cadence_orcad_failed', stage='write')
                message = 'ORCAD_OLB：' + (str(exc) or 'OrCAD 符号库导出失败')
                for row in orcad_rows:
                    row.export_errors.append(message)
                    _join_message(row, message)
            finally:
                if stage is not None:
                    shutil.rmtree(stage, ignore_errors=True)

    if 'ALLEGRO_PCB' in requested:
        allegro_rows = [row for row in rows if 'ALLEGRO_PCB' in row.pending_formats]
        if allegro_rows:
            stage = None
            try:
                check()
                stage = Path(tempfile.mkdtemp(prefix='cadence-allegro-', dir=str(temporary_directory())))
                target_stage = stage / 'out'
                target_stage.mkdir(parents=True, exist_ok=True)
                step_files = {}
                if options.bind_3d_models:
                    step_input = stage / 'steps'
                    step_input.mkdir(parents=True, exist_ok=True)
                    for row in allegro_rows:
                        entry = entries[row.part]
                        payloads = entry[2] if len(entry) > 2 else {}
                        raw = next((value for value in (payloads or {}).values()
                                    if isinstance(value, (bytes, bytearray)) and value), None)
                        if raw is not None:
                            name = re.sub(r'[^A-Za-z0-9_.\-]+', '_', row.part or 'part') + '.step'
                            path = step_input / name
                            path.write_bytes(bytes(raw))
                            step_files[row.part] = path
                if on_progress:
                    for row in allegro_rows:
                        on_progress(row.part, .85)
                components = [entries[row.part][0] for row in allegro_rows]
                built = build_allegro_library(components, target_stage, install=install,
                                              bind_3d=bool(options.bind_3d_models),
                                              step_files=step_files or None, check=check,
                                              package_names=package_names)
                check()
                committed = []
                for source in built.files:
                    relative = Path(source).resolve().relative_to(target_stage.resolve())
                    destination = _commit_output(stage, cadence_dir, target_stage / relative,
                                                  root=target_stage)
                    if destination is not None:
                        committed.append(destination)
                check()
                saved_by_name = {path.name: path for path in committed}
                any_row_completed = False
                for row in allegro_rows:
                    info = built.per_part.get(row.part, {})
                    status = str(info.get('status') or '')
                    if status in ('created', 'created_with_3d', 'reused_in_batch'):
                        any_row_completed = True
                        own = {Path(str(info[key])).name for key in ('dra', 'psm') if info.get(key)}
                        relevant = [path for path in committed
                                    if path.name in own or path.suffix.lower() in ('.pad', '.ssm')
                                    or 'step' in path.parts]
                        row.files.extend(str(path) for path in relevant)
                        row.folder = str(cadence_dir)
                        if 'ALLEGRO_PCB' not in row.completed_formats:
                            row.completed_formats.append('ALLEGRO_PCB')
                        note = '已导出 Allegro 封装库' + ('（含 STEP 绑定）' if info.get('step_bound') else '')
                        warning = str(info.get('warning') or '').strip()
                        if warning:
                            note += '：' + warning
                            log_event('WARNING', 'export.cadence_allegro_part_warning',
                                      part=safe_part(row.part), warning_length=len(warning))
                        _join_message(row, note)
                    else:
                        reason = str(info.get('warning') or built.error or 'Allegro 封装导出失败').strip()
                        message = 'ALLEGRO_PCB：' + reason
                        row.export_errors.append(message)
                        _join_message(row, message)
                if built.success:
                    log_event('INFO', 'export.cadence_allegro_completed',
                              count=len(allegro_rows), files=len(committed),
                              bound=sum(bool(value.get('step_bound')) for value in built.per_part.values()),
                              warnings=len(built.warnings))
                else:
                    record_error(DownloadError(built.error or 'Allegro 封装库导出失败'),
                                 'export.cadence_allegro_failed', stage='write')
                    if any_row_completed:
                        log_event('WARNING', 'export.cadence_allegro_partial',
                                  count=len(allegro_rows), files=len(committed))
            except Cancelled:
                log_event('INFO', 'export.cadence_allegro_cancelled')
                raise
            except Exception as exc:
                record_error(exc, 'export.cadence_allegro_failed', stage='write')
                message = 'ALLEGRO_PCB：' + (str(exc) or 'Allegro 封装库导出失败')
                for row in allegro_rows:
                    row.export_errors.append(message)
                    _join_message(row, message)
            finally:
                if stage is not None:
                    shutil.rmtree(stage, ignore_errors=True)
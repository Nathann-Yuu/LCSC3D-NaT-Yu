"""Extract datasheet candidates from cached PDFs and persist confirmed baselines."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import tempfile
import time

from lcsc3d.core.app_logging import log_event, record_error, safe_part
from lcsc3d.core.app_paths import data_directory, replace_file
from lcsc3d.core.errors import Cancelled, DownloadError
from lcsc3d.eda.datasheet_check import (DatasheetBaseline, MAX_PAGES, classify_package_type,
                                        parse_datasheet_pages)
from lcsc3d.services.datasheet_preview import ensure_datasheet

PART = re.compile(r'C[0-9]{1,18}')
MAX_PDF_BYTES = 64 * 1024 * 1024


def baseline_directory():
    return data_directory() / 'datasheets' / 'baselines'


def _normalize_part(part):
    value = (part or '').upper()
    if not PART.fullmatch(value):
        raise DownloadError('请使用有效的立创 C 编号')
    return value


def baseline_path(part):
    return baseline_directory() / f'{_normalize_part(part)}.json'


def load_baseline(part):
    """Return a validated baseline, or None when missing or unusable."""
    try:
        part = _normalize_part(part)
    except DownloadError:
        return None
    path = baseline_path(part)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text('utf-8'))
        if not isinstance(raw, dict):
            raise ValueError('mapping')
        baseline = DatasheetBaseline.from_mapping({**raw, 'part': part})
        if baseline.part != part or not baseline.has_any_fields:
            raise ValueError('baseline')
        return baseline
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        log_event('WARNING', 'datasheet.baseline_invalid', part=safe_part(part), reason=type(exc).__name__)
        return None


def save_baseline(baseline):
    if not isinstance(baseline, DatasheetBaseline):
        raise ValueError('baseline')
    part = _normalize_part(baseline.part)
    if not baseline.has_any_fields:
        raise DownloadError('手册核对至少需要一个字段')
    confirmed_at = baseline.confirmed_at or int(time.time())
    stored = DatasheetBaseline.from_mapping({**baseline.to_mapping(), 'part': part,
                                             'confirmed_at': confirmed_at})
    folder = baseline_directory()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'{part}.json'
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=folder,
                                         prefix='.baseline-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(stored.to_mapping(), stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            import os
            os.fsync(stream.fileno())
        replace_file(temporary, target)
    except Exception as exc:
        record_error(exc, 'datasheet.baseline_save_failed', part=safe_part(part))
        raise
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    log_event('INFO', 'datasheet.baseline_saved', part=safe_part(part),
              fields=stored.field_count, has_pdf=bool(stored.source_sha256),
              tolerance=stored.tolerance)
    return stored


def clear_baseline(part):
    part = _normalize_part(part)
    path = baseline_path(part)
    existed = path.is_file()
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        record_error(exc, 'datasheet.baseline_clear_failed', part=safe_part(part))
        raise
    if existed:
        log_event('INFO', 'datasheet.baseline_cleared', part=safe_part(part))
    return existed


def read_pdf_pages(path, cancelled=None):
    """Extract per-page text with QtPdf from one local PDF file."""
    from PySide6.QtPdf import QPdfDocument
    import shiboken6

    source = Path(path)
    try:
        if source.stat().st_size > MAX_PDF_BYTES:
            raise DownloadError('数据手册文件过大，无法解析文本')
    except OSError as exc:
        raise DownloadError('数据手册文件不可用') from exc
    document = QPdfDocument()
    try:
        error = document.load(str(source))
        if error != QPdfDocument.Error.None_:
            raise DownloadError('数据手册文件无法解析文本')
        total = document.pageCount()
        if total <= 0:
            raise DownloadError('数据手册文件无法解析文本')
        pages = []
        for index in range(min(total, MAX_PAGES)):
            if cancelled is not None and cancelled.is_set():
                raise Cancelled()
            selection = document.getAllText(index)
            text = selection.text() if selection is not None else ''
            pages.append(text if isinstance(text, str) else '')
        return pages, total
    finally:
        try:
            document.close()
        except Exception:
            pass
        try:
            shiboken6.delete(document)
        except Exception:
            pass


def extract_datasheet_candidates(part, cancelled=None, refresh=False, pdf_ready=None):
    """Fetch/cache the PDF, extract text pages and return candidate values only."""
    part = _normalize_part(part)
    result = ensure_datasheet(part, cancelled, refresh=refresh)
    files = [item for item in result.get('files') or [] if isinstance(item, dict)
             and isinstance(item.get('path'), str)]
    if not files:
        raise DownloadError('数据手册不可用')
    viewer_files = [{'path': item['path'], 'name': Path(item['path']).name} for item in files]
    if pdf_ready is not None:
        pdf_ready({'title': result.get('title') or part, 'files': viewer_files})
    all_pages, file_infos = [], []
    combined_sha = ''
    for item in files:
        if cancelled is not None and cancelled.is_set():
            raise Cancelled()
        path = Path(item['path'])
        try:
            payload = path.read_bytes()
        except OSError as exc:
            record_error(exc, 'datasheet.extract_read_failed', part=safe_part(part))
            raise DownloadError('数据手册文件不可用') from exc
        digest = hashlib.sha256(payload).hexdigest()
        if not combined_sha:
            combined_sha = digest
        pages, total = read_pdf_pages(path, cancelled)
        all_pages.extend(pages)
        file_infos.append({'name': path.name, 'sha256': digest, 'pages': total})
    extraction = parse_datasheet_pages(all_pages)
    package = result.get('package') if isinstance(result.get('package'), str) else ''
    package_type = classify_package_type(package, extraction.packages, all_pages)
    log_event('INFO', 'datasheet.extract_completed', part=safe_part(part),
              pdf_files=len(file_infos), pages=extraction.pages,
              candidates=len(extraction.candidates), package_type=package_type)
    return {
        'part': part, 'title': result.get('title') or part,
        'package': package, 'package_type': package_type,
        'files': viewer_files,
        'pages': extraction.pages,
        'source_file': ', '.join(info['name'] for info in file_infos)[:180],
        'source_sha256': combined_sha,
        'source_pages': sorted({item.page for item in extraction.candidates.values()}),
        'packages': list(extraction.packages),
        'ambiguous_packages': extraction.ambiguous_packages,
        'candidates': {key: {'value': item.value, 'page': item.page, 'snippet': item.snippet}
                       for key, item in extraction.candidates.items()},
    }
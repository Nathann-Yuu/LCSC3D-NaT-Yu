"""Fetch official datasheets into an app-data preview cache."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

from lcsc3d.core.app_logging import log_event, safe_part
from lcsc3d.core.app_paths import data_directory, replace_file
from lcsc3d.core.errors import Cancelled, DownloadError
from lcsc3d.services.pdf_download import DatasheetBatch, validate_pdf

CACHE_LIMIT_BYTES = 256 * 1024 * 1024
CACHE_LIMIT_FILES = 128
PART = re.compile(r'C[0-9]{1,18}')
NO_DATASHEET = '立创商城未提供 PDF 数据手册'


def cache_directory():
    return data_directory() / 'cache' / 'datasheets'


def _write_bytes(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.pdf-', suffix='.tmp', delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        replace_file(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_cached(part):
    folder = cache_directory() / part
    manifest_path = folder / 'manifest.json'
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        if not isinstance(manifest, dict):
            raise ValueError('manifest')
        title = manifest.get('title') if isinstance(manifest.get('title'), str) else part
        package = manifest.get('package') if isinstance(manifest.get('package'), str) else ''
        package = ' '.join(package.split())[:160]
        entries = manifest.get('files')
        if not isinstance(entries, list) or not entries:
            raise ValueError('files')
        files = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError('entry')
            name, url = entry.get('file'), entry.get('url')
            if not isinstance(name, str) or not isinstance(url, str) or Path(name).name != name:
                raise ValueError('name')
            path = folder / name
            validate_pdf(path.read_bytes())
            files.append({'url': url, 'path': str(path)})
        return {'part': part, 'title': title or part, 'package': package, 'files': files, 'from_cache': True}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError, DownloadError) as exc:
        log_event('WARNING', 'preview.pdf_cache_invalid', part=safe_part(part), reason=type(exc).__name__)
        return None


def _prune_cache(keep_folder):
    try:
        files = [path for path in cache_directory().rglob('*.pdf') if path.is_file()]
        files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError:
        return
    total, kept = 0, []
    for path in files:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if path.parent == keep_folder or (len(kept) < CACHE_LIMIT_FILES and total + size <= CACHE_LIMIT_BYTES):
            kept.append(path)
            total += size
        else:
            try:
                path.unlink()
            except OSError:
                continue
    removed = len(files) - len(kept)
    if removed:
        log_event('DEBUG', 'preview.pdf_cache_pruned', removed=removed, remaining=len(kept))


def ensure_datasheet(part, cancelled, progress=None, refresh=False):
    """Return cached or freshly downloaded PDF paths for one part."""
    part = (part or '').upper()
    if not PART.fullmatch(part):
        raise DownloadError('请使用有效的立创 C 编号。')
    if not refresh:
        cached = _read_cached(part)
        if cached:
            log_event('INFO', 'preview.pdf_cache_hit', part=safe_part(part), files=len(cached['files']))
            return cached
    batch = DatasheetBatch(cancelled)
    product = batch.product(part)
    if cancelled.is_set():
        raise Cancelled()
    title = product.get('title') if isinstance(product.get('title'), str) else ''
    title = title or part
    package = product.get('package') if isinstance(product.get('package'), str) else ''
    package = ' '.join(package.split())[:160]
    raw_links = product.get('datasheets')
    links = list(dict.fromkeys(url for url in raw_links if isinstance(url, str))) if isinstance(raw_links, list) else []
    if not links:
        log_event('WARNING', 'preview.pdf_missing', part=safe_part(part))
        raise DownloadError(NO_DATASHEET)
    folder = cache_directory() / part
    files, entries = [], []
    for index, url in enumerate(links):
        if cancelled.is_set():
            raise Cancelled()

        def transferred(done, total, index=index):
            if progress is not None:
                fraction = (index + (min(done / total, 1.0) if total else 0.0)) / len(links)
                progress(fraction)

        payload = batch.payload(url, transferred)
        if cancelled.is_set():
            raise Cancelled()
        validate_pdf(payload)
        name = f'{index + 1:02d}-{hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]}.pdf'
        path = folder / name
        _write_bytes(path, payload)
        entries.append({'url': url, 'file': name, 'bytes': len(payload)})
        files.append({'url': url, 'path': str(path)})
        if progress is not None:
            progress((index + 1) / len(links))
    manifest = {'title': title, 'package': package, 'saved_at': int(time.time()), 'files': entries}
    _write_bytes(folder / 'manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8'))
    for leftover in folder.glob('*.pdf'):
        if leftover.name not in {entry['file'] for entry in entries}:
            try:
                leftover.unlink()
            except OSError:
                pass
    _prune_cache(folder)
    log_event('INFO', 'preview.pdf_fetched', part=safe_part(part), files=len(files),
              bytes=sum(entry['bytes'] for entry in entries))
    return {'part': part, 'title': title, 'package': package, 'files': files, 'from_cache': False}
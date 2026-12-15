"""Shared backup storage primitives used by EDA writers and backup services."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
import uuid

from lcsc3d.core.app_logging import log_event
from lcsc3d.core.app_paths import data_directory
from lcsc3d.core.errors import DownloadError
from lcsc3d.core.i18n import text as ui_text
from lcsc3d.core import file_io
from lcsc3d.core.output_transaction import suspend_output_tracking

SUFFIXES = {'.schlib', '.pcblib', '.prjpcb', '.kicad_sym', '.kicad_mod', '.kicad_pro',
            '.sym-lib-table', '.fp-lib-table'}
MAX_BYTES = 512 * 1024 * 1024
LOCK = threading.RLock()


def backup_suffix(path):
    name = path.name.lower()
    return '.' + name if name in ('sym-lib-table', 'fp-lib-table') else path.suffix.lower()


def backup_directory():
    return data_directory() / 'backups'


def linked(path):
    return path.is_symlink() or path.is_junction()


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def create_backup(path, payload, *, reason='automatic'):
    path = Path(path).resolve()
    if backup_suffix(path) not in SUFFIXES or len(payload) > MAX_BYTES:
        raise DownloadError(ui_text('仅支持备份不超过 512 MiB 的 AD / KiCad 元件库、工程和工程库表文件。'))
    root = backup_directory()
    if linked(root):
        raise DownloadError(ui_text('备份目录不能是链接，请检查应用数据目录。'))
    with LOCK:
        root.mkdir(parents=True, exist_ok=True)
        key = uuid.uuid4().hex
        stage, destination = root / ('.pending-' + key), root / key
        stage.mkdir()
        data = stage / ('original' + backup_suffix(path))
        metadata = stage / 'metadata.json'
        try:
            with suspend_output_tracking():
                file_io.atomic_write(data, payload)
            value = dict(version=1, original_path=str(path), created=datetime.now(timezone.utc).isoformat(),
                         size=len(payload), sha256=digest(payload), reason=reason)
            with suspend_output_tracking():
                file_io.atomic_write(metadata, json.dumps(value, ensure_ascii=False, indent=2).encode('utf-8'))
            stage.rename(destination)
        finally:
            if stage.exists():
                data.unlink(missing_ok=True)
                metadata.unlink(missing_ok=True)
                stage.rmdir()
        log_event('INFO', 'backup.created', format=path.suffix.lower(), bytes=len(payload), reason=reason)
        return destination / data.name
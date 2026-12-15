"""Atomic file publication and safe generated file names."""
from pathlib import Path
import os
import re
import tempfile

from lcsc3d.core.app_logging import traced
from lcsc3d.core.app_paths import replace_file, temporary_directory
from lcsc3d.core.output_transaction import track_file_write


def safe_filename(name: str) -> str:
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')[:115].rstrip(' .')
    if not clean:
        return 'model'
    if re.fullmatch(r'(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])',
                    clean.split('.')[0].rstrip(' '), re.I):
        return '_' + clean[:114].rstrip(' .')
    return clean


@traced('file.write', lambda path, data: {'format': path.suffix.lower(), 'bytes': len(data)})
@track_file_write
def atomic_write(path: Path, data: bytes) -> None:
    """Replace complete files only. Partial downloads never become final files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.lcsc-', suffix='.tmp', dir=temporary_directory())
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        replace_file(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
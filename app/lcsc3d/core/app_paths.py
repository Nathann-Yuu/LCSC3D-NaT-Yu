"""Runtime paths and default export location.

Application-owned settings, logs, caches and temporary files stay in local app
data; the default export folder follows the portable EXE directory.
"""
from __future__ import annotations

import errno
import os
from pathlib import Path
import sys
import tempfile


def data_directory():
    local = os.environ.get('LOCALAPPDATA')
    base = Path(local) if local else Path.home() / 'AppData' / 'Local'
    return base / 'LCSC3D'


def directory_edition():
    """True for the extraction-free PyInstaller onedir build."""
    if not getattr(sys, 'frozen', False):
        return False
    from lcsc3d.core.assets import RESOURCE_ROOT
    return (RESOURCE_ROOT / 'directory-edition.marker').is_file()


DOWNLOAD_FOLDER_NAME = 'LC-Lib CT Downloads'


def default_download_directory():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / DOWNLOAD_FOLDER_NAME
    return data_directory() / DOWNLOAD_FOLDER_NAME


def temporary_directory():
    path = data_directory() / 'temp'
    path.mkdir(parents=True, exist_ok=True)
    return path


def updates_directory():
    path = data_directory() / 'updates'
    path.mkdir(parents=True, exist_ok=True)
    return path


def configure_runtime_paths():
    path = str(temporary_directory())
    os.environ['TEMP'] = path
    os.environ['TMP'] = path
    os.environ['TMPDIR'] = path
    tempfile.tempdir = None


def replace_file(source, target):
    """Use a flushed Windows move when app data and the destination differ."""
    try:
        os.replace(source, target)
    except OSError as exc:
        if sys.platform != 'win32' or (exc.errno != errno.EXDEV and getattr(exc, 'winerror', None) != 17):
            raise
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        move = kernel.MoveFileExW
        move.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        move.restype = wintypes.BOOL
        # REPLACE_EXISTING | COPY_ALLOWED | WRITE_THROUGH; no sidecar at target.
        if not move(str(source), str(target), 0x1 | 0x2 | 0x8):
            raise ctypes.WinError(ctypes.get_last_error())

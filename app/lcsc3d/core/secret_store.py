"""Protect locally saved secrets (AI API keys) with Windows DPAPI when available."""
from __future__ import annotations

import base64
import sys

DPAPI_PREFIX = 'dpapi:'
FALLBACK_PREFIX = 'b64:'
_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_MAX_SECRET = 4096


def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(data, len(data))
    source = DataBlob(len(data), buffer)
    target = DataBlob()
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    if protect:
        result = crypt32.CryptProtectData(ctypes.byref(source), 'LCSC3D', None, None, None,
                                          _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(target))
    else:
        result = crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None,
                                            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(target))
    if not result:
        raise OSError(ctypes.get_last_error(), 'DPAPI operation failed')
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree(target.pbData)


def protect_secret(text):
    if not isinstance(text, str) or not text:
        return ''
    raw = text.encode('utf-8')
    if sys.platform == 'win32':
        try:
            return DPAPI_PREFIX + base64.b64encode(_dpapi(raw, True)).decode('ascii')
        except (OSError, AttributeError):
            pass
    return FALLBACK_PREFIX + base64.b64encode(raw).decode('ascii')


def reveal_secret(value):
    if not isinstance(value, str) or not value:
        return ''
    try:
        if value.startswith(DPAPI_PREFIX):
            raw = _dpapi(base64.b64decode(value[len(DPAPI_PREFIX):], validate=True), False)
        elif value.startswith(FALLBACK_PREFIX):
            raw = base64.b64decode(value[len(FALLBACK_PREFIX):], validate=True)
        else:
            # Older plain values are accepted once so they can be re-saved protected.
            return value[:_MAX_SECRET]
        text = raw.decode('utf-8')
    except (OSError, ValueError, AttributeError):
        return ''
    return text if len(text) <= _MAX_SECRET else ''
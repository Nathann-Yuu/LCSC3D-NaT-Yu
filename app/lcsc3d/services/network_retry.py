"""Bounded retries for transient TLS/network failures on read-only requests."""
from __future__ import annotations

import http.client
import re
import ssl
import time
import urllib.error

from lcsc3d.core.app_logging import log_event
from lcsc3d.core.errors import Cancelled, DownloadError

RETRY_ATTEMPTS = 3
RETRY_DELAYS = (0.6, 1.5)
_TRANSIENT_MESSAGES = (
    '连接超时', '连接失败', '连接中断', '网络响应异常或不完整',
    '安全连接建立失败', '压缩响应损坏或不完整', '文件不完整',
)


def is_transient_network_error(error):
    if isinstance(error, (TimeoutError, ConnectionError, ssl.SSLError,
                          http.client.HTTPException, urllib.error.URLError)):
        return True
    message = str(error)
    if isinstance(error, DownloadError):
        return '不是完整的 PDF' in message
    if type(error).__name__ == 'StoreError':
        if re.search(r'HTTP (?:408|429|5\d\d)\b', message):
            return True
        return any(marker in message for marker in _TRANSIENT_MESSAGES)
    return False


def failure_reason(error):
    message = str(error)
    if isinstance(error, DownloadError):
        return 'payload'
    if isinstance(error, TimeoutError) or '超时' in message:
        return 'timeout'
    if isinstance(error, urllib.error.URLError):
        reason = getattr(error, 'reason', None)
        return 'tls' if isinstance(reason, ssl.SSLError) else 'network'
    if isinstance(error, ssl.SSLError):
        return 'tls'
    if isinstance(error, (http.client.HTTPException, ConnectionError)):
        return 'network'
    if re.search(r'HTTP (?:408|429|5\d\d)\b', message):
        return 'http_status'
    if '安全连接' in message:
        return 'tls'
    if '不完整' in message or '压缩响应' in message:
        return 'incomplete'
    return 'network'


def wait_cancelled(cancelled, seconds):
    if seconds <= 0:
        return
    if cancelled is None:
        time.sleep(seconds)
    elif cancelled.wait(seconds):
        raise Cancelled()


def retry_call(action, cancelled, *, stage, event, attempts=RETRY_ATTEMPTS,
               delays=RETRY_DELAYS, fields=None):
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except Cancelled:
            raise
        except Exception as error:
            if attempt >= attempts or not is_transient_network_error(error):
                raise
            delay = delays[min(attempt - 1, len(delays) - 1)] if delays else 0
            log_event('WARNING', event, stage=stage, attempt=attempt, max_attempts=attempts,
                      delay_ms=round(delay * 1000), reason=failure_reason(error), **(fields or {}))
            wait_cancelled(cancelled, delay)
"""JSON-line client for the deterministic native core executable.

The native core (``native/Core``) is a standalone C++ CLI speaking newline
delimited JSON on stdin/stdout, so the same core can be reused by other front
ends without Python. The UI keeps a lazily started, persistent process.
"""
from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

from lcsc3d.core.app_logging import log_event
from lcsc3d.core.app_paths import temporary_directory
from lcsc3d.core.assets import RESOURCE_ROOT

EXECUTABLE = 'lcsc3d-core.exe'
CREATE_NO_WINDOW = 0x08000000 if sys.platform == 'win32' else 0


class NativeCoreError(RuntimeError):
    def __init__(self, code, message=''):
        super().__init__(message or code)
        self.code = code
        self.detail = message


def native_core_path() -> Path:
    override = os.environ.get('LCSC3D_NATIVE_CORE')
    if override:
        return Path(override)
    return RESOURCE_ROOT / 'native' / 'bin' / EXECUTABLE


def available() -> bool:
    return sys.platform == 'win32' and native_core_path().is_file()


class NativeCoreClient:
    def __init__(self):
        self._lock = threading.Lock()
        self._process = None
        self._reader = None
        self._responses = None
        self._next_id = 0
        self._closed = False

    def _start(self):
        executable = native_core_path()
        if not executable.is_file():
            raise NativeCoreError('unavailable', 'native core executable is missing')
        working_directory = temporary_directory() if getattr(sys, 'frozen', False) else executable.parent
        try:
            self._process = subprocess.Popen(
                [str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
                cwd=str(working_directory))
        except OSError as exc:
            self._process = None
            raise NativeCoreError('start_failed', str(exc)) from exc
        self._responses = queue.Queue()
        self._reader = threading.Thread(target=self._read, name='native-core-reader', daemon=True)
        self._reader.start()
        log_event('INFO', 'native_core.started', executable=executable.name)

    def _read(self):
        process = self._process
        responses = self._responses
        if process is None or process.stdout is None or responses is None:
            return
        try:
            for raw in process.stdout:
                try:
                    message = json.loads(raw.decode('utf-8', 'replace'))
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(message, dict):
                    responses.put(message)
        except (OSError, ValueError):
            pass

    def _discard(self):
        process, self._process = self._process, None
        if process is not None:
            for stream in (process.stdin, process.stdout):
                try:
                    if stream is not None:
                        stream.close()
                except (OSError, ValueError):
                    pass
            try:
                process.terminate()
                process.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                    process.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired):
                    pass

    def call(self, method, params=None, timeout=15):
        with self._lock:
            if self._closed:
                raise NativeCoreError('closed', 'native core client is closed')
            if self._process is None or self._process.poll() is not None:
                self._discard()
                self._start()
            self._next_id += 1
            request_id = self._next_id
            request = {'id': request_id, 'method': method}
            if params is not None:
                request['params'] = params
            try:
                data = (json.dumps(request, ensure_ascii=False) + '\n').encode('utf-8')
                self._process.stdin.write(data)
                self._process.stdin.flush()
                response = self._responses.get(timeout=timeout)
            except queue.Empty as exc:
                self._discard()
                log_event('WARNING', 'native_core.request_failed', method=method, code='timeout')
                raise NativeCoreError('timeout', 'native core did not answer in time') from exc
            except (OSError, ValueError) as exc:
                self._discard()
                log_event('WARNING', 'native_core.request_failed', method=method, code='pipe_failed')
                raise NativeCoreError('pipe_failed', str(exc)) from exc
            if response.get('id') != request_id:
                self._discard()
                raise NativeCoreError('protocol_error', 'native core response id mismatch')
            if not response.get('ok'):
                error = response.get('error') if isinstance(response.get('error'), dict) else {}
                code = str(error.get('code', 'request_failed'))
                message = str(error.get('message', ''))[:160]
                log_event('WARNING', 'native_core.request_failed', method=method, code=code)
                raise NativeCoreError(code, message)
            return response.get('result')

    def shutdown(self):
        with self._lock:
            self._closed = True
            process, self._process = self._process, None
            if process is None:
                return
            try:
                if process.stdin is not None:
                    process.stdin.write(json.dumps({'id': 0, 'method': 'shutdown'}).encode('utf-8') + b'\n')
                    process.stdin.flush()
            except (OSError, ValueError):
                pass
            for stream in (process.stdin, process.stdout):
                try:
                    if stream is not None:
                        stream.close()
                except (OSError, ValueError):
                    pass
            try:
                process.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.terminate()
                    process.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        process.kill()
                        process.wait(timeout=1)
                    except (OSError, subprocess.TimeoutExpired):
                        pass


_client = None
_client_lock = threading.Lock()


def client():
    global _client
    with _client_lock:
        if _client is None:
            _client = NativeCoreClient()
        return _client


def call(method, params=None, timeout=15):
    return client().call(method, params, timeout=timeout)


def check_footprint(payload, timeout=15):
    return call('footprint.check', payload, timeout=timeout)


def pad_outline(vertices, rotation=0.0, tolerance=0.005, timeout=15):
    return call('easyeda.pad_outline', {
        'vertices': [[float(x), float(y)] for x, y in vertices],
        'rotation': float(rotation), 'tolerance': float(tolerance)}, timeout=timeout)


def shutdown():
    global _client
    with _client_lock:
        current, _client = _client, None
    if current is not None:
        current.shutdown()


atexit.register(shutdown)
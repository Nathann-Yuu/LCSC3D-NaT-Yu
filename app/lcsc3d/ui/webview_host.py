"""Hosted page widget backed by the system Microsoft Edge WebView2 runtime.

The preview pages stay ordinary local HTML/JavaScript. A small .NET Framework
child-window process (``native/WebViewHost``) embeds WebView2 into the Qt
window and exchanges JSON lines over stdin/stdout, so the application bundle no
longer ships Qt WebEngine/Chromium.
"""
from __future__ import annotations

import atexit
import base64
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import weakref
from types import SimpleNamespace

from PySide6.QtCore import QEventLoop, QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from lcsc3d.core.app_logging import log_event, log_context, safe_part
from lcsc3d.core.app_paths import data_directory
from lcsc3d.core.assets import RESOURCE_ROOT

CREATE_NO_WINDOW = 0x08000000 if sys.platform == 'win32' else 0
HOST_EXECUTABLE = 'LC-Lib.WebViewHost.exe'
HOST_FILES = (HOST_EXECUTABLE, 'Microsoft.Web.WebView2.Core.dll',
              'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll')
_LEVELS = {'debug': 0, 'log': 0, 'info': 1, 'warn': 1, 'error': 2}
_LIVE_HOSTS = weakref.WeakSet()
_HOST_PROCESSES = set()
_HOST_PROCESSES_LOCK = threading.Lock()


def _terminate_process_tree(process):
    if process is None:
        return
    if process.poll() is None:
        if sys.platform == 'win32':
            try:
                subprocess.run(
                    ['taskkill', '/PID', str(process.pid), '/T', '/F'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
                    timeout=8, check=False)
            except (OSError, subprocess.SubprocessError):
                try:
                    process.kill()
                except OSError:
                    pass
        else:
            try:
                process.terminate()
            except OSError:
                pass
    try:
        process.wait(timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
        except OSError:
            pass


def host_directory() -> Path:
    override = os.environ.get('LCSC3D_WEBVIEW_HOST_DIR')
    if override:
        return Path(override)
    return RESOURCE_ROOT / 'native' / 'bin'


def webview_available() -> bool:
    directory = host_directory()
    return all((directory / name).is_file() for name in HOST_FILES)


class WebViewConsoleLevel:
    """Qt WebEngine-compatible console level values (info=0, warning=1, error=2)."""

    def __init__(self, value: int):
        self.value = value


class WebViewSettings:
    def __init__(self):
        self.attributes = {}

    def setAttribute(self, attribute, value):
        self.attributes[attribute] = value


class WebViewProfile(QObject):
    """Shared profile identity; the WebView2 user data folder lives under LOCALAPPDATA."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cache_size = 0

    def setHttpCacheMaximumSize(self, size):
        self.cache_size = size

    def user_data_folder(self) -> Path:
        folder = data_directory() / 'webview2'
        folder.mkdir(parents=True, exist_ok=True)
        return folder


class WebViewPage(QObject):
    renderProcessTerminated = Signal(object, int)

    def __init__(self, profile=None, parent=None):
        super().__init__(parent)
        self.profile = profile if profile is not None else WebViewProfile(self)
        self.diagnostic_context = {}
        self._view = None

    def attach(self, view):
        self._view = view

    def runJavaScript(self, script, callback=None):
        if self._view is None:
            if callback is not None:
                QTimer.singleShot(0, lambda: callback(None))
            return
        self._view.run_javascript(script, callback)

    def setBackgroundColor(self, color):
        if self._view is not None:
            self._view.set_background(color)

    def javaScriptConsoleMessage(self, level, message, line, source):
        pass


class WebViewWidget(QWidget):
    """QWidget surface with the small part of QWebEngineView the app uses."""

    loadFinished = Signal(bool)
    hostEvent = Signal(object)
    hostFailed = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._page = WebViewPage(parent=self)
        self._page.attach(self)
        self._settings = WebViewSettings()
        self._background = QColor('#f3f6fa')
        self._process = None
        self._reader = None
        self._stderr = None
        self._outbox = None
        self._writer = None
        self._pointer_down = False
        self._ready = False
        self._failed = ''
        self._closed = False
        self._host_hwnd = None
        self._queue = []
        self._last_html = None
        self._next_id = 0
        self._callbacks = {}
        self._capture_waiter = None
        self._capture_result = None
        self.hostEvent.connect(self._handle_event)
        self.hostFailed.connect(self._fail)
        _LIVE_HOSTS.add(self)
        self.setFocusPolicy(Qt.StrongFocus)

    def page(self):
        return self._page

    def setPage(self, page):
        self._page = page
        page.attach(self)

    def settings(self):
        return self._settings

    def focusProxy(self):
        return self

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._background)
        painter.end()

    def set_background(self, color):
        self._background = QColor(color)
        self.update()
        if self._ready:
            self._send({'op': 'background', 'color': self._background.name()})

    def _schedule_start(self):
        if self._process is None and not self._closed and not self._failed:
            QTimer.singleShot(0, self._ensure_started)

    def _ensure_started(self):
        try:
            if not isValid(self):
                return
        except RuntimeError:
            return
        if self._process is not None or self._closed or self._failed:
            return
        # A hidden Qt window must become exposed before a foreign child window
        # is attached; creating it early keeps the frameless main window from
        # reporting exposure on Windows.
        try:
            if not self.isVisible():
                return
        except RuntimeError:
            return
        self._start_host()

    def showEvent(self, event):
        super().showEvent(event)
        if self._last_html is not None:
            self._schedule_start()

    def setHtml(self, html):
        self._last_html = html or ''
        self._send({'op': 'load_html', 'html': self._last_html})
        self._schedule_start()

    def reload(self):
        if self._last_html is None:
            return
        self._send({'op': 'reload_last'})
        self._schedule_start()

    def run_javascript(self, script, callback=None):
        if self._failed:
            if callback is not None:
                QTimer.singleShot(0, lambda: callback(None))
            return
        if self._process is None and self._last_html is None:
            # Appearance updates before any page exists must not start a browser.
            if callback is not None:
                QTimer.singleShot(0, lambda: callback(None))
            return
        self._next_id += 1
        request_id = self._next_id
        if callback is not None:
            self._callbacks[request_id] = callback
        self._send({'op': 'eval', 'id': request_id, 'script': script})
        self._schedule_start()

    def _start_host(self):
        if self._process is not None or self._closed:
            return
        directory = host_directory()
        executable = directory / HOST_EXECUTABLE
        if sys.platform != 'win32' or not executable.is_file() or not all(
                (directory / name).is_file() for name in HOST_FILES):
            self._fail('host_missing', 'WebView2 host files are missing')
            return
        try:
            user_data = self._page.profile.user_data_folder()
            self._process = subprocess.Popen(
                [str(executable), '--parent', str(int(self.winId())), '--user-data', str(user_data)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW, cwd=str(user_data))
        except OSError as exc:
            self._process = None
            self._fail('host_start_failed', str(exc))
            return
        with _HOST_PROCESSES_LOCK:
            _HOST_PROCESSES.add(self._process)
        _LIVE_HOSTS.add(self)
        if self._process.stdin is not None:
            self._outbox = queue.Queue(maxsize=2048)
            self._writer = threading.Thread(target=self._write_loop, args=(self._process, self._outbox),
                                            name='webview-stdin', daemon=True)
            self._writer.start()
        self._reader = threading.Thread(target=self._read_stdout, name='webview-stdout', daemon=True)
        self._reader.start()
        self._stderr = threading.Thread(target=self._read_stderr, name='webview-stderr', daemon=True)
        self._stderr.start()

    def _write_loop(self, process, outbox):
        try:
            while True:
                command = outbox.get()
                if command is None:
                    break
                stdin = process.stdin
                if stdin is None:
                    break
                try:
                    data = (json.dumps(command, ensure_ascii=False) + '\n').encode('utf-8')
                    stdin.write(data)
                    stdin.flush()
                except (OSError, ValueError):
                    if self._process is process and not self._closed:
                        try:
                            self.hostFailed.emit('host_pipe_failed', 'stdin closed')
                        except RuntimeError:
                            pass
                    break
        finally:
            stdin = process.stdin
            if stdin is not None:
                try:
                    stdin.close()
                except (OSError, ValueError):
                    pass

    def _read_stdout(self):
        process = self._process
        if process is None or process.stdout is None:
            return
        try:
            for raw in process.stdout:
                try:
                    event = json.loads(raw.decode('utf-8', 'replace'))
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(event, dict):
                    try:
                        self.hostEvent.emit(event)
                    except RuntimeError:
                        return
        except (OSError, ValueError):
            pass
        if self._process is process and not self._closed and not self._failed:
            try:
                self.hostFailed.emit('host_exited', f'code {process.poll()}')
            except RuntimeError:
                pass

    def _read_stderr(self):
        process = self._process
        if process is None or process.stderr is None:
            return
        total = 0
        try:
            for raw in process.stderr:
                total += len(raw)
        except (OSError, ValueError):
            pass
        if total:
            self._context_log('WARNING', 'webview.host_stderr', message_bytes=total)

    def _context_log(self, severity, message, **fields):
        context = getattr(self._page, 'diagnostic_context', {}) or {}
        with log_context(context):
            log_event(severity, message, **fields)

    def _fail(self, reason, detail=''):
        if self._failed:
            return
        self._failed = reason
        self._terminate_process()
        event = 'webview.runtime_unavailable' if reason == 'webview2_missing' else 'webview.host_failed'
        self._context_log('ERROR', event, reason=reason, detail_length=len(str(detail)))
        callbacks, self._callbacks = self._callbacks, {}
        for callback in callbacks.values():
            self._invoke(callback, None)
        if self._capture_waiter is not None:
            self._capture_waiter.quit()
        self.loadFinished.emit(False)

    def _invoke(self, callback, value):
        try:
            callback(value)
        except RuntimeError:
            pass

    def _send(self, command):
        if self._closed:
            return
        if not self._ready:
            self._queue.append(command)
            return
        self._write(command)

    def _write(self, command):
        if self._process is None or self._outbox is None:
            return
        try:
            self._outbox.put_nowait(command)
        except queue.Full:
            try:
                self.hostFailed.emit('host_unresponsive', 'command queue full')
            except RuntimeError:
                pass

    def _handle_event(self, event):
        try:
            if not isValid(self):
                return
        except RuntimeError:
            return
        if self._closed:
            return
        kind = event.get('event')
        if kind == 'ready':
            self._ready = True
            hwnd = event.get('hwnd')
            self._host_hwnd = hwnd if type(hwnd) is int else None
            self._context_log('INFO', 'webview.environment_ready',
                              runtime=str(event.get('runtime', ''))[:40],
                              version=str(event.get('version', ''))[:40])
            self._send({'op': 'background', 'color': self._background.name()})
            self._send({'op': 'resize', 'width': self._physical_width(),
                        'height': self._physical_height()})
            queued, self._queue = self._queue, []
            for command in queued:
                self._write(command)
        elif kind == 'fatal':
            error = str(event.get('error', 'webview_start_failed'))
            self._fail(error, str(event.get('detail', '')))
        elif kind == 'loaded':
            if not event.get('ok', False):
                self._context_log('WARNING', 'webview.navigation_failed',
                                  reason=str(event.get('error', ''))[:60])
            self.loadFinished.emit(bool(event.get('ok', False)))
        elif kind == 'message':
            self._dispatch_message(str(event.get('message', '')))
        elif kind == 'eval':
            request_id = event.get('id')
            callback = self._callbacks.pop(request_id, None)
            if event.get('error'):
                self._context_log('DEBUG', 'webview.eval_failed', reason='script_error')
                value = None
            else:
                raw = event.get('result')
                try:
                    value = json.loads(raw) if isinstance(raw, str) else raw
                except ValueError:
                    value = raw
            if callback is not None:
                self._invoke(callback, value)
        elif kind == 'capture':
            waiter, self._capture_waiter = self._capture_waiter, None
            raw = event.get('png')
            if isinstance(raw, str) and raw:
                try:
                    image = QImage.fromData(base64.b64decode(raw), 'PNG')
                    if not image.isNull():
                        self._capture_result = QPixmap.fromImage(image)
                except (ValueError, RuntimeError):
                    pass
            if waiter is not None:
                waiter.quit()
        elif kind == 'process_failed':
            self._context_log('ERROR', 'webview.process_failed',
                              kind=str(event.get('kind', ''))[:40],
                              reason=str(event.get('reason', ''))[:40],
                              exit_code=event.get('exit_code', 0) if type(event.get('exit_code')) is int else 0)
            callbacks, self._callbacks = self._callbacks, {}
            for callback in callbacks.values():
                self._invoke(callback, None)
            self._page.renderProcessTerminated.emit(
                SimpleNamespace(value=str(event.get('kind', 'unknown'))),
                event.get('exit_code', 0) if type(event.get('exit_code')) is int else 0)
        elif kind == 'navigation_blocked':
            self._context_log('WARNING', 'webview.navigation_blocked')
        elif kind == 'error':
            self._context_log('WARNING', 'webview.command_failed', operation=str(event.get('op', ''))[:40],
                              detail_length=len(str(event.get('detail', ''))))

    def _dispatch_message(self, text):
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if isinstance(payload, dict) and payload.get('kind') == 'console':
            level = WebViewConsoleLevel(_LEVELS.get(str(payload.get('level', 'log')), 0))
            message = str(payload.get('message', ''))
            line = payload.get('line', 0) if type(payload.get('line')) is int else 0
            source = str(payload.get('source', ''))
            if message.startswith('LCSC3D_UNCAUGHT: '):
                message = message.removeprefix('LCSC3D_UNCAUGHT: ')
                if level.value < 2:
                    level = WebViewConsoleLevel(2)
            self._page.javaScriptConsoleMessage(level, message, line, source)
        elif text:
            self._page.javaScriptConsoleMessage(WebViewConsoleLevel(0), text, 0, '')

    def _physical_width(self):
        return max(1, round(self.width() * self.devicePixelRatioF()))

    def _physical_height(self):
        return max(1, round(self.height() * self.devicePixelRatioF()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._closed:
            self._send({'op': 'resize', 'width': self._physical_width(),
                        'height': self._physical_height()})

    def grab(self):
        if not self._ready:
            pixmap = QPixmap(self.size())
            pixmap.fill(self._background)
            return pixmap
        loop = QEventLoop()
        self._capture_result = None
        self._capture_waiter = loop
        self._next_id += 1
        self._write({'op': 'capture', 'id': self._next_id})
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        if self._capture_waiter is loop:
            self._capture_waiter = None
        if self._capture_result is not None:
            return self._capture_result
        pixmap = QPixmap(self.size())
        pixmap.fill(self._background)
        return pixmap

    def _dispatch_pointer(self, kind, event, button=None):
        if not self._ready:
            return
        point = event.position() if hasattr(event, 'position') else QPointF(event.pos())
        qt_button = event.button() if button is None else button
        button_value = {Qt.LeftButton: 0, Qt.MiddleButton: 1, Qt.RightButton: 2}.get(qt_button, 0)
        buttons = 1 if kind == 'pointerdown' else (0 if kind == 'pointerup' else 1)
        script = ('(() => { const c = document.getElementById("canvas") || document.querySelector("canvas");'
                  ' if (!c) return; c.dispatchEvent(new PointerEvent("%s", {pointerId: 1, pointerType: "mouse",'
                  ' isPrimary: true, button: %d, buttons: %d, clientX: %s, clientY: %s, bubbles: true, cancelable: true})); })()'
                  % (kind, int(button_value), buttons, float(point.x()), float(point.y())))
        self._next_id += 1
        self._send({'op': 'eval', 'id': self._next_id, 'script': script})

    def wheelEvent(self, event):
        if self._ready:
            point = event.position()
            script = ('(() => { const c = document.getElementById("canvas") || document.querySelector("canvas");'
                      ' if (!c) return; c.dispatchEvent(new WheelEvent("wheel", {deltaY: %s, clientX: %s,'
                      ' clientY: %s, deltaMode: 0, bubbles: true, cancelable: true})); })()'
                      % (float(-event.angleDelta().y()), float(point.x()), float(point.y())))
            self._next_id += 1
            self._send({'op': 'eval', 'id': self._next_id, 'script': script})
        event.accept()

    def mousePressEvent(self, event):
        self.setFocus(Qt.MouseFocusReason)
        self._pointer_down = True
        self._dispatch_pointer('pointerdown', event)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._pointer_down or (event.buttons() & Qt.LeftButton):
            self._dispatch_pointer('pointermove', event)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._dispatch_pointer('pointerup', event)
        self._pointer_down = False
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if self._ready:
            point = event.position()
            script = ('(() => { const c = document.getElementById("canvas") || document.querySelector("canvas");'
                      ' if (!c) return; c.dispatchEvent(new MouseEvent("dblclick", {button: 0, clientX: %s,'
                      ' clientY: %s, bubbles: true, cancelable: true})); })()' % (float(point.x()), float(point.y())))
            self._next_id += 1
            self._send({'op': 'eval', 'id': self._next_id, 'script': script})
        event.accept()

    def _detach_host_window(self, process=None):
        hwnd, self._host_hwnd = self._host_hwnd, None
        if not hwnd or sys.platform != 'win32':
            return
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            user32.IsWindow.argtypes = [wintypes.HWND]
            user32.IsWindow.restype = wintypes.BOOL
            user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
            if not user32.IsWindow(hwnd):
                return
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if process is not None and owner.value != process.pid:
                return
            user32.ShowWindow(hwnd, 0)
            user32.SetParent(hwnd, 0)
        except Exception:
            pass

    def _terminate_process(self):
        process, self._process = self._process, None
        outbox, self._outbox = self._outbox, None
        self._pointer_down = False
        self._detach_host_window(process)
        if process is None:
            return
        with _HOST_PROCESSES_LOCK:
            _HOST_PROCESSES.add(process)
        if outbox is not None:
            try:
                if process.poll() is None:
                    outbox.put_nowait({'op': 'shutdown'})
                outbox.put_nowait(None)
            except (OSError, ValueError, queue.Full):
                pass
        # Reap off the UI thread so closing the window never waits for the
        # WebView2 browser/GPU processes to finish their own shutdown.
        threading.Thread(target=self._reap_process, args=(process,),
                         name='webview-reaper', daemon=True).start()

    @staticmethod
    def _reap_process(process):
        try:
            try:
                process.wait(timeout=0.8)
            except subprocess.TimeoutExpired:
                _terminate_process_tree(process)
        except OSError:
            pass
        finally:
            with _HOST_PROCESSES_LOCK:
                _HOST_PROCESSES.discard(process)
        for stream in (process.stdin, process.stdout, process.stderr):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):
                pass

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self._terminate_process()
        callbacks, self._callbacks = self._callbacks, {}
        for callback in callbacks.values():
            self._invoke(callback, None)
        if self._capture_waiter is not None:
            self._capture_waiter.quit()


def _wait_for_host_processes(timeout=2.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with _HOST_PROCESSES_LOCK:
            active = [process for process in _HOST_PROCESSES if process.poll() is None]
        if not active:
            return
        time.sleep(0.05)
    with _HOST_PROCESSES_LOCK:
        remaining = list(_HOST_PROCESSES)
    for process in remaining:
        _terminate_process_tree(process)
        with _HOST_PROCESSES_LOCK:
            _HOST_PROCESSES.discard(process)


def _shutdown_all():
    for view in list(_LIVE_HOSTS):
        try:
            view.shutdown()
        except RuntimeError:
            pass
    # PyInstaller's bootloader removes the extracted _MEI directory as soon as
    # Python returns. Wait for helper processes living inside it to exit first.
    _wait_for_host_processes()


atexit.register(_shutdown_all)

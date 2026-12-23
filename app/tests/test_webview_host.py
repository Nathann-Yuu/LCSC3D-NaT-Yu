"""Embedded WebView2 host keeps the local preview contract without Qt WebEngine."""
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.ui import webview_host
from lcsc3d.ui.webview_host import WebViewPage, WebViewProfile, WebViewWidget
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from qt_wait import wait_until


class RecordingPage(WebViewPage):
    def __init__(self, profile=None, parent=None):
        super().__init__(profile, parent)
        self.messages = []

    def javaScriptConsoleMessage(self, level, message, line, source):
        self.messages.append((level.value, message, line, source))


@unittest.skipUnless(sys.platform == 'win32' and webview_host.webview_available(),
                     'Windows with the built WebView2 host is required')
class WebViewHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.resize(420, 320)
        self.view = WebViewWidget(self.window)
        self.view.setGeometry(0, 0, 420, 320)
        self.profile = WebViewProfile(self.window)
        self.page = RecordingPage(self.profile, self.view)
        self.view.setPage(self.page)
        self.loaded = []
        self.view.loadFinished.connect(self.loaded.append)
        self.window.show()
        wait_until(lambda: self.window.windowHandle() is not None and self.window.windowHandle().isExposed(),
                   message='Test window was not exposed', timeout=15)

    def tearDown(self):
        self.view.shutdown()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def evaluate(self, script):
        values = []
        self.view.page().runJavaScript('JSON.stringify(' + script + ')', values.append)
        wait_until(lambda: bool(values), message=lambda: f'Script result missing: {script}', timeout=20)
        return json.loads(values[0])

    def load_page(self):
        self.view.setHtml('''<!doctype html><html><body style="background:#f3f6fa">
<div id="canvas" style="width:100%;height:100%"></div><script>
window.value = 41;
window.input = {};
document.getElementById('canvas').addEventListener('wheel', e => { window.input.wheel = e.deltaY; });
document.getElementById('canvas').addEventListener('pointerdown', e => {
  window.input.down = [e.clientX, e.clientY, e.button];
});
document.getElementById('canvas').addEventListener('pointermove', e => {
  window.input.move = [e.clientX, e.clientY];
});
console.log('LCSC3D_STATE:' + JSON.stringify({token: 1, status: 'ready', message: 'local 中文'}));
</script></body></html>''')
        wait_until(lambda: bool(self.loaded), message='WebView2 page did not finish loading', timeout=30)
        self.assertEqual(self.loaded[-1], True)

    def test_page_runs_scripts_reports_console_and_supports_input_and_capture(self):
        self.load_page()
        self.assertEqual(self.evaluate('window.value + 1'), 42)
        wait_until(lambda: any(message.startswith('LCSC3D_STATE:') for _, message, _, _ in self.page.messages),
                   message='Console bridge did not deliver the state message', timeout=10)
        state = next(message for _, message, _, _ in self.page.messages if message.startswith('LCSC3D_STATE:'))
        self.assertEqual(json.loads(state.split(':', 1)[1])['message'], 'local 中文')
        target = self.view.focusProxy()
        center = target.rect().center()
        wheel = QWheelEvent(QPointF(center), QPointF(target.mapToGlobal(center)), QPoint(), QPoint(0, 360),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(target, wheel)
        wait_until(lambda: self.evaluate('window.input.wheel ?? null') == -360,
                   message='Wheel input was not forwarded', timeout=10)
        QTest.mousePress(target, Qt.LeftButton, pos=center)
        QTest.mouseMove(target, center + QPoint(25, 15), delay=20)
        QTest.mouseRelease(target, Qt.LeftButton, pos=center + QPoint(25, 15))
        wait_until(lambda: self.evaluate('window.input.move ?? null') is not None,
                   message='Pointer input was not forwarded', timeout=10)
        pressed = self.evaluate('window.input.down')
        self.assertEqual(pressed[2], 0)
        self.assertEqual(pressed[:2], [center.x(), center.y()])
        pixmap = self.view.grab()
        self.assertFalse(pixmap.isNull())
        self.assertGreater(pixmap.width(), 0)
        self.assertEqual(self.view.page().profile, self.profile)

    def test_shutdown_does_not_block_the_ui_while_the_host_exits(self):
        process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)'],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        view = WebViewWidget()
        view._process = process
        started = time.monotonic()
        view.shutdown()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.3)
        wait_until(lambda: process.poll() is not None, message='Host process was not reaped', timeout=4)
        view.deleteLater()

    def test_stdin_writes_do_not_block_when_host_pipe_stalls(self):
        started_writing = threading.Event()
        release = threading.Event()

        class BlockingStdin:
            def __init__(self):
                self.received = []

            def write(self, data):
                started_writing.set()
                release.wait(3)
                self.received.append(data)

            def flush(self):
                pass

            def close(self):
                pass

        class StalledProcess:
            pid = 2468
            stdin = BlockingStdin()
            stdout = stderr = None

            def poll(self):
                return None

        view = WebViewWidget()
        process = StalledProcess()
        outbox = queue.Queue(maxsize=2048)
        view._process, view._outbox = process, outbox
        writer = threading.Thread(target=view._write_loop, args=(process, outbox), daemon=True)
        writer.start()
        self.addCleanup(lambda: release.set())
        started = time.monotonic()
        view._write({'op': 'eval', 'id': 1, 'script': 'one'})
        view._write({'op': 'eval', 'id': 2, 'script': 'two'})
        self.assertLess(time.monotonic() - started, 0.3)
        self.assertTrue(started_writing.wait(1), 'Writer thread never started writing')
        self.assertLess(time.monotonic() - started, 0.3)
        release.set()
        outbox.put(None)
        writer.join(2)
        self.assertFalse(writer.is_alive())
        self.assertEqual(len(process.stdin.received), 2)
        view._process = view._outbox = None
        view.deleteLater()

    def test_host_cwd_stays_outside_extracted_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            data = base / 'data'
            host = base / 'bundle' / 'native' / 'bin'
            host.mkdir(parents=True)
            for name in webview_host.HOST_FILES:
                (host / name).write_bytes(b'stub')

            class DummyProcess:
                pid = 123456
                stdin = stdout = stderr = None

                def poll(self):
                    return 0

                def wait(self, timeout=None):
                    return 0

            process = DummyProcess()
            with patch.object(webview_host, 'host_directory', return_value=host), \
                 patch.object(webview_host, 'data_directory', return_value=data), \
                 patch.object(webview_host.subprocess, 'Popen', return_value=process) as popen:
                view = WebViewWidget(self.window)
                view._start_host()
                kwargs = popen.call_args.kwargs
                self.assertEqual(Path(kwargs['cwd']), data / 'webview2')
                self.assertNotIn('bundle', Path(kwargs['cwd']).parts)
                self.assertIn(process, webview_host._HOST_PROCESSES)
                view._process = None
                with webview_host._HOST_PROCESSES_LOCK:
                    webview_host._HOST_PROCESSES.discard(process)
                view.deleteLater()

    @unittest.skipUnless(sys.platform == 'win32', 'Windows taskkill is required')
    def test_terminate_process_tree_uses_taskkill_tree_and_waits(self):
        class FakeProcess:
            pid = 4321
            waited = False

            def poll(self):
                return None

            def wait(self, timeout=None):
                self.waited = True
                return 0

            def kill(self):
                pass

        process = FakeProcess()
        with patch.object(webview_host.subprocess, 'run') as run:
            webview_host._terminate_process_tree(process)
        command = run.call_args.args[0]
        self.assertEqual(command[:5], ['taskkill', '/PID', '4321', '/T', '/F'])
        self.assertTrue(process.waited)

    def test_background_updates_before_content_do_not_spawn_a_host(self):
        self.view.page().setBackgroundColor('#101010')
        values = []
        self.view.page().runJavaScript('1 + 1', values.append)
        wait_until(lambda: values == [None], message='Pre-content script should complete without a host', timeout=5)
        self.assertIsNone(self.view._process)

    def test_missing_host_files_fail_closed_without_starting_a_process(self):
        empty = Path(tempfile.mkdtemp(prefix='lcsc3d-empty-host-'))
        with patch.object(webview_host, 'host_directory', return_value=empty):
            values = []
            self.view.loadFinished.connect(values.append)
            self.view.setHtml('<p>preview</p>')
            wait_until(lambda: False in values, message='Missing host did not report load failure', timeout=10)
            self.assertFalse(self.view._ready)
            self.assertIsNone(self.view._process)
            self.assertTrue(self.view._failed)


if __name__ == '__main__':
    unittest.main()

"""Background request workers shared by storefront and login pages."""
import threading

from PySide6.QtCore import QObject, QThread, Signal, Slot

from lcsc3d.core.app_logging import log_event, new_context, log_context, contextual, record_error
from lcsc3d.core.errors import Cancelled
from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.services.store_common import CaptchaRequired, CustomerCodeRequired, StoreError
from lcsc3d.services.store_diagnostics import record_request_error


class RequestWorker(QThread):
    loaded = Signal(object, object)
    progress = Signal(int, object)

    def __init__(self, channel, revision, operation, parent):
        super().__init__(parent)
        self.channel, self.revision, self.operation = channel, revision, operation
        self.cancelled = threading.Event()
        self.log_context = new_context(operation=channel, revision=revision, feature='store')

    @contextual
    def run(self):
        if self.cancelled.is_set():
            return
        try:
            log_event('DEBUG', 'store.job_started', operation=self.channel)
            value = self.operation(self.cancelled, self.progress.emit)
            if not self.cancelled.is_set():
                log_event('DEBUG', 'store.job_completed', operation=self.channel)
                self.loaded.emit(value, None)
        except Cancelled:
            log_event('DEBUG', 'store.job_cancelled', operation=self.channel)
        except Exception as exc:
            if not self.cancelled.is_set():
                if isinstance(exc, StoreError):
                    if isinstance(exc, CaptchaRequired):
                        log_event('INFO', 'store.challenge_required', operation=self.channel)
                    elif isinstance(exc, CustomerCodeRequired):
                        log_event('INFO', 'store.customer_code_required', operation=self.channel)
                    else:
                        record_request_error(exc, self.channel)
                    error = exc
                else:
                    recorded = record_request_error(exc, self.channel)
                    detail = ui_text('，诊断已保存到日志，可在「设置」中打开') if recorded else ''
                    error = StoreError(ui_message('请求处理异常（{0}）{1}，请重试。', type(exc).__name__, detail))
                self.loaded.emit(None, error)


class Jobs(QObject):
    idle = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.workers, self.revisions = {}, {}

    def cancel(self, channel):
        self.revisions[channel] = self.revisions.get(channel, 0) + 1
        for worker in self.workers:
            if worker.channel == channel:
                with log_context(worker.log_context):
                    log_event('INFO', 'store.cancel_requested')
                worker.cancelled.set()

    def cancel_all(self, except_channels=()):
        for channel in set(self.revisions):
            if channel not in except_channels:
                self.cancel(channel)

    def start(self, channel, operation, success, failure, progress=None):
        self.cancel(channel)
        worker = RequestWorker(channel, self.revisions[channel], operation, self)
        self.workers[worker] = (success, failure, progress)
        worker.loaded.connect(self._loaded)
        worker.progress.connect(self._progress)
        worker.finished.connect(self._finished)
        worker.start()
        return worker

    def current(self, worker):
        return worker in self.workers and not worker.cancelled.is_set() and self.revisions.get(worker.channel) == worker.revision

    @Slot(object, object)
    def _loaded(self, value, error):
        worker = self.sender()
        if self.current(worker):
            success, failure, _ = self.workers[worker]
            with log_context(worker.log_context):
                try:
                    (failure if error is not None else success)(error if error is not None else value)
                except Exception as exc:
                    record_error(exc, 'store.ui_callback_failed')
                    raise
        elif worker is not None:
            with log_context(worker.log_context):
                log_event('DEBUG', 'store.stale_result_ignored')

    @Slot(int, object)
    def _progress(self, page, items):
        worker = self.sender()
        if self.current(worker) and self.workers[worker][2]:
            with log_context(worker.log_context):
                self.workers[worker][2](page, items)

    @Slot()
    def _finished(self):
        worker = self.sender()
        self.workers.pop(worker, None)
        worker.deleteLater()
        if not self.workers:
            self.idle.emit()
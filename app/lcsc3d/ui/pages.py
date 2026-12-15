"""Single-window page primitives shared by dialogs and embedded views."""
from PySide6 import QtWidgets as W
from PySide6.QtCore import Qt, Signal
from shiboken6 import isValid


def page_host(widget):
    while widget is not None:
        host = getattr(widget, '_page_host', None)
        if host is not None:
            return host
        # Popup windows (including the standalone settings dialog) must not
        # inherit the main window's embedded-page host through their parent.
        if widget.isWindow():
            return None
        widget = widget.parentWidget()
    return None


class PageMixin:
    """Keep QDialog's signals/validation while displaying it as a child page."""
    def initialize_page(self, owner):
        self._page_owner = owner
        self._page_host = page_host(owner)
        self._page_finished = False
        if self._page_host is not None:
            self.setWindowFlags(Qt.Widget)
            self.setWindowModality(Qt.NonModal)

    def setWindowModality(self, modality):
        super().setWindowModality(Qt.NonModal if getattr(self, '_page_host', None) else modality)

    def show(self):
        self._page_finished = False
        if self._page_host is None:
            super().show()
        else:
            self._page_host.present(self)

    def open(self):
        self.show()

    def exec(self):
        if self._page_host is not None:
            raise RuntimeError('Embedded pages use show() and finished/accepted callbacks')
        return super().exec()

    def done(self, result):
        self._page_finished = True
        # Restore the preceding page before invoking accepted callbacks, which
        # may navigate to a new destination themselves.
        if self._page_host is not None:
            self._page_host.finish(self)
        super().done(result)

    def close(self):
        accepted = super().close()
        if accepted:
            self._page_finished = True
            if self._page_host is not None:
                self._page_host.finish(self)
        return accepted

    def raise_(self):
        if self._page_host is not None:
            self._page_host.present(self)
        else:
            super().raise_()

    def activateWindow(self):
        if self._page_host is None:
            super().activateWindow()


class PageDialog(PageMixin, W.QDialog):
    def __init__(self, parent=None, flags=Qt.WindowFlags()):
        super().__init__(parent, flags)
        self.initialize_page(parent)


class PageHost(W.QStackedWidget):
    changed = Signal(object)

    def __init__(self, owner, workspace):
        super().__init__(owner)
        self.owner, self.workspace = owner, workspace
        self.frames = {}
        self.history = []
        self.addWidget(workspace)
        self.currentChanged.connect(lambda _: self.changed.emit(self.current_page()))

    def current_page(self):
        frame = self.currentWidget()
        return getattr(frame, '_content_page', frame)

    def present(self, page, *, navigation=False):
        if page is self.workspace:
            frame = page
        else:
            frame = self.frames.get(page)
            if frame is None:
                page.setWindowFlags(Qt.Widget)
                page.setWindowModality(Qt.NonModal)
                page.setMinimumSize(0, 0)
                frame = W.QScrollArea()
                frame.setFrameShape(W.QFrame.NoFrame)
                frame.setWidgetResizable(True)
                frame.setWidget(page)
                frame._content_page = page
                self.frames[page] = frame
                self.addWidget(frame)
                page.destroyed.connect(lambda _=None, f=frame: self.forget(f))
            W.QWidget.show(page)
        current = self.currentWidget()
        if navigation:
            self.history = [] if frame is self.workspace else [self.workspace]
        elif frame is not current:
            # Reusing a page should still return to its latest caller. Keep
            # each frame only once so repeated sidebar visits cannot cycle.
            self.history = [p for p in self.history if p is not frame and p is not current]
            if current is not None:
                self.history.append(current)
        self.setCurrentWidget(frame)
        self.changed.emit(page)

    def finish(self, page):
        for child in list(self.frames):
            if not isValid(child) or child is page or child._page_finished:
                continue
            owner = getattr(child, '_page_owner', None)
            while owner is not None and owner is not self.owner:
                if owner is page:
                    child.reject()
                    break
                owner = getattr(owner, '_page_owner', None)
        frame = self.frames.get(page)
        self.history = [p for p in self.history if p is not frame]
        if self.currentWidget() is frame:
            target = self.history.pop() if self.history else self.workspace
            self.setCurrentWidget(target)
            content = getattr(target, '_content_page', None)
            if content is not None:
                W.QWidget.show(content)
        self.changed.emit(self.current_page())

    def forget(self, frame):
        if not isValid(self):
            return
        self.history = [p for p in self.history if p is not frame]
        for page, candidate in list(self.frames.items()):
            if candidate is frame:
                del self.frames[page]
                # Scroll areas own the C++ widgets, so mirror logical ownership
                # when a form is recreated. An update still cancelling its
                # worker stays under the main window until it becomes idle.
                for child in list(self.frames):
                    if isValid(child) and getattr(child, '_page_owner', None) is page:
                        if getattr(child, 'worker', None) is not None:
                            child._page_owner = self.owner
                        else:
                            child.deleteLater()
        if isValid(frame):
            self.removeWidget(frame)
            frame.deleteLater()

    def back(self):
        current = self.current_page()
        if current is not self.workspace:
            current.reject()

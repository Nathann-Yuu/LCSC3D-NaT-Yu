"""Public product photos embedded in the main component preview."""
from collections import OrderedDict

from lcsc3d.core.i18n import text as ui_text, message as ui_message
from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QWidget, QHBoxLayout, QVBoxLayout
from lcsc3d.ui.localized_widgets import QPushButton, QLabel

from lcsc3d.core.app_logging import log_event, safe_part
from lcsc3d.ui.jobs import Jobs
from lcsc3d.services.store import StoreError
from lcsc3d.services.international_store import catalog_client
from lcsc3d.ui.store_images import PhotoView, PhotoCache, fetch_photo, decode_photo


class ProductPreview(QWidget):
    state = Signal(str, str)

    def __init__(self, parent=None, *, client_factory=None):
        super().__init__(parent)
        self.factory = client_factory or catalog_client
        self.client = None
        self.jobs = Jobs(self)
        self.part, self.urls, self.index = '', [], -1
        self.cache = PhotoCache()
        self.product_cache = OrderedDict()
        self.load_state = ('empty', ui_text('选择器件后查看商品图片'))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.view = PhotoView()
        self.view.page_requested.connect(self.step_image)
        layout.addWidget(self.view, 1)
        controls = QHBoxLayout()
        self.previous, self.next = QPushButton(ui_text('上一张')), QPushButton(ui_text('下一张'))
        self.position = QLabel('')
        self.position.setAlignment(Qt.AlignCenter)
        self.previous.clicked.connect(lambda: self.step_image(-1))
        self.next.clicked.connect(lambda: self.step_image(1))
        controls.addWidget(self.previous)
        controls.addWidget(self.position, 1)
        controls.addWidget(self.next)
        layout.addLayout(controls)
        self.update_controls()

    def notify(self, state, text):
        self.load_state = state, text
        self.state.emit(state, text)

    def _store_client(self):
        if self.client is None:
            self.client = self.factory()
        return self.client

    def clear(self):
        self.jobs.cancel_all()
        self.part, self.urls, self.index = '', [], -1
        self.cache.clear()
        self.product_cache.clear()
        self.client = None
        self.view.clear_photo()
        self.update_controls()

    def _reset_part_view(self):
        self.jobs.cancel_all()
        self.urls, self.index = [], -1
        self.view.clear_photo()
        self.update_controls()

    def _active(self, channels):
        return any(worker.channel in channels for worker in self.jobs.workers)

    def select(self, part, refresh=False):
        same = self.part == part
        active = self.load_state[0] == 'loading' and self._active(('product-photo-detail', 'product-photo'))
        if same and (not refresh or active):
            if refresh and active:
                log_event('DEBUG', 'image.reload_coalesced', part=safe_part(part))
            self.state.emit(*self.load_state)
            return
        if same:
            # Refresh keeps the visible photo and cached pixels while metadata reloads.
            self.jobs.cancel('product-photo-detail')
            self.jobs.cancel('product-photo')
        else:
            self._reset_part_view()
            self.part = part
        if not refresh and part in self.product_cache:
            self.product_cache.move_to_end(part)
            self.product_loaded(self.product_cache[part])
            return
        self.notify('loading', ui_text('正在获取商城商品图片…'))
        client = self._store_client()
        fetch = getattr(client, 'product_images', client.product)
        self.jobs.start('product-photo-detail', lambda stop, progress: fetch(part, stop),
                        self.product_loaded, self.failed)

    def product_loaded(self, product):
        if product.get('part') != self.part:
            self.failed(StoreError(ui_text('商城返回的商品编号不一致，请重试')))
            return
        self.product_cache[self.part] = product
        self.product_cache.move_to_end(self.part)
        while len(self.product_cache) > 32:
            self.product_cache.popitem(last=False)
        self.urls = product.get('images') or ([product['image']] if product.get('image') else [])
        if not self.urls:
            self.failed(StoreError(ui_text('该元件暂无商品图片')))
            return
        index = self.index if 0 <= self.index < len(self.urls) else 0
        self.load_image(index)

    def step_image(self, offset):
        self.load_image(self.index + offset)

    def load_image(self, index):
        if not 0 <= index < len(self.urls):
            return
        self.jobs.cancel('product-photo')
        self.index = index
        self.update_controls()
        url = self.urls[index]
        if url in self.cache:
            log_event('DEBUG', 'image.cache_hit', part=safe_part(self.part), index=index)
            self.loaded(self.cache[url])
            return
        self.notify('loading', ui_message('正在加载商品图片 {0} / {1}…', index + 1, len(self.urls)))
        client, part = self._store_client(), self.part
        self.jobs.start('product-photo', lambda stop, progress: fetch_photo(client, url, stop),
                        lambda data, p=part, i=index: self.photo_loaded(p, i, data), self.failed)

    def photo_loaded(self, part, index, data):
        if part != self.part or index != self.index:
            return
        self.loaded(data)

    def loaded(self, data):
        pixmap = data if isinstance(data, QPixmap) else QPixmap.fromImage(decode_photo(data).image)
        if pixmap.isNull():
            self.failed(StoreError(ui_text('商品图片无法解码，请重新加载')))
            return
        if 0 <= self.index < len(self.urls):
            self.cache[self.urls[self.index]] = pixmap
        self.view.set_photo(pixmap)
        self.notify('ready', ui_message('商品实物图 · {0} × {1} · 滚轮缩放，Ctrl+滚轮切换，拖动平移',
                                        pixmap.width(), pixmap.height()))

    def failed(self, error):
        self.notify('error', str(error))

    def update_controls(self):
        self.previous.setEnabled(self.index > 0)
        self.next.setEnabled(0 <= self.index < len(self.urls) - 1)
        self.position.setText(ui_message('{0} / {1}', self.index + 1, len(self.urls)) if self.index >= 0 else ui_text('暂无图片'))

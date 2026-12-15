"""Native LCSC account login flow with WeChat QR, password and SMS pages."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QSizePolicy, QStackedWidget,
    QVBoxLayout, QWidget)

from lcsc3d.core.app_logging import log_event
from lcsc3d.core.i18n import text as ui_text
from lcsc3d.core.versions import APP_NAME
from lcsc3d.services.store import StoreClient
from lcsc3d.services.store_common import CaptchaRequired, CustomerCodeRequired, StoreError
from lcsc3d.ui.branding import BrandLogo
from lcsc3d.ui.jobs import Jobs
from lcsc3d.ui.localized_widgets import QCheckBox, QDialog, QLabel, QLineEdit, QPushButton
from lcsc3d.ui.store_images import ProductImage


def _label(value='', role=None, *, wrap=True):
    label = QLabel(value)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    if role:
        label.setObjectName(role)
    return label


class LoginDialog(QDialog):
    logged_in = Signal(object)
    activity_finished = Signal()

    def __init__(self, parent, client_factory=StoreClient):
        super().__init__(parent)
        self.factory = client_factory
        self.jobs = Jobs(self)
        self.jobs.idle.connect(self.activity_finished)
        self.active = False
        self.client = None
        self.credential_busy = False
        self.pending_action = ''
        self.captcha_scene, self.captcha_ticket_code = '', ''
        self.sms_sent_phone = ''
        self.sms_expires_at = 0
        self.qr_token = ''
        self.qr_last = ''
        self.qr_expires_at = 0.0
        self.qr_poll_busy = False
        self.customer_choices = []
        self.setWindowTitle(ui_text('登录立创商城'))
        self.setObjectName('loginDialog')
        self.setWindowModality(Qt.WindowModal)
        self.resize(960, 640)
        self.setMinimumSize(720, 540)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 16, 24, 16)
        outer.setSpacing(0)
        outer.addStretch(1)
        card_row = QHBoxLayout()
        card_row.addStretch(1)
        card = QFrame()
        card.setObjectName('loginCard')
        card.setMinimumWidth(620)
        card.setMinimumHeight(520)
        card.setMaximumWidth(880)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)
        card_row.addWidget(card, 4)
        card_row.addStretch(1)
        outer.addLayout(card_row, 1)
        outer.addStretch(1)

        sidebar = QFrame()
        sidebar.setObjectName('loginSidebar')
        sidebar.setFixedWidth(264)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(28, 28, 24, 24)
        side.setSpacing(12)
        side.addWidget(BrandLogo())
        side.addSpacing(8)
        brand_title = _label(APP_NAME, 'loginBrandTitle')
        side.addWidget(brand_title)
        side.addWidget(_label(ui_text('连接你的元件收藏'), 'muted'))
        side.addSpacing(18)
        side.addWidget(_label(ui_text('同步账号收藏\n批量导入下载列表\n安全保存登录状态'), 'loginFeature'))
        side.addStretch(1)
        side.addWidget(_label(ui_text('使用立创商城官方账号登录'), 'muted'))
        card_layout.addWidget(sidebar)

        panel = QFrame()
        panel.setObjectName('loginPanel')
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(34, 28, 34, 24)
        layout.setSpacing(10)
        layout.addWidget(_label(ui_text('登录立创商城'), 'loginTitle'))
        self.page_subtitle = _label('', 'muted')
        layout.addWidget(self.page_subtitle)

        self.method_bar = QWidget()
        method_row = QHBoxLayout(self.method_bar)
        method_row.setContentsMargins(0, 0, 0, 0)
        method_row.setSpacing(6)
        self.method_group = QButtonGroup(self)
        self.method_group.setExclusive(True)
        self.qr_mode_button = self._method_button('微信扫码登录', 0)
        self.password_mode_button = self._method_button('账号密码登录', 1)
        self.sms_mode_button = self._method_button('手机验证码登录', 2)
        method_row.addWidget(self.qr_mode_button, 1)
        method_row.addWidget(self.password_mode_button, 1)
        method_row.addWidget(self.sms_mode_button, 1)
        layout.addWidget(self.method_bar)
        layout.addSpacing(4)

        self.login_tabs = QStackedWidget()
        self.login_tabs.setObjectName('loginPages')

        # Page 0: WeChat Open Platform QR login.
        qr_page = QWidget()
        qr_layout = QVBoxLayout(qr_page)
        qr_layout.setContentsMargins(0, 0, 0, 0)
        qr_layout.setSpacing(10)
        qr_layout.addStretch(1)
        self.qr_image_label = ProductImage()
        self.qr_image_label.setObjectName('qrImage')
        self.qr_image_label.setFixedSize(196, 196)
        self.qr_image_label.setText(ui_text('正在加载二维码…'))
        qr_layout.addWidget(self.qr_image_label, 0, Qt.AlignHCenter)
        self.qr_refresh_button = QPushButton(ui_text('刷新二维码'))
        self.qr_refresh_button.setMinimumWidth(160)
        self.qr_refresh_button.clicked.connect(self.refresh_qr)
        self.qr_refresh_button.hide()
        qr_layout.addWidget(self.qr_refresh_button, 0, Qt.AlignHCenter)
        qr_layout.addStretch(1)
        self.login_tabs.addWidget(qr_page)

        # Page 1: account and password.
        password_page = QWidget()
        password_layout = QVBoxLayout(password_page)
        password_layout.setContentsMargins(0, 0, 0, 0)
        password_layout.setSpacing(10)
        password_layout.addWidget(_label(ui_text('账号'), 'loginFieldLabel'))
        self.account_input = QLineEdit()
        self.account_input.setMaxLength(160)
        self.account_input.setPlaceholderText(ui_text('手机号 / 客户编号 / 邮箱'))
        self.account_input.returnPressed.connect(lambda: self.password_input.setFocus())
        password_layout.addWidget(self.account_input)
        password_layout.addWidget(_label(ui_text('密码'), 'loginFieldLabel'))
        self.password_input = QLineEdit()
        self.password_input.setMaxLength(128)
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.setPlaceholderText(ui_text('请输入登录密码'))
        self.password_input.returnPressed.connect(self.submit_password)
        password_layout.addWidget(self.password_input)
        self.password_visible = QCheckBox(ui_text('显示密码'))
        self.password_visible.toggled.connect(
            lambda checked: self.password_input.setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password))
        password_layout.addWidget(self.password_visible)
        password_layout.addSpacing(2)
        self.password_submit = QPushButton(ui_text('登录'))
        self.password_submit.setObjectName('primary')
        self.password_submit.setMinimumHeight(36)
        self.password_submit.clicked.connect(self.submit_password)
        password_layout.addWidget(self.password_submit)
        password_layout.addStretch(1)
        self.login_tabs.addWidget(password_page)

        # Page 2: phone number and SMS code.
        sms_page = QWidget()
        sms_layout = QVBoxLayout(sms_page)
        sms_layout.setContentsMargins(0, 0, 0, 0)
        sms_layout.setSpacing(10)
        sms_layout.addWidget(_label(ui_text('手机号码'), 'loginFieldLabel'))
        self.phone_input = QLineEdit()
        self.phone_input.setMaxLength(20)
        self.phone_input.setPlaceholderText(ui_text('请输入绑定账号的手机号码'))
        self.phone_input.returnPressed.connect(lambda: self.sms_input.setFocus())
        sms_layout.addWidget(self.phone_input)
        sms_layout.addWidget(_label(ui_text('短信验证码'), 'loginFieldLabel'))
        code_row = QHBoxLayout()
        code_row.setSpacing(8)
        self.sms_input = QLineEdit()
        self.sms_input.setMaxLength(8)
        self.sms_input.setPlaceholderText(ui_text('请输入收到的验证码'))
        self.sms_input.returnPressed.connect(self.submit_sms)
        code_row.addWidget(self.sms_input, 1)
        self.sms_send_button = QPushButton(ui_text('获取验证码'))
        self.sms_send_button.setMinimumWidth(108)
        self.sms_send_button.clicked.connect(lambda: self.credential_action('sms-send'))
        code_row.addWidget(self.sms_send_button)
        sms_layout.addLayout(code_row)
        sms_layout.addSpacing(2)
        self.sms_submit = QPushButton(ui_text('登录'))
        self.sms_submit.setObjectName('primary')
        self.sms_submit.setMinimumHeight(36)
        self.sms_submit.clicked.connect(self.submit_sms)
        sms_layout.addWidget(self.sms_submit)
        sms_layout.addStretch(1)
        self.login_tabs.addWidget(sms_page)

        self.customer_page = QWidget()
        customer_layout = QVBoxLayout(self.customer_page)
        customer_layout.setContentsMargins(0, 0, 0, 0)
        customer_layout.setSpacing(10)
        self.customer_list = QListWidget()
        self.customer_list.setObjectName('customerList')
        self.customer_list.setSelectionMode(QListWidget.SingleSelection)
        self.customer_list.setMinimumHeight(132)
        self.customer_list.setMaximumHeight(190)
        self.customer_list.currentItemChanged.connect(self._customer_selection_changed)
        self.customer_list.itemSelectionChanged.connect(self._customer_selection_changed)
        customer_layout.addWidget(self.customer_list)
        self.customer_submit = QPushButton(ui_text('立即登录'))
        self.customer_submit.setObjectName('primary')
        self.customer_submit.setMinimumHeight(36)
        self.customer_submit.setEnabled(False)
        self.customer_submit.clicked.connect(self.submit_customer_code)
        customer_layout.addWidget(self.customer_submit)
        self.customer_back_button = QPushButton(ui_text('‹ 返回登录'))
        self.customer_back_button.setProperty('variant', 'text')
        self.customer_back_button.clicked.connect(self.return_from_customer)
        customer_layout.addWidget(self.customer_back_button, 0, Qt.AlignLeft)
        customer_layout.addStretch(1)

        self.content_stack = QStackedWidget()
        self.content_stack.setObjectName('loginContent')
        self.content_stack.addWidget(self.login_tabs)
        self.content_stack.addWidget(self.customer_page)
        layout.addWidget(self.content_stack, 1)

        self.captcha_panel = QFrame()
        self.captcha_panel.setObjectName('captchaPanel')
        captcha_layout = QVBoxLayout(self.captcha_panel)
        captcha_layout.setContentsMargins(10, 8, 10, 10)
        captcha_layout.setSpacing(6)
        captcha_layout.addWidget(_label(ui_text('图片验证码'), 'loginFieldLabel'))
        captcha_row = QHBoxLayout()
        captcha_row.setSpacing(8)
        self.captcha_image_label = ProductImage()
        self.captcha_image_label.setFixedSize(170, 64)
        self.captcha_image_label.clicked.connect(self.refresh_captcha)
        captcha_row.addWidget(self.captcha_image_label)
        self.captcha_input = QLineEdit()
        self.captcha_input.setMaxLength(12)
        self.captcha_input.setPlaceholderText(ui_text('输入图中字符'))
        self.captcha_input.returnPressed.connect(self.verify_captcha)
        captcha_row.addWidget(self.captcha_input, 1)
        self.captcha_refresh = QPushButton(ui_text('换一张'))
        self.captcha_refresh.clicked.connect(self.refresh_captcha)
        captcha_row.addWidget(self.captcha_refresh)
        captcha_layout.addLayout(captcha_row)
        self.captcha_verify_button = QPushButton(ui_text('验证并继续'))
        self.captcha_verify_button.clicked.connect(self.verify_captcha)
        captcha_layout.addWidget(self.captcha_verify_button)
        self.captcha_panel.hide()
        layout.addWidget(self.captcha_panel)

        self.status = _label('')
        self.status.setObjectName('loginStatus')
        self.status.setMinimumHeight(38)
        layout.addWidget(self.status)
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.remember_box = QCheckBox(ui_text('记住登录，下次启动自动恢复'))
        self.remember_box.setChecked(True)
        footer.addWidget(self.remember_box)
        footer.addStretch(1)
        cancel = QPushButton(ui_text('取消'))
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        layout.addLayout(footer)
        card_layout.addWidget(panel, 1)

        self.sms_cooldown = QTimer(self)
        self.sms_cooldown.setInterval(1000)
        self.sms_cooldown.timeout.connect(self.tick_sms)
        self.qr_timer = QTimer(self)
        self.qr_timer.setInterval(1000)
        self.qr_timer.timeout.connect(self.qr_tick)
        self.login_tabs.currentChanged.connect(self.mode_changed)
        self._sync_method_state()

    def _method_button(self, title, index):
        button = QPushButton(ui_text(title))
        button.setObjectName('loginMethod')
        button.setCheckable(True)
        button.clicked.connect(lambda: self.login_tabs.setCurrentIndex(index))
        self.method_group.addButton(button, index)
        return button

    def _sync_method_state(self):
        index = self.login_tabs.currentIndex()
        for button, position in ((self.qr_mode_button, 0), (self.password_mode_button, 1),
                                 (self.sms_mode_button, 2)):
            button.setChecked(position == index)
        subtitles = ('使用微信扫一扫，在手机上确认登录', '使用立创商城账号和密码登录',
                     '使用绑定账号的手机号码通过短信登录')
        self.page_subtitle.setText(ui_text(subtitles[index]))

    def begin(self):
        self.active = True
        self.jobs.cancel_all()
        self._stop_qr()
        self.sms_cooldown.stop()
        self.client = self.factory()
        self.pending_action = ''
        self.captcha_scene = ''
        self.captcha_ticket_code = ''
        self.captcha_panel.hide()
        self.sms_sent_phone = ''
        self.sms_expires_at = 0
        self.phone_input.setReadOnly(False)
        self.password_visible.setChecked(False)
        self._reset_customer_choices()
        self._sync_method_state()
        self.set_credential_busy(False)
        index = self.login_tabs.currentIndex()
        if index == 0:
            self.qr_image_label.clear()
            self.qr_image_label.setText(ui_text('正在加载二维码…'))
            self.refresh_qr()
        elif index == 1:
            self.status.setText(ui_text('输入账号和密码后登录。'))
        else:
            self.status.setText(ui_text('获取短信验证码后登录。'))

    def mode_changed(self):
        self.password_input.clear()
        self.sms_input.clear()
        self.captcha_input.clear()
        if self.active:
            self.begin()
        else:
            self._sync_method_state()

    def _reset_customer_choices(self):
        self.customer_choices = []
        self.customer_list.blockSignals(True)
        self.customer_list.clear()
        self.customer_list.blockSignals(False)
        self.customer_submit.setEnabled(False)
        self.method_bar.show()
        self.content_stack.setCurrentWidget(self.login_tabs)

    def _customer_ready(self):
        return (not self.credential_busy and bool(self.customer_list.selectedItems())
                and self.customer_list.currentItem() is not None)

    def _customer_selection_changed(self, *_):
        self.customer_submit.setEnabled(self._customer_ready())

    @staticmethod
    def _customer_label(customer):
        label = customer['customerCode']
        if customer.get('subAccountName'):
            label += '-' + customer['subAccountName']
        details = [value for value in (customer.get('accountName'), customer.get('role')) if value]
        return label + (' · ' + ' · '.join(details) if details else '')

    def _show_customer_choices(self, error):
        self.pending_action = ''
        self.customer_choices = list(error.customers)
        self.customer_list.blockSignals(True)
        self.customer_list.clear()
        for customer in self.customer_choices:
            item = QListWidgetItem(self._customer_label(customer))
            item.setData(Qt.UserRole, customer)
            self.customer_list.addItem(item)
        self.customer_list.clearSelection()
        self.customer_list.setCurrentItem(None)
        self.customer_list.blockSignals(False)
        self.customer_submit.setEnabled(False)
        self.method_bar.hide()
        self.content_stack.setCurrentWidget(self.customer_page)
        self.page_subtitle.setText(ui_text('检测到您有多个客编，请选择需要使用的客编。'))
        self.status.setText(ui_text('请选择需要登录的客编。'))
        log_event('INFO', 'login.customer_code_required', count=len(self.customer_choices))
        self.customer_list.setFocus()

    def submit_customer_code(self):
        if not self.active or self.credential_busy:
            return
        selected = self.customer_list.selectedItems()
        if not selected:
            self.status.setText(ui_text('请选择要登录的客编。'))
            return
        customer = selected[0].data(Qt.UserRole)
        client = self.client
        self.set_credential_busy(True)
        self.status.setText(ui_text('正在验证账号并登录商城…'))
        self.jobs.start('credential',
                        lambda stop, progress: client.submit_customer_code(
                            customer['customerCode'], customer.get('subAccountId'), stop),
                        lambda account: self.success(client), self.failed)

    def return_from_customer(self):
        if self.active and not self.credential_busy:
            self.begin()

    def set_credential_busy(self, busy):
        self.credential_busy = busy
        for widget in (self.qr_mode_button, self.password_mode_button, self.sms_mode_button,
                       self.account_input, self.password_input, self.password_visible,
                       self.phone_input, self.sms_input, self.qr_refresh_button,
                       self.customer_list, self.customer_back_button):
            widget.setEnabled(not busy)
        self.password_submit.setEnabled(not busy)
        self.sms_submit.setEnabled(not busy)
        self.captcha_verify_button.setEnabled(not busy)
        self.captcha_refresh.setEnabled(not busy)
        self.customer_submit.setEnabled(self._customer_ready())
        self.remember_box.setEnabled(not busy)
        self.tick_sms()

    def _stop_qr(self):
        self.qr_timer.stop()
        self.qr_token = ''
        self.qr_last = ''
        self.qr_expires_at = 0.0
        self.qr_poll_busy = False
        self.jobs.cancel('qr-poll')
        self.jobs.cancel('qr')

    def _qr_needs_refresh(self, message, placeholder):
        self._stop_qr()
        self.qr_image_label.clear()
        self.qr_image_label.setText(ui_text(placeholder))
        self.qr_refresh_button.show()
        self.qr_refresh_button.setEnabled(not self.credential_busy)
        self.status.setText(message)

    def refresh_qr(self):
        if not self.active or self.login_tabs.currentIndex() != 0 or self.credential_busy:
            return
        self._stop_qr()
        self.qr_image_label.clear()
        self.qr_image_label.setText(ui_text('正在加载二维码…'))
        self.qr_refresh_button.hide()
        self.status.setText(ui_text('正在获取登录二维码…'))
        client = self.client
        self.jobs.start('qr', lambda stop, progress: client.start_wechat_qr(stop),
                        self.qr_loaded, self.qr_failed)

    def qr_loaded(self, value):
        if not self.active or self.login_tabs.currentIndex() != 0:
            return
        image = value.get('image') or b''
        pixmap = QPixmap()
        if not pixmap.loadFromData(image):
            log_event('ERROR', 'login.wechat_qr_decode_failed', bytes=len(image))
            self._qr_needs_refresh(ui_text('二维码图片加载失败，请点击「刷新二维码」。'), '二维码加载失败')
            return
        self.qr_token = value['token']
        self.qr_last = ''
        self.qr_expires_at = time.monotonic() + float(value.get('expires') or 300)
        self.qr_image_label.clear()
        self.qr_image_label.set_image(pixmap)
        self.qr_refresh_button.hide()
        self.status.setText(ui_text('请使用微信扫描二维码登录。'))
        self.qr_poll_busy = False
        self.qr_timer.start()
        self.poll_qr()

    def qr_tick(self):
        if not self.active or self.login_tabs.currentIndex() != 0 or not self.qr_token:
            self.qr_timer.stop()
            return
        if time.monotonic() >= self.qr_expires_at:
            self.qr_expired()
            return
        if not self.qr_poll_busy:
            self.poll_qr()

    def poll_qr(self):
        if (not self.active or self.login_tabs.currentIndex() != 0 or not self.qr_token
                or self.credential_busy or self.qr_poll_busy):
            return
        self.qr_poll_busy = True
        token, last, client = self.qr_token, self.qr_last, self.client
        self.jobs.start('qr-poll', lambda stop, progress: client.scan_wechat_qr(token, stop, last=last),
                        self.qr_polled, self.qr_failed)

    def qr_polled(self, value):
        self.qr_poll_busy = False
        if not self.active or self.login_tabs.currentIndex() != 0:
            return
        status = value.get('status')
        if status == 'WAITING':
            if not self.qr_last:
                self.status.setText(ui_text('请使用微信扫描二维码登录。'))
        elif status == 'SCANNED':
            self.qr_last = '404'
            self.status.setText(ui_text('已扫码，请在手机上确认登录。'))
        elif status == 'CANCELLED':
            self._qr_needs_refresh(ui_text('已取消扫码，请重新扫码。'), '请刷新二维码')
        elif status == 'EXPIRED':
            self.qr_expired()
        elif status == 'SUCCESS':
            code = value.get('code', '')
            self.qr_timer.stop()
            self.qr_token = ''
            self.qr_last = ''
            self.qr_expires_at = 0.0
            self.qr_poll_busy = False
            self.qr_refresh_button.hide()
            self.pending_action = ''
            client, remember = self.client, self.remember_box.isChecked()
            self.set_credential_busy(True)
            self.status.setText(ui_text('扫码已确认，正在登录商城…'))
            self.jobs.start('credential',
                            lambda stop, progress: client.finish_wechat_login(code, stop, remember=remember),
                            lambda account: self.success(client), self.failed)

    def qr_failed(self, error):
        self.qr_poll_busy = False
        if not self.active:
            return
        self._qr_needs_refresh(str(error), '二维码加载失败')

    def qr_expired(self):
        if not self.active:
            return
        self._qr_needs_refresh(ui_text('二维码已过期，请点击「刷新二维码」。'), '二维码已过期')

    def submit_password(self):
        self.credential_action('password')

    def submit_sms(self):
        if not self.sms_sent_phone:
            self.status.setText(ui_text('请先点击「获取验证码」。'))
            return
        self.credential_action('sms-login')

    def credential_action(self, action, captcha_ticket=''):
        if not self.active or self.credential_busy:
            return
        client, remember = self.client, self.remember_box.isChecked()
        username, password = self.account_input.text(), self.password_input.text()
        phone, code = self.phone_input.text(), self.sms_input.text()
        if action == 'password' and (not username.strip() or not password):
            self.status.setText(ui_text('请输入账号和密码。'))
            return
        if action.startswith('sms'):
            try:
                phone = client._phone_number(phone)
            except StoreError as error:
                self.status.setText(str(error))
                return
            if action == 'sms-send' and time.monotonic() < self.sms_expires_at:
                return
            if action == 'sms-login' and phone != self.sms_sent_phone:
                self.status.setText(ui_text('手机号已修改，请重新获取验证码。'))
                return
        self.pending_action = action
        self.set_credential_busy(True)
        self.status.setText(ui_text('正在发送短信验证码…') if action == 'sms-send' else ui_text('正在验证账号并登录商城…'))
        if action == 'password':
            operation = lambda stop, progress: client.login_password(username, password, stop, remember=remember, captcha_ticket=captcha_ticket)
        elif action == 'sms-send':
            operation = lambda stop, progress: client.send_sms(phone, stop, captcha_ticket=captcha_ticket)
        else:
            operation = lambda stop, progress: client.login_sms(phone, code, stop, remember=remember, captcha_ticket=captcha_ticket)
        success = (lambda value: self.sms_sent(phone)) if action == 'sms-send' else (lambda account: self.success(client))
        self.jobs.start('credential', operation, success, self.failed)

    def sms_sent(self, phone):
        self.pending_action = ''
        self.captcha_panel.hide()
        self.sms_sent_phone = phone
        self.sms_expires_at = time.monotonic() + 60
        self.set_credential_busy(False)
        self.phone_input.setReadOnly(True)
        self.sms_cooldown.start()
        self.tick_sms()
        self.status.setText(ui_text('短信已发送，请输入收到的验证码。'))
        self.sms_input.setFocus()

    def tick_sms(self):
        seconds = max(0, int(self.sms_expires_at - time.monotonic()) + 1) if self.sms_expires_at else 0
        self.sms_send_button.setText(ui_text('{0} 秒后重试').format(seconds) if seconds else ui_text('获取验证码'))
        self.sms_send_button.setEnabled(not self.credential_busy and seconds == 0)
        if not seconds:
            self.phone_input.setReadOnly(False)
            self.sms_cooldown.stop()

    def refresh_captcha(self):
        if not self.active or not self.captcha_scene or self.credential_busy:
            return
        self.captcha_ticket_code = ''
        self.captcha_input.clear()
        self.captcha_image_label.clear()
        self.captcha_image_label.setText(ui_text('正在加载…'))
        client, scene = self.client, self.captcha_scene
        self.jobs.start('captcha', lambda stop, progress: client.captcha_image(scene, stop), self.captcha_loaded, self.failed)

    def captcha_loaded(self, value):
        pixmap = QPixmap()
        if not pixmap.loadFromData(value['image']):
            log_event('ERROR', 'login.captcha_image_decode_failed', bytes=len(value['image']))
            self.status.setText(ui_text('验证码图片加载失败，请点击「换一张」。'))
            return
        self.captcha_ticket_code = value['ticket_code']
        self.captcha_image_label.set_image(pixmap)
        self.captcha_input.setFocus()

    def verify_captcha(self):
        if not self.captcha_ticket_code or not self.captcha_input.text().strip() or self.credential_busy:
            self.status.setText(ui_text('请输入图片验证码。'))
            return
        self.set_credential_busy(True)
        client, scene, ticket, code = self.client, self.captcha_scene, self.captcha_ticket_code, self.captcha_input.text()
        self.jobs.start('captcha-check', lambda stop, progress: client.check_captcha(scene, ticket, code, stop),
                        self.captcha_verified, self.failed)

    def captcha_verified(self, ticket):
        self.set_credential_busy(False)
        self.captcha_panel.hide()
        self.credential_action(self.pending_action, ticket)

    def success(self, client):
        if not self.active:
            return
        self.logged_in.emit(client)
        self.accept()

    def failed(self, error):
        self.set_credential_busy(False)
        self.status.setText(str(error))
        self.remember_box.setEnabled(True)
        if isinstance(error, CustomerCodeRequired):
            self._show_customer_choices(error)
            return
        on_customer_page = self.content_stack.currentWidget() is self.customer_page
        if self.active and not on_customer_page and self.login_tabs.currentIndex() == 0:
            self._qr_needs_refresh(str(error), '请刷新二维码')
        if isinstance(error, CaptchaRequired) and self.pending_action in ('password', 'sms-send', 'sms-login'):
            self.captcha_scene = error.scene
            self.captcha_panel.show()
            self.refresh_captcha()

    def done(self, result):
        self.active = False
        self.sms_cooldown.stop()
        self._stop_qr()
        self.jobs.cancel_all()
        self.password_input.clear()
        self.account_input.clear()
        self.phone_input.clear()
        self.sms_input.clear()
        self.captcha_input.clear()
        self.captcha_ticket_code = ''
        self.qr_image_label.clear()
        self.qr_refresh_button.hide()
        self.sms_sent_phone = ''
        self.pending_action = ''
        self.client = None
        self.set_credential_busy(False)
        self._reset_customer_choices()
        super().done(result)

    def closeEvent(self, event):
        self.reject()
        event.accept()
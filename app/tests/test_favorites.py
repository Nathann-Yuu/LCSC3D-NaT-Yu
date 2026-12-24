"""Native storefront behavior against a local HTTP service, never a real account."""
import http.cookiejar
import http.client
import base64
import ctypes
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.ui import main
from lcsc3d.core.errors import Cancelled
from lcsc3d.ui.favorites import FavoritesDialog, THUMBNAIL_COLUMN
from lcsc3d.selftests.favorites_selftest import (OfflineStore, fixture_favorites, fixture_product, fixture_search,
                                fixture_store_record, fixture_detail, fixture_png, native_click)
from lcsc3d.services.store import (MemorySession, StoreClient, StoreError, SessionExpired, catalog_products,
                   favorite_products, normalize_items, public_url, product_page, search_page_products, CaptchaRequired,
                   CustomerCodeRequired, storefront_product)
from lcsc3d.services.store_session import SessionVault
from PySide6.QtCore import QEvent, Qt, QPoint, QPointF
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit
from lcsc3d.ui.webview_host import WebViewWidget
from qt_wait import wait_until


def captured_detail(part):
    fixtures = Path(__file__).parent / 'fixtures' / 'storefront_products.json'
    web = json.loads(fixtures.read_text(encoding='utf-8'))[part]
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({'props': {'pageProps': {'webData': web}}}) + '</script>'


def desktop_input_available():
    """Native foreground input requires an unlocked, visible Windows desktop."""
    from ctypes import wintypes
    class Flags(ctypes.Structure):
        _fields_ = [('inherit', wintypes.BOOL), ('reserved', wintypes.BOOL), ('flags', wintypes.DWORD)]
    user = ctypes.windll.user32
    station = user.GetProcessWindowStation
    station.restype = ctypes.c_void_p
    info = user.GetUserObjectInformationW
    info.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    flags, needed = Flags(), wintypes.DWORD()
    if not info(station(), 1, ctypes.byref(flags), ctypes.sizeof(flags), ctypes.byref(needed)) or not flags.flags & 1:
        return False
    open_input = user.OpenInputDesktop
    open_input.argtypes, open_input.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], ctypes.c_void_p
    handle = open_input(0, False, 1)
    if not handle:
        return False
    close = user.CloseDesktop
    close.argtypes = [ctypes.c_void_p]
    close(handle)
    return True


def activate_test_window(window):
    """Select this test window through native input, then restore ordinary style."""
    from ctypes import wintypes
    class MouseInput(ctypes.Structure):
        _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG), ('data', wintypes.DWORD),
                    ('flags', wintypes.DWORD), ('time', wintypes.DWORD), ('extra', ctypes.c_void_p)]
    class Input(ctypes.Structure):
        _fields_ = [('type', wintypes.DWORD), ('mouse', MouseInput)]
    QApplication.processEvents()
    user, hwnd = ctypes.windll.user32, int(window.winId())
    context = user.SetThreadDpiAwarenessContext
    context.argtypes, context.restype = [ctypes.c_void_p], ctypes.c_void_p
    previous_context = context(ctypes.c_void_p(-4))
    position = user.SetWindowPos
    position.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    previous = wintypes.POINT()
    user.GetCursorPos(ctypes.byref(previous))
    try:
        position(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x13)
        rectangle = wintypes.RECT()
        get_rect = user.GetWindowRect
        get_rect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
        assert get_rect(hwnd, ctypes.byref(rectangle))
        target = wintypes.POINT(rectangle.left + 80, rectangle.top + 80)
        hit = user.WindowFromPoint
        hit.argtypes, hit.restype = [wintypes.POINT], ctypes.c_void_p
        ancestor = user.GetAncestor
        ancestor.argtypes, ancestor.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
        assert ancestor(hit(target), 2) == hwnd, 'Test window is covered'
        user.SetCursorPos(target.x, target.y)
        events = (Input * 2)(Input(0, MouseInput(flags=2)), Input(0, MouseInput(flags=4)))
        send = user.SendInput
        send.argtypes, send.restype = [ctypes.c_uint, ctypes.POINTER(Input), ctypes.c_int], ctypes.c_uint
        assert send(2, events, ctypes.sizeof(Input)) == 2
        time.sleep(0.05)
        QApplication.processEvents()
    finally:
        position(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, 0x13)
        user.SetCursorPos(previous.x, previous.y)
        context(previous_context)
    style = user.GetWindowLongPtrW
    style.argtypes, style.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_ssize_t
    assert not style(hwnd, -20) & 8, 'Test window still has topmost style'


class ProductTests(unittest.TestCase):
    def test_captured_public_prices_stock_and_unquoted_product_are_parsed(self):
        data = json.loads((Path(__file__).parent / 'fixtures/storefront_commerce.json').read_text(encoding='utf-8'))
        for part, row in data.items():
            payload = fixture_search([(part, '')])
            payload['result']['searchResult']['productRecordList'] = [row]
            product = search_page_products(payload, 1)['items'][0]
            self.assertEqual(product['stock'], row['totalStockNumber'])
            if part == 'C499531':
                self.assertEqual([t['quantity'] for t in product['price_tiers']], [1, 10, 30, 100, 500, 1000])
                self.assertEqual(product['price_tiers'][0]['price'], '20.17')
            elif part == 'C20618009':
                self.assertEqual(product['price_tiers'], [])

    def test_mainland_prices_keep_precision_and_use_the_minimum_buy_quantity(self):
        record = fixture_store_record()
        record.update({'minBuyNumber': 5, 'productMinEncapsulationNumber': 5000,
                       'productHkDollerPriceList': [{'startPurchasedNumber': 1, 'productPrice': '99'}]})
        product = storefront_product(record)
        self.assertEqual([(t['quantity'], t['price']) for t in product['price_tiers']],
                         [(5, '0.012345'), (10, '0.010111'), (100, '0.008765')])
        self.assertEqual(product['min_quantity'], 5)
        self.assertEqual(product['unit'], '个')

    def test_default_prices_start_at_the_first_available_valid_tier(self):
        record = fixture_store_record()
        record['minBuyNumber'] = 20
        product = storefront_product(record)
        self.assertEqual([t['quantity'] for t in product['price_tiers']], [20, 100])
        self.assertEqual(product['price_tiers'][0]['price'], '0.010111')

    def test_bad_prices_are_unknown_and_missing_stock_is_not_zero(self):
        record = fixture_store_record()
        record.pop('stockNumber')
        record['productPriceList'] = [
            {'startPurchasedNumber': 1, 'productPrice': 'NaN'},
            {'startPurchasedNumber': 2, 'productPrice': False},
            {'startPurchasedNumber': 3, 'productPrice': '-1'},
            {'startPurchasedNumber': 4, 'productPrice': '1e9999999'}]
        product = storefront_product(record)
        self.assertNotIn('stock', product)
        self.assertEqual(product['price_tiers'], [])
        record['isShowPrice'] = False
        record['productPriceList'] = fixture_store_record()['productPriceList']
        self.assertEqual(storefront_product(record)['price_tiers'], [])

    def test_search_inventory_uses_the_row_total_including_zero(self):
        payload = fixture_search([('C2040', 'RP2040')])
        row = payload['result']['searchResult']['productRecordList'][0]
        row['totalStockNumber'], row['smtStockNumber'] = 0, 99000
        product = search_page_products(payload, 1)['items'][0]
        self.assertEqual(product['stock'], 0)
        self.assertEqual(len(product['price_tiers']), 3)

    def test_product_images_fall_back_to_official_international_page(self):
        images = ['https://assets.lcsc.com/images/lcsc/900x900/20260902_Amphenol-10132798-022100LF_C3651488_front.jpg',
                  'https://assets.lcsc.com/images/lcsc/900x900/20260902_Amphenol-10132798-022100LF_C3651488_back.jpg']
        record = {'productCode': 'C3651488', 'productId': 4219285, 'productModel': '10132798-022100LF',
                  'brandNameEn': 'Amphenol', 'encapStandard': 'SMD,P=0.5mm', 'productImages': images,
                  'stockNumber': 41, 'isShowForeignPrice': False, 'productPriceList': [], 'paramVOList': [],
                  'pdfUrl': 'https://datasheet.lcsc.com/datasheet/pdf/test.pdf?productCode=C3651488'}
        page = ('<script id="__NEXT_DATA__" type="application/json">' + json.dumps(
            {'props': {'pageProps': {'webData': record}}}) + '</script>').encode('utf-8')

        class FakeSession:
            def request(self, url, **kwargs):
                return page, url

        client = StoreClient()
        with patch.object(client, 'search_page', side_effect=StoreError('商城搜索接口被拒绝')), \
                patch.object(client, '_catalog_search', return_value=[]), \
                patch.object(client.session, 'request', side_effect=StoreError('商城详细资料暂不可用')), \
                patch('lcsc3d.services.store.MemorySession', FakeSession):
            product = client.product_images('C3651488')
        self.assertEqual(product['part'], 'C3651488')
        self.assertEqual(product['title'], '10132798-022100LF')
        self.assertEqual(product['images'], images)
        self.assertEqual(product['image'], images[0])
        with patch.object(client.session, 'request', return_value=(b'image-bytes', images[0])) as request:
            self.assertEqual(client.image(images[0]), b'image-bytes')
        request.assert_called_once()

    def test_import_normalization_rejects_bad_codes_and_preserves_first_title(self):
        result = normalize_items([{'part':' c2040 ', 'title':' RP2040 '}, {'part':'C2040'},
                                  {'part':'12345'}, {'part':'C1<script>'}, 'C2',
                                  {'part':'C3','title':'a'*999}, {'part':'C4','title':None}])
        self.assertEqual([p['part'] for p in result], ['C2040', 'C3', 'C4'])
        self.assertEqual(result[0]['title'], 'RP2040')
        self.assertEqual(len(result[1]['title']), 240)
        self.assertEqual(normalize_items({'part':'C1'}), [])

    def test_search_ranks_exact_code_and_deduplicates(self):
        raw = [fixture_product('C2','Other'), fixture_product(), fixture_product()]
        result = catalog_products({'code':0,'result':raw}, 'c2040')
        self.assertEqual([p['part'] for p in result], ['C2040','C2'])

    def test_search_contains_details_links_and_resource_associations(self):
        product = catalog_products({'code':0,'result':[fixture_product()]})[0]
        self.assertEqual(product['title'], 'RP2040')
        self.assertEqual(product['store_url'], 'https://item.szlcsc.com/2392.html')
        self.assertIn(('CPU Core','ARM Cortex-M0+'), product['parameters'])
        self.assertEqual(product['resources'], {'Symbol':True,'Footprint':True,'3D Model':True})

    def test_search_does_not_guess_code_from_model_name(self):
        result = catalog_products({'code':0,'result':[{'title':'C2040'}, {'product_code':'C1<script>'}]})
        self.assertEqual(result, [])

    def test_empty_search_and_api_error_are_distinct(self):
        self.assertEqual(catalog_products({'code':0,'result':[]}), [])
        for payload in (None, {'code':500,'result':[]}, {'code':0,'result':{}}, {'code':0,'success':False,'result':[]}):
            with self.assertRaises(StoreError):
                catalog_products(payload)

    def test_non_web_links_are_removed(self):
        for url in ('javascript:alert(1)','file:///C:/secret','https://user:pass@site.test','http://site.test'):
            self.assertEqual(public_url(url), '')
        self.assertEqual(public_url('//image.lceda.cn/test.png'), 'https://image.lceda.cn/test.png')

    def test_account_collection_uses_only_the_page_product_rows(self):
        payload = fixture_favorites([('C2040','RP2040'), ('C2040','RP2040'), ('M1','MRO'), ('C2','Resistor')], total=4)
        payload['result']['recommendations'] = [{'productCode':'C999'}]
        products, total, size = favorite_products(payload, 1)
        self.assertEqual([p['part'] for p in products], ['C2040','C2'])
        self.assertEqual((total,size), (4,2))
        self.assertEqual(products[0]['manufacturer'], 'Offline fixture')

    def test_bad_page_metadata_and_missing_page_are_errors(self):
        for payload in ({'code':200,'result':{}}, fixture_favorites([], page=2),
                        fixture_favorites([], total=2), fixture_favorites([], size=0)):
            with self.assertRaises(StoreError):
                favorite_products(payload, 1)

    def test_reported_oscillator_details_and_original_images_are_preserved(self):
        product = product_page(captured_detail('C20618009'), 'C20618009')
        self.assertEqual(product['package'], 'SMD5032-6P')
        self.assertEqual(len(product['parameters']), 7)
        self.assertIn(('频率', '100MHz'), product['parameters'])
        self.assertEqual(len(product['images']), 4)
        self.assertIn('/product/source/', product['images'][0])
        self.assertIn('/brand/product/certificate/', product['images'][3])
        self.assertTrue(product['datasheet'].startswith('https://atta.szlcsc.com/upload/public/pdf/'))

    def test_reported_resistor_has_all_three_native_photos(self):
        product = product_page(captured_detail('C5879483'), 'C5879483')
        self.assertEqual(product['title'], 'RT0603BRD0750RL')
        self.assertEqual(len(product['images']), 3)
        self.assertEqual(len(set(product['images'])), 3)
        self.assertTrue(all('/product/source/' in url for url in product['images']))

    def test_wrong_product_and_missing_page_data_are_not_shown_as_selected_details(self):
        for html in (captured_detail('C5879483'), '<html>Temporarily unavailable</html>'):
            with self.assertRaises(StoreError):
                product_page(html, 'C20618009')

    def test_store_search_checks_page_metadata_and_does_not_include_recommendations(self):
        page = fixture_search([('C2', 'Target')], total=1)
        page['result']['recommendations'] = [fixture_store_record('C999', 'Unrelated')]
        self.assertEqual([p['part'] for p in search_page_products(page, 1)['items']], ['C2'])
        for key, value in (('currePage', 2), ('pageSize', 0), ('totalCount', -1), ('countPage', 0)):
            broken = json.loads(json.dumps(page))
            broken['result']['searchResult'][key] = value
            with self.assertRaises(StoreError):
                search_page_products(broken, 1)


class StoreProtocolTests(unittest.TestCase):
    def test_detail_enrichment_preserves_search_stock_and_selected_price_data(self):
        product = self.client.search('C2040')[0]
        product['stock'] = 0
        product['min_quantity'] = 5
        product['price_tiers'][0]['quantity'] = 5
        before = {k: product[k] for k in ('stock', 'min_quantity', 'price_tiers', 'unit')}
        detailed = self.client.product(product)
        self.assertTrue(detailed['details_complete'])
        self.assertEqual({k: detailed[k] for k in before}, before)

    def setUp(self):
        self.service = OfflineStore()
        self.addCleanup(self.service.close)
        self.client = self.service.client()

    def login(self):
        return self.client.login_password('OFFLINE', 'fixture-password')

    def test_wechat_qr_login_uses_open_platform_connect_and_requested_remember(self):
        for name in ('start_qr', 'scan_status', 'finish_login'):
            self.assertFalse(hasattr(self.client, name))
        qr = self.client.start_wechat_qr()
        self.assertEqual(qr['token'], 'offline-wechat-uuid')
        self.assertTrue(qr['image'].startswith(b'\x89PNG'))
        self.assertEqual(qr['expires'], 300)
        connect = next(r for r in self.service.requests if r[1] == '/connect/qrconnect')
        self.assertEqual(connect[2]['appid'], ['wx7cbcbc6a6fa72713'])
        self.assertEqual(connect[2]['redirect_uri'], ['https://passport.jlc.com/wechat/callback'])
        self.assertEqual(connect[2]['scope'], ['snsapi_login'])
        self.assertEqual(self.client.scan_wechat_qr(qr['token'])['status'], 'WAITING')
        self.service.wechat_qr_state = 'SCANNED'
        scanned = self.client.scan_wechat_qr(qr['token'])
        self.assertEqual((scanned['status'], scanned['last']), ('SCANNED', '404'))
        self.service.wechat_qr_state = 'SUCCESS'
        confirmed = self.client.scan_wechat_qr(qr['token'], last='404')
        self.assertEqual(confirmed['status'], 'SUCCESS')
        self.assertTrue(confirmed['code'])
        polls = [r for r in self.service.requests if r[1] == '/connect/l/qrconnect']
        self.assertEqual(polls[-1][2]['last'], ['404'])
        account = self.client.finish_wechat_login(confirmed['code'], remember=True)
        self.assertEqual(account['code'], 'OFFLINE')
        paths = [r[1] for r in self.service.requests]
        self.assertLess(paths.index('/api/cas/login/get-init-session'), paths.index('/api/cas/login/with-wechat'))
        self.assertLess(paths.index('/api/cas/login/with-wechat'), paths.index('/cas/login'))
        submission = next(json.loads(r[3]) for r in self.service.requests if r[1] == '/api/cas/login/with-wechat')
        self.assertEqual(submission, {'wechatOAuthCode': confirmed['code'], 'isAutoLogin': True})

    def test_wechat_qr_statuses_and_invalid_authorization_do_not_sign_in(self):
        qr = self.client.start_wechat_qr()
        for state, status, last in (('CANCELLED', 'CANCELLED', '403'), ('EXPIRED', 'EXPIRED', ''),
                                    ('SCANNED', 'SCANNED', '404')):
            self.service.wechat_qr_state = state
            with self.subTest(state=state):
                self.assertEqual(self.client.scan_wechat_qr(qr['token']),
                                 {'status': status, 'last': last, 'code': ''})
        with self.assertRaisesRegex(StoreError, '二维码无效'):
            self.client.scan_wechat_qr('bad token')
        with self.assertRaisesRegex(StoreError, '操作失败'):
            self.client.finish_wechat_login('unknown-wechat-code')
        self.assertIsNone(self.client.account)
        self.assertFalse(any(r[1] == '/cas/login' for r in self.service.requests))

    def test_multiple_customer_codes_require_selection_before_sign_in(self):
        self.service.customer_choices = [
            {'customerCode': 'CUST-A', 'subAccountId': None, 'accountNameEncrypt': '个人账号',
             'subAccountNameEncrypt': '', 'subAccountRoleName': ''},
            {'customerCode': 'CUST-A', 'subAccountId': 1201, 'accountNameEncrypt': '企业账号',
             'subAccountNameEncrypt': '采购', 'subAccountRoleName': '管理员'}]
        with self.assertRaises(CustomerCodeRequired) as caught:
            self.login()
        self.assertEqual(caught.exception.service_code, 2015)
        self.assertEqual([item['customerCode'] for item in caught.exception.customers], ['CUST-A', 'CUST-A'])
        self.assertEqual(caught.exception.customers[1]['subAccountId'], 1201)
        self.assertIsNone(self.client.account)
        self.assertFalse(any(r[1] == '/cas/login' for r in self.service.requests))
        with self.assertRaisesRegex(StoreError, '客编选择失败'):
            self.client.submit_customer_code('CUST-A', 9999)
        account = self.client.submit_customer_code('CUST-A', 1201)
        self.assertEqual(account['code'], 'OFFLINE')
        submissions = [json.loads(r[3]) for r in self.service.requests if r[1] == '/api/cas/login/submit']
        self.assertEqual(submissions[-1], {'customerCode': 'CUST-A', 'subAccountId': 1201})
        paths = [r[1] for r in self.service.requests]
        self.assertLess(paths.index('/api/cas/login/with-password'), paths.index('/api/cas/login/submit'))
        self.assertLess(paths.index('/api/cas/login/submit'), paths.index('/cas/login'))

    def test_wechat_qr_login_supports_customer_code_selection(self):
        self.service.customer_choices = [
            {'customerCode': 'CUST-A', 'subAccountId': None, 'accountNameEncrypt': '个人账号',
             'subAccountNameEncrypt': '', 'subAccountRoleName': ''}]
        qr = self.client.start_wechat_qr()
        self.service.wechat_qr_state = 'SUCCESS'
        code = self.client.scan_wechat_qr(qr['token'])['code']
        with self.assertRaises(CustomerCodeRequired) as caught:
            self.client.finish_wechat_login(code)
        self.assertEqual(caught.exception.customers[0]['customerCode'], 'CUST-A')
        account = self.client.submit_customer_code('CUST-A', None)
        self.assertEqual(account['code'], 'OFFLINE')
        submission = next(json.loads(r[3]) for r in self.service.requests if r[1] == '/api/cas/login/submit')
        self.assertEqual(submission, {'customerCode': 'CUST-A', 'subAccountId': None})

    def test_rejected_risk_check_never_submits_password_or_sends_sms(self):
        original = self.client._json

        def rejected(url, **kwargs):
            if '/secure/check-' in url:
                return {'code': 500, 'message': '登录服务暂不可用'}
            return original(url, **kwargs)

        for action in ('password', 'sms'):
            with self.subTest(action=action), patch.object(self.client, '_json', side_effect=rejected), \
                    self.assertRaisesRegex(StoreError, '登录服务暂不可用'):
                if action == 'password':
                    self.client.login_password('OFFLINE', 'fixture-password')
                else:
                    self.client.send_sms('13800000000')
        self.assertEqual(self.service.sms_sends, 0)
        self.assertFalse(self.service.auth_inputs)
        self.assertFalse(any('/with-password' in row[1] or '/with-sms/' in row[1] for row in self.service.requests))

    def test_malformed_authorization_does_not_establish_an_account(self):
        with self.assertRaisesRegex(StoreError, '登录授权数据格式异常'):
            self.client._finish_auth({'code': 200, 'data': 'unexpected response'})
        self.assertIsNone(self.client.account)
        self.assertFalse(self.service.requests)

    def test_authorization_is_exchanged_and_account_is_verified(self):
        self.assertEqual(self.login()['code'], 'OFFLINE')
        paths = [r[1] for r in self.service.requests]
        self.assertLess(paths.index('/api/cas/login/get-init-session'), paths.index('/api/cas/login/with-password'))
        self.assertLess(paths.index('/cas/login'), paths.index('/cas/user/info'))
        submission = next(json.loads(r[3]) for r in self.service.requests if r[1].endswith('with-password'))
        self.assertFalse(submission['isAutoLogin'])

    def test_additional_identity_verification_is_not_reported_as_logged_in(self):
        self.service.credential_code = 2014
        with self.assertRaises(StoreError):
            self.login()
        self.assertIsNone(self.client.account)
        self.assertFalse(any(r[1] == '/cas/login' for r in self.service.requests))

    def test_remember_login_requests_the_official_persistent_session(self):
        self.client.login_password('OFFLINE', 'fixture-password', remember=True)
        submission = next(json.loads(r[3]) for r in self.service.requests if r[1].endswith('with-password'))
        self.assertTrue(submission['isAutoLogin'])

    def test_valid_sso_renews_an_expired_store_session_without_credentials(self):
        self.service.account_valid = False
        self.service.sso_valid = True
        self.assertEqual(self.client.restore_account()['code'], 'OFFLINE')
        self.assertFalse(any(r[1].endswith(('/with-password', '/with-sms/check-code')) for r in self.service.requests))

    def test_account_verification_failure_does_not_promote_session(self):
        self.service.account_valid = False
        with self.assertRaises(SessionExpired):
            self.login()
        self.assertIsNone(self.client.account)

    def test_unlogged_session_cannot_read_favorites(self):
        with self.assertRaises(SessionExpired):
            self.client.favorites()
        self.assertFalse(any(r[1] == '/member/favorite/v3' for r in self.service.requests))

    def test_account_favorites_automatically_pages_and_deduplicates(self):
        self.login()
        progress = []
        products = self.client.favorites(on_page=lambda page, rows: progress.append((page,rows)))
        self.assertEqual([p['part'] for p in products], ['C2040','C20197','C163691'])
        self.assertEqual([p[0] for p in progress], [1,2])
        self.assertEqual(self.client.pages_read, 2)
        requests = [r for r in self.service.requests if r[1] == '/member/favorite/v3']
        self.assertEqual([r[2]['currentPage'] for r in requests], [['1'],['2']])
        self.assertTrue(all(r[0] == 'GET' for r in requests))

    def test_empty_collection_is_success(self):
        self.login()
        self.service.pages[1] = fixture_favorites([], total=0)
        self.assertEqual(self.client.favorites(), [])

    def test_duplicate_page_stops_and_preserves_completed_page(self):
        self.login()
        self.service.pages[2] = fixture_favorites([('C2040','RP2040'),('C20197','Resistor')], page=2)
        progress = []
        with self.assertRaises(StoreError):
            self.client.favorites(on_page=lambda page, rows: progress.append(page))
        self.assertEqual(progress, [1])

    def test_empty_followup_page_is_not_silently_treated_as_complete(self):
        self.login()
        self.service.pages[2] = fixture_favorites([], page=2)
        with self.assertRaises(StoreError):
            self.client.favorites()

    def test_stopping_prevents_requesting_another_page(self):
        self.login()
        stop = threading.Event()
        with self.assertRaises(Cancelled):
            self.client.favorites(stop, lambda page, rows: stop.set())
        self.assertEqual(sum(r[1] == '/member/favorite/v3' for r in self.service.requests), 1)

    def test_expired_account_stops_collection_before_reading(self):
        self.login()
        self.service.account_valid = False
        with self.assertRaises(SessionExpired):
            self.client.favorites()

    def test_clear_removes_cookies_and_account(self):
        self.login()
        self.client.clear()
        self.assertIsNone(self.client.account)
        self.assertFalse(list(self.client.session.cookies))

    def multi_page_search(self):
        rows = [(f'C{1000 + i}', f'MCU{i}') for i in range(75)]
        for page in range(1, 4):
            self.service.search_pages[('单片机', page)] = fixture_search(rows[(page-1)*30:page*30], page, len(rows))
        return rows

    def test_page_size_slices_native_pages_for_ten_twenty_and_fifty(self):
        rows = self.multi_page_search()
        ten = self.client.search_results_page('单片机', page_size=10)
        self.assertEqual([p['part'] for p in ten['items']], [part for part, _ in rows[:10]])
        self.assertEqual((ten['pages'], ten['size']), (8, 10))
        fifty_first = self.client.search_results_page('单片机', page_size=50)
        fifty_last = self.client.search_results_page('单片机', 2, page_size=50)
        self.assertEqual([p['part'] for p in fifty_first['items']], [part for part, _ in rows[:50]])
        self.assertEqual([p['part'] for p in fifty_last['items']], [part for part, _ in rows[50:]])
        self.assertEqual((fifty_last['pages'], fifty_last['size']), (2, 50))
        with self.assertRaises(StoreError):
            self.client.search_results_page('单片机', page_size=30)

    def test_twenty_result_pages_cover_native_page_boundaries_without_gaps(self):
        rows = self.multi_page_search()
        first = self.client.search_results_page('单片机')
        self.assertEqual([p['part'] for p in first['items']], [part for part, _ in rows[:20]])
        self.assertEqual((first['total'], first['pages'], first['size']), (75, 4, 20))
        requests = [r for r in self.service.requests if r[1] == '/query/product']
        self.assertEqual([json.loads(r[3])['currentPage'] for r in requests], [1])
        self.assertTrue(all(r[0] == 'POST' and json.loads(r[3])['pageSize'] == 30 for r in requests))
        second = self.client.search_results_page('单片机', 2)
        self.assertEqual([p['part'] for p in second['items']], [part for part, _ in rows[20:40]])
        third = self.client.search_results_page('单片机', 3)
        last = self.client.search_results_page('单片机', 4)
        combined = first['items'] + second['items'] + third['items'] + last['items']
        self.assertEqual([p['part'] for p in combined], [part for part, _ in rows])
        self.assertEqual([len(p['items']) for p in (first, second, third, last)], [20, 20, 20, 15])

    def test_cancelled_search_stops_before_requesting_followup_pages(self):
        self.multi_page_search()
        stop = threading.Event()
        original = self.client.search_page
        def read(keyword, page, cancelled):
            result = original(keyword, page, cancelled)
            stop.set()
            return result
        self.client.search_page = read
        with self.assertRaises(Cancelled):
            self.client.search_results_page('单片机', cancelled=stop)
        self.assertEqual(sum(r[1] == '/query/product' for r in self.service.requests), 1)

    def test_repeated_search_page_is_reported_instead_of_silently_truncating(self):
        self.multi_page_search()
        repeated = json.loads(json.dumps(self.service.search_pages[('单片机', 1)]))
        repeated['result']['searchResult']['currePage'] = 2
        self.service.search_pages[('单片机', 2)] = repeated
        with self.assertRaises(StoreError):
            self.client.search_results_page('单片机', 2)

    def test_storefront_detail_is_available_when_eda_has_no_component(self):
        self.service.catalog_missing.add('C2')
        product = self.client.product({'part': 'C2', 'product_id': '102'})
        self.assertEqual(product['part'], 'C2')
        self.assertTrue(product['details_complete'])
        self.assertGreater(len(product['parameters']), 1)
        self.assertEqual(len(product['images']), 3)
        self.assertEqual(product['detail_source'], '立创商城')

    def test_detail_can_resolve_a_part_code_without_an_existing_product_id(self):
        product = self.client.product('C2')
        self.assertEqual(product['product_id'], '102')
        self.assertTrue(product['details_complete'])
        self.assertTrue(any(r[1] == '/102.html' for r in self.service.requests))

    def test_adding_an_existing_favorite_never_toggles_it_off(self):
        self.login()
        product = self.client.product('C2040')
        self.assertFalse(self.client.add_favorite(product)['added'])
        self.assertFalse(any(r[1].endswith('/add/dynamic') for r in self.service.requests))
        self.assertTrue(self.client.favorite_state('2392'))

    def test_new_favorite_is_verified_and_repeated_add_is_idempotent(self):
        self.login()
        product = self.client.product('C2')
        self.assertTrue(self.client.add_favorite(product)['added'])
        self.assertFalse(self.client.add_favorite(product)['added'])
        self.assertTrue(self.client.favorite_state('102'))
        self.assertIn('C2', [p['part'] for p in self.client.favorites()])
        self.assertEqual(sum(r[1].endswith('/add/dynamic') for r in self.service.requests), 1)

    def test_favorite_failure_and_expired_account_never_report_success_or_retry_toggle(self):
        product = self.client.product('C2')
        with self.assertRaises(SessionExpired):
            self.client.add_favorite(product)
        self.login()
        self.service.toggle_code = 500
        with self.assertRaises(StoreError):
            self.client.add_favorite(product)
        self.assertFalse(self.client.favorite_state('102'))
        self.assertEqual(sum(r[1].endswith('/add/dynamic') for r in self.service.requests), 1)

    def test_cancel_favorite_uses_form_post_and_is_verified_and_idempotent(self):
        self.login()
        product = self.client.product('C2040')
        self.assertTrue(self.client.remove_favorite(product)['removed'])
        self.assertFalse(self.client.favorite_state(product['product_id']))
        self.assertFalse(self.client.remove_favorite(product)['removed'])
        requests = [r for r in self.service.requests if r[1] == '/async/favorite/cancel']
        self.assertEqual(len(requests), 1)
        self.assertEqual((requests[0][0], requests[0][3]), ('POST', b'productIds=2392'))
        self.assertNotIn('C2040', [p['part'] for p in self.client.favorites()])

    def test_cancel_failure_keeps_the_favorite_and_invalid_account_never_sends_cancel(self):
        product = self.client.product('C2040')
        with self.assertRaises(SessionExpired):
            self.client.remove_favorite(product)
        self.login()
        self.service.cancel_code = 500
        with self.assertRaises(StoreError):
            self.client.remove_favorite(product)
        self.assertTrue(self.client.favorite_state('2392'))

    def test_password_login_encrypts_credentials_and_verifies_store_account(self):
        self.assertEqual(self.client.login_password('OFFLINE', 'fixture-password', remember=True)['code'], 'OFFLINE')
        submitted = next(r for r in self.service.requests if r[1].endswith('/with-password'))
        self.assertNotIn(b'fixture-password', submitted[3])
        self.assertNotIn(b'OFFLINE', submitted[3])
        self.assertEqual(self.service.auth_inputs[-1][1]['password'], 'fixture-password')
        self.assertTrue(self.service.auth_inputs[-1][1]['isAutoLogin'])

    def test_sms_login_requires_encrypted_phone_and_verified_account(self):
        self.assertTrue(self.client.send_sms('13800000000')['sent'])
        self.assertEqual(self.service.sms_sends, 1)
        self.assertEqual(self.client.login_sms('13800000000', '123456')['code'], 'OFFLINE')
        requests = [r for r in self.service.requests if '/with-sms/' in r[1]]
        self.assertEqual(len(requests), 2)
        self.assertTrue(all(b'13800000000' not in r[3] for r in requests))
        self.assertEqual(self.service.auth_inputs[-1][1]['validateCode'], '123456')

    def test_image_captcha_continues_auth_and_invalid_answer_never_succeeds(self):
        self.service.risk_required = True
        with self.assertRaises(CaptchaRequired) as error:
            self.client.login_password('OFFLINE', 'fixture-password')
        self.assertEqual(error.exception.scene, 'pass_word_login')
        self.assertFalse(self.service.auth_inputs)
        image = self.client.captcha_image(error.exception.scene)
        self.assertTrue(image['image'].startswith(b'\x89PNG'))
        with self.assertRaises(StoreError):
            self.client.check_captcha(error.exception.scene, image['ticket_code'], 'wrong')
        ticket = self.client.check_captcha(error.exception.scene, image['ticket_code'], '1234')
        self.assertEqual(self.client.login_password('OFFLINE', 'fixture-password', captcha_ticket=ticket)['code'], 'OFFLINE')

    def test_encrypted_auth_response_is_decoded_before_storefront_exchange(self):
        self.service.encrypt_auth_response = True
        self.assertEqual(self.client.login_password('OFFLINE', 'fixture-password')['code'], 'OFFLINE')
        exchange = next(r for r in self.service.requests if r[1] == '/cas/login')
        self.assertEqual(exchange[2]['code'], ['offline-auth'])

    def test_offline_transport_key_keeps_leading_zero_bytes_in_wire_format(self):
        from gmalg import SM2
        self.service.transport_secret, self.service.transport_public = SM2(rnd_fn=lambda bits: 1).generate_keypair()
        self.service.encrypt_auth_response = True
        self.assertLess(len(self.service.transport_secret), 32)
        self.assertEqual(self.client.login_password('OFFLINE', 'fixture-password')['code'], 'OFFLINE')
        self.assertEqual(self.client._auth_keys['privateHexKey'], '00' * 31 + '01')
        exchange = next(r for r in self.service.requests if r[1] == '/cas/login')
        self.assertEqual(exchange[2]['code'], ['offline-auth'])

    def test_bad_credentials_and_invalid_fields_never_promote_a_session(self):
        for username, password in (('', 'x'), ('user', '')):
            with self.assertRaises(StoreError):
                self.client.login_password(username, password)
        with self.assertRaises(StoreError):
            self.client.send_sms('bad phone')
        self.assertFalse(self.service.requests)
        self.service.credential_code = 10212
        with self.assertRaises(StoreError):
            self.client.login_password('OFFLINE', 'fixture-password')
        self.assertIsNone(self.client.account)


@unittest.skipUnless(sys.platform == 'win32', 'Windows current-user DPAPI')
class SessionVaultTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.vault = SessionVault(Path(self.directory.name) / 'session.bin')
        self.client = StoreClient()
        cookie = http.cookiejar.Cookie(0,'synthetic-account','synthetic-secret-value',None,False,'.szlcsc.com',
                                       True,True,'/',True,True,None,True,None,None,{'HttpOnly':None},False)
        self.client.session.cookies.set_cookie(cookie)

    def test_encrypted_session_restores_in_a_new_client(self):
        self.vault.save(self.client, self.vault.generation)
        encrypted = self.vault.path.read_bytes()
        self.assertNotIn(b'synthetic-secret-value', encrypted)
        restored = StoreClient()
        self.assertTrue(SessionVault(self.vault.path).load_into(restored))
        self.assertEqual([(c.name,c.value,c.secure) for c in restored.session.cookies],
                         [('synthetic-account','synthetic-secret-value',True)])

    def test_logout_invalidates_a_queued_save(self):
        ticket = self.vault.generation
        self.vault.delete()
        self.assertFalse(self.vault.save(self.client, ticket))
        self.assertFalse(self.vault.exists())

    def test_corrupt_saved_session_is_removed(self):
        self.vault.path.write_bytes(b'bad-encrypted-session')
        self.assertFalse(self.vault.load_into(StoreClient()))
        self.assertFalse(self.vault.exists())

    def test_expired_and_unrelated_cookies_are_excluded(self):
        cookie = next(iter(self.client.session.cookies))
        self.client.session.cookies.set_cookie(http.cookiejar.Cookie(0,'expired','old',None,False,'.szlcsc.com',True,True,'/',True,True,1,False,None,None,{},False))
        self.client.session.cookies.set_cookie(http.cookiejar.Cookie(0,'unrelated','private',None,False,'.example.com',True,True,'/',True,True,None,True,None,None,{},False))
        self.vault.save(self.client, self.vault.generation)
        restored = StoreClient()
        self.vault.load_into(restored)
        self.assertEqual([c.name for c in restored.session.cookies], [cookie.name])

    def test_cancelled_save_preserves_previous_encrypted_file(self):
        self.vault.save(self.client, self.vault.generation)
        before = self.vault.path.read_bytes()
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Cancelled):
            self.vault.save(self.client, self.vault.generation, stop)
        self.assertEqual(self.vault.path.read_bytes(), before)


@unittest.skipUnless(sys.platform == 'win32', 'Native Qt window regression')
class NativeStoreWindowTests(unittest.TestCase):
    def test_deferred_store_restores_account_before_building_its_tables(self):
        dialog = FavoritesDialog(self.window, client_factory=self.service.client, vault=False, deferred=True)
        self.assertFalse(dialog.ui_ready)
        self.assertFalse(hasattr(dialog, 'search_table'))
        client = self.service.client()
        client.account = {'name': 'Restored before opening'}
        dialog.session_restored(client)
        self.assertIn('Restored before opening', dialog.account_label.text())
        dialog.show()
        self.assertTrue(dialog.ui_ready)
        self.assertEqual(dialog.login_button.text(), '退出登录')
        self.assertIn('Restored before opening', dialog.account_label.text())
        table = dialog.search_table
        dialog.setup_ui()
        self.assertIs(dialog.search_table, table)
        dialog.shutdown()
        self.wait_until(lambda: not dialog.has_jobs())
        dialog.close()
        dialog.deleteLater()

    def test_thumbnail_changes_do_not_recount_or_change_checked_products(self):
        from PySide6.QtGui import QImage
        table = self.dialog.search_table
        self.dialog.append_row(table, dict(part='C1', thumbnails=['fixture']))
        with patch.object(self.dialog, 'update_count', wraps=self.dialog.update_count) as count:
            self.dialog.thumbnail_loaded(table, 0, ('fixture', QImage.fromData(fixture_png())))
            count.assert_not_called()
            table.item(0, 0).setCheckState(Qt.Checked)
            self.assertEqual(count.call_count, 1)
        self.assertEqual([p['part'] for p in self.dialog.selected_items()], ['C1'])

    def test_large_favorite_list_loads_visible_photos_and_bounds_retained_icons(self):
        requests = []
        def image(url, stop):
            requests.append(url)
            return fixture_png()
        with patch.object(self.dialog, 'factory', return_value=SimpleNamespace(image=image)), \
                patch.object(self.dialog, 'show_detail'), patch.object(self.dialog, 'request_detail'):
            self.dialog.page_loaded(1, [dict(part=f'C{i+1}', thumbnails=[f'photo-{i}']) for i in range(300)])
            QTest.qWait(100)
            self.wait_until(lambda: not self.dialog.has_jobs())
            self.assertLessEqual(len(requests), 128)
            self.dialog.set_mode('favorites')
            QTest.qWait(60)
            table = self.dialog.favorite_table
            table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())
            self.wait_until(lambda: not table.item(299, table.thumbnail_column).icon().isNull())
            self.wait_until(lambda: not self.dialog.has_jobs())
            self.assertLessEqual(sum(not table.item(row, table.thumbnail_column).icon().isNull()
                                     for row in range(table.rowCount())), 128)
            self.assertLessEqual(len(self.dialog.thumbnail_cache), 128)

    def test_favorite_photos_fit_rows_and_preserve_filter_selection_and_gallery(self):
        self.login()
        self.wait_until(lambda: not self.dialog.has_jobs())
        table = self.dialog.favorite_table
        self.assertEqual(table.rowCount(), 3)
        for row in range(3):
            cell = table.item(row, table.thumbnail_column)
            self.assertFalse(cell.icon().isNull())
            self.assertLess(table.visualItemRect(cell).right(), table.visualItemRect(table.item(row, 1)).left())
            self.assertGreaterEqual(table.rowHeight(row), table.iconSize().height() + 12)
        self.assertGreaterEqual(table.columnWidth(2), 150)
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        table.item(2, 0).setCheckState(Qt.Checked)
        self.dialog.filter_input.setText('C163691')
        self.assertTrue(table.isRowHidden(0))
        self.assertFalse(table.isRowHidden(2))
        self.assertEqual([p['part'] for p in self.dialog.selected_items()], ['C163691'])
        self.dialog.filter_input.clear()
        point = table.visualItemRect(table.item(0, table.thumbnail_column)).center()
        controller = next(c for c in self.dialog.hover_controllers if c.table is table)
        controller._hover(point, table.viewport().mapToGlobal(point))
        controller._show()
        self.wait_until(lambda: self.dialog.hover_preview.isVisible()
                        and self.dialog.hover_source in self.dialog.hover_cache)
        self.assertEqual(self.dialog.hover_cache[self.dialog.hover_source].width(), 640)
        self.assertEqual(self.dialog.hover_preview.image_label.pixmap().width(), 280)
        self.assertFalse(self.dialog.galleries)
        self.assertEqual([p['part'] for p in self.dialog.selected_items()], ['C163691'])
        controller._clear()
        self.assertFalse(self.dialog.hover_preview.isVisible())

    def test_streamed_favorite_photos_continue_without_restarting_or_blocking_search(self):
        self.dialog.tabs.setCurrentIndex(1)
        started, release = threading.Event(), threading.Event()
        requests = []
        def read(url, stop):
            requests.append(url)
            if url == 'slow':
                started.set()
                release.wait(5)
            return b'bad image' if url == 'bad' else fixture_png()
        client = SimpleNamespace(image=read)
        extra = [dict(part=f'C{index}', thumbnails=[f'photo-{index}']) for index in range(10, 35)]
        with patch.object(self.dialog, 'factory', return_value=client), \
             patch.object(self.dialog, 'show_detail'), patch.object(self.dialog, 'request_detail'):
            try:
                self.dialog.page_loaded(1, [dict(part='C1', thumbnails=['slow'])])
                self.wait_until(started.is_set)
                self.dialog.page_loaded(2, [dict(part='C2', thumbnails=['later']),
                                           dict(part='C3', thumbnails=['bad']), dict(part='C4')] + extra)
                self.dialog.tabs.setCurrentIndex(0)
                self.dialog.search_loaded(dict(page=1, pages=1, total=1,
                                               items=[dict(part='C5', thumbnails=['search'])]))
                self.wait_until(lambda: not self.dialog.search_table.item(0, THUMBNAIL_COLUMN).icon().isNull())
                self.assertFalse(release.is_set())
            finally:
                release.set()
            self.wait_until(lambda: not self.dialog.has_jobs())
            self.dialog.tabs.setCurrentIndex(1)
            table = self.dialog.favorite_table
            # Photos outside the viewport are intentionally deferred. Scroll
            # through the favorites to verify subsequent batches and caching.
            for row in range(table.rowCount()):
                table.scrollToItem(table.item(row, 1))
                self.dialog.start_thumbnails(table)
                self.wait_until(lambda: not self.dialog.has_jobs())
        table = self.dialog.favorite_table
        self.assertFalse(table.item(0, table.thumbnail_column).icon().isNull())
        self.assertFalse(table.item(1, table.thumbnail_column).icon().isNull())
        self.assertEqual(table.item(2, table.thumbnail_column).text(), '—')
        self.assertEqual(table.item(3, table.thumbnail_column).text(), '—')
        for row in range(4, table.rowCount()):
            self.assertFalse(table.item(row, table.thumbnail_column).icon().isNull())
        self.assertCountEqual(requests, ['slow', 'later', 'bad', 'search'] + [f'photo-{index}' for index in range(10, 35)])

    def test_removing_favorite_during_photo_load_cannot_shift_photos_to_another_product(self):
        self.dialog.tabs.setCurrentIndex(1)
        started, release = threading.Event(), threading.Event()
        def read(url, stop):
            if url == 'removed':
                started.set()
                release.wait(5)
            return fixture_png()
        client = SimpleNamespace(image=read)
        with patch.object(self.dialog, 'factory', return_value=client):
            try:
                self.dialog.page_loaded(1, [dict(part='C1', thumbnails=['removed'])])
                self.wait_until(started.is_set)
                self.dialog.page_loaded(2, [dict(part='C2', thumbnails=['remaining'])])
                self.dialog.favorite_removed(dict(product=dict(part='C1'), removed=True))
                table = self.dialog.favorite_table
                self.wait_until(lambda: not table.item(0, table.thumbnail_column).icon().isNull())
            finally:
                release.set()
            self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 1).text(), 'C2')
        self.assertEqual(table.item(0, table.thumbnail_column).data(Qt.UserRole), 'remaining')
        self.assertNotIn('removed', self.dialog.thumbnail_cache)

    def test_new_favorite_reuses_search_photo_cache_and_refresh_discards_old_photos(self):
        self.login()
        self.search_ready('C2')
        self.wait_until(lambda: not self.dialog.has_jobs())
        product = self.dialog.current_product
        requests = len(self.service.requests)
        self.dialog.favorite_added(dict(product=product, added=True))
        table = self.dialog.favorite_table
        self.assertFalse(table.item(3, table.thumbnail_column).icon().isNull())
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertEqual(len(self.service.requests), requests)

        started, release = threading.Event(), threading.Event()
        def read(url, stop):
            started.set()
            release.wait(5)
            return fixture_png()
        client = SimpleNamespace(image=read)
        with patch.object(self.dialog, 'factory', return_value=client):
            try:
                self.dialog.tabs.setCurrentIndex(1)
                self.dialog.page_loaded(3, [dict(part='C9', thumbnails=['old-account'])])
                self.wait_until(started.is_set)
                self.dialog.start_read()
            finally:
                release.set()
            self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertEqual(table.rowCount(), 3)
        self.assertNotIn('old-account', self.dialog.thumbnail_cache)

    def test_search_photos_fit_rows_reuse_cache_and_open_original_gallery(self):
        self.service.search_pages[('图片', 1)] = fixture_search([('C2040', 'RP2040'), ('C2', 'Other')])
        self.search_ready('图片')
        table = self.dialog.search_table
        for row in range(2):
            cell = table.item(row, THUMBNAIL_COLUMN)
            self.assertFalse(cell.icon().isNull())
            self.assertLess(table.visualItemRect(cell).right(), table.visualItemRect(table.item(row, 1)).left())
            self.assertGreaterEqual(table.rowHeight(row), table.iconSize().height() + 12)
        self.assertGreaterEqual(table.columnWidth(2), 150)
        urls = [table.item(row, THUMBNAIL_COLUMN).data(Qt.UserRole) for row in range(2)]
        self.assertTrue(all('/breviary/' in url for url in urls))
        requests = len(self.service.requests)
        self.dialog.start_thumbnails()
        QTest.qWait(30)
        self.assertEqual(len(self.service.requests), requests)
        table.item(1, 0).setCheckState(Qt.Checked)
        point = table.visualItemRect(table.item(0, THUMBNAIL_COLUMN)).center()
        controller = next(c for c in self.dialog.hover_controllers if c.table is table)
        controller._hover(point, table.viewport().mapToGlobal(point))
        controller._show()
        self.wait_until(lambda: self.dialog.hover_preview.isVisible()
                        and self.dialog.hover_source in self.dialog.hover_cache)
        self.assertIn(table.item(0, 1).text(), self.dialog.hover_preview.caption.text())
        self.assertEqual([item['part'] for item in self.dialog.selected_items()], ['C2'])
        self.assertFalse(self.dialog.galleries)
        QTest.mouseDClick(table.viewport(), Qt.LeftButton, pos=point)
        self.assertFalse(self.dialog.galleries)

    def test_unavailable_row_photos_do_not_block_other_products_or_prices(self):
        items = [dict(part='C1', title='Wide', thumbnails=['wide'], stock=10),
                 dict(part='C2', title='Missing'), dict(part='C3', title='Bad', thumbnails=['bad'])]
        client = SimpleNamespace(image=lambda url, stop: fixture_png(128, 32) if url == 'wide' else b'bad image')
        with patch.object(self.dialog, 'factory', return_value=client), \
             patch.object(self.dialog, 'show_detail'), patch.object(self.dialog, 'request_detail'):
            self.dialog.search_loaded(dict(page=1, total=3, pages=1, items=items))
            self.wait_until(lambda: not self.dialog.has_jobs())
        table = self.dialog.search_table
        self.assertFalse(table.item(0, THUMBNAIL_COLUMN).icon().isNull())
        self.assertEqual(table.item(0, 6).text(), '10')
        self.assertEqual(table.item(1, THUMBNAIL_COLUMN).text(), '—')
        self.assertEqual(table.item(2, THUMBNAIL_COLUMN).text(), '—')
        image = self.dialog.thumbnail_cache['wide']
        self.assertEqual(image.size().toTuple(), (128, 128))
        self.assertEqual(image.pixelColor(32, 20).name(), '#ffffff')
        self.assertEqual(image.pixelColor(0, 63).name(), '#000000')  # Image centered without stretching.
        self.assertEqual(table.rowCount(), 3)

    def test_late_thumbnail_from_previous_page_never_replaces_new_row(self):
        started, release = threading.Event(), threading.Event()
        def read(url, stop):
            if url == 'old':
                started.set()
                release.wait(5)
            return fixture_png()
        client = SimpleNamespace(image=read)
        with patch.object(self.dialog, 'factory', return_value=client), \
             patch.object(self.dialog, 'show_detail'), patch.object(self.dialog, 'request_detail'):
            try:
                self.dialog.search_loaded(dict(page=1, pages=2, total=2, items=[dict(part='C1', thumbnails=['old'])]))
                self.wait_until(started.is_set)
                self.dialog.search_loaded(dict(page=2, pages=2, total=2, items=[dict(part='C2', thumbnails=['new'])]))
                self.wait_until(lambda: not self.dialog.search_table.item(0, THUMBNAIL_COLUMN).icon().isNull())
            finally:
                release.set()
            self.wait_until(lambda: not self.dialog.has_jobs())
        cell = self.dialog.search_table.item(0, THUMBNAIL_COLUMN)
        self.assertEqual(cell.data(Qt.UserRole), 'new')
        self.assertEqual(self.dialog.search_table.item(0, 1).text(), 'C2')
        self.assertNotIn('old', self.dialog.thumbnail_cache)

    def test_search_rows_show_read_only_unit_price_stock_and_status_like_favorites(self):
        payload = fixture_search([('C2040', 'RP2040'), ('C2', 'Other')])
        payload['result']['searchResult']['productRecordList'][1]['productVO']['minBuyNumber'] = 5
        self.service.search_pages[('报价', 1)] = payload
        self.search_ready('报价')
        table = self.dialog.search_table
        for column in (table.price_column, table.stock_column, table.status_column):
            self.assertIsNone(table.cellWidget(0, column))
            self.assertIsNone(table.cellWidget(1, column))
        self.assertEqual(table.item(0, table.price_column).text(), '¥0.012345')
        self.assertEqual(table.item(0, table.stock_column).text(), '12,345')
        self.assertEqual(table.item(0, table.status_column).text(), '—')
        headers = [table.horizontalHeaderItem(column).text() for column in range(table.columnCount())]
        self.assertNotIn('数量', headers)
        self.assertNotIn('递增量', headers)
        self.assertNotIn('单价 / 梯度', headers)
        self.assertEqual(table.horizontalHeaderItem(1).text(), '商品编号')
        self.assertEqual(table.horizontalHeaderItem(table.stock_column).text(), '库存')
        self.assertEqual(self.dialog.purchase_quantities['C2040'], 1)
        self.assertEqual(self.dialog.purchase_quantities['C2'], 5)
        self.assertEqual(table.item(0, 0).checkState(), Qt.Unchecked)

    def test_search_pages_keep_read_only_table_and_default_purchase_quantities(self):
        rows = [(f'C{1000+i}', f'MCU{i}') for i in range(75)]
        for page in range(1, 4):
            self.service.search_pages[('分页报价', page)] = fixture_search(rows[(page-1)*30:page*30], page, 75)
        self.search_ready('分页报价')
        table = self.dialog.search_table
        self.assertEqual(self.dialog.purchase_quantities['C1000'], 1)
        for button, page in ((self.dialog.next_page_button, 2), (self.dialog.previous_page_button, 1)):
            button.click()
            self.wait_until(lambda: not self.dialog.searching and self.dialog.search_page == page)
            self.assertEqual(table.rowCount(), 20)
            for column in (table.price_column, table.stock_column, table.status_column):
                self.assertIsNone(table.cellWidget(0, column))
        self.assertEqual(self.dialog.purchase_quantities['C1000'], 1)
        self.dialog.start_search()
        self.wait_until(lambda: not self.dialog.searching and not self.dialog.has_jobs())
        self.assertEqual(table.rowCount(), 20)
        self.assertIsNone(table.cellWidget(0, table.price_column))

    def test_unknown_search_price_and_stock_and_zero_stock_are_distinct(self):
        products = [{'part': 'C404', 'title': 'Unknown', 'details_complete': True},
                    {'part': 'C405', 'title': 'Out of stock', 'stock': 0, 'details_complete': True}]
        self.dialog.search_loaded({'items': products, 'page': 1, 'pages': 1, 'total': 2})
        table = self.dialog.search_table
        self.assertIsNone(table.cellWidget(0, 5))
        self.assertEqual(table.item(0, 5).text(), '—')
        self.assertEqual(table.item(0, 6).text(), '—')
        self.assertEqual(table.item(1, 6).text(), '0')
        for column in (table.price_column, table.stock_column, table.status_column):
            self.assertIsNone(table.cellWidget(0, column))

    def test_long_description_and_parameter_values_are_readable_in_details_scroll(self):
        self.dialog.resize(1180, 700)
        description = ('这是较长的商品介绍，用于核对自动换行和完整显示。' * 35) + '介绍结束标记'
        feature = ('轻载高效模式；外部补偿；逐波限流；热保护；软启动。' * 10) + '参数结束标记'
        self.dialog.show_detail({'part': 'C499531', 'title': 'SIC461ED-T1-GE3', 'description': description,
                                 'parameters': [('普通参数', str(i)) for i in range(12)] + [('功能特性', feature)]})
        label = self.dialog.product_description
        self.wait_until(lambda: self.dialog.detail_scroll.verticalScrollBar().maximum() > 0
                        and self.dialog.parameters.rowHeight(12) > 60
                        and label.height() >= label.heightForWidth(label.width()))
        self.assertEqual(label.text(), description)
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        self.assertEqual(self.dialog.parameters.item(12, 1).text(), feature)
        for table in self.dialog.parameters.tables:
            self.assertGreaterEqual(table.viewport().height(), table.verticalHeader().length())
        self.dialog.detail_scroll.verticalScrollBar().setValue(self.dialog.detail_scroll.verticalScrollBar().maximum())
        self.app.processEvents()
        self.assertTrue(self.dialog.datasheet_button.isVisible())
        self.assertTrue(self.dialog.image_label.isVisible())
        # The Material inspector scrolls the photo together with long details;
        # the account and document actions remain available outside the scroll.
        self.assertTrue(self.dialog.detail_scroll.isAncestorOf(self.dialog.image_label))
        self.assertFalse(self.dialog.detail_scroll.isAncestorOf(self.dialog.collect_button))
        self.dialog.resize(1420, 820)
        self.wait_until(lambda: label.height() >= label.heightForWidth(label.width()))
        self.assertEqual(label.text(), description)
        self.assertTrue(self.dialog.image_label.isVisible())
        self.window.resize(1060, 760)
        self.app.processEvents()
        small = self.dialog.image_label.width()
        self.window.resize(1700, 900)
        self.wait_until(lambda: self.dialog.image_label.width() > small)
        self.assertGreaterEqual(small, 168)
        self.assertEqual(self.dialog.image_label.width(), self.dialog.image_label.height())
        self.assertLessEqual(self.dialog.image_label.width(), 320)

    @classmethod
    def setUpClass(cls):
        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle('Fusion')
        cls.app.setStyleSheet(main.STYLES)

    def setUp(self):
        for method in ('_setup_preview','request_component_info','show_preview'):
            stub = patch.object(main.MainWindow, method)
            stub.start()
            self.addCleanup(stub.stop)
        self.service = OfflineStore()
        self.window = main.MainWindow(settings_enabled=False)
        self.window.show()
        self.dialog = FavoritesDialog(self.window, client_factory=self.service.client, vault=False)
        self.window.bind_store(self.dialog)
        self.dialog.show()
        self.app.processEvents()

    def tearDown(self):
        self.dialog.shutdown()
        self.dialog.close()
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.window.close()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.service.close()

    def wait_until(self, condition, timeout=60):
        wait_until(condition, timeout=timeout, message=lambda: f'{self.dialog.status.text()} · '
                   f'active={[(w.channel, w.isRunning()) for w in self.dialog.jobs.workers]}')
        active = [(w.channel, w.isRunning()) for w in self.dialog.jobs.workers]
        self.assertTrue(condition(), self.dialog.status.text() + ' · active=' + str(active))

    def login(self):
        self.dialog.set_mode('favorites')
        self.dialog.open_login()
        login = self.dialog.login_dialog
        self.wait_until(login.isVisible)
        login.login_tabs.setCurrentIndex(1)
        login.account_input.setText('OFFLINE')
        login.password_input.setText('fixture-password')
        login.password_submit.click()
        self.wait_until(lambda: bool(self.dialog.client.account) and not self.dialog.busy
                        and not self.dialog.has_jobs() and self.dialog.tabs.currentIndex() == 1)

    def test_search_details_and_login_use_native_widgets(self):
        self.dialog.search_input.setText('C2040')
        self.dialog.start_search()
        self.wait_until(lambda: self.dialog.current_product and self.dialog.current_product.get('details_complete'))
        self.assertEqual(self.dialog.current_product['part'], 'C2040')
        self.assertGreaterEqual(self.dialog.parameters.rowCount(), 2)
        self.assertFalse(self.dialog.findChildren(WebViewWidget))
        self.dialog.open_login()
        login = self.dialog.login_dialog
        self.wait_until(login.isVisible)
        self.assertEqual(login.login_tabs.currentIndex(), 0)
        self.assertTrue(login.qr_mode_button.isChecked())
        self.assertTrue(login.qr_mode_button.isVisible())
        self.assertTrue(login.password_mode_button.isVisible())
        self.assertTrue(login.sms_mode_button.isVisible())
        self.assertFalse(login.findChildren(WebViewWidget))
        self.assertTrue(login.remember_box.isChecked())

    def search_ready(self, keyword='C2040'):
        self.dialog.set_mode('search')
        self.dialog.search_input.setText(keyword)
        self.dialog.start_search()
        self.wait_until(lambda: not self.dialog.searching and self.dialog.current_product
                        and self.dialog.current_product.get('details_complete') and not self.dialog.has_jobs())

    def test_single_store_entry_reopens_the_same_window_and_preserves_its_tab(self):
        self.assertEqual(self.window.market_button.text(), '')
        self.assertEqual(self.window.market_button.accessibleName(), '立创商城')
        self.assertFalse(hasattr(self.window, 'search_button'))
        self.assertFalse(hasattr(self.window, 'favorites_button'))
        self.dialog.set_mode('favorites')
        self.window.market_button.click()
        self.assertIs(self.window.favorites_dialog, self.dialog)
        self.assertEqual(self.dialog.tabs.currentIndex(), 1)

    def test_store_is_embedded_and_preview_returns_to_workspace(self):
        self.window.show()
        self.search_ready()
        self.assertIs(self.dialog.window(), self.window)
        self.assertFalse(self.dialog.isWindow())
        self.assertEqual(self.dialog.windowModality(), Qt.NonModal)
        self.dialog.preview_button.click()
        self.assertIs(self.window._page_host.current_page(), self.window.content_scroll)
        self.assertFalse(self.dialog.isVisible())
        self.window.market_button.click()
        self.assertTrue(self.dialog.isVisible())

    def test_header_and_store_account_entries_share_login_with_settings_in_navigation(self):
        self.window.show()
        self.app.processEvents()
        self.assertTrue(self.window.navigation.isAncestorOf(self.window.settings_button))
        self.assertFalse(self.window.navigation.isAncestorOf(self.window.account_button))
        self.window.account_button.click()
        login = self.dialog.login_dialog
        self.wait_until(lambda: login is not None and login.isVisible())
        self.assertIs(login._page_owner, self.dialog)
        self.assertIs(login.window(), self.window)
        login.login_tabs.setCurrentIndex(1)
        login.account_input.setText('OFFLINE')
        login.password_input.setText('fixture-password')
        login.password_submit.click()
        self.wait_until(lambda: self.dialog.client.account and not self.dialog.has_jobs())
        self.assertIn('账号：', self.window.account_button.text())
        self.assertIn('已登录', self.dialog.account_label.text())
        self.assertEqual(self.dialog.login_button.text(), '退出登录')
        self.window.account_button.click()
        self.assertTrue(any(action.text() == '退出登录' for action in self.window.account_menu.actions()))
        self.dialog.clear_session()
        self.assertEqual(self.window.account_button.text(), '账号登录')
        self.assertEqual(self.dialog.login_button.text(), '账号登录')

    def test_password_tab_authenticates_natively_and_clears_the_secret_on_close(self):
        self.window.account_button.click()
        login = self.dialog.login_dialog
        login.login_tabs.setCurrentIndex(1)
        self.assertFalse(login.password_visible.isChecked())
        self.assertEqual(login.password_input.echoMode(), QLineEdit.Password)
        login.account_input.setText('OFFLINE')
        login.password_input.setText('fixture-password')
        login.password_submit.click()
        self.wait_until(lambda: self.dialog.client.account and not self.dialog.has_jobs())
        self.assertFalse(login.isVisible())
        self.assertFalse(login.password_input.text())
        self.assertIn('账号：', self.window.account_button.text())

    def test_login_network_failure_shows_details_and_can_be_retried(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict('os.environ', {'LOCALAPPDATA': folder}), \
                patch('urllib.request.OpenerDirector.open',
                      side_effect=http.client.IncompleteRead(b'', 16)):
            self.dialog.open_login()
            login = self.dialog.login_dialog
            self.wait_until(login.isVisible)
            login.login_tabs.setCurrentIndex(1)
            login.account_input.setText('OFFLINE')
            login.password_input.setText('fixture-password')
            login.password_submit.click()
            self.wait_until(lambda: not self.dialog.has_jobs())
            self.assertIn('网络响应异常或不完整', login.status.text())
            self.assertTrue(login.password_submit.isEnabled())
            login.login_tabs.setCurrentIndex(2)
            login.phone_input.setText('13800000000')
            login.sms_send_button.click()
            self.wait_until(lambda: not self.dialog.has_jobs())
            self.assertIn('网络响应异常或不完整', login.status.text())
            self.assertTrue(login.sms_send_button.isEnabled())
            self.assertFalse(login.sms_sent_phone)
            self.assertEqual(self.service.sms_sends, 0)
        self.assertIsNone(self.dialog.client.account)

    def test_sms_tab_sends_once_during_cooldown_and_authenticates(self):
        self.window.account_button.click()
        login = self.dialog.login_dialog
        login.login_tabs.setCurrentIndex(2)
        login.phone_input.setText('13800000000')
        login.sms_send_button.click()
        self.wait_until(lambda: bool(login.sms_sent_phone))
        self.assertFalse(login.sms_send_button.isEnabled())
        login.credential_action('sms-send')
        self.assertEqual(self.service.sms_sends, 1)
        login.sms_input.setText('123456')
        login.sms_submit.click()
        self.wait_until(lambda: self.dialog.client.account and not self.dialog.has_jobs())
        self.assertFalse(login.sms_input.text())
        self.assertFalse(login.phone_input.text())

    def test_password_risk_challenge_uses_native_image_input_and_continues(self):
        self.service.risk_required = True
        self.window.account_button.click()
        login = self.dialog.login_dialog
        login.login_tabs.setCurrentIndex(1)
        login.account_input.setText('OFFLINE')
        login.password_input.setText('fixture-password')
        login.password_submit.click()
        self.wait_until(lambda: bool(login.captcha_ticket_code))
        self.assertTrue(login.captcha_panel.isVisible())
        self.assertFalse(login.findChildren(WebViewWidget))
        login.captcha_input.setText('1234')
        login.captcha_verify_button.click()
        self.wait_until(lambda: self.dialog.client.account and not self.dialog.has_jobs())

    def test_cancel_collect_removes_only_the_account_entry_and_keeps_download_queue(self):
        self.login()
        self.wait_until(lambda: self.dialog.current_product and self.dialog.current_product.get('details_complete'))
        self.assertFalse(self.dialog.favorite_checked)
        self.dialog.favorite_table.item(0, 0).setCheckState(Qt.Checked)
        self.dialog.import_selected()
        before = self.window.ids[:]
        self.dialog.uncollect_button.click()
        self.wait_until(lambda: not self.dialog.collecting and 'C2040' not in self.dialog.items)
        self.assertEqual(self.window.ids, before)
        self.assertFalse(self.dialog.client.favorite_state('2392'))

    def test_cancelling_a_password_attempt_discards_its_late_success(self):
        self.window.account_button.click()
        login = self.dialog.login_dialog
        login.login_tabs.setCurrentIndex(1)
        started, release = threading.Event(), threading.Event()
        original = login.client.login_password
        def delayed(username, password, stop, **kwargs):
            started.set()
            release.wait(3)
            return original(username, password, stop, **kwargs)
        login.client.login_password = delayed
        login.account_input.setText('OFFLINE')
        login.password_input.setText('fixture-password')
        login.password_submit.click()
        self.wait_until(started.is_set)
        login.reject()
        release.set()
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertIsNone(self.dialog.client.account)
        self.assertEqual(self.window.account_button.text(), '账号登录')

    def test_preview_leaves_the_store_and_its_selection_open(self):
        self.search_ready()
        preview = []
        self.dialog.preview_requested.connect(preview.append)
        before = self.dialog.selected_product()['part']
        self.dialog.preview_button.click()
        self.assertFalse(self.dialog.isVisible())
        self.assertFalse(self.dialog._page_finished)
        self.assertEqual(preview, [before])
        self.assertEqual(self.dialog.selected_product()['part'], before)
        self.window.market_button.click()
        self.assertTrue(self.dialog.isVisible())

    def test_pagination_preserves_cross_page_choices_and_only_displays_one_page(self):
        rows = [(f'C{1000+i}', f'MCU{i}') for i in range(75)]
        for page in range(1, 4):
            self.service.search_pages[('单片机', page)] = fixture_search(rows[(page-1)*30:page*30], page, 75)
        self.search_ready('单片机')
        self.assertEqual(self.dialog.search_table.rowCount(), 20)
        self.assertFalse(self.dialog.selected_items())
        self.assertFalse(self.dialog.previous_page_button.isEnabled())
        self.dialog.search_table.item(0, 0).setCheckState(Qt.Checked)
        self.dialog.next_page_button.click()
        self.wait_until(lambda: not self.dialog.searching and self.dialog.search_page == 2)
        self.assertEqual(self.dialog.search_table.rowCount(), 20)
        self.assertTrue(self.dialog.next_page_button.isEnabled())
        self.assertTrue(all(self.dialog.search_table.item(r, 0).checkState() == Qt.Unchecked for r in range(20)))
        self.dialog.search_table.item(0, 0).setCheckState(Qt.Checked)
        self.assertIn('75', self.dialog.search_hint.text())
        self.assertEqual([p['part'] for p in self.dialog.selected_items()], ['C1000', 'C1020'])
        self.dialog.pagination.number_buttons[4].click()
        self.wait_until(lambda: not self.dialog.searching and self.dialog.search_page == 4)
        self.assertEqual(self.dialog.search_table.rowCount(), 15)
        self.assertFalse(self.dialog.next_page_button.isEnabled())
        self.assertEqual([p['part'] for p in self.dialog.selected_items()], ['C1000', 'C1020'])
        self.dialog.pagination.number_buttons[2].click()
        self.wait_until(lambda: not self.dialog.searching and self.dialog.search_page == 2)
        self.dialog.previous_page_button.click()
        self.wait_until(lambda: not self.dialog.searching and self.dialog.search_page == 1)
        self.assertEqual(self.dialog.search_table.item(0, 0).checkState(), Qt.Checked)
        self.dialog.import_selected()
        self.assertEqual(self.window.ids, ['C1000', 'C1020'])
        self.search_ready('C2040')
        self.assertFalse(self.dialog.search_selected)
        self.assertFalse(self.dialog.selected_items())

    def test_page_size_combo_switches_between_ten_twenty_and_fifty_results(self):
        rows = [(f'C{1000+i}', f'MCU{i}') for i in range(75)]
        for page in range(1, 4):
            self.service.search_pages[('分页大小', page)] = fixture_search(rows[(page-1)*30:page*30], page, 75)
        self.search_ready('分页大小')
        combo = self.dialog.page_size_combo
        self.assertEqual([combo.itemText(i) for i in range(combo.count())], ['10', '20', '50'])
        self.assertEqual(combo.currentData(), 20)
        self.assertEqual(self.dialog.search_table.rowCount(), 20)
        combo.setCurrentIndex(combo.findData(10))
        self.wait_until(lambda: not self.dialog.searching and not self.dialog.has_jobs())
        self.assertEqual(self.dialog.search_table.rowCount(), 10)
        self.assertEqual(self.dialog.search_page, 1)
        self.assertEqual(self.dialog.search_pages, 8)
        self.assertEqual([p['part'] for p in self.dialog.search_items],
                         [part for part, _ in rows[:10]])
        combo.setCurrentIndex(combo.findData(50))
        self.wait_until(lambda: not self.dialog.searching and not self.dialog.has_jobs())
        self.assertEqual(self.dialog.search_table.rowCount(), 50)
        self.assertEqual(self.dialog.search_pages, 2)
        self.assertEqual([p['part'] for p in self.dialog.search_items],
                         [part for part, _ in rows[:50]])
        combo.setCurrentIndex(combo.findData(20))
        self.wait_until(lambda: not self.dialog.searching and not self.dialog.has_jobs())
        self.assertEqual(self.dialog.search_table.rowCount(), 20)
        self.assertEqual(self.dialog.search_pages, 4)

    def test_stopped_page_navigation_keeps_existing_page_and_discards_late_response(self):
        release = threading.Event()
        self.dialog.search_keyword = 'test'
        self.dialog.search_loaded({'items':[{'part':'C2','title':'Kept','details_complete':True}], 'page':1,'total':75,'pages':2})
        self.dialog.search_table.item(0, 0).setCheckState(Qt.Checked)
        def search(keyword, page, stop, **kwargs):
            release.wait(3)
            return {'items':[{'part':'C3','title':'Late'}], 'page':2,'total':75,'pages':2}
        self.dialog.catalog.search_results_page = search
        self.dialog.next_page_button.click()
        self.dialog.search_stop_button.click()
        release.set()
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertEqual([p['part'] for p in self.dialog.search_items], ['C2'])
        self.assertTrue(self.dialog.import_button.isEnabled())

    def test_clicking_the_photo_opens_all_original_images_with_zoom_and_navigation(self):
        self.search_ready()
        QTest.mouseClick(self.dialog.image_label, Qt.LeftButton)
        self.wait_until(lambda: bool(self.dialog.galleries) and self.dialog.galleries[0].view.photo)
        gallery = self.dialog.galleries[0]
        self.assertTrue(gallery.isWindow())
        self.assertIs(gallery.parentWidget(), self.dialog)
        self.assertIs(self.window._page_host.current_page(), self.dialog)
        self.assertEqual(gallery.thumbnails.count(), 3)
        self.assertEqual((gallery.cache[0].width(), gallery.cache[0].height()), (640, 480))
        gallery.actual.click()
        self.assertAlmostEqual(gallery.view.zoom, 1)
        gallery.plus.click()
        self.assertGreater(gallery.view.zoom, 1)
        wheel = QWheelEvent(QPointF(100, 100), QPointF(100, 100), QPoint(), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(gallery.view.viewport(), wheel)
        self.assertGreater(gallery.view.zoom, 1.25)
        gallery.next.click()
        self.wait_until(lambda: gallery.thumbnails.currentRow() == 1 and gallery.view.photo)
        self.assertEqual(gallery.position.text(), '2 / 3')
        gallery.thumbnails.setCurrentRow(2)
        self.wait_until(lambda: gallery.view.photo and gallery.thumbnails.currentRow() == 2)
        self.assertFalse(gallery.next.isEnabled())
        gallery.close()
        self.wait_until(lambda: not self.dialog.galleries)
        self.assertTrue(self.dialog.isVisible())

    def test_search_product_can_be_saved_to_the_account_and_seen_in_favorites(self):
        self.login()
        self.search_ready('C2')
        self.dialog.collect_button.click()
        self.wait_until(lambda: 'C2' in self.dialog.items and not self.dialog.collecting)
        self.assertIn('账号收藏', self.dialog.status.text())
        self.assertFalse(self.dialog.collect_button.isEnabled())
        self.assertTrue(self.dialog.client.favorite_state('102'))
        self.dialog.set_mode('favorites')
        self.assertIn('C2', [self.dialog.favorite_table.item(r, 1).text()
                             for r in range(self.dialog.favorite_table.rowCount())])

    def test_click_during_detail_loading_waits_for_the_complete_gallery(self):
        started, release = threading.Event(), threading.Event()
        factory = self.dialog.factory
        def slow_factory():
            client = factory()
            original = client.product
            def product(row, stop):
                started.set()
                release.wait(3)
                return original(row, stop)
            client.product = product
            return client
        self.dialog.factory = slow_factory
        self.dialog.set_mode('favorites')
        self.dialog.page_loaded(1, [{'part':'C2040', 'product_id':'2392', 'title':'RP2040',
                                    'image':'https://alimg.szlcsc.com/offline.png'}])
        self.dialog.favorite_table.selectRow(0)
        self.wait_until(started.is_set)
        self.dialog.gallery_button.click()
        self.assertFalse(self.dialog.galleries)
        self.assertEqual(self.dialog.pending_gallery_part, 'C2040')
        release.set()
        self.wait_until(lambda: bool(self.dialog.galleries) and self.dialog.galleries[0].view.photo)
        self.assertEqual(self.dialog.galleries[0].thumbnails.count(), 3)

    def test_logout_discards_an_inflight_favorite_response_from_the_previous_account(self):
        self.login()
        self.search_ready('C2')
        started, release = threading.Event(), threading.Event()
        def add(product, stop):
            started.set()
            release.wait(3)
            return {'product': product, 'added': True}
        self.dialog.client.add_favorite = add
        self.dialog.collect_selected()
        self.wait_until(started.is_set)
        self.dialog.clear_session()
        release.set()
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertFalse(self.dialog.items)
        self.assertIsNone(self.dialog.client.account)
        self.assertFalse(self.dialog.collecting)

    def test_favorite_rows_import_from_highlight_and_ctrl_shift_without_checkboxes(self):
        self.login()
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertTrue(self.dialog.inspector.isHidden())
        self.assertFalse(self.dialog.product_actions.isHidden())
        table = self.dialog.favorite_table
        self.assertEqual(self.dialog.selected_items(), [])
        self.assertFalse(self.dialog.import_button.isEnabled())

        def click(row, modifier):
            point = table.visualItemRect(table.item(row, 2)).center()
            QTest.mouseClick(table.viewport(), Qt.LeftButton, modifier, point)
            self.app.processEvents()

        click(0, Qt.NoModifier)
        self.assertEqual([p['part'] for p in self.dialog.selected_items()], ['C2040'])
        self.assertTrue(table.is_checked(0))
        self.assertTrue(self.dialog.import_button.isEnabled())
        self.assertIn('已选 1 / 3', self.dialog.count.text())
        click(2, Qt.ShiftModifier)
        self.assertEqual([p['part'] for p in self.dialog.selected_items()], ['C2040', 'C20197', 'C163691'])
        self.dialog.import_selected()
        self.assertEqual(self.window.ids, ['C2040', 'C20197', 'C163691'])

    def test_highlighting_and_previewing_do_not_check_new_rows(self):
        self.search_ready()
        self.assertTrue(self.dialog.preview_button.isEnabled())
        self.dialog.preview_button.click()
        self.assertFalse(self.dialog.selected_items())
        self.assertEqual(self.dialog.search_table.item(0, 0).checkState(), Qt.Unchecked)

    def test_login_is_confirmed_and_favorites_are_automatically_fetched(self):
        self.login()
        self.assertEqual(list(self.dialog.items), ['C2040','C20197','C163691'])
        self.assertEqual(self.dialog.pages_read, 2)
        self.assertIn('已登录', self.dialog.account_label.text())
        self.assertFalse(self.dialog.login_dialog.isVisible())

    def test_selected_import_preserves_queue_results_checkboxes_and_preview_row(self):
        self.window.input.setPlainText('C2040\nC1')
        self.window.load_queue()
        self.window.table.item(0, main.DOWNLOAD_COLUMN).setCheckState(Qt.Unchecked)
        old = SimpleNamespace(title='RP2040', model='', status='成功')
        self.window.results['C2040'] = old
        self.window.table.item(0, main.RESULT_COLUMN).setText('成功')
        self.window.table.selectRow(1)
        self.login()
        self.dialog.table.item(0,0).setCheckState(Qt.Checked)
        self.dialog.table.item(1,0).setCheckState(Qt.Checked)
        self.dialog.import_selected()
        self.assertEqual(self.window.ids, ['C2040','C1','C20197'])
        self.assertEqual(self.window.table.currentRow(), 1)
        self.assertEqual(self.window.table.item(0,main.DOWNLOAD_COLUMN).checkState(), Qt.Unchecked)
        self.assertIs(self.window.results['C2040'], old)
        self.dialog.import_selected()
        self.assertEqual(len(self.window.ids), 3)

    def test_pending_manual_input_is_merged_and_invalid_input_is_preserved(self):
        self.window.input.setPlainText('C1')
        self.window.load_queue()
        self.window.input.setPlainText('C2')
        self.assertEqual(self.window.import_favorites([{'part':'C3'}]), 1)
        self.assertEqual(self.window.ids, ['C1','C2','C3'])
        self.window.input.setPlainText('C4\nbad-input')
        self.assertEqual(self.window.import_favorites([{'part':'C5'}]), 0)
        self.assertEqual(self.window.input.toPlainText(), 'C4\nbad-input')

    def test_downloading_disables_import_but_leaves_search_available(self):
        self.dialog.search_loaded({'items':[{'part':'C2040','title':'RP2040','parameters':[]}], 'page':1,'total':1,'pages':1})
        self.dialog.search_table.item(0, 0).setCheckState(Qt.Checked)
        self.window.set_running(True)
        self.assertFalse(self.dialog.import_button.isEnabled())
        self.assertTrue(self.dialog.search_button.isEnabled())
        self.window.import_favorites([{'part':'C20197'}])
        self.assertEqual(self.window.ids, [])
        self.window.set_running(False)
        self.assertTrue(self.dialog.import_button.isEnabled())

    def test_filter_selects_and_imports_only_visible_favorites(self):
        self.login()
        self.dialog.filter_input.setText('C163691')
        self.dialog.favorite_table.item(2, 0).setCheckState(Qt.Checked)
        self.assertEqual([p['part'] for p in self.dialog.selected_items()], ['C163691'])
        self.dialog.import_selected()
        self.assertEqual(self.window.ids, ['C163691'])

    def test_cancelling_login_closes_the_form_without_an_account(self):
        self.dialog.open_login()
        login = self.dialog.login_dialog
        self.wait_until(login.isVisible)
        login.login_tabs.setCurrentIndex(1)
        login.account_input.setText('OFFLINE')
        login.password_input.setText('fixture-password')
        login.reject()
        self.wait_until(lambda: not login.jobs.workers)
        self.assertFalse(login.active)
        self.assertFalse(login.password_input.text())
        self.assertIsNone(self.dialog.client.account)

    def test_switching_login_modes_clears_entered_secrets(self):
        self.dialog.open_login()
        login = self.dialog.login_dialog
        self.wait_until(lambda: login.isVisible and bool(login.qr_token))
        self.assertEqual(login.login_tabs.currentIndex(), 0)
        login.password_mode_button.click()
        self.assertEqual(login.login_tabs.currentIndex(), 1)
        self.assertTrue(login.password_mode_button.isChecked())
        self.assertFalse(login.qr_mode_button.isChecked())
        login.account_input.setText('OFFLINE')
        login.password_input.setText('fixture-password')
        login.sms_mode_button.click()
        self.assertEqual(login.login_tabs.currentIndex(), 2)
        self.assertTrue(login.sms_mode_button.isChecked())
        self.assertEqual(login.password_input.text(), '')
        self.assertIn('短信', login.status.text())
        login.qr_mode_button.click()
        self.assertEqual(login.login_tabs.currentIndex(), 0)
        self.wait_until(lambda: bool(login.qr_token) and not login.qr_image_label.pixmap().isNull())
        self.assertIn('扫描二维码', login.status.text())

    def test_wechat_qr_tab_scans_confirms_and_signs_in(self):
        self.window.account_button.click()
        login = self.dialog.login_dialog
        self.wait_until(lambda: login.isVisible and bool(login.qr_token)
                        and not login.qr_image_label.pixmap().isNull())
        self.assertTrue(login.qr_image_label.pixmap().width() > 0)
        self.assertIn('微信扫一扫', login.page_subtitle.text())
        self.service.wechat_qr_state = 'SCANNED'
        self.wait_until(lambda: login.qr_last == '404' and '已扫码' in login.status.text())
        self.service.wechat_qr_state = 'SUCCESS'
        self.wait_until(lambda: self.dialog.client.account and not self.dialog.has_jobs())
        self.assertFalse(login.isVisible())
        self.assertIn('账号：', self.window.account_button.text())
        self.assertFalse(any(r[1].endswith('/with-password') for r in self.service.requests))
        submission = next(json.loads(r[3]) for r in self.service.requests
                          if r[1].endswith('/with-wechat'))
        self.assertEqual(set(submission), {'wechatOAuthCode', 'isAutoLogin'})
        self.assertTrue(submission['isAutoLogin'])

    def test_wechat_qr_login_asks_to_choose_customer_code_natively(self):
        self.service.customer_choices = [
            {'customerCode': 'CUST-A', 'subAccountId': None, 'accountNameEncrypt': '个人账号',
             'subAccountNameEncrypt': '', 'subAccountRoleName': ''},
            {'customerCode': 'CUST-A', 'subAccountId': 1201, 'accountNameEncrypt': '企业账号',
             'subAccountNameEncrypt': '采购', 'subAccountRoleName': '管理员'}]
        self.window.account_button.click()
        login = self.dialog.login_dialog
        self.wait_until(lambda: login.isVisible and bool(login.qr_token)
                        and not login.qr_image_label.pixmap().isNull())
        self.service.wechat_qr_state = 'SUCCESS'
        self.wait_until(lambda: login.content_stack.currentWidget() is login.customer_page
                        and login.customer_list.count() == 2)
        self.assertFalse(login.method_bar.isVisible())
        self.assertFalse(login.customer_submit.isEnabled())
        self.assertIn('多个客编', login.page_subtitle.text())
        self.assertIn('采购', login.customer_list.item(1).text())
        self.assertIn('管理员', login.customer_list.item(1).text())
        login.customer_list.setCurrentRow(1)
        if not login.customer_list.selectedItems():
            login.customer_list.item(1).setSelected(True)
        self.assertTrue(login.customer_submit.isEnabled())
        login.customer_submit.click()
        self.wait_until(lambda: self.dialog.client.account and not self.dialog.has_jobs())
        self.assertFalse(login.isVisible())
        submission = next(json.loads(r[3]) for r in self.service.requests if r[1].endswith('/login/submit'))
        self.assertEqual(submission, {'customerCode': 'CUST-A', 'subAccountId': 1201})
        self.assertIn('账号：', self.window.account_button.text())

    def test_expired_wechat_qr_can_be_refreshed_and_reloaded(self):
        self.dialog.open_login()
        login = self.dialog.login_dialog
        self.wait_until(lambda: login.isVisible and bool(login.qr_token))
        self.service.wechat_qr_state = 'EXPIRED'
        self.wait_until(lambda: not login.qr_token and login.qr_refresh_button.isVisible())
        self.assertIn('二维码已过期', login.status.text())
        self.assertIn('二维码已过期', login.qr_image_label.text())
        self.service.wechat_qr_state = 'WAITING'
        login.qr_refresh_button.click()
        self.wait_until(lambda: bool(login.qr_token) and not login.qr_image_label.pixmap().isNull()
                        and not login.qr_refresh_button.isVisible())
        self.assertIn('扫描二维码', login.status.text())

    def test_old_search_response_cannot_replace_the_new_search(self):
        release = threading.Event()
        original = self.dialog.catalog.search_results_page
        def search(keyword, page, stop, **kwargs):
            if keyword == 'old':
                release.wait(3)
                return {'items':[{'part':'C1','title':'Old','parameters':[]}],'page':1,'total':1,'pages':1}
            return original(keyword, page, stop, **kwargs)
        self.dialog.catalog.search_results_page = search
        self.dialog.search_input.setText('old')
        self.dialog.start_search()
        self.dialog.search_input.setText('C2040')
        self.dialog.start_search()
        self.wait_until(lambda: bool(self.dialog.search_items))
        release.set()
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertEqual([p['part'] for p in self.dialog.search_items], ['C2040'])

    def test_stop_keeps_completed_favorites_and_discards_late_pages(self):
        release = threading.Event()
        self.dialog.client.account = {'code':'OFFLINE','name':'Test'}
        def favorites(stop, progress):
            progress(1,[{'part':'C2040','title':'RP2040'}])
            release.wait(3)
            progress(2,[{'part':'C2','title':'Late'}])
            return []
        self.dialog.client.favorites = favorites
        self.dialog.set_mode('favorites')
        self.dialog.start_read()
        self.wait_until(lambda: bool(self.dialog.items))
        self.dialog.favorite_table.item(0, 0).setCheckState(Qt.Checked)
        self.dialog.stop_read()
        release.set()
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertEqual(list(self.dialog.items), ['C2040'])
        self.assertTrue(self.dialog.import_button.isEnabled())

    def test_logout_clears_account_favorites_but_keeps_download_queue(self):
        self.login()
        self.dialog.favorite_table.item(0, 0).setCheckState(Qt.Checked)
        self.dialog.import_selected()
        before = self.window.ids[:]
        old = self.dialog.client
        self.dialog.clear_session()
        self.wait_until(lambda: not self.dialog.has_jobs())
        self.assertEqual(self.dialog.items, {})
        self.assertIsNone(self.dialog.client.account)
        self.assertFalse(list(old.session.cookies))
        self.assertEqual(self.window.ids, before)

    def test_parent_close_waits_for_cancelled_requests_to_finish(self):
        started, release = threading.Event(), threading.Event()
        def search(keyword, page, stop, **kwargs):
            started.set()
            release.wait(3)
            return {'items':[], 'page':1,'pages':0,'total':0}
        self.dialog.catalog.search_results_page = search
        self.window.show()
        self.dialog.search_input.setText('C2040')
        self.dialog.start_search()
        self.wait_until(started.is_set)
        self.window.close()
        self.assertTrue(self.window.close_when_finished)
        self.assertTrue(self.dialog.has_jobs())
        release.set()
        self.wait_until(lambda: not self.dialog.has_jobs() and not self.window.isVisible())

    def test_persisted_session_restores_without_creating_another_login(self):
        with tempfile.TemporaryDirectory() as folder:
            vault = SessionVault(Path(folder)/'session.bin', domains=('127.0.0.1',))
            client = self.service.client()
            client.login_password('OFFLINE', 'fixture-password')
            vault.save(client, vault.generation)
            before = sum(r[1].endswith('/with-password') for r in self.service.requests)
            old = self.dialog
            old.close()
            self.dialog = FavoritesDialog(self.window, client_factory=self.service.client, vault=vault)
            self.window.favorites_dialog = self.dialog
            self.dialog.activity_finished.connect(self.window.store_activity_finished)
            self.dialog.set_mode('favorites')
            self.dialog.show()
            self.wait_until(lambda: bool(self.dialog.client.account) and bool(self.dialog.items) and not self.dialog.has_jobs())
            self.assertEqual(sum(r[1].endswith('/with-password') for r in self.service.requests), before)
            self.dialog.clear_session()
            self.wait_until(lambda: not self.dialog.has_jobs())
            self.assertFalse(vault.exists())

    def test_invalid_saved_session_is_cleared_and_login_is_available(self):
        with tempfile.TemporaryDirectory() as folder:
            vault = SessionVault(Path(folder)/'session.bin', domains=('127.0.0.1',))
            client = self.service.client()
            client.login_password('OFFLINE', 'fixture-password')
            vault.save(client, vault.generation)
            self.service.account_valid = False
            self.dialog.close()
            self.dialog = FavoritesDialog(self.window, client_factory=self.service.client, vault=vault)
            self.window.favorites_dialog = self.dialog
            self.dialog.show()
            self.wait_until(lambda: not self.dialog.has_jobs() and not vault.exists())
            self.assertIsNone(self.dialog.client.account)
            self.assertFalse(self.dialog.restoring)

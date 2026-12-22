"""Shopping regressions use synthetic cookies and a local server, never an account."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt, QUrl, QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from lcsc3d.core import app_logging as logs
from lcsc3d.services.store import (StoreClient, StoreError, SessionExpired, product_page, datasheet_url,
                                  commercial_data, purchase_availability, favorite_products)
from lcsc3d.services.commerce import (add_to_cart, add_cart_batch, CartItemRejected, cart_items, order_page,
                                     update_quantity, read_cart, read_cart_data, read_cart_list, create_cart,
                                     rename_cart, read_item_groups, create_item_group, rename_item_group,
                                     delete_item_group, move_to_group, move_to_cart, read_orders, CART_URL)
from lcsc3d.selftests.favorites_selftest import OfflineStore, fixture_store_record, fixture_identity
from lcsc3d.ui.commerce import QuantityInput, PriceTierBox
from lcsc3d.ui.favorites import FavoritesDialog
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.core.app_settings import Preferences
from qt_wait import wait_until


def page(record, **extra):
    return '<script id="__NEXT_DATA__">' + json.dumps({'props': {'pageProps': {'webData': {
        'productRecord': record, **extra}}}}) + '</script>'


class DatasheetTests(unittest.TestCase):
    def test_five_reported_public_parts(self):
        cases = json.loads((Path(__file__).parent / 'fixtures' / 'datasheets_241.json').read_text('utf-8'))
        for part, data in cases.items():
            with self.subTest(part=part):
                self.assertEqual(product_page(page(data['productRecord']), part)['datasheet'], data['expected'])

    def test_new_manufacturer_link_and_unrelated_certificates(self):
        record = {'productCode': 'C2861386', 'fileTypeVOList': [
            {'fileType': 'certification_data_property', 'detailVOList': [{'fileUrl': '/upload/public/pdf/rohs.pdf'}]},
            {'fileType': 'pdf_property', 'detailVOList': [{'linkAddress': 'https://www.ti.com/cn/lit/ds/symlink/tlv757p.pdf'}]}]}
        self.assertEqual(product_page(page(record), 'C2861386')['datasheet'],
                         'https://www.ti.com/cn/lit/ds/symlink/tlv757p.pdf')
        record['fileTypeVOList'].pop()
        self.assertEqual(product_page(page(record), 'C2861386')['datasheet'], '')

    def test_current_relative_file_legacy_and_invalid_candidates(self):
        data = {'productRecord': {'fileTypeVOList': [{'fileType': 'pdf_property', 'detailVOList': [
            None, {'linkAddress': 'javascript:alert(1)'}, {'fileUrl': '/upload/public/pdf/source/a.pdf'}]}]}}
        self.assertEqual(datasheet_url(data), 'https://atta.szlcsc.com/upload/public/pdf/source/a.pdf')
        for groups in (None, {}, [None], [{'fileType': 'pdf_property', 'detailVOList': 7}]):
            data['productRecord']['fileTypeVOList'] = groups
            data['pdfFileDetailVO'] = {'fileUrl': '//datasheet.lcsc.com/legacy.pdf'}
            self.assertEqual(datasheet_url(data), 'https://datasheet.lcsc.com/legacy.pdf')

    def test_eda_link_supplements_official_page_missing_pdf(self):
        client = StoreClient()
        official = page({'productCode': 'C1', 'productId': 123})
        catalog = dict(part='C1', model='', resources={}, datasheet='https://item.szlcsc.com/datasheet/part/123.html')
        with patch.object(client.session, 'request', return_value=(official, 'https://item.szlcsc.com/123.html')), \
                patch.object(client, '_catalog_search', return_value=[catalog]):
            product = client.product({'part': 'C1', 'product_id': '123'})
        self.assertEqual(product['datasheet'], catalog['datasheet'])
        self.assertTrue(product['details_complete'])


class CartApiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.env = patch.dict(os.environ, LOCALAPPDATA=self.folder.name)
        self.env.start(); self.addCleanup(self.env.stop)
        logs.configure_logging(version='2.4.1'); self.addCleanup(logs.close_logging)
        self.service = OfflineStore(); self.addCleanup(self.service.close)
        self.client = self.service.client()

    def test_quick_add_posts_product_units_once_and_rejects_invalid_quantity(self):
        product = {'part': 'C2040', 'min_quantity': 5}
        for quantity in (0, -1, 4, True, '5', 1000000000):
            with self.assertRaises(StoreError):
                add_to_cart(self.client, product, quantity)
        self.assertFalse(self.service.cart_adds)
        add_to_cart(self.client, product, 25)
        self.assertEqual(self.service.cart_adds, [{'productCode': ['C2040'], 'productNumber': ['25']}])
        self.service.cart_code = 500
        with self.assertRaises(StoreError):
            add_to_cart(self.client, product, 10)
        self.assertEqual(len(self.service.cart_adds), 2)
        self.service.cart_code = 401
        with self.assertRaises(SessionExpired):
            add_to_cart(self.client, product, 10)

    def test_purchase_increment_uses_ratio_and_converts_minimum_and_tiers_to_pieces(self):
        for step in (5, 50):
            with self.subTest(step=step):
                data = commercial_data({'minBuyNumber': 2, 'theRatio': step, 'convesionRatio': step,
                    'productMinEncapsulationNumber': 3000, 'productPriceList': [
                        {'startPurchasedNumber': 1, 'endPurchasedNumber': 9, 'productPrice': '0.125'},
                        {'startPurchasedNumber': 10, 'endPurchasedNumber': -1, 'productPrice': '0.10'}]})
                self.assertEqual((data['min_quantity'], data['quantity_step']), (2 * step, step))
                self.assertEqual([r['quantity'] for r in data['price_tiers']], [2 * step, 10 * step])
                self.assertEqual(data['price_tiers'][0]['end'], 9 * step)
                self.assertEqual(data['price_tiers'][0]['price'], '0.125')

    def test_invalid_increment_is_rejected_before_cart_write(self):
        with self.assertRaises(StoreError):
            add_to_cart(self.client, {'part': 'C2040', 'min_quantity': 5, 'quantity_step': 5}, 7)
        with self.assertRaises(StoreError):
            update_quantity(self.client, {'part': 'C2040', 'minimum': 10, 'quantity_step': 5}, 12)
        self.assertFalse(self.service.cart_adds or self.service.cart_updates)

    def test_transport_error_is_never_retried_and_logs_exclude_secret(self):
        with patch.object(self.client, '_json', side_effect=StoreError('SENSITIVE fixture')) as request:
            with self.assertRaises(StoreError):
                add_to_cart(self.client, {'part': 'C2040'}, 1)
            self.assertEqual(request.call_count, 1)
        data = (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8')
        self.assertIn('cart.add.failed', data)
        self.assertNotIn('SENSITIVE', data)

    def test_cart_list_handles_single_cart_shapes_and_falls_back_safely(self):
        cases = (
            ({'code': 200, 'result': [{'cartName': '我的购物车', 'isDefault': True, 'productCount': 2}]},
             [{'code': 'cookie-cart', 'name': '我的购物车', 'count': 2, 'is_default': True, 'remark': ''}]),
            ({'code': 200, 'result': {'cartList': [{'cartCode': 'cart-a', 'cartName': '默认', 'isDefault': True}]}},
             [{'code': 'cart-a', 'name': '默认', 'count': 0, 'is_default': True, 'remark': ''}]),
            ({'code': 200, 'result': {'cartCode': 'cart-b', 'cartName': '单购物车', 'productCount': 1}},
             [{'code': 'cart-b', 'name': '单购物车', 'count': 1, 'is_default': False, 'remark': ''}]),
            ({'code': 200, 'result': [{'unexpected': 1}], 'message': 'PRIVATE'},
             [{'code': 'cookie-cart', 'name': '购物车', 'count': 0, 'is_default': True, 'remark': ''}]),
            ({'code': 500, 'msg': 'PRIVATE'},
             [{'code': 'cookie-cart', 'name': '购物车', 'count': 0, 'is_default': True, 'remark': ''}]),
        )
        for payload, expected in cases:
            with self.subTest(payload=payload):
                with patch.object(self.client, '_json', return_value=payload), \
                        patch('lcsc3d.services.commerce.current_cart', return_value='cookie-cart'):
                    self.assertEqual(read_cart_list(self.client), expected)
        log = (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8')
        self.assertIn('cart.list_fallback', log)
        self.assertNotIn('PRIVATE', log)

    def test_multiple_carts_and_item_groups_round_trip(self):
        self.assertEqual([cart['code'] for cart in read_cart_list(self.client)], ['offline-cart'])
        created = create_cart(self.client, '实验购物车')
        self.assertEqual(created['name'], '实验购物车')
        rename_cart(self.client, created['code'], '量产购物车')
        self.assertEqual([cart['name'] for cart in read_cart_list(self.client)], ['默认购物车', '量产购物车'])
        with self.assertRaises(StoreError):
            create_cart(self.client, 'x')
        with self.assertRaises(StoreError):
            rename_cart(self.client, 'offline-cart', 'x')
        add_to_cart(self.client, {'part': 'C1'}, 5, cart_code=created['code'])
        add_to_cart(self.client, {'part': 'C2'}, 10, cart_code=created['code'])
        data = read_cart_data(self.client, cart_code=created['code'])
        self.assertEqual([row['part'] for row in data['rows']], ['C1', 'C2'])
        self.assertTrue(all(row['shop_car_id'] for row in data['rows']))
        create_item_group(self.client, created['code'], '主料')
        groups = read_item_groups(self.client, created['code'])['groups']
        self.assertEqual([group['name'] for group in groups], ['主料'])
        group_id = groups[0]['id']
        move_to_group(self.client, group_id, [data['rows'][0]])
        rows = read_cart_data(self.client, cart_code=created['code'])['rows']
        first = next(row for row in rows if row['part'] == 'C1')
        self.assertEqual((first['group_id'], first['group_name']), (group_id, '主料'))
        rename_item_group(self.client, group_id, '贴片料')
        groups = read_item_groups(self.client, created['code'])['groups']
        self.assertEqual(groups[0]['name'], '贴片料')
        second = next(row for row in rows if row['part'] == 'C2')
        with self.assertRaises(StoreError):
            move_to_cart(self.client, created['code'], created['code'], [second])
        move_to_cart(self.client, created['code'], 'offline-cart', [second])
        self.assertEqual([row['part'] for row in read_cart_data(self.client, cart_code='offline-cart')['rows']], ['C2'])
        delete_item_group(self.client, group_id, delete_items=False)
        rows = read_cart_data(self.client, cart_code=created['code'])['rows']
        self.assertFalse(read_item_groups(self.client, created['code'])['groups'])
        self.assertEqual(rows[0]['part'], 'C1')
        self.assertFalse(rows[0].get('group_name'))
        log = (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8')
        for event in ('cart.list_loaded', 'cart.created', 'cart.renamed', 'cart.item_groups_loaded',
                      'cart.item_group_created', 'cart.items_moved_to_group', 'cart.item_group_renamed',
                      'cart.items_moved_to_cart', 'cart.item_group_deleted'):
            self.assertIn(event, log)
        self.assertNotIn('实验购物车', log)
        self.assertNotIn('贴片料', log)

    def test_cart_groups_ratio_prices_and_overseas_are_preserved(self):
        row = dict(shopCarMapKey='0~123~RMB~CN', productCode='C2040', productModel='RP2040',
                   productNumber='2', convesionRatio='10', productConsultPrice='0.125', lineMoney='2.50', checked=True,
                   stockNumber='120')
        cart = {'rmbCnShoppingCart': {'currentlyProductList': [row]}, 'shoppingCartOverseaVO': {
            'digikeyProductList': [{**row, 'shopCarMapKey': '1~345', 'productCode': 'P1', 'isChecked': True}]}}
        rows = cart_items({'code': 200, 'result': {'shoppingCartVO': {'cartItemGroups': [cart]}, 'isCartItemGroup': True}})
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]['quantity'], rows[0]['price'], rows[0]['total']), (20, '0.125', '2.50'))
        self.assertEqual(rows[0]['stock'], 120)
        self.assertEqual(rows[1]['region'], 'overseas')
        self.assertEqual((rows[0]['minimum'], rows[0]['quantity_step']), (10, 10))
        unavailable = {**row, 'errStatus': 'cannot_buy'}
        blocked = cart_items({'code': 200, 'result': {'shoppingCartVO': {'rmbCnShoppingCart': {'currentlyProductList': [unavailable]}}}})[0]
        self.assertFalse(blocked['available'])
        with patch.object(self.client, '_json', return_value={'code': 200}) as request:
            update_quantity(self.client, rows[0], 50)
            self.assertEqual(request.call_args.kwargs['form']['productNumber'], '5')

    def test_order_list_uses_customer_order_list_and_rejects_truncated_pages(self):
        self.client.session.request('https://www.szlcsc.com/cas/login')
        result = read_orders(self.client)
        self.assertEqual(result['items'][0]['code'], 'TEST-20261013')
        self.assertEqual(result['items'][0]['status'], '待处理')
        self.assertEqual(result['items'][0]['payment'], '待付款')
        self.assertIn('RP2040', result['items'][0]['summary'])
        self.assertNotIn('linkMan', result['items'][0])
        with self.assertRaises(StoreError):
            order_page({'code': 200, 'result': {'page': {'currPage': 1, 'pageRow': 20, 'totalRow': 2}, 'customerOrderList': []}}, 1)

    def batch(self, parts=('C20618009', 'C5832372', 'C2040')):
        self.client.session.request('https://www.szlcsc.com/cas/login')
        return add_cart_batch(self.client, [({'part': part}, 1) for part in parts])

    def test_business_rejection_continues_and_logs_per_item_without_response_secrets(self):
        self.service.cart_replies['C20618009'] = {'code': 402, 'msg': '商品已下架 PRIVATE_RESPONSE_ABC 13812345678'}
        result = self.batch(('C20618009', 'C5832372'))
        self.assertEqual([row['status'] for row in result['items']], ['rejected', 'added'])
        self.assertEqual(result['items'][0]['reason'], 'unavailable')
        self.assertEqual(result['items'][0]['service_code'], 402)
        self.assertTrue(all(row['request_attempted'] for row in result['items']))
        self.assertEqual([row['productCode'][0] for row in self.service.cart_adds], ['C20618009', 'C5832372'])
        self.assertEqual([row['productCode'] for row in self.service.cart_rows], ['C5832372'])
        log = (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8')
        self.assertIn('cart.response_rejected', log)
        self.assertIn('"commerce_reason": "unavailable"', log)
        self.assertIn('"disposition": "added"', log)
        self.assertNotIn('PRIVATE_RESPONSE_ABC', log)
        self.assertNotIn('13812345678', log)
        from lcsc3d.services.log_support import package_logs, clear_logs
        from zipfile import ZipFile
        with ZipFile(package_logs()['path']) as archive:
            bundled = archive.read('logs/LCSC3D.log').decode('utf-8')
            self.assertIn('cart.batch_completed', bundled)
            self.assertNotIn('PRIVATE_RESPONSE_ABC', bundled)
        self.assertFalse(clear_logs()['failures'])
        self.assertTrue(logs.log_event('INFO', 'verification.cart_after_clear'))
        self.assertIn('verification.cart_after_clear', (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8'))

    def test_unknown_402_reason_is_not_mislabeled_as_discontinued(self):
        self.service.cart_replies['C20618009'] = {'code': 402, 'msg': 'unrecognized PRIVATE_REASON'}
        result = self.batch(('C20618009', 'C5832372'))
        self.assertEqual(result['items'][0]['reason'], 'store_rejected')
        self.assertEqual(result['items'][1]['status'], 'added')
        self.assertNotIn('PRIVATE_REASON', json.dumps(result))

    def test_uncertain_server_failure_stops_without_replaying_success(self):
        self.service.cart_replies['C5832372'] = {'code': 500, 'msg': 'fixture'}
        result = self.batch()
        self.assertEqual([row['status'] for row in result['items']], ['added', 'unconfirmed', 'not_sent'])
        self.assertEqual(len(self.service.cart_adds), 2)
        self.assertEqual(result['stop_reason'], 'previous_unconfirmed')
        self.assertFalse(result['items'][2]['request_attempted'])

    def test_expired_login_preserves_success_and_stops_rest(self):
        self.service.cart_replies['C5832372'] = {'code': 401}
        result = self.batch()
        self.assertTrue(result['session_expired'])
        self.assertEqual([row['status'] for row in result['items']], ['added', 'rejected', 'not_sent'])
        self.assertEqual(len(self.service.cart_adds), 2)

    def test_preflight_failure_has_no_add_requests_and_records_unsent_items(self):
        self.client.account_info = lambda stop: (_ for _ in ()).throw(StoreError('verify unavailable'))
        result = add_cart_batch(self.client, [({'part': 'C1'}, 1), ({'part': 'C2'}, 1)])
        self.assertEqual([row['status'] for row in result['items']], ['not_sent', 'not_sent'])
        self.assertFalse(self.service.cart_adds)
        self.assertEqual(result['stop_reason'], 'account_check_failed')

    def test_stopped_sale_preflight_does_not_block_next_item_or_reject_stock_only(self):
        self.client.session.request('https://www.szlcsc.com/cas/login')
        unavailable = purchase_availability({'productCycle': 'sold_out', 'productStockStatus': 'no'})
        self.assertEqual(unavailable, {'purchase_status': 'unavailable'})
        raw = {'productCode': 'C20618009', 'productCycle': 'sold_out', 'productStockStatus': 'no'}
        self.assertEqual(product_page(page(raw), 'C20618009')['purchase_status'], 'unavailable')
        favorites, _, _ = favorite_products({'code': 200, 'result': {'page': {
            'currPage': 1, 'pageRow': 100, 'totalRow': 1, 'dataList': [raw]}}}, 1)
        self.assertEqual(favorites[0]['purchase_status'], 'unavailable')
        self.assertNotEqual(purchase_availability({'stockNumber': 0}), unavailable)
        self.assertNotEqual(purchase_availability({'productCycle': 'sold_out', 'productStockStatus': 'no',
                            'usableTransitNum': 100, 'isDisplayUsableTransitNum': True}), unavailable)
        result = add_cart_batch(self.client, [({'part': 'C20618009', **unavailable}, 1), ({'part': 'C5832372'}, 1)])
        self.assertEqual([row['status'] for row in result['items']], ['rejected', 'added'])
        self.assertFalse(result['items'][0]['request_attempted'])
        self.assertEqual(len(self.service.cart_adds), 1)

    def test_unexpected_exception_and_partial_response_keep_previous_success(self):
        self.client.session.request('https://www.szlcsc.com/cas/login')
        rows = [({'part': 'C1'}, 1), ({'part': 'C2'}, 1), ({'part': 'C3'}, 1)]
        with patch('lcsc3d.services.commerce.add_to_cart', side_effect=[{}, RuntimeError('SECRET')]) as add:
            result = add_cart_batch(self.client, rows)
        self.assertEqual(add.call_count, 2)
        self.assertEqual([row['status'] for row in result['items']], ['added', 'unconfirmed', 'not_sent'])
        self.assertNotIn('SECRET', json.dumps(result))
        self.service.cart_replies['C2'] = {'code': 200, 'result': {'hkAddFail': True}}
        result = add_cart_batch(self.client, rows)
        self.assertEqual([row['status'] for row in result['items']], ['added', 'unconfirmed', 'not_sent'])

    def test_cancel_records_completed_and_unsent_rows_without_more_requests(self):
        from lcsc3d.core.errors import Cancelled
        self.client.session.request('https://www.szlcsc.com/cas/login')
        stop = threading.Event()
        def added(*args, **kwargs):
            stop.set(); return {}
        with patch('lcsc3d.services.commerce.add_to_cart', side_effect=added) as add:
            with self.assertRaises(Cancelled):
                add_cart_batch(self.client, [({'part': 'C1'}, 1), ({'part': 'C2'}, 1)], cancelled=stop)
        self.assertEqual(add.call_count, 1)
        log = (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8')
        self.assertIn('"disposition": "not_sent"', log)
        self.assertIn('"stop_reason": "cancelled"', log)

    def test_rules_lookup_failure_skips_that_item_and_continues_known_rules(self):
        self.client.session.request('https://www.szlcsc.com/cas/login')
        with patch.object(self.client, 'product', side_effect=StoreError('PRIVATE_LOOKUP')):
            result = add_cart_batch(self.client, [({'part': 'C1'}, 1),
                ({'part': 'C2', 'min_quantity': 5, 'quantity_step': 5}, 5)])
        self.assertEqual([row['status'] for row in result['items']], ['not_sent', 'added'])
        self.assertEqual([r['productCode'][0] for r in self.service.cart_adds], ['C2'])
        self.assertEqual(result['items'][0]['reason'], 'rules_unavailable')
        self.assertNotIn('PRIVATE_LOOKUP', json.dumps(result))

    def test_cancel_during_rule_lookup_never_reports_a_cart_request(self):
        from lcsc3d.core.errors import Cancelled
        self.client.session.request('https://www.szlcsc.com/cas/login')
        with patch.object(self.client, 'product', side_effect=Cancelled()):
            with self.assertRaises(Cancelled):
                add_cart_batch(self.client, [({'part': 'C1'}, 1), ({'part': 'C2'}, 1)])
        entries = [json.loads(line) for line in (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8').splitlines() if line]
        items = [row for row in entries if row['event'] == 'cart.batch_item']
        self.assertEqual([row['disposition'] for row in items], ['not_sent', 'not_sent'])
        self.assertTrue(all(not row['request_attempted'] for row in items))
        self.assertFalse(self.service.cart_adds)


class CommerceUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        env = patch.dict(os.environ, LOCALAPPDATA=self.folder.name)
        env.start(); self.addCleanup(env.stop); self.addCleanup(logs.close_logging)
        theme_manager().applied = False
        theme_manager().apply(Preferences())
        self.service = OfflineStore(); self.addCleanup(self.service.close)
        self.client = self.service.client()
        self.client.session.request('https://www.szlcsc.com/cas/login')
        self.client.account = self.client.account_info()
        self.dialog = FavoritesDialog(client_factory=lambda: self.client, vault=False)
        self.dialog.request_detail = lambda product: None
        self.dialog.show(); self.addCleanup(self.close)

    def close(self):
        self.dialog.shutdown(); self.dialog.close()
        self.wait(lambda: not self.dialog.has_jobs())
        self.dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def wait(self, condition, timeout=60):
        wait_until(condition, timeout=timeout, message=lambda: f'cart_loading={self.dialog.cart_loading}, '
                   f'has_jobs={self.dialog.has_jobs()}, status={self.dialog.status.text()!r}')
        self.assertTrue(condition())

    def products(self):
        rows = [dict(part='C1', title='One', min_quantity=5, details_complete=True),
                dict(part='C2', title='Two', details_complete=True)]
        for product in rows:
            self.dialog.append_row(self.dialog.search_table, product)
        return rows

    def test_search_price_refresh_is_read_only_and_clears_to_unknown(self):
        table = self.dialog.search_table
        product = dict(part='C1', title='One', min_quantity=1, quantity_step=1, details_complete=True,
                       price_tiers=[{'quantity': 1, 'end': None, 'price': '0.125'}])
        self.dialog.append_row(table, product)
        table.selectRow(0)
        self.assertIsNone(table.cellWidget(0, 5))
        self.assertEqual(table.item(0, 5).text(), '¥0.125')
        self.dialog.detail_loaded(dict(product, price_tiers=[]))
        self.assertIsNone(table.cellWidget(0, 5))
        self.assertEqual(table.item(0, 5).text(), '—')

    def test_cart_quantity_column_shows_read_only_stock(self):
        self.dialog.add_cart_products([dict(part='C2040', purchase_quantity=5)])
        self.wait(lambda: not self.dialog.cart_busy)
        self.dialog.tabs.setCurrentIndex(2)
        self.wait(lambda: self.dialog.cart_panel.loaded)
        panel = self.dialog.cart_panel
        self.assertIsNone(panel.table.cellWidget(0, panel.table.stock_column))
        self.assertEqual(panel.table.item(0, panel.table.stock_column).text(), '4,321')
        self.assertEqual(panel.table.item(0, panel.table.quantity_column if hasattr(panel.table, 'quantity_column') else 6).text(), '4,321')
        self.assertEqual(panel.table.horizontalHeaderItem(panel.table.stock_column).text(), '库存')
        self.assertEqual(panel.table.horizontalHeaderItem(1).text(), '商品编号')
        self.assertEqual(panel.table.item(0, 1).text(), 'C2040')
        self.assertEqual(int(panel.table.item(0, 1).textAlignment()) & int(Qt.AlignHorizontal_Mask), int(Qt.AlignHCenter))
        refresh_before = len([r for r in self.service.requests if r[1] == '/cart/display'])
        panel.refresh.click()
        self.wait(lambda: not self.dialog.cart_loading and not self.dialog.cart_mutating)
        self.assertGreater(len([r for r in self.service.requests if r[1] == '/cart/display']), refresh_before)
        self.assertFalse(self.service.cart_updates)

    def test_favorite_detail_refreshes_stock_price_and_status(self):
        product = dict(part='C1', title='One', product_id='1')
        self.dialog.items['C1'] = product
        table = self.dialog.favorite_table
        self.dialog.append_row(table, product)
        self.assertEqual(table.item(0, table.stock_column).text(), '—')
        self.assertEqual(table.item(0, table.price_column).text(), '—')
        self.assertEqual(table.item(0, table.status_column).text(), '—')
        self.dialog.tabs.setCurrentIndex(1)
        table.selectRow(0)
        self.dialog.detail_loaded(dict(product, stock=77, purchase_status='available',
                                       price_tiers=[{'quantity': 1, 'end': None, 'price': '0.25'}]))
        self.assertEqual(table.item(0, table.stock_column).text(), '77')
        self.assertEqual(table.item(0, table.price_column).text(), '¥0.25')
        self.assertEqual(table.item(0, table.status_column).text(), '在售')
        self.assertIsNone(table.cellWidget(0, table.stock_column))

    def test_favorite_filter_restores_details_of_the_current_visible_row(self):
        product = dict(part='C1', title='One', details_complete=True)
        self.dialog.items['C1'] = product
        self.dialog.append_row(self.dialog.favorite_table, product)
        self.dialog.tabs.setCurrentIndex(1)
        self.dialog.favorite_table.selectRow(0)
        self.assertEqual(self.dialog.current_product['part'], 'C1')
        self.dialog.filter_input.setText('no match')
        self.assertIsNone(self.dialog.current_product)
        self.dialog.filter_input.clear()
        self.assertEqual(self.dialog.favorite_table.currentRow(), 0)
        self.assertEqual(self.dialog.current_product['part'], 'C1')

    def test_context_menus_release_actions_after_dismissal(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMenu
        self.products()
        table = self.dialog.search_table
        self.app.processEvents()
        position = table.visualItemRect(table.item(0, 1)).center()
        create = self.dialog.make_product_menu
        def dismiss(*args):
            menu = create(*args)
            QTimer.singleShot(0, menu.close)
            return menu
        with patch.object(self.dialog, 'make_product_menu', side_effect=dismiss):
            for _ in range(20):
                self.dialog.product_context_menu(table, position)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(table.findChildren(QMenu))

    def test_numeric_columns_are_centered_and_action_bars_share_layout(self):
        from PySide6.QtWidgets import QTableWidgetItem
        product = dict(part='C1', title='One', min_quantity=1, quantity_step=5, stock=123,
                       details_complete=True,
                       price_tiers=[{'quantity': 1, 'end': None, 'price': '0.125'}])
        self.dialog.append_row(self.dialog.search_table, product)
        self.dialog.append_row(self.dialog.favorite_table, product)

        def centered(table, row, column):
            item = table.item(row, column)
            return int(item.textAlignment()) & int(Qt.AlignHorizontal_Mask) == int(Qt.AlignHCenter)

        def centered_header(table, column):
            item = table.horizontalHeaderItem(column)
            return int(item.textAlignment()) & int(Qt.AlignHorizontal_Mask) == int(Qt.AlignHCenter)

        search = self.dialog.search_table
        favorite = self.dialog.favorite_table
        for table in (search, favorite):
            self.assertFalse(hasattr(table, 'quantity_column'))
            self.assertFalse(hasattr(table, 'step_column'))
            self.assertIsNone(table.cellWidget(0, table.price_column))
            self.assertIsNone(table.cellWidget(0, table.stock_column))
            self.assertIsNone(table.cellWidget(0, table.status_column))
            self.assertEqual(table.item(0, table.stock_column).text(), '123')
            self.assertEqual(table.item(0, table.price_column).text(), '¥0.125')
            self.assertEqual(table.horizontalHeaderItem(1).text(), '商品编号')
            self.assertEqual(table.horizontalHeaderItem(table.stock_column).text(), '库存')
            for column in (1, 5, 6, 7):
                self.assertTrue(centered_header(table, column))
                self.assertTrue(centered(table, 0, column))
            headers = [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
            self.assertNotIn('数量', headers)
            self.assertNotIn('递增量', headers)
            self.assertNotIn('小计', headers)
            self.assertNotIn('单价 / 梯度', headers)

        rows = [dict(key='1', part='C1', title='One', package='', image='', status='现货',
                     checked=False, price='1.25', total='2.50', quantity=2, minimum=1,
                     quantity_step=1, stock=456, currency='¥')]
        panel = self.dialog.cart_panel
        panel.show_rows(rows)
        table = panel.table
        for column in (1, 5, 6, 7):
            self.assertTrue(centered_header(table, column))
            self.assertTrue(centered(table, 0, column))
        self.assertIsNone(table.cellWidget(0, table.stock_column))
        self.assertEqual(table.item(0, table.stock_column).text(), '456')
        self.assertEqual(table.horizontalHeaderItem(1).text(), '商品编号')
        self.assertEqual(table.horizontalHeaderItem(table.stock_column).text(), '库存')
        cart_headers = [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
        self.assertNotIn('小计', cart_headers)
        self.assertNotIn('递增量', cart_headers)

        fav_bar = self.dialog.product_actions
        cart_bar = panel.action_bar
        fav_layout, cart_layout = fav_bar.layout(), cart_bar.layout()
        self.assertEqual(fav_bar.objectName(), cart_bar.objectName())
        self.assertEqual(fav_layout.spacing(), cart_layout.spacing())
        self.assertEqual(self.dialog.select_button.text(), panel.select.text())
        self.assertEqual(self.dialog.count.objectName(), panel.summary.objectName())
        self.assertEqual(self.dialog.import_button.objectName(), panel.download.objectName())
        self.assertEqual(self.dialog.import_button.objectName(), 'primary')
        self.assertIs(fav_layout.itemAt(fav_layout.count() - 1).widget(), self.dialog.import_button)
        self.assertIs(cart_layout.itemAt(cart_layout.count() - 1).widget(), panel.download)
        self.assertIs(fav_layout.itemAt(1).widget(), self.dialog.count)
        self.assertIs(cart_layout.itemAt(1).widget(), panel.summary)
        self.assertIn('Ctrl / Shift 多选', panel.summary.text())
        self.assertEqual(self.dialog.favorite_remove_button.property('variant'), panel.remove.property('variant'))
        self.dialog.resize(1200, 800)
        panel.resize(1000, 500)
        panel.show()
        self.app.processEvents()
        buttons = (self.dialog.select_button, self.dialog.preview_button, self.dialog.favorite_remove_button,
                   self.dialog.cart_button, self.dialog.import_button, panel.select, panel.remove,
                   panel.open_cart, panel.download)
        self.assertEqual(len({button.sizeHint().height() for button in buttons}), 1)

    def test_cart_panel_switches_carts_and_filters_groups_without_management_buttons(self):
        self.service.carts.append({'cartCode': 'cart-2', 'cartName': '实验采购', 'isDefault': False, 'remark': ''})
        self.service.extra_cart_rows['cart-2'] = []
        self.dialog.add_cart_products([dict(part='C1', purchase_quantity=5),
                                       dict(part='C2', purchase_quantity=10)])
        self.wait(lambda: not self.dialog.cart_busy)
        rows = read_cart_data(self.client, cart_code='offline-cart')['rows']
        create_item_group(self.client, 'offline-cart', '主料')
        group = read_item_groups(self.client, 'offline-cart')['groups'][0]
        move_to_group(self.client, group['id'], [rows[0]])
        self.dialog.tabs.setCurrentIndex(2)
        self.wait(lambda: self.dialog.cart_panel.loaded)
        panel = self.dialog.cart_panel
        for removed in ('new_cart_button', 'rename_cart_button', 'new_group_button',
                        'move_group_button', 'manage_group_button', 'prompt_bar', 'hint'):
            self.assertFalse(hasattr(panel, removed), removed)
        self.app.processEvents()
        self.assertEqual(panel.cart_combo.width(), panel.group_combo.width())
        self.assertLessEqual(panel.cart_combo.width(), 200)
        self.assertEqual(panel.cart_combo.geometry().y(), panel.group_combo.geometry().y())
        self.assertEqual(panel.cart_label.geometry().y(), panel.cart_combo.geometry().y())
        self.assertGreater(panel.group_label.geometry().x(), panel.cart_combo.geometry().right())
        self.assertGreater(panel.refresh.geometry().x(), panel.group_combo.geometry().right())
        self.assertGreaterEqual(panel.refresh.geometry().y(), 0)
        self.assertEqual(panel.cart_combo.count(), 2)
        self.assertEqual(panel.group_combo.count(), 3)
        index = panel.cart_combo.findData('cart-2')
        panel.cart_combo.setCurrentIndex(index)
        panel._cart_activated(index)
        self.wait(lambda: self.dialog.cart_code == 'cart-2' and not self.dialog.cart_loading and panel.loaded)
        self.assertEqual(panel.table.rowCount(), 0)
        self.assertEqual(panel.current_cart()['name'], '实验采购')
        index = panel.cart_combo.findData('offline-cart')
        panel.cart_combo.setCurrentIndex(index)
        panel._cart_activated(index)
        self.wait(lambda: self.dialog.cart_code == 'offline-cart' and not self.dialog.cart_loading and panel.loaded)
        self.assertEqual(panel.table.rowCount(), 2)
        index = panel.group_combo.findData('group:' + group['id'])
        self.assertGreaterEqual(index, 0)
        panel.group_combo.setCurrentIndex(index)
        self.app.processEvents()
        self.assertEqual(panel.table.rowCount(), 1)
        self.assertEqual(panel.table.item(0, 1).text(), 'C1')
        index = panel.group_combo.findData('all')
        panel.group_combo.setCurrentIndex(index)
        self.app.processEvents()
        self.assertEqual(panel.table.rowCount(), 2)

    def test_cart_selection_supports_ctrl_and_shift_checks(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QAbstractItemView
        from lcsc3d.ui.commerce import CartPanel
        rows = [dict(key=str(i), part=f'C{i + 1}', title='Part', package='', image='', status='',
                     checked=False, price='1.00', total='1.00', quantity=1, minimum=1, currency='¥')
                for i in range(4)]
        panel = CartPanel(self.dialog)
        panel.resize(900, 400)
        panel.show()
        panel.show_rows(rows)
        self.app.processEvents()
        table = panel.table

        def click(row, modifier):
            point = table.visualItemRect(table.item(row, 2)).center()
            QTest.mouseClick(table.viewport(), Qt.LeftButton, modifier, point)
            self.app.processEvents()

        click(3, Qt.NoModifier)
        self.assertEqual(panel.selected_rows(), [rows[3]])
        self.assertTrue(table.is_checked(3))
        self.assertTrue(panel.download.isEnabled())
        self.assertIn('已选 1 项', panel.summary.text())
        table.clearSelection()
        self.app.processEvents()
        self.assertEqual(panel.selected_rows(), [])
        click(0, Qt.ControlModifier)
        self.assertEqual(panel.selected_rows(), [rows[0]])
        click(2, Qt.ShiftModifier)
        self.assertEqual(panel.selected_rows(), rows[:3])
        click(1, Qt.ControlModifier)
        self.assertEqual([row['key'] for row in panel.selected_rows()], ['0', '2'])
        self.assertEqual(table.horizontalHeaderItem(0).text(), '')
        self.assertEqual(table.selectionMode(), QAbstractItemView.ExtendedSelection)
        self.assertIn('勾选首列可多选', panel.summary.text())
        panel.close(); panel.deleteLater()

    def test_cart_checkbox_cells_toggle_independently_without_modifiers(self):
        from PySide6.QtTest import QTest
        from lcsc3d.ui.commerce import CartPanel
        rows = [dict(key=str(i), part=f'C{i + 1}', title='Part', package='', image='', status='',
                     checked=False, price='1.00', total='1.00', quantity=1, minimum=1, currency='¥')
                for i in range(4)]
        panel = CartPanel(self.dialog)
        panel.resize(900, 400)
        panel.show()
        panel.show_rows(rows)
        self.app.processEvents()
        table = panel.table

        def click_checkbox(row, modifier=Qt.NoModifier):
            point = table.visualItemRect(table.item(row, 0)).center()
            QTest.mouseClick(table.viewport(), Qt.LeftButton, modifier, point)
            self.app.processEvents()

        click_checkbox(0)
        self.assertEqual([row['key'] for row in panel.selected_rows()], ['0'])
        click_checkbox(2)
        self.assertEqual([row['key'] for row in panel.selected_rows()], ['0', '2'])
        click_checkbox(1, Qt.ControlModifier)
        self.assertEqual([row['key'] for row in panel.selected_rows()], ['0', '1', '2'])
        click_checkbox(2, Qt.ShiftModifier)
        self.assertEqual([row['key'] for row in panel.selected_rows()], ['0', '1'])
        click_checkbox(0)
        self.assertEqual([row['key'] for row in panel.selected_rows()], ['1'])
        self.assertTrue(table.is_checked(1))
        self.assertFalse(table.is_checked(0))
        self.assertIn('已选 1 项', panel.summary.text())
        panel.close(); panel.deleteLater()

    def test_cart_bulk_selection_updates_total_once_and_keeps_quantities(self):
        from lcsc3d.ui.commerce import CartPanel
        rows = [dict(key=str(i), part=f'C{i + 1}', title='Part', package='', image='', status='',
                     checked=False, price='1.25', total='2.50', quantity=2, minimum=1,
                     currency='¥', stock=321)
                for i in range(200)]
        panel = CartPanel(self.dialog)
        panel.show_rows(rows)
        with patch.object(panel, 'update_summary', wraps=panel.update_summary) as summary:
            panel.toggle_selection()
            self.assertEqual(len(panel.selected_rows()), 200)
            self.assertNotIn('500.00', panel.summary.text())
            self.assertEqual(summary.call_count, 1)
            panel.toggle_selection()
            self.assertEqual(panel.selected_rows(), [])
            self.assertEqual(summary.call_count, 2)
        self.assertTrue(all(panel.table.cellWidget(i, 6) is None for i in range(200)))
        self.assertTrue(all(panel.table.item(i, 6).text() == '321' for i in range(200)))

    def test_batch_favorite_expiration_clears_session_and_stops_remaining_writes(self):
        products = [dict(part=f'C{i}', title=str(i), product_id=str(i)) for i in range(1, 4)]
        self.client.account = {'name': 'OFFLINE'}
        with patch.object(self.client, 'add_favorite', side_effect=[
                {'product': products[0], 'added': True}, SessionExpired('商城登录已失效，请重新登录。')]) as add:
            self.dialog.collect_products(products)
            self.wait(lambda: not self.dialog.collecting and not self.dialog.has_jobs())
            self.assertEqual(add.call_count, 2)
        self.assertIsNone(self.dialog.client.account)
        self.assertFalse(self.dialog.items)
        self.assertIn('收藏完成 1 项', self.dialog.status.source_text())
        self.assertIn('重新登录', self.dialog.status.source_text())

    def test_search_and_favorite_rows_share_read_only_commerce_columns(self):
        rows = [dict(part='C1', title='One', min_quantity=5, quantity_step=5, stock=999,
                     purchase_status='available', details_complete=True,
                     price_tiers=[{'quantity': 5, 'end': 45, 'price': '1.2345'},
                                  {'quantity': 50, 'end': None, 'price': '0.99'}])]
        table = self.dialog.search_table
        self.dialog.append_row(table, rows[0])
        self.dialog.append_row(self.dialog.favorite_table, rows[0])
        for target in (table, self.dialog.favorite_table):
            self.assertFalse(hasattr(target, 'quantity_column'))
            self.assertFalse(hasattr(target, 'step_column'))
            self.assertIsNone(target.cellWidget(0, target.price_column))
            self.assertIsNone(target.cellWidget(0, target.stock_column))
            self.assertIsNone(target.cellWidget(0, target.status_column))
            self.assertEqual(target.item(0, target.price_column).text(), '¥1.2345')
            self.assertEqual(target.item(0, target.stock_column).text(), '999')
            self.assertEqual(target.item(0, target.status_column).text(), '在售')
        self.assertEqual(self.dialog.purchase_quantities['C1'], 5)
        self.dialog.make_product_menu(rows, table).actions()[2].trigger()
        self.wait(lambda: not self.dialog.cart_busy)
        self.assertEqual(self.service.cart_adds[0]['productNumber'], ['5'])

    def test_cart_increment_saves_physical_quantity_as_pack_count(self):
        self.service.cart_steps['C2040'] = 5
        add_to_cart(self.client, {'part': 'C2040'}, 10)
        self.dialog.tabs.setCurrentIndex(2)
        self.wait(lambda: self.dialog.cart_panel.loaded)
        panel = self.dialog.cart_panel
        self.assertEqual(panel.table.item(0, panel.table.stock_column).text(), '4,321')
        self.assertIsNone(panel.table.cellWidget(0, panel.table.stock_column))
        self.assertIsNone(panel.table.cellWidget(0, panel.table.price_column))
        self.assertIsNone(panel.table.cellWidget(0, panel.table.status_column))
        self.assertEqual(panel.table.item(0, panel.table.price_column).text(), '¥0.5')
        self.assertEqual(panel.table.item(0, panel.table.status_column).text(), '现货')
        self.assertEqual(int(panel.table.item(0, 1).textAlignment()) & int(Qt.AlignHorizontal_Mask), int(Qt.AlignHCenter))
        self.assertFalse(self.service.cart_updates)

    def test_quantity_upper_bound_is_a_valid_multiple_and_price_can_be_unknown(self):
        spin = QuantityInput(1, 100, step=50)
        self.assertEqual(spin.value(), 100)
        spin.lineEdit().setText('999999999'); spin.interpretText()
        self.assertEqual(spin.value() % 50, 0)
        self.assertLessEqual(spin.value(), 999999999)
        price = PriceTierBox({'price_tiers': [{'quantity': 10, 'end': 20, 'price': '0.01'}]})
        price.set_quantity(25)
        self.assertEqual(price.currentIndex(), -1)

    def test_existing_cart_quantity_is_displayed_exactly_until_edited(self):
        spin = QuantityInput(7, 10, step=5, preserve_initial=True)
        self.assertEqual(spin.value(), 7)
        spin.stepUp()
        self.assertEqual(spin.value(), 10)
        spin.stepDown()
        self.assertEqual(spin.value(), 10)

    def test_right_click_adds_default_order_quantities_without_page_or_dialog(self):
        from lcsc3d.ui.webview_host import WebViewWidget
        products = self.products(); table = self.dialog.search_table
        for row in range(2):
            table.item(row, 0).setCheckState(Qt.Checked)
        menu = self.dialog.make_product_menu(self.dialog.context_products(table, 0), table)
        menu.actions()[2].trigger(); menu.actions()[2].trigger()
        self.wait(lambda: not self.dialog.cart_busy)
        self.assertEqual([r['productNumber'][0] for r in self.service.cart_adds], ['5', '1'])
        self.assertEqual(self.dialog.tabs.currentIndex(), 0)
        self.assertFalse(self.dialog.findChildren(WebViewWidget))
        self.assertFalse(hasattr(self.dialog, 'cart_dialog'))

    def test_stored_quantities_survive_page_changes_and_sync_favorites(self):
        rows = self.products(); table = self.dialog.search_table
        self.dialog.set_purchase_quantity('C1', 30)
        table.setRowCount(0)
        self.dialog.append_row(table, rows[0])
        self.dialog.append_row(self.dialog.favorite_table, rows[0])
        favorite = self.dialog.favorite_table
        self.assertIsNone(favorite.cellWidget(0, favorite.stock_column))
        self.assertEqual(self.dialog.purchase_quantities['C1'], 30)
        self.dialog.set_purchase_quantity('C1', 50)
        self.assertEqual(self.dialog.purchase_quantities['C1'], 50)
        self.assertEqual(table.cellWidget(0, table.price_column), None)
        self.assertEqual(self.dialog.context_products(table, 0)[0]['part'], 'C1')

    def test_partial_add_stops_without_replaying_prior_rows(self):
        rows = self.products() + [dict(part='C3', title='Three')]
        with patch('lcsc3d.services.commerce.add_to_cart', side_effect=[{'product': rows[0]}, StoreError('fixture failure')]) as add:
            self.dialog.add_cart_products(rows)
            self.wait(lambda: not self.dialog.cart_busy)
        self.assertEqual(add.call_count, 2)
        self.assertIn('成功 1 项；失败 0 项；未确认 1 项；未发送 1 项', self.dialog.status.text())

    def test_two_checked_favorites_continue_after_402_and_show_exact_results(self):
        rows = [dict(part='C20618009', title='Unavailable'), dict(part='C5832372', title='Available')]
        table = self.dialog.favorite_table
        self.dialog.items = {product['part']: product for product in rows}
        self.dialog.tabs.setCurrentIndex(1)
        for index, product in enumerate(rows):
            self.dialog.append_row(table, product)
            table.item(index, 0).setCheckState(Qt.Checked)
        self.service.cart_replies['C20618009'] = {'code': 402, 'msg': '商品已停售'}
        with patch('lcsc3d.ui.commerce_actions.notify') as notice:
            self.dialog.add_cart_products(self.dialog.selected_items())
            self.wait(lambda: not self.dialog.cart_busy)
        self.assertIn('成功 1 项；失败 1 项；未确认 0 项；未发送 0 项', self.dialog.status.text())
        self.assertIn('C20618009', self.dialog.status.text())
        details = notice.call_args.kwargs['details']
        self.assertIn('C20618009 × 1：失败', details)
        self.assertIn('C5832372 × 1：成功', details)
        self.assertIn('402', details)
        self.assertEqual(table.item(0, 0).checkState(), Qt.Checked)
        self.assertEqual(table.item(1, 0).checkState(), Qt.Unchecked)
        self.assertIn('已停售', table.item(0, 2).text())
        self.dialog.add_cart_products(self.dialog.selected_items())
        self.wait(lambda: not self.dialog.cart_busy)
        self.assertEqual([r['productCode'][0] for r in self.service.cart_adds].count('C5832372'), 1)

    def test_stopped_sale_is_visible_and_preflight_still_allows_other_products(self):
        product = dict(part='C20618009', title='Model', purchase_status='unavailable')
        self.dialog.append_row(self.dialog.search_table, product)
        self.assertIn('已停售', self.dialog.search_table.item(0, 2).text())
        self.dialog.add_cart_products([product, {'part': 'C5832372'}])
        self.wait(lambda: not self.dialog.cart_busy)
        self.assertEqual([r['productCode'][0] for r in self.service.cart_adds], ['C5832372'])

    def test_expired_mid_batch_clears_session_and_keeps_result_counts(self):
        self.service.cart_replies['C2'] = {'code': 401}
        self.dialog.add_cart_products([{'part': 'C1'}, {'part': 'C2'}, {'part': 'C3'}])
        self.wait(lambda: not self.dialog.has_jobs())
        self.assertFalse(self.dialog.client.account)
        self.assertIn('成功 1 项；失败 1 项；未确认 0 项；未发送 1 项', self.dialog.status.text())
        self.assertIn('登录已失效', self.dialog.status.text())
        self.assertEqual([r['productCode'][0] for r in self.service.cart_adds], ['C1', 'C2'])

    def test_favorite_missing_rules_checks_minimum_without_silently_increasing_cart(self):
        part = 'C5832372'
        raw = {**fixture_store_record(part), 'convesionRatio': 20, 'minBuyNumber': 1}
        self.service.details[str(fixture_identity(part))] = raw
        product = dict(part=part, title='FTC252012S2R2MBCA', product_id=str(fixture_identity(part)))
        self.dialog.items = {part: product}
        self.dialog.tabs.setCurrentIndex(1)
        table = self.dialog.favorite_table
        self.dialog.append_row(table, product)
        table.item(0, 0).setCheckState(Qt.Checked)
        self.assertFalse(hasattr(table, 'step_column'))
        self.assertIsNone(table.cellWidget(0, table.stock_column))
        self.assertEqual(self.dialog.purchase_quantities[part], 1)
        self.dialog.add_cart_products(self.dialog.selected_items())
        self.wait(lambda: not self.dialog.cart_busy)
        self.assertFalse(self.service.cart_adds)
        self.assertIn('起订量 20，递增量 20', self.dialog.status.text())
        self.assertEqual(self.dialog.purchase_quantities[part], 20)
        before = len([r for r in self.service.requests if r[1].endswith('.html')])
        self.dialog.add_cart_products(self.dialog.selected_items())
        self.wait(lambda: not self.dialog.cart_busy)
        self.assertEqual(self.service.cart_adds[0]['productNumber'], ['20'])
        self.assertEqual(len([r for r in self.service.requests if r[1].endswith('.html')]), before)
        self.dialog.set_purchase_rules({'part': part})
        self.assertEqual(self.dialog.purchase_rules[part], (20, 20))

    def test_cart_selector_count_refreshes_after_removal_and_external_clear(self):
        logs.configure_logging(version='2.4.1')
        add_to_cart(self.client, {'part': 'C2040'}, 5)
        add_to_cart(self.client, {'part': 'C1'}, 1)
        self.dialog.tabs.setCurrentIndex(2)
        self.wait(lambda: self.dialog.cart_panel.loaded and not self.dialog.cart_loading)
        panel = self.dialog.cart_panel
        self.assertEqual(panel.cart_combo.currentText(), '默认购物车 (2)')
        if not panel.selected_rows():
            panel.toggle_selection()
        self.assertEqual(len(panel.selected_rows()), 2)
        with patch('lcsc3d.ui.commerce_actions.notify') as notice:
            self.dialog.remove_cart_selection()
            notice.call_args.kwargs['actions'][0][1]()
        self.wait(lambda: not self.dialog.cart_loading and not self.dialog.cart_mutating and panel.loaded)
        self.assertEqual(panel.table.rowCount(), 0)
        self.assertEqual(panel.cart_combo.currentText(), '默认购物车 (0)')
        self.assertEqual(panel.current_cart()['count'], 0)
        add_to_cart(self.client, {'part': 'C2040'}, 5)
        panel.refresh.click()
        self.wait(lambda: not self.dialog.cart_loading and not self.dialog.cart_mutating and panel.loaded)
        self.assertEqual(panel.cart_combo.currentText(), '默认购物车 (1)')
        # Clearing rows on the server must refresh the selector to zero.
        self.service.cart_rows.clear()
        panel.refresh.click()
        self.wait(lambda: not self.dialog.cart_loading and not self.dialog.cart_mutating and panel.loaded)
        self.assertEqual(panel.table.rowCount(), 0)
        self.assertEqual(panel.cart_combo.currentText(), '默认购物车 (0)')
        with patch('lcsc3d.ui.commerce_actions.read_cart_data',
                   return_value={'rows': [], 'cart_code': 'offline-cart', 'groups': []}), \
                patch('lcsc3d.ui.commerce_actions.read_item_groups',
                      return_value={'groups': [], 'enabled': True}):
            from lcsc3d.ui.commerce_actions import read_cart_bundle
            bundle = read_cart_bundle(self.client, carts=[
                {'code': 'offline-cart', 'name': '默认购物车', 'count': 17, 'is_default': True}])
        self.assertEqual(bundle['carts'][0]['count'], 0)
        log = (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8')
        self.assertIn('cart.count_reconciled', log)

    def test_order_filter_dropdown_uses_theme_rows(self):
        panel = self.dialog.orders_panel
        self.dialog.tabs.setCurrentIndex(3)
        self.app.processEvents()
        panel.filter.showPopup()
        self.app.processEvents()
        frame = panel.filter.popup_frame
        self.assertIsNotNone(frame)
        self.assertTrue(frame.isVisible())
        view = panel.filter.dropdown.view
        self.assertEqual(view.sizeHintForRow(0), 28)
        image = view.viewport().grab().toImage()
        rect = view.visualRect(view.model().index(0, 0))
        color = image.pixelColor(view.viewport().width() - 14, rect.center().y()).name()
        self.assertEqual(color, theme_manager().tokens['accent_soft'])
        panel.filter.hidePopup()

    def test_native_cart_shows_stock_read_only_then_opens_browser_without_checkout(self):
        self.dialog.add_cart_products([dict(part='C2040', purchase_quantity=5)])
        self.wait(lambda: not self.dialog.cart_busy)
        self.dialog.tabs.setCurrentIndex(2)
        self.wait(lambda: self.dialog.cart_panel.loaded)
        panel = self.dialog.cart_panel
        self.assertIsNone(panel.table.cellWidget(0, panel.table.stock_column))
        self.assertEqual(panel.table.item(0, panel.table.stock_column).text(), '4,321')
        self.assertEqual(panel.rows[0]['quantity'], 5)
        panel.table.clearSelection()
        self.app.processEvents()
        self.assertFalse(panel.remove.isEnabled())
        self.dialog.set_import_enabled(False)
        panel.show_rows(panel.rows)
        self.assertFalse(panel.download.isEnabled())
        self.dialog.set_import_enabled(True)
        with patch('lcsc3d.ui.commerce_actions.QDesktopServices.openUrl', return_value=True) as opened:
            before = len(self.service.requests)
            panel.open_cart.click()
            self.assertEqual(len(self.service.requests), before)
        self.assertFalse(self.service.checkout_requests)
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(opened.call_args.args[0].toString(), CART_URL)
        self.assertFalse(panel.table.isHidden())

    def test_cart_link_works_without_selection_account_or_native_requests(self):
        self.dialog.clear_session()
        panel = self.dialog.cart_panel
        self.assertEqual(panel.open_cart.text(), '跳转到购物车')
        self.assertTrue(panel.open_cart.isEnabled())
        with patch.object(self.client, '_json') as request, \
                patch('lcsc3d.ui.commerce_actions.QDesktopServices.openUrl', return_value=True) as opened:
            panel.open_cart.click()
            request.assert_not_called()
            self.assertEqual(opened.call_args.args[0].toString(), CART_URL)
        self.assertFalse(self.service.checkout_requests)

    def test_browser_failure_retry_only_reopens_cart_and_is_logged(self):
        logs.configure_logging(version='2.4.1')
        with patch('lcsc3d.ui.commerce_actions.QDesktopServices.openUrl', side_effect=[False, True]) as opened, \
                patch('lcsc3d.ui.commerce_actions.notify') as notice, patch.object(self.client, '_json') as request:
            self.dialog.cart_panel.open_cart.click()
            notice.call_args.kwargs['actions'][0][1]()
            self.assertEqual([call.args[0].toString() for call in opened.call_args_list], [CART_URL, CART_URL])
            request.assert_not_called()
        events = (logs.get_log_directory() / 'LCSC3D.log').read_text('utf-8')
        self.assertIn('commerce.external_open', events)
        self.assertIn('"opened": false', events)
        self.assertIn('"opened": true', events)

    def test_native_orders_pagination_filter_and_logout(self):
        self.service.order_rows = [{**self.service.order_rows[0], 'uuid': f'fixture-{n}', 'orderCode': f'TEST-{n:02}'} for n in range(25)]
        self.dialog.tabs.setCurrentIndex(3)
        panel = self.dialog.orders_panel
        self.wait(lambda: panel.loaded)
        self.assertEqual(panel.table.rowCount(), 20)
        panel.next.click(); self.wait(lambda: not self.dialog.orders_loading)
        self.assertEqual((panel.page, panel.table.rowCount()), (2, 5))
        panel.keyword.setText('TEST-03'); panel.refresh.click()
        self.wait(lambda: not self.dialog.orders_loading)
        self.assertEqual(panel.table.rowCount(), 1)
        self.assertEqual(panel.table.item(0, 0).text(), 'TEST-03')
        self.dialog.clear_session()
        self.assertEqual(panel.table.rowCount(), 0)
        self.assertFalse(panel.loaded)

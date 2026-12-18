"""Exercise search authentication responses through the HTTP stack without a network."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from urllib3.response import HTTPResponse

from lcsc3d.core.app_logging import close_logging, configure_logging
from lcsc3d.services.catalog_filters import CATEGORY_PRODUCTS_URL, PARAMETERS_URL, read_parameters
from lcsc3d.services.store import (
    FAVORITES_API, PASSPORT, SEARCH_URL, STORE_SEARCH_URL, STOREFRONT, SessionExpired, StoreClient, StoreError,
    catalog_products, original_image,
)


LOGIN_HTML = b'<!DOCTYPE html><html><title>Log in</title></html>'
LOGIN_URL = PASSPORT + '/login?source=offline-redirect-marker'
FORCED_LOGIN = {'code': 411, 'msg': '强制用户登录！！！', 'ok': False}
SEARCH_RESULT = {'code': 200, 'result': {'searchResult': {
    'currePage': 1, 'pageSize': 30, 'totalCount': 1, 'countPage': 1,
    'productRecordList': [{'productVO': {'productCode': 'C123', 'productModel': 'Part'}}],
}}}
ACCOUNT = {'code': 200, 'result': {'customerCode': 'OFFLINE', 'customerLogin': 1}}


def response(body=b'', *, status=200, headers=None):
    if isinstance(body, dict):
        body = json.dumps(body, ensure_ascii=False).encode('utf-8')
    return HTTPResponse(body=io.BytesIO(body), status=status, headers=headers, preload_content=False)


class StoreSearchSessionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('lcsc3d.services.store.proxy_settings', return_value={}))
        self.pool = self.enterContext(patch('lcsc3d.services.pooled_http.connection_pool')).return_value
        self.client = StoreClient()

    def test_keyword_redirect_retries_once_without_cookies_and_keeps_account(self):
        self.pool.request.side_effect = [
            response(ACCOUNT, headers={'Set-Cookie': 'fixture=active; Domain=szlcsc.com; Path=/; Secure'}),
            response(status=302, headers={'Location': LOGIN_URL}),
            response(LOGIN_HTML),
            response(SEARCH_RESULT, headers={'Set-Cookie': 'fixture=anonymous; Domain=szlcsc.com; Path=/; Secure'}),
            response(ACCOUNT),
        ]
        self.client.account = self.client.account_info()
        result = self.client.search_results_page('Part')
        self.assertEqual([item['part'] for item in result['items']], ['C123'])
        self.assertEqual(self.client.account_info(), self.client.account)

        account, search, redirect, retry, account_after = self.pool.request.call_args_list
        self.assertEqual(search.args, ('POST', STORE_SEARCH_URL))
        self.assertEqual(redirect.args, ('GET', LOGIN_URL))
        self.assertEqual(retry.args, search.args)
        self.assertEqual(retry.kwargs['body'], search.kwargs['body'])
        self.assertEqual(search.kwargs['headers']['Cookie'], 'fixture=active')
        self.assertNotIn('Cookie', retry.kwargs['headers'])
        self.assertEqual(account_after.args, account.args)
        self.assertEqual(account_after.kwargs['headers']['Cookie'], 'fixture=active')

    def test_code_411_retries_then_reports_search_auth_with_diagnostics(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'LOCALAPPDATA': directory}))
        configure_logging('WARNING')
        self.addCleanup(close_logging)
        self.pool.request.side_effect = [
            response(status=302, headers={'Location': LOGIN_URL}),
            response(LOGIN_HTML),
            response({**FORCED_LOGIN, 'needLogin': True}),
        ]
        with self.assertRaisesRegex(StoreError, '当前登录态可能仍有效') as caught:
            self.client.search_results_page('Part')
        self.assertNotIsInstance(caught.exception, SessionExpired)
        self.assertEqual(caught.exception.service_code, 411)
        self.assertEqual(self.pool.request.call_count, 3)
        log = Path(directory) / 'LCSC3D' / 'logs' / 'LCSC3D.log'
        contents = log.read_text(encoding='utf-8')
        rows = [json.loads(line) for line in contents.splitlines()]
        events = [row for row in rows if row['event'] == 'catalog.search_access_rejected']
        self.assertEqual([row['reason'] for row in events], ['redirect_to_login', 'code_411'])
        self.assertEqual([row['operation'] for row in events], ['搜索商城商品'] * 2)
        self.assertEqual((events[0]['request_host'], events[0]['request_path']), ('so.szlcsc.com', '/query/product'))
        self.assertEqual((events[0]['final_host'], events[0]['final_path']), ('passport.jlc.com', '/login'))
        self.assertEqual((events[1]['final_host'], events[1]['final_path']), ('so.szlcsc.com', '/query/product'))
        self.assertEqual(events[1]['service_code'], 411)
        self.assertNotIn('offline-redirect-marker', contents)
        self.assertNotIn(FORCED_LOGIN['msg'], contents)

    def test_keyword_code_411_can_recover_on_anonymous_retry(self):
        self.pool.request.side_effect = [response(FORCED_LOGIN), response(SEARCH_RESULT)]
        self.assertEqual(self.client.search_page('Part')['items'][0]['part'], 'C123')
        self.assertEqual(self.pool.request.call_count, 2)

    def test_normal_json_requires_one_request(self):
        self.pool.request.return_value = response(SEARCH_RESULT)
        result = self.client.search_page('Part')
        self.assertEqual(result['items'][0]['part'], 'C123')
        self.assertEqual(result['total'], 1)
        self.assertEqual(self.pool.request.call_count, 1)

    def test_same_host_login_html_retries_once_and_http_401_is_a_search_error(self):
        self.pool.request.side_effect = [response(LOGIN_HTML), response(status=401)]
        with self.assertRaisesRegex(StoreError, '商城搜索接口被拒绝') as caught:
            self.client.search_page('Part')
        self.assertNotIsInstance(caught.exception, SessionExpired)
        self.assertEqual(self.pool.request.call_count, 2)

    def test_category_search_redirect_is_a_search_error(self):
        self.pool.request.side_effect = [response(status=302, headers={'Location': LOGIN_URL}), response(LOGIN_HTML)]
        with self.assertRaisesRegex(StoreError, '商城搜索接口被拒绝') as caught:
            self.client.search_page('', filters={'catalogIdFilter': '12'})
        self.assertNotIsInstance(caught.exception, SessionExpired)
        self.assertEqual([call.args for call in self.pool.request.call_args_list],
                         [('POST', CATEGORY_PRODUCTS_URL), ('GET', LOGIN_URL)])

    def test_parameter_search_code_411_is_a_search_error(self):
        self.pool.request.return_value = response(FORCED_LOGIN)
        with self.assertRaisesRegex(StoreError, '商城搜索接口被拒绝') as caught:
            read_parameters(self.client, 'Part', {'catalogIdFilter': '12'}, [])
        self.assertNotIsInstance(caught.exception, SessionExpired)
        self.assertEqual(caught.exception.service_code, 411)
        self.assertEqual(self.pool.request.call_args.args, ('POST', PARAMETERS_URL))
        self.assertEqual(self.pool.request.call_count, 1)

    def test_session_gate_redirects_still_report_expired_sessions(self):
        for url in (PASSPORT + '/api/cas/sso/check-login', STOREFRONT + '/cas/user/info', FAVORITES_API,
                    'https://cart-api.szlcsc.com/cart/display', 'https://order-api.szlcsc.com/member/order/list'):
            with self.subTest(url=url):
                self.pool.request.side_effect = [
                    response(status=302, headers={'Location': LOGIN_URL}), response(LOGIN_HTML),
                ]
                with self.assertRaises(SessionExpired):
                    self.client._json(url)

    def test_other_post_failures_are_not_retried(self):
        for url in (STORE_SEARCH_URL, 'https://cart-api.szlcsc.com/cart/quick'):
            with self.subTest(url=url):
                self.pool.request.reset_mock()
                self.pool.request.side_effect = [response(status=503)]
                with self.assertRaisesRegex(StoreError, 'HTTP 503'):
                    if url == STORE_SEARCH_URL:
                        self.client.search_page('Part')
                    else:
                        self.client._json(url, payload={})
                self.assertEqual(self.pool.request.call_count, 1)

    def test_rejected_storefront_search_falls_back_to_eda_catalog_and_logs_counts_only(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'LOCALAPPDATA': directory}))
        configure_logging('INFO')
        self.addCleanup(close_logging)
        catalog = {'success': True, 'code': 0, 'result': [
            {'product_code': f'C{index}', 'display_title': f'Part {index}', 'attributes': {
                'Supplier Part': f'C{index}', 'Manufacturer Part': f'Part {index}', 'Manufacturer': 'Maker',
                'Supplier Footprint': '0603', 'Datasheet': f'https://item.szlcsc.com/datasheet/Part/{1000 + index}.html'},
             'images': [f'https://alimg.szlcsc.com/upload/public/product/middle/{1000 + index}.jpg'],
             'tags': {'child_tag': {'name_cn': '电阻'}}}
            for index in range(1, 13)]}
        self.pool.request.side_effect = [
            response(status=302, headers={'Location': LOGIN_URL}), response(LOGIN_HTML),
            response(FORCED_LOGIN), response(catalog),
        ]
        result = self.client.search_results_page_with_fallback('PRIVATE_QUERY_MARKER', 2, page_size=10)
        self.assertEqual([item['part'] for item in result['items']], ['C11', 'C12'])
        self.assertEqual((result['total'], result['pages'], result['page'], result['size']), (12, 2, 2, 10))
        self.assertFalse(result['items'][0]['details_complete'])
        self.assertEqual([call.args for call in self.pool.request.call_args_list], [
            ('POST', STORE_SEARCH_URL), ('GET', LOGIN_URL), ('POST', STORE_SEARCH_URL),
            ('GET', SEARCH_URL + '?wd=PRIVATE_QUERY_MARKER')])
        contents = (Path(directory) / 'LCSC3D' / 'logs' / 'LCSC3D.log').read_text(encoding='utf-8')
        events = [json.loads(line) for line in contents.splitlines()
                  if '"catalog.search_fallback"' in line]
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]['provider'], events[0]['page'], events[0]['total'],
                          events[0]['count'], events[0]['pages'], events[0]['page_size']),
                         ('eda_catalog', 2, 12, 2, 2, 10))
        self.assertNotIn('PRIVATE_QUERY_MARKER', contents)

    def test_catalog_middle_images_upgrade_to_source_and_keep_small_thumbnails(self):
        middle = 'https://alimg.szlcsc.com/upload/public/product/middle/20230102/photo.jpg'
        source = 'https://alimg.szlcsc.com/upload/public/product/source/20230102/photo.jpg'
        self.assertEqual(original_image(middle), source)
        self.assertEqual(original_image(middle.replace('middle', 'breviary')), source)
        products = catalog_products({'success': True, 'code': 0, 'result': [{
            'product_code': 'C128401', 'display_title': 'TPS25200DRVR',
            'images': [middle], 'attributes': {'Supplier Part': 'C128401'}}]})
        self.assertEqual(products[0]['images'], [source])
        self.assertEqual(products[0]['thumbnails'], [middle])
        self.assertEqual(products[0]['image'], source)

    def test_product_uses_eda_identity_for_official_original_photos_without_search(self):
        from lcsc3d.services.store import _SearchAuthRequired
        fixtures = Path(__file__).parent / 'fixtures' / 'storefront_products.json'
        part = 'C20618009'
        web = json.loads(fixtures.read_text(encoding='utf-8'))[part]
        html = ('<script id="__NEXT_DATA__" type="application/json">'
                + json.dumps({'props': {'pageProps': {'webData': web}}}) + '</script>').encode('utf-8')
        catalog = [{'part': part, 'product_id': '763635', 'model': 'MODEL',
                    'resources': {'Symbol': True},
                    'images': ['https://alimg.szlcsc.com/upload/public/product/middle/thumb.jpg']}]
        calls = []
        def request(url, **kwargs):
            calls.append(url)
            return html, url
        with patch.object(self.client, '_catalog_search', return_value=catalog), \
                patch.object(self.client, 'search_page', side_effect=_SearchAuthRequired('rejected')), \
                patch.object(self.client.session, 'request', side_effect=request):
            product = self.client.product(part)
        self.assertEqual(calls, ['https://item.szlcsc.com/763635.html'])
        self.assertTrue(product['details_complete'])
        self.assertEqual(product['model'], 'MODEL')
        self.assertEqual(len(product['images']), 4)
        self.assertIn('/product/source/', product['images'][0])


if __name__ == '__main__':
    unittest.main()

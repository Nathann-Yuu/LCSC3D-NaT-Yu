import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.core.app_logging import close_logging, configure_logging
from lcsc3d.services.backend import Cancelled, DownloadError, NetworkApi, Options, atomic_write, download_part, get_component_metadata, parse_part_numbers, safe_filename
from lcsc3d.services.store import StoreError
from lcsc3d.models.model3d import ModelReference, model_reference

STEP = b'ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;'
OBJ = 'newmtl body\nKd 0.25 0.25 0.25\nendmtl\nv 0 0 0\nv 2.54 0 0\nv 0 2.54 0\nusemtl body\nf 1 2 3\n'


class FakeApi:
    def __init__(self, step=STEP, obj=None, title='Test component'):
        self.step, self.obj = step, obj
        self.title = title
        self.step_calls = 0

    def check_cancelled(self):
        pass

    def get_cad_data_of_component(self, part):
        return {'title': self.title, 'lcsc': {'id': 2392}}

    def get_step_3d_model(self, uuid):
        self.step_calls += 1
        if isinstance(self.step, Exception):
            raise self.step
        return self.step

    def get_raw_3d_model_obj(self, uuid):
        return self.obj


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.library = self.folder / 'Library' / 'AltiumDesigner'
        self.model = SimpleNamespace(name='QFN/56', uuid='test-uuid')

    def tearDown(self):
        self.temp.cleanup()

    def importer(self):
        return patch('lcsc3d.services.backend.model_reference', return_value=self.model)

    def test_input_dedup_and_invalid_number(self):
        self.assertEqual(parse_part_numbers('c2040，C20197\nC2040; C12bad'), (['C2040', 'C20197'], ['C12bad'], 1))

    def test_component_metadata_reads_title_and_model_without_model_transfers(self):
        api = FakeApi(title=' RP2040 ')
        with self.importer() as importer, patch.object(api, 'get_step_3d_model') as step, \
                patch.object(api, 'get_raw_3d_model_obj') as obj:
            self.assertEqual(get_component_metadata('C2040', api), {'title': 'RP2040', 'model': 'QFN/56', 'brand': '', 'package': '', 'stock': '', 'price': '', 'currency_symbol': '', 'description': ''})
        importer.assert_called_once_with({'title': ' RP2040 ', 'lcsc': {'id': 2392}})
        step.assert_not_called()
        obj.assert_not_called()

    def test_component_metadata_keeps_title_without_a_3d_association(self):
        for error in (KeyError('packageDetail'), TypeError('bad shape')):
            with self.subTest(error=error), patch('lcsc3d.services.backend.model_reference', side_effect=error):
                self.assertEqual(get_component_metadata('C2040', FakeApi(title='RP2040')),
                                 {'title': 'RP2040', 'model': '', 'brand': '', 'package': '', 'stock': '', 'price': '', 'currency_symbol': '', 'description': ''})
        with patch('lcsc3d.services.backend.model_reference', return_value=None):
            self.assertEqual(get_component_metadata('C2040', FakeApi(title='RP2040')),
                             {'title': 'RP2040', 'model': '', 'brand': '', 'package': '', 'stock': '', 'price': '', 'currency_symbol': '', 'description': ''})

    def test_component_metadata_reads_brand_stock_and_unit_price(self):
        class MetadataApi(FakeApi):
            def get_cad_data_of_component(self, part):
                return {'title': 'RP2040', 'lcsc': {'id': 2392, 'stock': 62600, 'price': 0.0034},
                        'dataStr': {'head': {'c_para': {'Manufacturer': 'Raspberry Pi(树莓派)'}}}}
        with patch('lcsc3d.services.backend.model_reference', return_value=None):
            self.assertEqual(get_component_metadata('C2040', MetadataApi()),
                             {'title': 'RP2040', 'model': '', 'brand': 'Raspberry Pi(树莓派)',
                              'package': '', 'stock': 62600, 'price': 0.0034, 'currency_symbol': 'US$',
                              'description': ''})

    def test_component_metadata_uses_storefront_fallback_for_missing_or_zero_stock(self):
        class FallbackApi(FakeApi):
            def __init__(self, lcsc, fallback):
                super().__init__()
                self.lcsc, self.fallback = lcsc, fallback
            def get_cad_data_of_component(self, part):
                return {'title': 'TPS7A9401', 'lcsc': self.lcsc, 'szlcsc': {'stock': 922}}
            def get_storefront_metadata(self, part):
                return self.fallback
        with patch('lcsc3d.services.backend.model_reference', return_value=None):
            zero = get_component_metadata('C114409', FallbackApi(
                {'price': 11.55, 'stock': 0}, {'stock': 9, 'price': 11.5128}))
            self.assertEqual((zero['stock'], zero['price']), (9, 11.55))
            missing = get_component_metadata('C5220127', FallbackApi({}, {'stock': 1933, 'price': '2.3421'}))
            self.assertEqual((missing['stock'], missing['price']), (1933, '2.3421'))
            fallback_failed = get_component_metadata('C5220127', FallbackApi({}, {}))
            self.assertEqual((fallback_failed['stock'], fallback_failed['price']), (922, ''))

    def test_component_metadata_prefers_domestic_cny_price_for_chinese_ui(self):
        class DomesticApi(FakeApi):
            def __init__(self, lcsc):
                super().__init__()
                self.lcsc = lcsc
                self.domestic_calls = 0

            def get_cad_data_of_component(self, part):
                return {'title': 'RP2040', 'lcsc': self.lcsc}

            def get_domestic_metadata(self, part):
                self.domestic_calls += 1
                return {'stock': 1234, 'price': '6.50'}

        with patch('lcsc3d.services.backend.model_reference', return_value=None):
            api = DomesticApi({'id': 2392, 'stock': 0, 'price': 0.0034})
            info = get_component_metadata('C2040', api)
            self.assertEqual((info['price'], info['currency_symbol'], info['stock']),
                             ('6.50', '¥', 1234))
            self.assertEqual(api.domestic_calls, 1)
            english = DomesticApi({'id': 2392, 'stock': 100, 'price': 0.0034})
            with patch('lcsc3d.services.backend.get_preferences',
                       return_value=SimpleNamespace(language='en_US')):
                info = get_component_metadata('C2040', english)
            self.assertEqual((info['price'], info['currency_symbol']), (0.0034, 'US$'))
            self.assertEqual(english.domestic_calls, 0)

    def test_component_metadata_falls_back_to_cad_domestic_cny_price(self):
        class DomesticApi(FakeApi):
            def get_cad_data_of_component(self, part):
                return {'title': 'TPS25200DRVR', 'dataStr': {'head': {'c_para': {'package': 'WSON-6'}}},
                        'lcsc': {'id': 139686, 'stock': 22, 'price': 1.3918},
                        'szlcsc': {'id': 139686, 'price': 8.23, 'stock': 3593}}

            def get_domestic_metadata(self, part):
                return {}

        with patch('lcsc3d.services.backend.model_reference', return_value=None):
            info = get_component_metadata('C128401', DomesticApi())
            self.assertEqual((info['price'], info['currency_symbol']), (8.23, '¥'))
            with patch('lcsc3d.services.backend.get_preferences',
                       return_value=SimpleNamespace(language='en_US')):
                english = get_component_metadata('C128401', DomesticApi())
            self.assertEqual((english['price'], english['currency_symbol']), (1.3918, 'US$'))

    def test_component_metadata_falls_back_to_store_description(self):
        class DescDomesticApi(FakeApi):
            def get_cad_data_of_component(self, part):
                return {'title': 'RP2040', 'lcsc': {'id': 2392, 'stock': 10, 'price': 0.5}}

            def get_domestic_metadata(self, part):
                return {'stock': 10, 'price': '3.6', 'description': '  RP2040   微控制器  '}

        with patch('lcsc3d.services.backend.model_reference', return_value=None):
            info = get_component_metadata('C2040', DescDomesticApi())
            self.assertEqual(info['description'], 'RP2040 微控制器')

            class DescFallbackApi(FakeApi):
                def get_cad_data_of_component(self, part):
                    return {'title': 'RP2040', 'lcsc': {'id': 2392, 'stock': 10, 'price': 0.5}}

                def get_storefront_metadata(self, part):
                    return {'stock': 10, 'price': 0.5, 'description': ' RP2040   MCU '}

            with patch('lcsc3d.services.backend.get_preferences',
                       return_value=SimpleNamespace(language='en_US')):
                english = get_component_metadata('C2040', DescFallbackApi())
            self.assertEqual(english['description'], 'RP2040 MCU')

    def test_store_metadata_returns_normalized_description(self):
        class FakeDomesticStore:
            def search_results_page(self, part, page, cancelled):
                return {'items': [{'part': part, 'stock': 12,
                                   'price_tiers': [{'quantity': 1, 'price': '1.25'}],
                                   'description': '  国内   简介  '}]}

        class FakeStore:
            def __init__(self, *args, **kwargs):
                pass

            def search_results_page(self, part, page, cancelled):
                return {'items': [{'part': part, 'stock': 8,
                                   'price_tiers': [{'quantity': 1, 'price': '0.99'}],
                                   'description': 'Store   description'}]}

        api = NetworkApi(threading.Event())
        with patch('lcsc3d.services.store.StoreClient', FakeDomesticStore), \
                patch('lcsc3d.services.store_session.SessionVault') as vault, \
                patch('lcsc3d.services.international_store.InternationalStoreClient', FakeStore):
            vault.return_value.load_into.return_value = False
            domestic = api.get_domestic_metadata('C128401')
            storefront = api.get_storefront_metadata('C128401')
        self.assertEqual(domestic, {'stock': 12, 'price': '1.25', 'description': '国内 简介'})
        self.assertEqual(storefront, {'stock': 8, 'price': '0.99', 'description': 'Store description'})

    def test_domestic_metadata_loads_saved_session_before_search(self):
        calls = []

        class FakeDomesticStore:
            def __init__(self):
                self.session = SimpleNamespace(cookies=[])

            def search_results_page(self, part, page, cancelled):
                calls.append(('search', part))
                return {'items': [{'part': part, 'stock': 3593,
                                   'price_tiers': [{'quantity': 1, 'price': '8.23'}]}]}

        class FakeVault:
            def load_into(self, client):
                calls.append(('load', bool(client.session)))
                return True

        api = NetworkApi(threading.Event())
        with patch('lcsc3d.services.store.StoreClient', FakeDomesticStore), \
                patch('lcsc3d.services.store_session.SessionVault', FakeVault):
            result = api.get_domestic_metadata('C128401')
        self.assertEqual(result, {'stock': 3593, 'price': '8.23'})
        self.assertEqual(calls, [('load', True), ('search', 'C128401')])

    def test_domestic_metadata_uses_mainland_item_price_and_retries_transient_failure(self):
        calls = []

        class FakeDomesticStore:
            def search_results_page(self, part, page, cancelled):
                calls.append(part)
                if len(calls) == 1:
                    raise StoreError('商城请求失败：安全连接建立失败，请检查网络或代理。')
                return {'items': [{'part': part, 'stock': 1234,
                                   'price_tiers': [{'quantity': 1, 'price': '6.50'}]}]}

        api = NetworkApi(threading.Event())
        with patch('lcsc3d.services.store.StoreClient', FakeDomesticStore), \
                patch('lcsc3d.services.network_retry.wait_cancelled'):
            result = api.get_domestic_metadata('C2040')
        self.assertEqual(result, {'stock': 1234, 'price': '6.50'})
        self.assertEqual(calls, ['C2040', 'C2040'])

    def test_storefront_metadata_retries_transient_tls_failure(self):
        calls = []
        class FakeStore:
            def __init__(self, *args, **kwargs):
                pass
            def search_results_page(self, part, page, cancelled):
                calls.append(part)
                if len(calls) == 1:
                    raise StoreError('商城请求失败：安全连接建立失败，请检查网络或代理。')
                return {'items': [{'part': part, 'stock': 458,
                                   'price_tiers': [{'quantity': 1, 'price': '76.7685'}]}]}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp):
            configure_logging('DEBUG', version='test')
            try:
                api = NetworkApi(threading.Event())
                with patch('lcsc3d.services.international_store.InternationalStoreClient', FakeStore), \
                        patch('lcsc3d.services.network_retry.wait_cancelled'):
                    result = api.get_storefront_metadata('C2862572')
            finally:
                close_logging()
        self.assertEqual(result, {'stock': 458, 'price': '76.7685'})
        self.assertEqual(calls, ['C2862572', 'C2862572'])

    def test_storefront_metadata_does_not_retry_permanent_failure(self):
        calls = []
        class FakeStore:
            def __init__(self, *args, **kwargs):
                pass
            def search_results_page(self, part, page, cancelled):
                calls.append(part)
                raise StoreError('商城请求失败：服务器返回 HTTP 404，请稍后重试。')
        api = NetworkApi(threading.Event())
        with patch('lcsc3d.services.international_store.InternationalStoreClient', FakeStore), \
                patch('lcsc3d.services.network_retry.wait_cancelled'):
            with self.assertRaises(StoreError):
                api.get_storefront_metadata('C2862572')
        self.assertEqual(calls, ['C2862572'])

    def test_component_metadata_checks_cancellation_before_querying(self):
        api = NetworkApi(threading.Event())
        api.cancelled.set()
        with patch.object(api, 'get_cad_data_of_component') as fetch:
            with self.assertRaises(Cancelled):
                get_component_metadata('C2040', api)
        fetch.assert_not_called()

    def test_step_survives_unavailable_obj(self):
        with self.importer():
            result = download_part('C2040', Options(self.folder, ('STEP', 'OBJ'), bind_3d_models=False), FakeApi())
        self.assertEqual(result.status, '部分完成')
        self.assertEqual((self.library / 'Test component_C2040/C2040_QFN_56.step').read_bytes(), STEP)
        self.assertFalse((self.library / 'Test component_C2040/C2040_QFN_56.obj').exists())

    def test_rerun_downloads_and_replaces_existing_selected_files(self):
        options = Options(self.folder, ('STEP', 'OBJ'), bind_3d_models=False)
        updated_step = STEP.replace(b'HEADER;', b'HEADER; /* refreshed */')
        updated_obj = OBJ.replace('2.54', '5.08')
        with self.importer():
            download_part('C2040', options, FakeApi(obj=OBJ))
            api = FakeApi(step=updated_step, obj=updated_obj)
            with patch.object(api, 'get_raw_3d_model_obj', wraps=api.get_raw_3d_model_obj) as fetch_obj:
                result = download_part('C2040', options, api)
        self.assertEqual(result.status, '成功')
        self.assertEqual(api.step_calls, 1)
        fetch_obj.assert_called_once_with(self.model.uuid)
        self.assertEqual((Path(result.folder) / 'C2040_QFN_56.step').read_bytes(), updated_step)
        self.assertEqual((Path(result.folder) / 'C2040_QFN_56.obj').read_text(), updated_obj)

    def test_failed_refresh_preserves_existing_file(self):
        with self.importer():
            original = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi())
            result = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi(step=DownloadError('timeout')))
        self.assertEqual(result.status, '失败')
        self.assertEqual(Path(original.files[0]).read_bytes(), STEP)
        self.assertEqual(set(Path(original.folder).iterdir()), {Path(original.files[0])})

    def test_refresh_does_not_replace_unselected_formats(self):
        with self.importer():
            original = download_part('C2040', Options(self.folder, ('STEP', 'OBJ'), bind_3d_models=False), FakeApi(obj=OBJ))
            result = download_part('C2040', Options(self.folder, ('STEP',), bind_3d_models=False), FakeApi(step=STEP + b'\n'))
        self.assertEqual(result.status, '成功')
        self.assertEqual(len(result.files), 1)
        self.assertEqual(Path(result.files[0]).read_bytes(), STEP + b'\n')
        self.assertEqual((Path(original.folder) / 'C2040_QFN_56.obj').read_text(), OBJ)

    def test_failed_file_replacement_keeps_previous_content_and_cleans_up(self):
        path = self.folder / 'library.SchLib'
        path.write_bytes(b'previous library')
        with patch('lcsc3d.services.backend.os.replace', side_effect=PermissionError('file in use')):
            with self.assertRaises(PermissionError):
                atomic_write(path, b'new library')
        self.assertEqual(path.read_bytes(), b'previous library')
        self.assertEqual(list(self.folder.iterdir()), [path])

    def test_network_failure_has_no_placeholder_file(self):
        with self.importer():
            result = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi(step=DownloadError('timeout')))
        self.assertEqual(result.status, '失败')
        self.assertFalse((self.library / 'Test component_C2040/C2040_QFN_56.step').exists())

    def test_zero_byte_output_is_replaced(self):
        path = self.library / 'Test component_C2040/C2040_QFN_56.step'
        path.parent.mkdir(parents=True)
        path.touch()
        with self.importer():
            result = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi())
        self.assertEqual(result.status, '成功')
        self.assertEqual(path.read_bytes(), STEP)

    def test_different_part_numbers_do_not_share_a_file(self):
        with self.importer():
            first = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi())
            second = download_part('C20197', Options(self.folder, bind_3d_models=False), FakeApi())
        self.assertEqual(Path(first.folder).name, 'Test component_C2040')
        self.assertEqual(Path(second.folder).name, 'Test component_C20197')
        self.assertEqual(len(list(self.folder.rglob('*.step'))), 2)

    def test_folder_uses_component_title_instead_of_model_name(self):
        with self.importer():
            result = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi(title='RP2040'))
        self.assertEqual(Path(result.folder), self.library / 'RP2040_C2040')
        self.assertEqual(result.status, '成功')
        self.assertTrue(all(Path(file).parent == Path(result.folder) for file in result.files))

    def test_folder_handles_unicode_and_windows_characters(self):
        with self.importer():
            result = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi(title=' 温度/传感器:V1 '))
        self.assertEqual(Path(result.folder), self.library / '温度_传感器_V1_C2040')
        self.assertEqual(result.status, '成功')
        self.assertEqual(result.title, '温度/传感器:V1')

    def test_missing_title_still_exports_to_number_suffixed_folder(self):
        for data in ({}, {'title': None}, {'title': ''}, {'title': ' \t '}):
            with self.subTest(data=data):
                api = FakeApi()
                with self.importer(), patch.object(api, 'get_cad_data_of_component', return_value=data):
                    result = download_part('C2040', Options(self.folder, bind_3d_models=False), api)
                self.assertEqual(Path(result.folder), self.library / '未命名器件_C2040')
                self.assertEqual(result.status, '成功')

    def test_long_title_keeps_number_suffix_and_stays_inside_destination(self):
        with self.importer():
            result = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi(title='../' + 'x' * 200))
        folder = Path(result.folder)
        self.assertEqual(folder.resolve().parent, self.library.resolve())
        self.assertTrue(folder.name.endswith('_C2040'))
        self.assertLessEqual(len(folder.name), 122)
        self.assertEqual(result.status, '成功')

    def test_ad_filenames_use_only_the_sanitized_component_title(self):
        for title, basename in [(' RP2040 ', 'RP2040'), ('温度/传感器:V1', '温度_传感器_V1'),
                                ('CON', '_CON'), ('x' * 200, 'x' * 115), ('', '未命名器件')]:
            with self.subTest(title=title), patch('lcsc3d.services.backend.model_reference', return_value=None), \
                    patch('lcsc3d.services.backend.export_schlib', return_value=b'schematic'), \
                    patch('lcsc3d.services.backend.export_pcblib', return_value=b'footprint'):
                result = download_part('C2040', Options(self.folder, ('SCHLIB', 'PCBLIB'), bind_3d_models=False), FakeApi(title=title))
            self.assertEqual(result.status, '成功', result.message)
            self.assertEqual(Path(result.folder), self.library / f'{basename}_C2040')
            self.assertEqual({Path(file).name for file in result.files}, {f'{basename}.SchLib', f'{basename}.PcbLib'})
            self.assertEqual({Path(file).read_bytes() for file in result.files}, {b'schematic', b'footprint'})

    def test_cancelled_request_does_not_connect(self):
        event = threading.Event()
        event.set()
        api = NetworkApi(event)
        with patch('urllib.request.urlopen') as connect:
            with self.assertRaises(Cancelled):
                api.fetch('https://easyeda.com/')
            connect.assert_not_called()

    def test_official_svg_not_drawn_is_empty_state_without_mirror_request(self):
        api = NetworkApi()
        payload = '{"success":false,"code":422,"message":"原理图未绘制"}'.encode('utf-8')
        with patch.object(api, 'fetch', return_value=payload) as fetch:
            data = api.get_svg_data_of_component('C3651488')
        fetch.assert_called_once_with('https://lceda.cn/api/products/C3651488/svgs')
        self.assertEqual(data['result'], [])
        self.assertIs(data['not_drawn'], True)

    def test_model_falls_back_to_official_footprint_asset_when_cad_api_is_missing(self):
        api = NetworkApi(use_cache=False)
        package_uuid = '491b1fb5adf34fd9bf08e36a676fa722'
        model_uuid = 'e93414086f2d4cabb7cb4ec5a73aa15e'
        footprint = {
            'head': {'c_para': {'package': 'CONN-SMD_TEST', '3DModel': 'CONN-SMD_TEST'}},
            'shape': ['SVGNODE~' + json.dumps({'attrs': {'c_etype': 'outline3D',
                                                         'uuid': model_uuid, 'title': 'CONN-SMD_TEST'}})],
        }
        calls = []
        def fake_fetch(url, optional=False, *, method='GET', body=None, headers=None):
            calls.append((method, url))
            if 'getPackageUuidByCodes' in url:
                return json.dumps({'success': True, 'result': {'data': [
                    {'code': 'C3651488', 'package_uuid': package_uuid}]}}).encode()
            if 'searchByUuids' in url:
                self.assertEqual(method, 'POST')
                self.assertIn(package_uuid.encode(), body)
                return json.dumps({'success': True, 'result': [
                    {'uuid': package_uuid, 'title': 'CONN-SMD_TEST', 'dataStr': footprint}]}).encode()
            raise AssertionError(url)
        with patch.object(api, 'get_cad_data_of_component', side_effect=DownloadError('HTTP 404')):
            with patch.object(api, 'fetch', side_effect=fake_fetch):
                data = api.get_cad_data_with_model_fallback('C3651488')
        self.assertEqual(model_reference(data), ModelReference('CONN-SMD_TEST', model_uuid))
        self.assertEqual([method for method, _ in calls], ['GET', 'POST'])

    def test_official_svg_endpoint_records_domestic_source(self):
        payload = b'{"success":true,"result":[]}'
        api = NetworkApi()
        with patch.object(api, 'fetch', return_value=payload) as fetch:
            data = api.get_svg_data_of_component('C2040')
        fetch.assert_called_once_with('https://lceda.cn/api/products/C2040/svgs')
        self.assertEqual(data['source_url'], 'https://lceda.cn/api/products/C2040/svgs')
        self.assertEqual(data['result'], [])

    def test_official_svg_mirror_recovers_host_failure(self):
        api = NetworkApi()
        with patch.object(api, 'fetch', side_effect=[DownloadError('HTTP 418'), b'{"success":true,"result":[]}']) as fetch:
            data = api.get_svg_data_of_component('C20197')
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(data['source_url'], 'https://easyeda.com/api/products/C20197/svgs')

    def test_svg_error_and_cancellation_never_return_placeholder_data(self):
        api = NetworkApi()
        for response in (b'<html>blocked</html>', b'{"success":false,"result":[]}', b'{"success":true,"result":{}}'):
            with self.subTest(response=response), patch.object(api, 'fetch', return_value=response) as fetch:
                with self.assertRaises(DownloadError):
                    api.get_svg_data_of_component('C2040')
                self.assertEqual(fetch.call_count, 2)
        with patch.object(api, 'fetch', side_effect=Cancelled()) as fetch:
            with self.assertRaises(Cancelled):
                api.get_svg_data_of_component('C2040')
            fetch.assert_called_once()

    def test_svg_invalid_number_never_connects(self):
        api = NetworkApi()
        with patch.object(api, 'fetch') as fetch:
            with self.assertRaises(DownloadError):
                api.get_svg_data_of_component('../C2040')
            fetch.assert_not_called()

    def test_filename_sanitizing_keeps_output_inside_target(self):
        self.assertNotIn('/', safe_filename('../../CON:<bad>'))
        self.assertEqual(safe_filename('CON'), '_CON')

    def test_filenames_with_device_stems_and_truncated_dots_are_writable(self):
        for name in ('CON.txt', 'nul.part', 'COM1.lib', 'LPT9.model', 'COM¹.txt',
                     'LPT².pcb', 'x' * 114 + '.suffix', 'x' * 114 + ' suffix'):
            with self.subTest(name=name):
                clean = safe_filename(name)
                self.assertFalse(Path(clean).is_reserved(), clean)
                self.assertEqual(clean, clean.rstrip(' .'))
                path = self.folder / (clean + '.SchLib')
                atomic_write(path, b'complete library')
                self.assertEqual(path.read_bytes(), b'complete library')

    def test_custom_library_names_reject_device_stems_before_export(self):
        from lcsc3d.services.backend import library_filename
        from lcsc3d.eda.kicad import library_name
        for name in ('CON .extra', 'CONIN$', 'CONOUT$', 'LPT1 .extra'):
            with self.subTest(name=name):
                with self.assertRaises(DownloadError):
                    library_filename(name, 'SCHLIB')
                with self.assertRaises(DownloadError):
                    library_name(name)

    def test_unsupported_formats_are_rejected_before_network_access(self):
        for formats in (('WRL',), ('SYMBOL',), ('FOOTPRINT',),
                        ('JSON',), ('SVG',), ('STEP', 'SYMBOL'), ()):
            with self.subTest(formats=formats), patch.object(FakeApi, 'get_cad_data_of_component') as fetch:
                with self.assertRaises(DownloadError):
                    download_part('C2040', Options(self.folder, formats, bind_3d_models=False), FakeApi())
                fetch.assert_not_called()

    def test_missing_model_does_not_create_output_files(self):
        with patch('lcsc3d.services.backend.model_reference', return_value=None):
            result = download_part('C2040', Options(self.folder, bind_3d_models=False), FakeApi())
        self.assertEqual(result.status, '无模型')
        self.assertEqual(result.files, [])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_official_3d_formats_preserve_payload_without_conversion(self):
        with self.importer():
            result = download_part('C2040', Options(self.folder, ('STEP', 'OBJ'), bind_3d_models=False), FakeApi(obj=OBJ))
        self.assertEqual(result.status, '成功')
        self.assertEqual({Path(file).suffix for file in result.files}, {'.step', '.obj'})
        self.assertEqual(set(Path(result.folder).iterdir()), {Path(file) for file in result.files})
        self.assertEqual(next(Path(file) for file in result.files if file.endswith('.obj')).read_text(), OBJ)



if __name__ == '__main__':
    unittest.main()

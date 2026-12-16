"""Final EXE: native cart, inline quantities, orders and external cart link stub."""
import json
from pathlib import Path
import sys
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView
from lcsc3d.core.app_logging import log_event, get_log_directory
from lcsc3d.services.log_support import package_logs, clear_logs
from lcsc3d.services.commerce import CART_URL
from lcsc3d.selftests.favorites_selftest import OfflineStore, fixture_search, fixture_store_record
from lcsc3d.ui import commerce_actions
from lcsc3d.ui.favorites import FavoritesDialog


def start(window, folder):
    main = sys.modules[type(window).__module__]
    root = Path(folder).resolve(); root.mkdir(parents=True, exist_ok=True)
    report = dict(version=main.VERSION, frozen=bool(getattr(sys, 'frozen', False)))
    state = dict(mode='local-filter-start', deadline=time.monotonic() + 60, done=False)
    service = OfflineStore(); client = service.client()
    service.cart_steps = {'C2861386': 5, 'C507270': 10}
    filter_payload = fixture_search([('C2040', 'RP2040'), ('C20197', '4D03WGJ0102T5E'),
                                     ('C163691', 'SMDRS1275-152N')], 1, 3)
    filter_records = filter_payload['result']['searchResult']['productRecordList']
    filter_records[0]['productVO'].update(productType='单片机(MCU)', productGradePlateName='品牌甲',
                                          encapsulationModel='LQFN-56')
    filter_records[1]['productVO'].update(productType='电阻', productGradePlateName='品牌乙',
                                          encapsulationModel='0603')
    filter_records[2]['productVO'].update(productType='晶振', productGradePlateName='品牌甲',
                                          encapsulationModel='SMD5032')
    service.search_pages[('本地筛选', 1)] = filter_payload
    client.session.request('https://www.szlcsc.com/cas/login')
    client.account = client.account_info()
    window.request_component_info = lambda: None
    window.show_preview = lambda *args, **kw: None
    original_desktop = commerce_actions.QDesktopServices
    opened = []
    class Desktop:
        @staticmethod
        def openUrl(url):
            opened.append(url.toString())
            return True
    commerce_actions.QDesktopServices = Desktop
    dialog = window.bind_store(FavoritesDialog(window, client_factory=lambda: client, vault=False))
    dialog.request_detail = lambda product: None
    timer = QTimer(window); timer.setInterval(25)

    def finish(error=''):
        if state['done']:
            return
        state['done'] = True; timer.stop()
        report.update(success=not error, error=error, stage=state['mode'])
        (root / 'commerce-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
        commerce_actions.QDesktopServices = original_desktop
        dialog.shutdown()
        def close():
            if dialog.has_jobs():
                QTimer.singleShot(50, close)
                return
            service.close(); window.close(); QApplication.instance().exit(1 if error else 0)
        close()

    def tick():
        try:
            if time.monotonic() > state['deadline']:
                raise AssertionError('Native commerce verification timed out')
            mode = state['mode']
            if mode == 'local-filter-start':
                window.open_favorites()
                dialog.search_input.setText('本地筛选'); dialog.start_search()
                state['mode'] = 'local-filter'
            elif mode == 'local-filter' and not dialog.searching and not dialog.has_jobs() and dialog.search_items:
                bar = dialog.local_filters
                assert bar.isVisible() and dialog.search_table.rowCount() == 3
                remote = [row[1] for row in service.requests]
                assert '/query/product' in remote
                assert not any(path in remote for path in ('/common/data/resource-catalog-list-new.json',
                                                           '/query/param/agg', '/category/product'))
                category = bar.combos['category']
                assert category.count() > 1
                category.setCurrentIndex(category.findData('电阻'))
                QApplication.processEvents()
                visible = [dialog.search_table.item(row, 1).text() for row in range(3)
                           if not dialog.search_table.isRowHidden(row)]
                assert visible == ['C20197'], visible
                assert '筛选后显示 1' in dialog.search_hint.text()
                window.grab().save(str(root / 'native-filters.png'))
                bar.reset()
                assert all(not dialog.search_table.isRowHidden(row) for row in range(3))
                report['native_local_search_filters'] = True
                dialog.search_table.setRowCount(0); dialog.search_items = []; dialog.search_selected.clear()
                bar.set_items([]); bar.hide()
                state['mode'] = 'start'
            elif mode == 'start':
                window.open_favorites()
                assert [dialog.tabs.tabText(i) for i in range(4)] == ['搜索商品', '我的收藏', '购物车', '我的订单']
                rows = [dict(part='C2861386', title='TLV75718PDRVR', manufacturer='TI', package='WSON-6',
                             datasheet='https://www.ti.com/cn/lit/ds/symlink/tlv757p.pdf', details_complete=True,
                             min_quantity=5, quantity_step=5, price_tiers=[{'quantity': 5, 'end': 45, 'price': '0.50'},
                                 {'quantity': 50, 'end': None, 'price': '0.40'}]),
                        dict(part='C507270', title='TLV75718PDBVR', manufacturer='TI', package='SOT-23-5',
                             min_quantity=10, quantity_step=10, details_complete=True)]
                for product in rows:
                    dialog.append_row(dialog.search_table, product)
                table = dialog.search_table
                assert not hasattr(table, 'quantity_column') and not hasattr(table, 'step_column')
                headers = [table.horizontalHeaderItem(column).text() for column in range(table.columnCount())]
                assert '数量' not in headers and '递增量' not in headers and '单价 / 梯度' not in headers
                assert table.horizontalHeaderItem(1).text() == '商品编号'
                assert table.horizontalHeaderItem(table.price_column).text() == '单价'
                assert table.horizontalHeaderItem(table.stock_column).text() == '库存'
                assert table.horizontalHeaderItem(table.status_column).text() == '状态'
                for row in range(2):
                    for column in (table.price_column, table.stock_column, table.status_column):
                        assert table.cellWidget(row, column) is None
                assert table.item(0, table.price_column).text() == '¥0.5'
                assert table.item(1, table.price_column).text() == '—'
                assert table.item(0, table.stock_column).text() == '—'
                assert dialog.purchase_quantities['C2861386'] == 5
                assert dialog.purchase_quantities['C507270'] == 10
                report['read_only_search_table'] = True
                report['default_purchase_quantities'] = True
                for row in range(2):
                    table.item(row, 0).setCheckState(Qt.Checked)
                table.selectRow(0)
                table.item(1, 0).setCheckState(Qt.Checked)
                assert dialog.datasheet_button.isEnabled()
                menu = dialog.make_product_menu(dialog.context_products(table, 0), table)
                menu.actions()[0].trigger()
                assert 'C2861386' in window.ids
                assert window.table.columnCount() == 7
                assert window.purchase_quantities['C2861386'] == 5
                report['download_list_without_quantity'] = True
                report['context_download_and_quantity_sync'] = True
                for toast in list(window.notifications.toasts):
                    toast.close()
                window.grab().save(str(root / 'native-search.png'))
                menu.actions()[2].trigger(); menu.actions()[2].trigger()
                state['mode'] = 'added'
            elif mode == 'added' and not dialog.cart_busy:
                assert [row['productNumber'][0] for row in service.cart_adds] == ['5', '10']
                assert window._page_host.current_page() is dialog
                assert not hasattr(dialog, 'cart_dialog')
                assert not dialog.findChildren(QWebEngineView)
                report['inline_add_without_navigation'] = report['no_storefront_webview'] = True
                dialog.tabs.setCurrentIndex(2)
                state['mode'] = 'cart'
            elif mode == 'cart' and dialog.cart_panel.loaded:
                panel = dialog.cart_panel
                if any(panel.table.item(row, panel.table.thumbnail_column).icon().isNull() for row in range(panel.table.rowCount())):
                    return
                assert panel.table.rowCount() == 2
                assert panel.table.horizontalHeaderItem(1).text() == '商品编号'
                assert panel.table.horizontalHeaderItem(panel.table.stock_column).text() == '库存'
                assert panel.table.cellWidget(0, panel.table.stock_column) is None
                assert panel.table.cellWidget(0, panel.table.price_column) is None
                assert panel.table.item(0, panel.table.stock_column).text() == '4,321'
                assert not hasattr(panel, 'hint')
                assert all(panel.table.item(row, column) is None or column == 2
                           or panel.table.item(row, column).toolTip() == ('单击复制' if column == 1 else '')
                           for row in range(panel.table.rowCount())
                           for column in range(panel.table.columnCount()))
                assert panel.table.item(0, panel.table.thumbnail_column).toolTip() == ''
                part = panel.table.item(0, 1).text()
                status_before = dialog.status.text()
                panel.table.cellClicked.emit(0, 1)
                assert QApplication.clipboard().text() == part and dialog.status.text() == status_before
                panel.table.cellClicked.emit(0, panel.table.price_column)
                assert QApplication.clipboard().text() == part and dialog.status.text() == status_before
                report['cart_stock_read_only'] = True
                report['cart_hover_copy_verified'] = True
                report['cart_product_photos'] = True
                for toast in list(window.notifications.toasts):
                    toast.close()
                window.grab().save(str(root / 'native-cart.png'))
                panel.table.clearSelection()
                assert not panel.remove.isEnabled()
                before = len(service.requests)
                panel.open_cart.click()
                assert len(service.requests) == before
                state['mode'] = 'checkout'
            elif mode == 'checkout' and not dialog.cart_mutating:
                assert not service.cart_updates
                assert opened == [CART_URL]
                assert not service.checkout_requests
                report['external_cart_without_checkout'] = True
                dialog.tabs.setCurrentIndex(3)
                state['mode'] = 'orders'
            elif mode == 'orders' and dialog.orders_panel.loaded:
                assert dialog.orders_panel.table.item(0, 0).text() == 'TEST-20261013'
                assert all(dialog.orders_panel.table.item(row, column) is None
                           or dialog.orders_panel.table.item(row, column).toolTip() == ''
                           for row in range(dialog.orders_panel.table.rowCount())
                           for column in range(dialog.orders_panel.table.columnCount()) if column != 2)
                report['native_order_list'] = True
                window.grab().save(str(root / 'native-orders.png'))
                state['browser_count'] = len(opened)
                dialog.orders_panel.table.setCurrentCell(0, 0)
                dialog.orders_panel.table.cellClicked.emit(0, 0)
                state['mode'] = 'order-items'
            elif mode == 'order-items' and dialog.orders_panel.detail.loaded:
                panel = dialog.orders_panel
                detail = panel.detail
                if detail.table.item(0, detail.table.thumbnail_column).icon().isNull():
                    return
                report['order_product_photos'] = True
                assert panel.content.currentWidget() is detail and not detail.isWindow()
                assert detail.table.rowCount() == 2 and '¥12.50' in detail.summary.text()
                assert all(detail.table.item(row, column) is None or column == 2
                           or detail.table.item(row, column).toolTip() == ('单击复制' if column == 1 else '')
                           for row in range(detail.table.rowCount())
                           for column in range(detail.table.columnCount()))
                assert detail.back.geometry().x() > detail.details.geometry().x()
                detail_part = detail.table.item(0, 1).text()
                status_before = dialog.status.text()
                detail.table.cellClicked.emit(0, 1)
                QApplication.processEvents()
                assert any(w.isVisible() and w.objectName() == 'qtooltip_label'
                           and w.text() == '已复制商品编号' for w in QApplication.topLevelWidgets())
                assert QApplication.clipboard().text() == detail_part and dialog.status.text() == status_before
                report['order_detail_copy_and_back_right'] = True
                assert len(opened) == state['browser_count']
                window.grab().save(str(root / 'native-order-items.png'))
                detail.select.click(); detail.download.click()
                assert 'C2040' in window.ids and 'P-TOOL' not in window.ids
                detail.back.click()
                assert panel.content.currentWidget() is panel.list_page and panel.table.currentRow() == 0
                report['native_order_items_in_place'] = report['order_parts_to_download'] = True
                dialog.tabs.setCurrentIndex(0)
                assert dialog.search_table.cellWidget(0, dialog.search_table.price_column) is None
                assert dialog.purchase_quantities['C2861386'] == 5
                report['read_only_search_preserved_between_tabs'] = True
                batch_products = (
                    dict(part='C20618009', title='OD1EL89CEIBXE6YLC-100M', details_complete=True),
                    dict(part='C5832372', title='FTC252012S2R2MBCA', details_complete=True,
                         product_id='6763492'))
                service.details['6763492'] = {**fixture_store_record('C5832372'),
                                              'productId': '6763492', 'convesionRatio': 20}
                dialog.items = {product['part']: product for product in batch_products}
                dialog.tabs.setCurrentIndex(1)
                table = dialog.favorite_table
                table.setRowCount(0)
                for index, product in enumerate(batch_products):
                    dialog.append_row(table, product)
                    table.item(index, 0).setCheckState(Qt.Checked)
                service.cart_replies['C20618009'] = {'code': 402, 'msg': '商品已停售'}
                for toast in list(window.notifications.toasts):
                    toast.close()
                dialog.cart_button.click()
                state['mode'] = 'favorite-rules'
            elif mode == 'favorite-rules' and not dialog.cart_busy:
                assert '失败 2 项' in dialog.status.text()
                assert not any(row['productCode'][0] == 'C5832372' for row in service.cart_adds)
                table = dialog.favorite_table
                assert table.cellWidget(1, table.stock_column) is None
                assert not hasattr(table, 'step_column')
                assert dialog.purchase_quantities['C5832372'] == 20
                report['favorite_rules_checked_before_write'] = True
                for toast in list(window.notifications.toasts):
                    toast.close()
                dialog.cart_button.click()
                state['mode'] = 'batch-result'
            elif mode == 'batch-result' and not dialog.cart_busy:
                assert [row['productCode'][0] for row in service.cart_adds[-2:]] == ['C20618009', 'C5832372']
                assert '成功 1 项；失败 1 项；未确认 0 项；未发送 0 项' in dialog.status.text()
                assert 'C20618009' in dialog.status.text()
                assert '已停售' in dialog.favorite_table.item(0, 2).text()
                assert dialog.favorite_table.item(1, 0).checkState() == Qt.Unchecked
                entry = window.notifications.history.entries[0]
                assert 'C20618009 × 1：失败' in entry['details'] and 'C5832372 × 20：成功' in entry['details']
                report['batch_rejection_continues'] = report['per_item_cart_results'] = True
                state['capture_after'] = time.monotonic() + .4
                state['mode'] = 'batch-capture'
            elif mode == 'batch-capture' and time.monotonic() >= state['capture_after']:
                window.grab().save(str(root / 'native-batch-result.png'))
                dialog.clear_session()
                assert dialog.cart_panel.table.rowCount() == dialog.orders_panel.table.rowCount() == 0
                report['logout_clears_account_tables'] = True
                state['mode'] = 'finish'
            elif mode == 'finish' and not dialog.has_jobs():
                events = (get_log_directory() / 'LCSC3D.log').read_text('utf-8')
                assert all(event in events for event in ('cart.add_confirmed', 'orders.loaded',
                    'orders.detail_loaded', 'orders.download_import', 'image.thumbnails.finished',
                    'commerce.external_open', 'cart.response_rejected', 'cart.batch_item', 'cart.batch_completed', 'cart.batch_presented'))
                assert package_logs()['path'].is_file()
                assert not clear_logs()['failures']
                assert log_event('INFO', 'verification.native_commerce_after_clear')
                assert 'verification.native_commerce_after_clear' in (get_log_directory() / 'LCSC3D.log').read_text('utf-8')
                report['logs_package_and_continue_after_clear'] = True
                report['single_native_window'] = [w for w in QApplication.topLevelWidgets()
                    if w.isVisible() and w.objectName() != 'qtooltip_label'] == [window]
                assert report['single_native_window']
                finish()
        except Exception as exc:
            finish(type(exc).__name__ + ': ' + str(exc))
    timer.timeout.connect(tick); timer.start()

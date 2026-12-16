"""Native cart/order data and bounded writes; checkout continues in the browser."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from urllib.parse import unquote, urlencode

from lcsc3d.core.app_logging import log_event, traced, safe_part, record_error
from lcsc3d.core.errors import Cancelled
from lcsc3d.services.store import (PART, StoreError, SessionExpired, check_cancelled, quantity, decimal_number,
                                  text, public_url, MAX_PARTS, product_introduction, stock_quantity)

CART_URL = 'https://cart.szlcsc.com/cart/display.html'
ORDERS_URL = 'https://member.szlcsc.com/member/order/list.html'
CART_API = 'https://cart-api.szlcsc.com'
CART_WEB = 'https://cart.szlcsc.com'
ORDERS_API = 'https://order-api.szlcsc.com/member/order/list'
CART_QUICK_API = CART_API + '/cart/quick'
CART_GROUP_LIST_API = CART_API + '/cart/group/list'
CART_CREATE_API = CART_API + '/cart/member/manage/create'
CART_UPDATE_URL = CART_WEB + '/cart/member/manage/update'
CART_MOVE_API = CART_API + '/cart/move'
ITEM_GROUP_LIST_API = CART_API + '/cart/item/group/list'
ITEM_GROUP_CREATE_API = CART_API + '/cart/item/group/create'
ITEM_GROUP_UPDATE_API = CART_API + '/cart/item/group/update'
ITEM_GROUP_DELETE_API = CART_API + '/cart/item/group/delete'
ITEM_GROUP_MOVE_API = CART_API + '/cart/item/group/move'
CART_HEADERS = {'Origin': CART_WEB, 'Referer': CART_URL}
CART_CODE = re.compile(r'[\w-]{1,100}\Z')
SHOP_CAR_ID = re.compile(r'[\w-]{1,64}\Z')
MAX_CART_QUANTITY = 999999999
CART_ERRORS = {'out_of_stock': '商品不可售', 'cannot_buy': '商品不可购买', 'quantity_below_threshold': '数量未达门槛'}
OVERSEAS_LISTS = ('arrowProductList', 'digikeyProductList', 'mouserProductList', 'vericalProductList',
    'avnetUsProductList', 'avnetEurProductList', 'avnetAsiaProductList', 'futureProductList',
    'elementProductList', 'onlinecomponentsList', 'rscomponentsList', 'corestaffList', 'ttiList',
    'tmeList', 'rutronikList', 'powellProductList', 'sagerProductList', 'chip1stopProductList',
    'questcompProductList', 'element14UkProductList', 'heilindProductList', 'tiOvsProductList',
    'burklinProductList', 'ttiEurProductList', 'avnetEuEbvProductList', 'avnetEuSilicaProductList', 'flipProductList')

REJECTION_REASONS = {
    'unavailable': '商品已停售或下架，无法加购。',
    'stock_limit': '商城提示库存不足，请核对商品库存。',
    'quantity_rule': '购买数量不符合起订量或递增量要求。',
    'purchase_limit': '购买数量超出商城限购要求。',
    'price_unavailable': '商品暂无可用报价，请在商城商品页确认。',
    'store_rejected': '商城拒绝加购，请在商城商品页核对购买条件。',
    'invalid_part': '器件编号无效。',
    'rules_unavailable': '购买规则暂未核实，本项未发送，请稍后重试。',
}


class CartItemRejected(StoreError):
    """A local validation or explicit business refusal; no retry is needed."""
    def __init__(self, reason, *, service_code=None, stage='preflight'):
        self.commerce_reason = reason if reason in REJECTION_REASONS else 'store_rejected'
        self.commerce_stage = stage
        super().__init__(REJECTION_REASONS[self.commerce_reason], service_code=service_code)


def rejection_reason(message):
    # Only emit predefined categories/text. Never copy an arbitrary response to
    # logs or persisted notifications, where it might include account data.
    message = text(message, 1000)
    for reason, phrases in (
        ('unavailable', ('停售', '下架', '停止销售')),
        ('stock_limit', ('库存不足', '超过库存', '超出库存', '无库存')),
        ('quantity_rule', ('起订量', '递增量', '整数倍', '最小购买量')),
        ('purchase_limit', ('限购', '最大购买量')),
        ('price_unavailable', ('暂无报价', '暂无价格', '无价格', '未报价')),
    ):
        if any(phrase in message for phrase in phrases):
            return reason
    return 'store_rejected'


def purchase_rules_known(product):
    return bool(product.get('purchase_rules_known', True) and quantity(product.get('min_quantity'))
                and quantity(product.get('quantity_step')))


def current_cart(client):
    with client.session.lock:
        for cookie in client.session.cookies:
            if cookie.name != 'currentCartVo' or cookie.is_expired() or cookie.domain.lstrip('.') != 'szlcsc.com':
                continue
            try:
                value = json.loads(unquote(cookie.value)).get('cartCode')
                if isinstance(value, str) and re.fullmatch(r'[\w-]{1,100}', value):
                    return value
            except (ValueError, AttributeError):
                pass
    return ''


def cart_request(client, path, *, form=None, payload=None, cancelled=None, headers=None):
    request_headers = dict(CART_HEADERS)
    request_headers.update(headers or {})
    result = client._json(path if path.startswith('https://') else CART_API + path,
                          form=form, payload=payload, cancelled=cancelled, headers=request_headers)
    if result.get('code') != 200:
        code = result.get('code')
        reason = rejection_reason(result.get('msg'))
        rejected = path == '/cart/quick' and type(code) is int and code == 402
        log_event('WARNING', 'cart.response_rejected', service_code=code if type(code) is int else None,
                  reason=reason, disposition='rejected' if rejected else 'unconfirmed',
                  reason_source='response_message' if reason != 'store_rejected' else 'unknown',
                  response_message_present=bool(text(result.get('msg'), 1000)))
        if rejected:
            raise CartItemRejected(reason, service_code=code, stage='response')
        raise StoreError('商城未接受操作，请刷新购物车核对库存、数量或商品限制。', service_code=result.get('code'))
    details = result.get('result')
    if isinstance(details, dict) and (details.get('hkAddFail') or details.get('shifting')):
        log_event('WARNING', 'cart.partial_response', hk_add_failed=bool(details.get('hkAddFail')),
                  shifting=bool(details.get('shifting')))
        raise StoreError('商城未完成操作，请刷新购物车核对商品限制。')
    return result


def money(value):
    number = decimal_number(value)
    return format(number, 'f') if number is not None else ''


def safe_shop_car_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ''
    value = str(value).strip()
    return value if SHOP_CAR_ID.fullmatch(value) else ''


def valid_cart_code(value, *, optional=False):
    if value in (None, '') and optional:
        return ''
    if not isinstance(value, str) or not CART_CODE.fullmatch(value):
        raise StoreError('购物车标识无效，请刷新后重试。')
    return value


def cart_items(payload):
    """Use the same explicit cart groups as the official cart application."""
    result = payload.get('result') if isinstance(payload, dict) else None
    cart = result.get('shoppingCartVO') if isinstance(result, dict) else None
    if not isinstance(payload, dict) or payload.get('code') != 200 or not isinstance(cart, dict):
        raise StoreError('购物车数据格式已变化，请稍后刷新。')
    groups = cart.get('cartItemGroups')
    grouped = bool(result.get('isCartItemGroup') and isinstance(groups, list) and groups)
    groups = [(group, True) for group in groups if isinstance(group, dict)] if grouped else [(cart, False)]
    output, seen = [], set()
    for group, is_group in groups:
        if not isinstance(group, dict):
            continue
        group_id = str(group.get('cartItemGroupId') or '') if is_group else ''
        group_name = text(group.get('cartItemGroupName'), 40) if is_group else ''
        for band, currency, ratio_field, region in (
                ('rmbCnShoppingCart', '¥', 'convesionRatio', 'cn'),
                ('rmbHkShoppingCart', '¥', 'hkConvesionRatio', 'hk-rmb'),
                ('dollerHkShoppingCart', '$', 'hkConvesionRatio', 'hk-usd'),
                ('shoppingCartOverseaVO', '¥', 'convesionRatio', 'overseas')):
            section = group.get(band) or {}
            if not isinstance(section, dict):
                continue
            kinds = OVERSEAS_LISTS + ('cnOverseasProductList',) if region == 'overseas' else ('currentlyProductList', 'isNeedProductList', 'isFreeProductList')
            for kind in kinds:
                rows = section.get(kind) or []
                if not isinstance(rows, list):
                    raise StoreError('购物车商品列表无法识别，请刷新后重试。')
                for raw in rows:
                    if not isinstance(raw, dict):
                        continue
                    key = text(raw.get('shopCarMapKey'), 240)
                    if not key:
                        raise StoreError('购物车商品标识缺失，请刷新后重试。')
                    if key in seen:
                        continue
                    seen.add(key)
                    ratio = decimal_number(raw.get(ratio_field)) or Decimal(1)
                    packs = decimal_number(raw.get('productNumber'))
                    amount = quantity(packs * ratio) if packs is not None else None
                    if amount is None or not 1 <= amount <= MAX_CART_QUANTITY:
                        raise StoreError('购物车数量无法识别，已停止显示以避免误购。')
                    price = money(raw.get('productConsultPrice'))
                    if not price and decimal_number(raw.get('lineMoney')) is not None:
                        price = format(decimal_number(raw.get('lineMoney')) / amount, 'f')
                    output.append(dict(key=key, part=text(raw.get('productCode'), 48),
                        title=text(raw.get('productModel') or raw.get('productName')),
                        description=product_introduction(raw, text(raw.get('productModel') or raw.get('productName'))),
                        shop_car_id=safe_shop_car_id(raw.get('shopCarId')),
                        group_id=group_id, group_name=group_name,
                        manufacturer=text(raw.get('productGradePlateName') or raw.get('brandName')),
                        category=text(raw.get('productType')),
                        product_id=str(raw.get('productId') or ''), package=text(raw.get('encapsulationModel') or raw.get('encapStandard')),
                        quantity=amount, ratio=str(ratio), price=price, total=money(raw.get('lineMoney')),
                        currency=currency, region=region, checked=bool(raw.get('checked') or raw.get('isChecked')),
                        unit=text(raw.get('productUnit'), 20) or '个',
                        minimum=(quantity(raw.get('minBuyNumber')) or 1) * (quantity(ratio) or 1),
                        quantity_step=(quantity(ratio) or 1) if region in ('cn', 'overseas') else 1,
                        stock=stock_quantity(raw),
                        available=raw.get('errStatus') not in CART_ERRORS,
                        status=CART_ERRORS.get(raw.get('errStatus')) or ('待订货' if kind == 'isNeedProductList' else '现货'),
                        image=public_url(raw.get('breviaryImageUrl'))))
                    if len(output) > MAX_PARTS:
                        raise StoreError('购物车商品过多，请先在商城整理后刷新。')
    if not output and (quantity(cart.get('cartTotalSize')) or 0) > 0:
        raise StoreError('购物车商品分组无法识别，请刷新后重试。')
    return output


def cart_payload(payload):
    result = payload.get('result') if isinstance(payload, dict) else None
    cart = result.get('shoppingCartVO') if isinstance(result, dict) else None
    if not isinstance(payload, dict) or payload.get('code') != 200 or not isinstance(cart, dict):
        raise StoreError('购物车数据格式已变化，请稍后刷新。')
    return result, cart


def cart_item_groups(payload):
    """Group metadata from the official grouped cart display payload."""
    result, cart = cart_payload(payload)
    raw_groups = cart.get('cartItemGroups')
    if not result.get('isCartItemGroup') or not isinstance(raw_groups, list):
        return []
    output = []
    for group in raw_groups:
        if not isinstance(group, dict):
            continue
        group_id = str(group.get('cartItemGroupId') or '')
        name = text(group.get('cartItemGroupName'), 40)
        if not SHOP_CAR_ID.fullmatch(group_id) or not name:
            continue
        count = quantity(group.get('cartItemCount'))
        total = quantity(group.get('cartTotalSize'))
        output.append(dict(id=group_id, name=name,
                           count=count if count is not None else total or 0,
                           is_default=bool(group.get('isDefault'))))
    return output


def _cart_action(client, url, *, form=None, payload=None, cancelled=None, operation='cart.operation'):
    result = cart_request(client, url, form=form, payload=payload, cancelled=cancelled)
    if result.get('code') != 200:
        code = result.get('code')
        log_event('WARNING', 'cart.operation_rejected', operation=operation,
                  service_code=code if type(code) is int and not isinstance(code, bool) else None)
        raise StoreError('商城未接受购物车操作，请刷新后重试。',
                         service_code=code if type(code) is int and not isinstance(code, bool) else None)
    return result


def _object_result(result, message):
    data = result.get('result')
    if not isinstance(data, (dict, list)):
        raise StoreError(message)
    return data


def _cart_list_rows(data):
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    keys = {str(key).casefold(): value for key, value in data.items()}
    if any(key in keys for key in ('cartcode', 'cartname', 'cart_code', 'cart_name', 'isdefault', 'is_default')):
        return [data]
    for key in ('cartlist', 'cartinfolist', 'cartinfo', 'carts', 'cartgrouplist', 'list', 'records',
                'datalist', 'data', 'result'):
        value = keys.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            nested = _cart_list_rows(value)
            if nested:
                return nested
    return []


def _cart_field(row, *names):
    normalized = {str(key).casefold(): value for key, value in row.items()}
    for name in names:
        if name.casefold() in normalized:
            return normalized[name.casefold()]
    return None


def _fallback_cart(client):
    return dict(code=current_cart(client), name='购物车', count=0, is_default=True, remark='')


@traced('cart.groups', level='INFO')
def read_cart_list(client, cancelled=None):
    try:
        result = _cart_action(client, CART_GROUP_LIST_API, cancelled=cancelled, operation='cart.list')
    except SessionExpired:
        raise
    except StoreError as error:
        code = getattr(error, 'service_code', None)
        log_event('WARNING', 'cart.list_fallback', reason='request_failed',
                  service_code=code if type(code) is int and not isinstance(code, bool) else None, count=1)
        return [_fallback_cart(client)]
    data = result.get('result')
    rows = _cart_list_rows(data)
    output = []
    for raw in rows:
        if isinstance(raw, (str, int)) and not isinstance(raw, bool):
            raw = {'cartCode': raw}
        if not isinstance(raw, dict):
            continue
        for nested_key in ('cart', 'cartInfo', 'cartVO', 'shoppingCart'):
            nested = _cart_field(raw, nested_key)
            if isinstance(nested, dict):
                raw = {**raw, **nested}
                break
        if not any(_cart_field(raw, key) is not None for key in
                   ('cartCode', 'cart_code', 'code', 'cartName', 'cart_name', 'name', 'isDefault', 'is_default')):
            continue
        code = _cart_field(raw, 'cartCode', 'cart_code', 'code')
        code = str(code).strip() if isinstance(code, (str, int)) and not isinstance(code, bool) else ''
        is_default = bool(_cart_field(raw, 'isDefault', 'is_default', 'default'))
        if not CART_CODE.fullmatch(code) and (is_default or len(rows) == 1):
            code = current_cart(client)
        if code and not CART_CODE.fullmatch(code):
            continue
        name = text(_cart_field(raw, 'cartName', 'cart_name', 'name'), 40) or '购物车'
        count = quantity(_cart_field(raw, 'productCount', 'product_count', 'itemCount', 'count'))
        output.append(dict(code=code, name=name, count=count if count is not None else 0,
                           is_default=is_default, remark=text(_cart_field(raw, 'remark'), 60)))
    if not output:
        log_event('WARNING', 'cart.list_fallback', reason='unrecognized_rows', count=len(rows) if isinstance(rows, list) else 0)
        output = [_fallback_cart(client)]
    log_event('INFO', 'cart.list_loaded', count=len(output))
    return output


@traced('cart.create', lambda client, name, **kw: {'name_chars': len(name) if isinstance(name, str) else 0}, level='INFO')
def create_cart(client, name, cancelled=None):
    name = text(name, 100).strip()
    if not 2 <= len(name) <= 15:
        raise StoreError('购物车名称需为 2–15 个字符。')
    result = _cart_action(client, CART_CREATE_API, payload={'cartName': name},
                          cancelled=cancelled, operation='cart.create')
    data = result.get('result') if isinstance(result.get('result'), dict) else {}
    code = data.get('cartCode')
    code = str(code).strip() if isinstance(code, (str, int)) and not isinstance(code, bool) else ''
    if not CART_CODE.fullmatch(code):
        raise StoreError('商城未返回新购物车信息，请刷新后重试。')
    log_event('INFO', 'cart.created')
    return dict(code=code, name=text(data.get('cartName'), 40) or name, count=0,
                is_default=bool(data.get('isDefault')), remark='')


@traced('cart.rename', level='INFO')
def rename_cart(client, cart_code, name, cancelled=None):
    cart_code = valid_cart_code(cart_code)
    name = text(name, 100).strip()
    if not 2 <= len(name) <= 15:
        raise StoreError('购物车名称需为 2–15 个字符。')
    _cart_action(client, CART_UPDATE_URL, payload={'cartCode': cart_code, 'cartName': name},
                 cancelled=cancelled, operation='cart.rename')
    log_event('INFO', 'cart.renamed')


@traced('cart.item_groups', level='INFO')
def read_item_groups(client, cart_code='', cancelled=None):
    cart_code = valid_cart_code(cart_code or current_cart(client), optional=True)
    url = ITEM_GROUP_LIST_API + ('?' + urlencode({'cartCode': cart_code}) if cart_code else '')
    result = _cart_action(client, url, cancelled=cancelled, operation='cart.item_groups')
    data = result.get('result')
    if not isinstance(data, dict):
        raise StoreError('购物车分组数据格式已变化，请稍后刷新。')
    rows = data.get('cartItemGroupList') or []
    if not isinstance(rows, list):
        raise StoreError('购物车分组数据格式已变化，请稍后刷新。')
    groups = []
    for row in rows:
        if not isinstance(row, dict):
            raise StoreError('购物车分组数据无法识别，请刷新后重试。')
        group_id = row.get('cartItemGroupId')
        group_id = str(group_id).strip() if isinstance(group_id, (str, int)) and not isinstance(group_id, bool) else ''
        name = text(row.get('cartItemGroupName'), 40)
        if not SHOP_CAR_ID.fullmatch(group_id) or not name:
            raise StoreError('购物车分组数据无法识别，请刷新后重试。')
        count = quantity(row.get('cartItemCount'))
        groups.append(dict(id=group_id, name=name, count=count if count is not None else 0,
                           is_default=bool(row.get('isDefault'))))
    enabled = data.get('isEnable', True) is not False
    log_event('INFO', 'cart.item_groups_loaded', count=len(groups), enabled=enabled)
    return dict(enabled=enabled, groups=groups)


def _group_name(name):
    name = text(name, 100).strip()
    if not 1 <= len(name) <= 20:
        raise StoreError('分组名称需为 1–20 个字符。')
    return name


def _group_id(value):
    text_value = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ''
    if not SHOP_CAR_ID.fullmatch(text_value):
        raise StoreError('购物车分组标识无效，请刷新后重试。')
    return text_value


@traced('cart.group.create', lambda client, cart_code, name, **kw: {'move_selected': bool(kw.get('move_items'))}, level='INFO')
def create_item_group(client, cart_code, name, *, move_items=False, cancelled=None):
    cart_code = valid_cart_code(cart_code or current_cart(client), optional=True)
    name = _group_name(name)
    _cart_action(client, ITEM_GROUP_CREATE_API, form={
        'cartCode': cart_code, 'cartItemGroupName': name,
        'isMoveCartItems': 'true' if move_items else 'false'}, cancelled=cancelled, operation='cart.group.create')
    log_event('INFO', 'cart.item_group_created', move_selected=bool(move_items))


@traced('cart.group.rename', level='INFO')
def rename_item_group(client, group_id, name, cancelled=None):
    _cart_action(client, ITEM_GROUP_UPDATE_API, form={
        'cartItemGroupId': _group_id(group_id), 'cartItemGroupName': _group_name(name)},
        cancelled=cancelled, operation='cart.group.rename')
    log_event('INFO', 'cart.item_group_renamed')


@traced('cart.group.delete', lambda client, group_id, **kw: {'delete_items': bool(kw.get('delete_items'))}, level='INFO')
def delete_item_group(client, group_id, *, delete_items=False, cancelled=None):
    _cart_action(client, ITEM_GROUP_DELETE_API, form={
        'cartItemGroupId': _group_id(group_id),
        'isDeleteCartItems': 'true' if delete_items else 'false'},
        cancelled=cancelled, operation='cart.group.delete')
    log_event('INFO', 'cart.item_group_deleted', delete_items=bool(delete_items))


def _shop_car_ids(rows):
    ids = []
    for row in rows or []:
        value = safe_shop_car_id(row.get('shop_car_id') if isinstance(row, dict) else None)
        if not value:
            raise StoreError('部分商品缺少购物车条目信息，请刷新后重试。')
        if value not in ids:
            ids.append(value)
    if not ids:
        raise StoreError('请先选择购物车商品。')
    return ids


@traced('cart.group.move', lambda client, group_id, rows, **kw: {'count': len(rows or [])}, level='INFO')
def move_to_group(client, group_id, rows, cancelled=None):
    _cart_action(client, ITEM_GROUP_MOVE_API, form={
        'cartItemGroupId': _group_id(group_id), 'shoppingCartIds': ','.join(_shop_car_ids(rows))},
        cancelled=cancelled, operation='cart.group.move')
    log_event('INFO', 'cart.items_moved_to_group', count=len(rows))


@traced('cart.move', lambda client, source, target, rows, **kw: {'count': len(rows or [])}, level='INFO')
def move_to_cart(client, cart_code, target_cart_code, rows, cancelled=None):
    cart_code = valid_cart_code(cart_code or current_cart(client), optional=True)
    target_cart_code = valid_cart_code(target_cart_code)
    if cart_code and cart_code == target_cart_code:
        raise StoreError('目标购物车与当前购物车相同。')
    _cart_action(client, CART_MOVE_API, form={
        'cartCode': cart_code, 'targetCartCode': target_cart_code, 'ck': '~'.join(_shop_car_ids(rows))},
        cancelled=cancelled, operation='cart.move')
    log_event('INFO', 'cart.items_moved_to_cart', count=len(rows))


@traced('cart.read')
def read_cart(client, cancelled=None, *, cart_code=None):
    cart_code = valid_cart_code(cart_code, optional=True) if cart_code else current_cart(client)
    payload = cart_request(client, '/cart/display?' + urlencode({'isInit': 'true', 'cartCode': cart_code}),
                           cancelled=cancelled)
    rows = cart_items(payload)
    log_event('INFO', 'cart.loaded', count=len(rows))
    return rows


@traced('cart.read_data')
def read_cart_data(client, cancelled=None, *, cart_code=''):
    cart_code = valid_cart_code(cart_code or current_cart(client), optional=True)
    payload = cart_request(client, '/cart/display?' + urlencode({'isInit': 'true', 'cartCode': cart_code}),
                           cancelled=cancelled)
    rows = cart_items(payload)
    groups = cart_item_groups(payload)
    log_event('INFO', 'cart.loaded', count=len(rows), groups=len(groups))
    return dict(cart_code=cart_code, rows=rows, groups=groups)


def validate_quantity(amount, minimum=1, step=1):
    if type(amount) is not int or not max(1, minimum) <= amount <= MAX_CART_QUANTITY:
        raise StoreError('请输入不低于起订量的有效数量。')
    if amount % max(1, step):
        raise StoreError('购买数量必须是递增量的整数倍。')


@traced('cart.add', lambda client, product, amount, **kw: {'part': safe_part(product.get('part')), 'quantity': amount}, level='INFO')
def add_to_cart(client, product, amount, cancelled=None, *, cart_code=None):
    part = str(product.get('part', '')).upper()
    if not PART.fullmatch(part):
        raise CartItemRejected('invalid_part')
    if product.get('purchase_status') == 'unavailable':
        raise CartItemRejected('unavailable')
    try:
        validate_quantity(amount, quantity(product.get('min_quantity')) or 1, quantity(product.get('quantity_step')) or 1)
    except StoreError:
        raise CartItemRejected('quantity_rule') from None
    check_cancelled(cancelled)
    cart_code = valid_cart_code(cart_code, optional=True) if cart_code else current_cart(client)
    form = {'productCode': part, 'productNumber': amount}
    if cart_code:
        form['cartCode'] = cart_code
    cart_request(client, '/cart/quick', form=form, cancelled=cancelled)
    log_event('INFO', 'cart.add_confirmed', part=safe_part(part), quantity=amount)
    return {'product': product, 'quantity': amount}


@traced('cart.batch', lambda client, rows, **kw: {'requested_count': len(rows)}, level='INFO')
def add_cart_batch(client, rows, cancelled=None, *, cart_code=None):
    """Continue explicit item rejections; stop uncertain writes without replay."""
    result = {'items': [], 'products': [], 'session_expired': False, 'stop_reason': ''}

    def item(index, status, reason='', error=None):
        product, amount = rows[index]
        code = getattr(error, 'service_code', None)
        row = dict(part=safe_part(product.get('part')) or '—', quantity=amount, status=status,
                   reason=reason, service_code=code if type(code) is int else None,
                   request_attempted=status != 'not_sent' and getattr(error, 'commerce_stage', '') != 'preflight')
        result['items'].append(row)
        fields = dict(index=index + 1, part=safe_part(product.get('part')), quantity=amount,
                      disposition=status, reason=reason, service_code=row['service_code'],
                      request_attempted=row['request_attempted'])
        if error:
            record_error(error, 'cart.batch_item', level='WARNING', **fields)
        else:
            log_event('INFO', 'cart.batch_item', **fields)

    def remaining(start, reason):
        result['stop_reason'] = reason
        for index in range(start, len(rows)):
            item(index, 'not_sent', reason)

    def complete():
        counts = {status: sum(row['status'] == status for row in result['items'])
                  for status in ('added', 'rejected', 'unconfirmed', 'not_sent')}
        log_event('WARNING' if counts['rejected'] or counts['unconfirmed'] or counts['not_sent'] else 'INFO',
                  'cart.batch_completed', count=counts['added'], failed_count=counts['rejected'],
                  unconfirmed_count=counts['unconfirmed'], pending_count=counts['not_sent'],
                  stop_reason=result['stop_reason'])
        return result

    try:
        check_cancelled(cancelled)
        client.account_info(cancelled)
    except Cancelled:
        remaining(0, 'cancelled'); complete()
        raise
    except Exception as error:
        result['session_expired'] = isinstance(error, SessionExpired)
        reason = 'session_expired' if result['session_expired'] else 'account_check_failed'
        record_error(error, 'cart.batch_preflight_failed', reason=reason)
        remaining(0, reason)
        return complete()

    for index, (product, amount) in enumerate(rows):
        request_attempted = False
        if cancelled is not None and cancelled.is_set():
            remaining(index, 'cancelled'); complete()
            raise Cancelled()
        try:
            if product.get('purchase_status') != 'unavailable' and not purchase_rules_known(product):
                try:
                    product = client.product(product, cancelled) or product
                except Cancelled:
                    raise
                except SessionExpired as error:
                    result['session_expired'] = True
                    item(index, 'not_sent', 'session_expired', error)
                    remaining(index + 1, 'session_expired')
                    break
                except Exception as error:
                    item(index, 'not_sent', 'rules_unavailable', error)
                    continue
                result['products'].append({key: product[key] for key in
                    ('part', 'min_quantity', 'quantity_step', 'purchase_rules_known', 'purchase_status') if key in product})
                log_event('INFO', 'cart.purchase_rules', part=safe_part(product.get('part')),
                          minimum=quantity(product.get('min_quantity')), increment=quantity(product.get('quantity_step')),
                          available=product.get('purchase_status') != 'unavailable', known=purchase_rules_known(product))
                if product.get('purchase_status') != 'unavailable' and not purchase_rules_known(product):
                    item(index, 'not_sent', 'rules_unavailable')
                    continue
            request_attempted = True
            add_to_cart(client, product, amount, cancelled=cancelled, cart_code=cart_code)
        except CartItemRejected as error:
            item(index, 'rejected', error.commerce_reason, error)
            continue
        except Cancelled:
            if request_attempted:
                item(index, 'unconfirmed', 'cancelled_during_request')
            remaining(index + 1 if request_attempted else index, 'cancelled'); complete()
            raise
        except SessionExpired as error:
            result['session_expired'] = True
            item(index, 'rejected', 'session_expired', error)
            remaining(index + 1, 'session_expired')
            break
        except Exception as error:
            item(index, 'unconfirmed', 'request_unconfirmed', error)
            remaining(index + 1, 'previous_unconfirmed')
            break
        else:
            item(index, 'added')
    return complete()


def cart_key(row):
    key = row.get('key')
    if not isinstance(key, str) or not key or len(key) > 240 or any(c in key for c in ',@\r\n'):
        raise StoreError('购物车商品标识无效，请刷新。')
    return key


@traced('cart.quantity', lambda client, row, amount, **kw: {'part': safe_part(row.get('part')), 'quantity': amount}, level='INFO')
def update_quantity(client, row, amount, cancelled=None, *, cart_code=None):
    validate_quantity(amount, row.get('minimum', 1), row.get('quantity_step', 1))
    ratio = decimal_number(row.get('ratio'))
    if not ratio:
        raise StoreError('商品包装换算数据无效，请刷新购物车。')
    cart_code = valid_cart_code(cart_code, optional=True) if cart_code else current_cart(client)
    return cart_request(client, '/cart/update', form={'cartKey': cart_key(row),
        'productNumber': format(Decimal(amount) / ratio, 'f'), 'cartCode': cart_code}, cancelled=cancelled)


@traced('cart.remove', lambda client, rows, **kw: {'count': len(rows)}, level='INFO')
def remove_items(client, rows, cancelled=None, *, cart_code=None):
    cart_code = valid_cart_code(cart_code, optional=True) if cart_code else current_cart(client)
    return cart_request(client, '/cart/delete', payload={'cartKeyList': [cart_key(row) for row in rows],
        'isSelectAll': False, 'cartCode': cart_code}, cancelled=cancelled)


def safe_display(value, limit=240):
    return '' if isinstance(value, str) and value.startswith('SMEncrypt#') else text(value, limit)


def order_page(payload, expected_page):
    result = payload.get('result') if isinstance(payload, dict) else None
    page = result.get('page') if isinstance(result, dict) else None
    rows = result.get('customerOrderList') if isinstance(result, dict) else None
    if not isinstance(payload, dict) or payload.get('code') != 200 or not isinstance(page, dict) or not isinstance(rows, list):
        raise StoreError('订单列表数据格式已变化，请稍后刷新。')
    current, size, total = (quantity(page.get(k)) for k in ('currPage', 'pageRow', 'totalRow'))
    if current != expected_page or not size or size > 100 or total is None:
        raise StoreError('订单分页数据异常，请重新查询。')
    if not rows and total > (current - 1) * size:
        raise StoreError('订单分页为空，请重新查询，避免遗漏订单。')
    statuses, payments = result.get('orderStatusMap') or {}, result.get('onlineDefrayStatusMap') or {}
    if not isinstance(statuses, dict) or not isinstance(payments, dict):
        raise StoreError('订单状态数据无法识别。')
    output = []
    for row in rows[:size]:
        if not isinstance(row, dict):
            continue
        identity = safe_display(row.get('uuid'), 100)
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', identity):
            continue
        details = row.get('orderDetailVOList') or []
        products = [safe_display(v.get('productCode'), 48) + ' ' + safe_display(v.get('productModel'))
                    for v in details if isinstance(v, dict)] if isinstance(details, list) else []
        output.append(dict(identity=identity, code=safe_display(row.get('orderCode')), date=safe_display(row.get('orderTime')),
            summary='；'.join(products) or '元器件订单', total=money(row.get('orderTotalMoney')),
            currency='$' if row.get('currencyType') == 'USD' else '¥',
            status=text(statuses.get(row.get('orderStatus'))) or safe_display(row.get('orderStatus')),
            payment=text(payments.get(row.get('onlineDefrayStatus'))) or safe_display(row.get('onlineDefrayStatus')),
            url='https://member.szlcsc.com/member/order/details.html?' + urlencode({'uuid': identity})))
    if len(output) != len(rows):
        raise StoreError('部分订单数据无法识别，请刷新后重试。')
    return dict(items=output, page=current, total=total, pages=(total + size - 1) // size)


@traced('orders.read', lambda client, page=1, **kw: {'page': page})
def read_orders(client, page=1, *, keyword='', status='', cancelled=None):
    if type(page) is not int or page < 1:
        raise StoreError('订单页码无效。')
    query = {'currentPage': page, 'pageSize': 20, 'searchKeywords': text(keyword, 160)}
    if status == 'wait':
        query['onlineDefrayStatus'] = 'wait'
    elif status in ('wait_audit', 'notSend', 'already_send', 'canceled'):
        query['orderStatus'] = status
    result = client._json(ORDERS_API + '?' + urlencode(query), cancelled=cancelled,
                          headers={'Origin': 'https://member.szlcsc.com', 'Referer': ORDERS_URL})
    result = order_page(result, page)
    log_event('INFO', 'orders.loaded', count=len(result['items']), page=page)
    return result

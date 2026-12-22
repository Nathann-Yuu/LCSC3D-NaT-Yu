"""Storefront errors and small value parsers shared without client coupling."""
from decimal import Decimal, InvalidOperation
import re
from urllib.parse import urlsplit

from lcsc3d.core.errors import Cancelled

PART = re.compile(r'C[0-9]{1,18}\Z', re.I)


def public_url(url):
    """Discard non-web URLs before opening catalog links or loading images."""
    if not isinstance(url, str):
        return ''
    if url.startswith('//'):
        url = 'https:' + url
    try:
        p = urlsplit(url)
        return url if p.scheme == 'https' and p.hostname and not p.username and not p.password else ''
    except ValueError:
        return ''


class StoreError(ValueError):
    def __init__(self, message, *, service_code=None):
        super().__init__(message)
        self.service_code = service_code if type(service_code) is int else None


class SessionExpired(StoreError):
    pass


class CaptchaRequired(StoreError):
    def __init__(self, scene):
        super().__init__('请完成图片验证码后继续登录。')
        self.scene = scene


class CustomerCodeRequired(StoreError):
    def __init__(self, customers):
        super().__init__('检测到多个客编，请选择需要使用的客编。', service_code=2015)
        self.customers = tuple(customers)


def check_cancelled(cancelled):
    if cancelled is not None and cancelled.is_set():
        raise Cancelled()


def text(value, limit=240):
    return value[:limit].strip() if isinstance(value, str) else ''


def product_id(value):
    value = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ''
    return value if value.isdigit() and len(value) <= 18 else ''


def decimal_number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    raw = str(value).strip()
    if not raw or len(raw) > 64:
        return None
    try:
        number = Decimal(raw)
        return number if number.is_finite() and number >= 0 and -30 <= number.adjusted() <= 18 else None
    except InvalidOperation:
        return None


def quantity(value):
    number = decimal_number(value)
    return int(number) if number is not None and number == number.to_integral_value() else None
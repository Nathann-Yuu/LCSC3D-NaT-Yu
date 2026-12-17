"""Versioned, target-independent component model.

Geometry is Decimal millimetres in object-local, Y-up coordinates; angles are
counterclockwise degrees. The immutable model is never styled in place.
The wire format preserves unknown optional fields; new required semantics must
declare a feature. Unknown major versions and required features fail closed.
"""
from __future__ import annotations

from dataclasses import dataclass, fields, field
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json
import math
import types
from typing import get_args, get_origin, get_type_hints

from lcsc3d.core.errors import DownloadError, EdaError

SCHEMA_VERSION = '1.4'
CORE_FEATURES = frozenset({'local-mm-y-up', 'symbol-units', 'pad-copper-drill', 'through-vias',
                           'model-placement', 'model-direct-placement', 'model-source-anchor'})
# Open vocabulary: readers preserve future/source-specific values verbatim.
# `power` records an undirected source declaration; it is not `power_in`.
PIN_ELECTRICAL_TYPES = frozenset({'unspecified', 'input', 'output', 'bidirectional',
    'tri_state', 'passive', 'free', 'power', 'power_in', 'power_out',
    'open_collector', 'open_emitter', 'no_connect'})
from lcsc3d.domain import D, ZERO, Extension, Record, ModelPlacement, ModelAsset, Model3D, Diagnostic


def decimal(value):
    try:
        result = D(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise DownloadError('EDA 坐标或尺寸无效') from exc
    # Preserve near-zero rotation terms, but bound fixed-point expansion of
    # corrupted exponents before converters format the value as text.
    if not result.is_finite() or result.copy_abs() > 10_000_000 or result and result.adjusted() < -1000:
        raise DownloadError('EDA 坐标或尺寸超出支持范围')
    return result if result else ZERO


@dataclass(frozen=True)
class Point(Record):
    x: Decimal = ZERO
    y: Decimal = ZERO


@dataclass(frozen=True)
class Stroke(Record):
    width: Decimal = D('0.254')
    color: str = '#000000'
    style: str = 'solid'


@dataclass(frozen=True)
class TextStyle(Record):
    family: str = ''
    height: Decimal = D('2.822222222222222222222222222')  # 8 pt in mm
    color: str = '#000000'
    bold: bool = False
    italic: bool = False


@dataclass(frozen=True)
class Graphic(Record):
    kind: str = ''
    points: tuple[Point, ...] = ()
    size: Point = field(default_factory=Point)
    radius: Point = field(default_factory=Point)
    # SVG path grammar, with all coordinates/lengths normalized to local mm.
    path: str = ''
    stroke: Stroke = field(default_factory=Stroke)
    fill: str = 'none'
    text: str = ''
    text_style: TextStyle = field(default_factory=TextStyle)
    rotation: Decimal = ZERO
    justify: str = 'start'
    layer: str = ''
    visible: bool = True
    mirrored: bool = False
    region_type: str = 'solid'
    source_kind: str = ''  # Diagnostic provenance; targets never parse raw records.


@dataclass(frozen=True)
class Pin(Record):
    number: str = ''
    name: str = ''
    connection: Point = field(default_factory=Point)
    body: Point = field(default_factory=Point)
    electrical: str = 'unspecified'  # Source semantics, never an export override.
    visible: bool = True
    name_visible: bool = True
    number_visible: bool = True
    inverted: bool = False
    clock: bool = False
    color: str = '#000000'
    name_style: TextStyle = field(default_factory=TextStyle)
    number_style: TextStyle = field(default_factory=TextStyle)
    name_position: Point = field(default_factory=Point)
    number_position: Point = field(default_factory=Point)


@dataclass(frozen=True)
class Pad(Record):
    number: str = ''
    shape: str = 'rect'
    center: Point = field(default_factory=Point)  # hole origin, when drilled
    copper_center: Point = field(default_factory=Point)
    size: Point = field(default_factory=Point)
    vertices: tuple[Point, ...] = ()
    rotation: Decimal = ZERO
    layer: str = 'top_copper'
    drill: Decimal = ZERO
    slot_length: Decimal = ZERO
    drill_rotation: Decimal = ZERO  # absolute orientation, independent of copper
    plated: bool = True
    paste_margin: Decimal = ZERO
    solder_margin: Decimal = ZERO
    mechanical_hole: bool = False


@dataclass(frozen=True)
class Via(Record):
    center: Point = field(default_factory=Point)
    diameter: Decimal = ZERO
    drill: Decimal = ZERO
    start_layer: str = 'top_copper'
    end_layer: str = 'bottom_copper'
    net: str = ''  # Source net label; library export does not invent a pin number.


@dataclass(frozen=True)
class Property(Record):
    name: str = ''
    value: str = ''


@dataclass(frozen=True)
class SymbolUnit(Record):
    number: int = 1
    items: tuple[Pin | Graphic, ...] = ()


@dataclass(frozen=True)
class Symbol(Record):
    name: str = ''
    reference: str = 'U?'
    units: tuple[SymbolUnit, ...] = ()
    properties: tuple[Property, ...] = ()
    licence: str = ''


@dataclass(frozen=True)
class Footprint(Record):
    name: str = ''
    items: tuple[Pad | Via | Graphic, ...] = ()
    licence: str = ''


@dataclass(frozen=True)
class Component(Record):
    part: str = ''
    title: str = ''
    description: str = ''
    source: str = 'JLCEDA/EasyEDA Official Library'
    source_url: str = ''
    footprint_name: str = ''
    has_footprint: bool = False
    symbol: Symbol | None = None
    footprint: Footprint | None = None
    models: tuple[Model3D, ...] = ()
    model_assets: tuple[ModelAsset, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    schema_version: str = SCHEMA_VERSION
    required_features: tuple[str, ...] = ('local-mm-y-up',)


RECORD_TYPES = {t.__name__: t for t in (
    Extension, Point, Stroke, TextStyle, Graphic, Pin, Pad, Via, Property, SymbolUnit,
    Symbol, Footprint, ModelPlacement, ModelAsset, Model3D, Diagnostic, Component)}


def _encode(value):
    if type(value) in RECORD_TYPES.values():
        result = json.loads(value.extra_json) if isinstance(value, Record) else {}
        result.update({'@type': type(value).__name__})
        result.update({f.name: _encode(getattr(value, f.name)) for f in fields(value) if f.name != 'extra_json'})
        return result
    if isinstance(value, D):
        return {'@decimal': str(value)}
    if isinstance(value, tuple):
        return [_encode(v) for v in value]
    return value


def _decode(value):
    if isinstance(value, list):
        return tuple(_decode(v) for v in value)
    if not isinstance(value, dict):
        return value
    if '@decimal' in value:
        return decimal(value['@decimal'])
    cls = RECORD_TYPES.get(value.get('@type'))
    if cls is None:
        raise DownloadError('IR 包含未知对象类型：' + str(value.get('@type', '')))
    known = {f.name for f in fields(cls)} - {'extra_json'}
    values = {key: _decode(item) for key, item in value.items() if key in known}
    unknown = {key: item for key, item in value.items() if key not in known and key != '@type'}
    if unknown:
        if not issubclass(cls, Record):
            raise DownloadError('IR 扩展记录包含未知字段')
        values['extra_json'] = json.dumps(unknown, ensure_ascii=False)
    return cls(**values)


@lru_cache(maxsize=None)
def _hints(cls):
    return get_type_hints(cls)


def _validate(value, expected, depth=0):
    if depth > 60:
        raise DownloadError('IR 嵌套层级过深')
    origin, args = get_origin(expected), get_args(expected)
    if origin is types.UnionType:
        if not any(isinstance(value, t) for t in args):
            raise DownloadError('IR 字段类型不匹配')
        expected = next(t for t in args if isinstance(value, t))
    elif origin is tuple:
        if not isinstance(value, tuple) or len(value) > 200000:
            raise DownloadError('IR 集合无效或过大')
        for item in value:
            _validate(item, args[0], depth + 1)
        return
    if type(value) is not expected:
        raise DownloadError('IR 字段类型不匹配：' + str(expected))
    if isinstance(value, D):
        decimal(value)
    elif type(value) in RECORD_TYPES.values():
        for key, hint in _hints(type(value)).items():
            _validate(getattr(value, key), hint, depth + 1)
        if isinstance(value, Record):
            if not isinstance(json.loads(value.extra_json), dict):
                raise DownloadError('IR 可选扩展字段必须为对象')


def _python_validate(component):
    _validate(component, Component)
    try:
        major, minor = (int(v) for v in component.schema_version.split('.'))
    except (ValueError, AttributeError) as exc:
        raise DownloadError('IR 版本号无效') from exc
    if major != 1 or minor < 0:
        raise DownloadError('不支持此 IR 版本：' + component.schema_version)
    missing = set(component.required_features) - CORE_FEATURES
    if missing:
        raise DownloadError('IR 需要尚不支持的能力：' + ', '.join(sorted(missing)))
    assets = {}
    for asset in component.model_assets:
        if (asset.format != 'STEP' or len(asset.sha256) != 64 or
                any(c not in '0123456789abcdef' for c in asset.sha256) or
                (asset.bounds and (len(asset.bounds) != 6 or any(asset.bounds[i+3] <= asset.bounds[i] for i in range(3))))
                or (not asset.bounds and 'model-direct-placement' not in component.required_features)):
            raise DownloadError('IR 模型资源元数据无效')
        if asset.sha256 in assets:
            raise DownloadError('IR 模型资源重复')
        assets[asset.sha256] = asset
    for model in component.models:
        if model.placement is not None:
            p = model.placement
            size_valid = (not p.size and p.convention in ('step-origin-zxy', 'source-anchor-zxy')) or (len(p.size) == 2 and min(p.size) > 0)
            if len(p.position) != 3 or len(p.angles) != 3 or not size_valid:
                raise DownloadError('IR 模型放置参数无效')
        if model.transform and (len(model.transform) != 16 or not model.asset_id or
                model.transform[12:] != (D(0), D(0), D(0), D(1))):
            raise DownloadError('IR 模型变换矩阵无效')
        if model.transform and (model.asset_id not in assets or len(model.scale) != 3 or
                min(model.scale) <= 0 or 'model-placement' not in component.required_features):
            raise DownloadError('IR 模型缺少资源、缩放比例或能力声明')
        if (model.transform and model.placement is not None and model.placement.convention == 'source-anchor-zxy'
                and 'model-source-anchor' not in component.required_features):
            raise DownloadError('IR 模型缺少 model-source-anchor 能力声明')
    return component


_IR_NATIVE_MESSAGES = {
    'decimal_invalid': 'EDA 坐标或尺寸无效',
    'decimal_range': 'EDA 坐标或尺寸超出支持范围',
    'nesting': 'IR 嵌套层级过深',
    'field_type_union': 'IR 字段类型不匹配',
    'collection': 'IR 集合无效或过大',
    'extra_type': 'IR 可选扩展字段必须为对象',
    'schema_format': 'IR 版本号无效',
    'asset_meta': 'IR 模型资源元数据无效',
    'asset_duplicate': 'IR 模型资源重复',
    'placement': 'IR 模型放置参数无效',
    'transform': 'IR 模型变换矩阵无效',
    'transform_asset': 'IR 模型缺少资源、缩放比例或能力声明',
    'source_anchor': 'IR 模型缺少 model-source-anchor 能力声明',
}


def _native_validation_message(result):
    code = str(result.get('code') or '')
    detail = str(result.get('detail') or '')
    if code == 'field_type':
        return 'IR 字段类型不匹配：' + detail
    if code == 'schema_version':
        return '不支持此 IR 版本：' + detail
    if code == 'features':
        return 'IR 需要尚不支持的能力：' + detail
    return _IR_NATIVE_MESSAGES.get(code, 'IR 文档结构无效')


def validate(component):
    if isinstance(component, Component):
        from lcsc3d.core import native_core
        if native_core.available():
            code = 'encode_failed'
            try:
                result = native_core.call('ir.validate', {'document': _encode(component)})
            except (native_core.NativeCoreError, TypeError, ValueError, AttributeError) as exc:
                code = getattr(exc, 'code', 'encode_failed')
                detail = getattr(exc, 'detail', str(exc))
                from lcsc3d.core.app_logging import log_event
                log_event('WARNING', 'ir.native_fallback', code=code, reason_length=len(str(detail)))
            else:
                if isinstance(result, dict) and result.get('valid') is True:
                    return component
                if isinstance(result, dict) and result.get('valid') is False:
                    raise DownloadError(_native_validation_message(result))
                from lcsc3d.core.app_logging import log_event
                log_event('WARNING', 'ir.native_fallback', code='protocol_error', reason_length=16)
    return _python_validate(component)


def dumps(component):
    validate(component)
    return json.dumps(_encode(component), ensure_ascii=False, indent=2, allow_nan=False)


def loads(payload):
    if not isinstance(payload, str) or len(payload) > 64 * 1024 * 1024:
        raise DownloadError('IR 文档无效或过大')
    try:
        return validate(_decode(json.loads(payload)))
    except (ValueError, TypeError, RecursionError, AttributeError) as exc:
        raise DownloadError('IR 文档结构无效') from exc


def require_domain(component, domain):
    """Validate only requested content; a bad symbol must not block a footprint."""
    validate(component)
    value = getattr(component, domain)
    diagnostic = next((d for d in component.diagnostics if d.domain == domain and d.severity == 'error'), None)
    error = diagnostic.message if diagnostic else ''
    if value is None or error:
        raise EdaError(error or ('官方库中没有可导出的' + ('符号' if domain == 'symbol' else '封装')),
            code=diagnostic.code if diagnostic else 'missing_domain', domain=domain,
            primitive=diagnostic.primitive if diagnostic else '', source_id=diagnostic.source_id if diagnostic else '')
    check_extensions(component)
    def inspect(record):
        if not isinstance(record, Record):
            return
        check_extensions(record)
        for f in fields(record):
            child = getattr(record, f.name)
            if isinstance(child, Record):
                inspect(child)
            elif isinstance(child, tuple):
                for item in child:
                    inspect(item)
    inspect(value)
    return value


def check_extensions(value):
    for extension in value.extensions:
        if extension.required:
            raise DownloadError('导出器不支持必要扩展：' + extension.namespace)


def check_via(via):
    if not 0 < via.drill < via.diameter:
        raise EdaError('过孔的孔径和铜环直径无效', code='invalid_via_dimensions',
                       domain='footprint', primitive='VIA', source_id=via.source_id)
    if (via.start_layer, via.end_layer) != ('top_copper', 'bottom_copper'):
        raise EdaError('当前导出器仅支持贯穿顶层到底层的过孔', code='unsupported_via_span',
                       domain='footprint', primitive='VIA', source_id=via.source_id)


def xy(point):
    return float(point.x), float(point.y)


def rotate(point, degrees):
    angle = math.radians(float(degrees))
    x, y = xy(point)
    return Point(decimal(math.cos(angle) * x - math.sin(angle) * y),
                 decimal(math.sin(angle) * x + math.cos(angle) * y))


def graphic_paths(graphic, check_cancelled=lambda: None):
    from lcsc3d.eda.eda_geometry import path_points
    return path_points(graphic.path, tolerance=0.00127, check_cancelled=check_cancelled)

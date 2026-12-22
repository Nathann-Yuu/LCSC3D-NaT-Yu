"""Cadence OrCAD Capture library export (native .olb with EDIF fallback).

The native path renders Capture's documented ``olb.xsd`` XML, stages it in an
ASCII-only work directory, invokes Cadence ``tclsh`` with ``DboTclWriteBasic``
and ``XMATIC_XML2OLB``, then verifies the resulting library through
``DboSession`` before committing it to the requested target. Existing libraries
are backed up and restored when anything fails.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from lcsc3d.core.app_logging import log_event
from lcsc3d.core.errors import Cancelled, DownloadError, EdaError
from lcsc3d.eda.eda_ir import (D, Point, Pin, Graphic, decimal, rotate, require_domain,
                               check_extensions, graphic_paths)
from lcsc3d.eda.cadence_env import (CadenceInstall, cadence_process_env, select_installation,
                                    subprocess_flags)


ORCAD_UNIT_MM = D('0.254')  # 10 mil: OrCAD Capture's internal XML grid
_DEFAULT_TIMEOUT = 60
_VERIFY_TIMEOUT = 45


@dataclass(frozen=True)
class OrcadBuildResult:
    success: bool
    mode: str
    library_path: Path | None = None
    files: tuple[Path, ...] = ()
    warnings: tuple[str, ...] = ()
    error: str = ''


@dataclass(frozen=True)
class OlbXsdCaps:
    has_font_charset: bool = False
    has_value_if_value_exist: bool = False
    has_text_justification: bool = True
    has_package_timezone: bool = True
    has_package_timestamp: bool = True
    has_package_pcb_lib: bool = True
    has_package_pcb_footprint: bool = True
    has_libpart_cell_name: bool = True
    has_is_number_visible: bool = True
    has_default_placed_inst_is_primitive: bool = True
    has_default_drawn_inst_is_primitive: bool = True
    has_default_part_field_mapping: bool = True

    @classmethod
    def from_xsd_content(cls, content: str) -> 'OlbXsdCaps':
        def present(name: str) -> bool:
            return (f'name="{name}"' in content) or (f"name='{name}'" in content)

        return cls(
            has_font_charset=present('charset'),
            has_value_if_value_exist=present('ValueIfValueExist'),
            has_text_justification=present('textJustification'),
            has_package_timezone=present('timezone'),
            has_package_timestamp=present('timestamp'),
            has_package_pcb_lib=present('pcbLib'),
            has_package_pcb_footprint=present('pcbFootprint'),
            has_libpart_cell_name=present('CellName'),
            has_is_number_visible=present('IsNumberVisible'),
            has_default_placed_inst_is_primitive=present('DefaultPlacedInstIsPrimitive'),
            has_default_drawn_inst_is_primitive=present('DefaultDrawnInstIsPrimitive'),
            has_default_part_field_mapping=present('DefaultPartFieldMapping'),
        )

    @classmethod
    def from_xsd_path(cls, xsd_path) -> 'OlbXsdCaps':
        if not xsd_path:
            return cls()
        try:
            content = Path(xsd_path).read_text(encoding='utf-8-sig', errors='ignore')
        except OSError:
            return cls()
        return cls.from_xsd_content(content)


_ELECTRICAL_TYPES = {
    'input': 0,
    'bidirectional': 1,
    'output': 2,
    'open_collector': 3,
    'passive': 4,
    'free': 4,
    'unspecified': 4,
    'no_connect': 4,
    'tri_state': 5,
    'open_emitter': 6,
    'power': 7,
    'power_in': 7,
    'power_out': 7,
}


def _electrical_type(value: str) -> int:
    return _ELECTRICAL_TYPES.get(str(value or 'unspecified').casefold(), 4)


def _xml_escape(value) -> str:
    text = ''.join(' ' if (ord(ch) < 32 and ch not in '\r\n\t') else ch for ch in str(value))
    return (text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            .replace('"', '&quot;').replace("'", '&apos;'))


def _identifier(value, fallback: str, limit: int = 64) -> str:
    text = re.sub(r'[^A-Za-z0-9_.\-]+', '_', str(value or '').strip()).strip('._-')
    if not text:
        text = fallback
    if len(text) > limit:
        digest = hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]
        text = text[:limit - 9].rstrip('._-') + '_' + digest
    return text


def _library_identifier(name: str) -> str:
    return _identifier(name, 'LCSC3D_LIB', 64)


def _to_units(value) -> int:
    amount = decimal(value) / ORCAD_UNIT_MM
    return int(amount.quantize(D('1'), rounding=ROUND_HALF_UP))


def _orcad_point(point: Point) -> tuple[int, int]:
    # IR is Y-up; Capture OLB XML uses the same Y-down orientation as EasyEDA.
    return _to_units(point.x), _to_units(-point.y)


def _orcad_xy(x_mm, y_mm) -> tuple[int, int]:
    amount_x = decimal(x_mm) / ORCAD_UNIT_MM
    amount_y = decimal(-decimal(y_mm)) / ORCAD_UNIT_MM
    return (int(amount_x.quantize(D('1'), rounding=ROUND_HALF_UP)),
            int(amount_y.quantize(D('1'), rounding=ROUND_HALF_UP)))


def _ceil_grid(value: int, step: int = 10) -> int:
    return max(step, -(-int(value) // step) * step)


def _floor_grid(value: int, step: int = 10) -> int:
    return (int(value) // step) * step


def _raw_primitive(item, check):
    """Convert one IR symbol graphic into raw Y-down OrCAD 10-mil coordinates."""
    check_extensions(item)
    if not item.visible:
        return None
    kind = item.kind
    filled = item.fill != 'none'
    if kind == 'rect':
        pos, size = item.points[0], item.size
        if size.x <= 0 or size.y <= 0:
            raise DownloadError('OrCAD 符号矩形尺寸无效')
        corners = [
            _orcad_point(pos),
            _orcad_point(Point(pos.x + size.x, pos.y)),
            _orcad_point(Point(pos.x + size.x, pos.y + size.y)),
            _orcad_point(Point(pos.x, pos.y + size.y)),
        ]
        xs, ys = [p[0] for p in corners], [p[1] for p in corners]
        return ('rect', min(xs), min(ys), max(xs), max(ys), filled)
    if kind == 'ellipse':
        center = item.points[0]
        rx = abs(_to_units(item.radius.x))
        ry = abs(_to_units(item.radius.y))
        if rx == 0 or ry == 0:
            raise DownloadError('OrCAD 符号椭圆半径必须大于零')
        cx, cy = _orcad_point(center)
        return ('ellipse', cx - rx, cy - ry, cx + rx, cy + ry, filled)
    if kind in ('polyline', 'polygon'):
        pts = [_orcad_point(p) for p in item.points]
        if kind == 'polyline' and len(pts) >= 2:
            return ('polyline', pts)
        if kind == 'polygon' and len(pts) >= 3:
            return ('polygon', pts, filled)
        return None
    if kind in ('path', 'region'):
        primitives = []
        for raw_path in graphic_paths(item, check):
            pts = [_orcad_xy(point[0], point[1]) for point in raw_path]
            if len(pts) < 2:
                continue
            closed = (item.kind == 'region' or item.fill != 'none' or
                      len(pts) >= 3 and pts[0] == pts[-1])
            if closed and len(pts) >= 3:
                if pts[0] == pts[-1] and len(set(pts[:-1])) >= 3:
                    pts = pts[:-1]
                if len(pts) >= 3:
                    primitives.append(('polygon', pts, filled or item.kind == 'region'))
            elif len(pts) >= 2:
                primitives.append(('polyline', pts))
        return primitives or None
    if kind == 'text':
        x, y = _orcad_point(item.points[0])
        text = str(item.text or '')
        width = max(20, len(text) * 6)
        return ('text', x, y, text, width, item.text_style.italic)
    raise DownloadError('OrCAD 符号导出暂不支持图元：' + str(kind))


def _primitive_points(primitive):
    kind = primitive[0]
    if kind in ('rect', 'ellipse'):
        _, x1, y1, x2, y2 = primitive[:5]
        return [(x1, y1), (x2, y2)]
    if kind == 'polyline' or kind == 'polygon':
        return list(primitive[1])
    if kind == 'text':
        _, x, y, _text, width, _italic = primitive
        return [(x, y), (x + width, y - 10)]
    return []


def _shift_primitive(primitive, shift_x: int, shift_y: int):
    kind = primitive[0]
    if kind in ('rect', 'ellipse'):
        _, x1, y1, x2, y2, filled = primitive
        return (kind, x1 - shift_x, y1 - shift_y, x2 - shift_x, y2 - shift_y, filled)
    if kind == 'polyline':
        return ('polyline', [(x - shift_x, y - shift_y) for x, y in primitive[1]])
    if kind == 'polygon':
        _, pts, filled = primitive
        return ('polygon', [(x - shift_x, y - shift_y) for x, y in pts], filled)
    if kind == 'text':
        _, x, y, text, width, italic = primitive
        return ('text', x - shift_x, y - shift_y, text, width, italic)
    return primitive


@dataclass
class _UnitModel:
    cell_name: str
    bbox: tuple[int, int, int, int]
    graphics: list
    pins: list
    display_ref: tuple[int, int]
    display_value: tuple[int, int]
    pin_names_visible: bool
    pin_numbers_visible: bool


def _build_unit_model(unit, symbol_name: str, unit_index: int, unit_count: int, check) -> _UnitModel:
    check_extensions(unit)
    pins = []
    primitives = []
    all_points = []
    for item in unit.items:
        check()
        if isinstance(item, Pin):
            check_extensions(item)
            conn = _orcad_point(item.connection)
            body = _orcad_point(item.body)
            pins.append((item, conn, body))
            all_points.extend((conn, body))
        elif isinstance(item, Graphic):
            raw = _raw_primitive(item, check)
            entries = raw if isinstance(raw, list) else ([raw] if raw else [])
            for primitive in entries:
                primitives.append(primitive)
                all_points.extend(_primitive_points(primitive))
        else:
            raise DownloadError('OrCAD 符号包含不支持的条目')
    if not all_points:
        all_points = [(0, 0), (10, 10)]
    min_x = min(p[0] for p in all_points)
    min_y = min(p[1] for p in all_points)
    max_x = max(p[0] for p in all_points)
    max_y = max(p[1] for p in all_points)
    # Keep pin hotspots on the native 100-mil grid when the source geometry was
    # already aligned, while guaranteeing every coordinate is on the 10-mil grid.
    shift_x = _floor_grid(min_x, 10)
    shift_y = _floor_grid(min_y, 10)
    width = _ceil_grid(max_x - shift_x, 10)
    height = _ceil_grid(max_y - shift_y, 10)
    shifted_graphics = [_shift_primitive(p, shift_x, shift_y) for p in primitives]
    shifted_pins = []
    for pin, conn, body in pins:
        shifted_pins.append((pin, (conn[0] - shift_x, conn[1] - shift_y),
                             (body[0] - shift_x, body[1] - shift_y)))
    has_top = any(conn[1] < body[1] for _pin, conn, body in shifted_pins)
    has_bottom = any(conn[1] > body[1] for _pin, conn, body in shifted_pins)
    ref_y = -20 if has_top else -15
    value_y = height + (20 if has_bottom else 15)
    if unit_count <= 1:
        cell_name = symbol_name
    else:
        label = chr(ord('A') + unit_index) if unit_count <= 26 else str(unit_index + 1)
        cell_name = f'{symbol_name}_{label}'
    return _UnitModel(
        cell_name=cell_name,
        bbox=(0, 0, width, height),
        graphics=shifted_graphics,
        pins=shifted_pins,
        display_ref=(0, ref_y),
        display_value=(0, value_y),
        pin_names_visible=any(pin.name_visible for pin, _c, _b in pins) if pins else True,
        pin_numbers_visible=any(pin.number_visible for pin, _c, _b in pins) if pins else True,
    )


def _symbol_properties(component, symbol) -> dict[str, str]:
    values = {}
    for prop in symbol.properties:
        key = str(prop.name or '').strip()
        if key and key.casefold() not in values:
            values[key.casefold()] = str(prop.value or '').strip()

    def pick(*names):
        for name in names:
            value = values.get(name.casefold(), '')
            if value:
                return value
        return ''

    footprint = component.footprint_name or (component.footprint.name if component.footprint else '')
    return {
        'LCSC': pick('lcsc', 'lcsc part', 'supplier part') or str(component.part or ''),
        'MPN': pick('mpn', 'manufacturer part number', 'part number', 'value') or str(component.title or component.part or ''),
        'Manufacturer': pick('manufacturer', 'brand', 'mfr'),
        'PCB Footprint': footprint,
        'Datasheet': pick('datasheet', 'datasheet url', 'datasheet_url'),
        'Description': pick('description') or str(component.description or ''),
        'Source': pick('source') or str(component.source or ''),
    }


def _symbol_name_for(component, symbol, used: set[str]) -> str:
    candidate = _identifier(symbol.name or component.title or component.part, 'PART', 64)
    name = candidate
    if name.casefold() in used:
        suffix = _identifier(component.part, 'PART', 24)
        name = f'{candidate}_{suffix}'
    index = 2
    while name.casefold() in used:
        name = f'{candidate}_{index}'
        index += 1
    used.add(name.casefold())
    return name


def _write_display_prop(lines: list[str], name: str, x: int, y: int, disp_val: int, caps: OlbXsdCaps):
    just = ' textJustification="0"' if caps.has_text_justification else ''
    charset = 'charset="0" ' if caps.has_font_charset else ''
    if_exists = 'ValueIfValueExist="0" ' if caps.has_value_if_value_exist else ''
    lines.append('        <SymbolDisplayProp>')
    lines.append(f'          <Defn locX="{x}" locY="{y}" name="{_xml_escape(name)}" rotation="0"{just}/>')
    lines.append(f'          <PropFont><Defn {charset}escapement="0" height="-9" italic="0" name="Arial" '
                 'orientation="0" weight="400" width="4"/></PropFont>')
    lines.append('          <PropColor><Defn val="48"/></PropColor>')
    lines.append(f'          <PropDispType><Defn {if_exists}val="{disp_val}"/></PropDispType>')
    lines.append('        </SymbolDisplayProp>')


def _write_user_prop(lines: list[str], name: str, value: str):
    text = str(value or '').strip()
    if not text:
        return
    lines.append(f'        <SymbolUserProp><Defn name="{_xml_escape(name)}" val="{_xml_escape(text)}"/></SymbolUserProp>')


def _write_graphic(lines: list[str], primitive, caps: OlbXsdCaps):
    kind = primitive[0]
    if kind == 'rect':
        _, x1, y1, x2, y2, filled = primitive
        fill_style = 0 if filled else 1
        lines.append('        <Rect><Defn fillStyle="%d" hatchStyle="0" lineStyle="0" lineWidth="0" '
                     'x1="%d" x2="%d" y1="%d" y2="%d"/></Rect>' % (fill_style, x1, x2, y1, y2))
    elif kind == 'line':
        _, x1, y1, x2, y2 = primitive
        lines.append('        <Line><Defn lineStyle="0" lineWidth="0" x1="%d" x2="%d" y1="%d" y2="%d"/></Line>'
                     % (x1, x2, y1, y2))
    elif kind == 'polyline':
        pts = primitive[1]
        if len(pts) < 2:
            return
        if len(pts) == 2:
            (x1, y1), (x2, y2) = pts
            lines.append('        <Line><Defn lineStyle="0" lineWidth="0" x1="%d" x2="%d" y1="%d" y2="%d"/></Line>'
                         % (x1, x2, y1, y2))
            return
        lines.append('        <Polyline>')
        lines.append('          <Defn lineStyle="0" lineWidth="0"/>')
        for x, y in pts:
            lines.append(f'          <PolylinePoint><Defn x="{x}" y="{y}"/></PolylinePoint>')
        lines.append('        </Polyline>')
    elif kind == 'polygon':
        _, pts, filled = primitive
        if len(pts) < 3:
            return
        lines.append('        <Polygon>')
        lines.append('          <Defn fillStyle="%d" hatchStyle="0" lineStyle="0" lineWidth="0"/>'
                     % (0 if filled else 1))
        for x, y in pts:
            lines.append(f'          <PolygonPoint><Defn x="{x}" y="{y}"/></PolygonPoint>')
        lines.append('        </Polygon>')
    elif kind == 'ellipse':
        _, x1, y1, x2, y2, filled = primitive
        lines.append('        <Ellipse><Defn fillStyle="%d" hatchStyle="0" lineStyle="0" lineWidth="0" '
                     'x1="%d" x2="%d" y1="%d" y2="%d"/></Ellipse>'
                     % (0 if filled else 1, x1, x2, y1, y2))
    elif kind == 'text':
        _, x, y, text, width, italic = primitive
        just = ' textJustification="0"' if caps.has_text_justification else ''
        charset = 'charset="0" ' if caps.has_font_charset else ''
        lines.append('        <CommentText>')
        lines.append(f'          <Defn locX="{x}" locY="{y}" name="{_xml_escape(text)}"{just} '
                     f'x1="{x}" x2="{x + width}" y1="{y - 10}" y2="{y}"/>')
        lines.append(f'          <TextFont><Defn {charset}escapement="0" height="-9" italic="{1 if italic else 0}" '
                     'name="Arial" orientation="0" weight="400" width="4"/></TextFont>')
        lines.append('        </CommentText>')


def _write_pin(lines: list[str], pin: Pin, position: int, conn: tuple[int, int],
               body: tuple[int, int], caps: OlbXsdCaps):
    hot_x, hot_y = conn
    start_x, start_y = body
    is_long = 1 if max(abs(hot_x - start_x), abs(hot_y - start_y)) >= 25 else 0
    name = str(pin.name or pin.number or f'PIN{position + 1}')
    lines.append('        <SymbolPinScalar>')
    lines.append(f'          <Defn hotptX="{hot_x}" hotptY="{hot_y}" name="{_xml_escape(name)}" '
                 f'position="{position}" startX="{start_x}" startY="{start_y}" '
                 f'type="{_electrical_type(pin.electrical)}" visible="{1 if pin.visible else 0}"/>')
    lines.append(f'          <IsLong><Defn val="{is_long}"/></IsLong>')
    lines.append(f'          <IsClock><Defn val="{1 if pin.clock else 0}"/></IsClock>')
    lines.append(f'          <IsDot><Defn val="{1 if pin.inverted else 0}"/></IsDot>')
    lines.append('          <IsLeftPointing><Defn val="0"/></IsLeftPointing>')
    lines.append('          <IsRightPointing><Defn val="0"/></IsRightPointing>')
    lines.append('          <IsNetStyle><Defn val="0"/></IsNetStyle>')
    lines.append('          <IsNoConnect><Defn val="0"/></IsNoConnect>')
    lines.append('          <IsGlobal><Defn val="0"/></IsGlobal>')
    if caps.has_is_number_visible:
        lines.append(f'          <IsNumberVisible><Defn val="{1 if pin.number_visible else 0}"/></IsNumberVisible>')
    lines.append(f'          <PinUserProp><Defn name="Order" val="{position}"/></PinUserProp>')
    lines.append('        </SymbolPinScalar>')


def _write_defaults(lines: list[str], caps: OlbXsdCaps):
    charset = 'charset="0" ' if caps.has_font_charset else ''
    lines.append('  <DefaultValues>')
    lines.append('    <Defn/>')
    for index in range(24):
        height, width = (8, 0) if index in (3, 4) or index >= 17 else (-9, 4)
        lines.append('    <DefaultFont>')
        lines.append(f'      <Defn {charset}escapement="0" height="{height}" index="{index}" italic="0" '
                     f'name="Arial" orientation="0" weight="400" width="{width}"/>')
        lines.append('    </DefaultFont>')
    lines.append('    <DefaultPageRec>')
    lines.append('      <Defn ANSIGridRefs="1" BorderDisplayed="1" BorderPrinted="1" GridRefDisplayed="1" '
                 'GridRefPrinted="1" HorizontalLabelCount="5" HorizontalLabelIsAscending="1" '
                 'HorizontalLabelIsChar="1" HorizontalLabelWidth="100" IsMetric="0" PinToPin="100" '
                 'TitleBlockDisplayed="1" TitleBlockPrinted="1" VerticalLabelCount="4" '
                 'VerticalLabelIsAscending="0" VerticalLabelIsChar="0" VerticalLabelWidth="100"/>')
    lines.append('    </DefaultPageRec>')
    if caps.has_default_placed_inst_is_primitive:
        lines.append('    <DefaultPlacedInstIsPrimitive><Defn val="0"/></DefaultPlacedInstIsPrimitive>')
    if caps.has_default_drawn_inst_is_primitive:
        lines.append('    <DefaultDrawnInstIsPrimitive><Defn val="0"/></DefaultDrawnInstIsPrimitive>')
    if caps.has_default_part_field_mapping:
        for index in range(1, 9):
            lines.append(f'    <DefaultPartFieldMapping><Defn index="{index}" val="{index}TH PART FIELD"/>'
                         '</DefaultPartFieldMapping>')
    lines.append('  </DefaultValues>')


def generate_orcad_xml(components, library_name, xsd_path=None) -> str:
    """Render one or more IR components into Cadence Capture ``olb.xsd`` XML."""
    caps = OlbXsdCaps.from_xsd_path(xsd_path)
    lib_attr = _library_identifier(library_name)
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="no" ?>']
    if xsd_path:
        lines.append('<Lib xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
                     'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                     f'xsi:noNamespaceSchemaLocation="{_xml_escape(str(xsd_path).replace(chr(92), "/"))}">')
    else:
        lines.append('<Lib xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
                     'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">')
    lines.append(f'  <Defn name="{_xml_escape(lib_attr)}"/>')
    _write_defaults(lines, caps)
    timestamp = int(time.time())
    used_names: set[str] = set()
    for component in components:
        try:
            symbol = require_domain(component, 'symbol')
        except EdaError as exc:
            raise DownloadError(str(exc) or '器件没有可导出的符号') from exc
        if not symbol.units:
            raise DownloadError('OrCAD 符号没有可导出的单元')
        symbol_name = _symbol_name_for(component, symbol, used_names)
        unit_count = len(symbol.units)
        models = [_build_unit_model(unit, symbol_name, index, unit_count, lambda: None)
                  for index, unit in enumerate(symbol.units)]
        properties = _symbol_properties(component, symbol)
        refdes = str(symbol.reference or 'U').rstrip('?0123456789') or 'U'
        refdes = _identifier(refdes, 'U', 16)
        fp_name = properties['PCB Footprint']
        pcb_fp_attr = f' pcbFootprint="{_xml_escape(fp_name)}"' if caps.has_package_pcb_footprint else ''
        pcb_lib_attr = ' pcbLib=""' if caps.has_package_pcb_lib else ''
        ts_attr = f' timestamp="{timestamp}"' if caps.has_package_timestamp else ''
        tz_attr = ' timezone="0"' if caps.has_package_timezone else ''
        numbering = 2 if unit_count <= 1 else (1 if unit_count <= 26 else 0)
        homogeneous = 1 if unit_count <= 1 else 0
        lines.append('  <Package>')
        lines.append(f'    <Defn alphabeticNumbering="{numbering}" isHomogeneous="{homogeneous}" '
                     f'name="{_xml_escape(symbol_name)}"{pcb_fp_attr}{pcb_lib_attr} '
                     f'refdesPrefix="{_xml_escape(refdes)}"{ts_attr}{tz_attr}/>')
        for model in models:
            lines.append('    <LibPart>')
            cell_def = (f'      <Defn CellName="{_xml_escape(model.cell_name)}"/>'
                        if caps.has_libpart_cell_name else '      <Defn/>')
            lines.append(cell_def)
            lines.append('      <NormalView>')
            lines.append('        <Defn suffix=".Normal"/>')
            _write_display_prop(lines, 'Part Reference', model.display_ref[0], model.display_ref[1], 1, caps)
            _write_display_prop(lines, 'Value', model.display_value[0], model.display_value[1], 1, caps)
            for key in ('LCSC', 'MPN', 'Manufacturer', 'PCB Footprint', 'Datasheet', 'Description', 'Source'):
                _write_user_prop(lines, key, properties.get(key, ''))
            reserved = {key.casefold() for key in properties}
            for prop in symbol.properties:
                key = str(prop.name or '').strip()
                if not key or key.casefold() in reserved:
                    continue
                _write_user_prop(lines, key, str(prop.value or ''))
            lines.append('        <SymbolColor><Defn val="48"/></SymbolColor>')
            bx1, by1, bx2, by2 = model.bbox
            lines.append(f'        <SymbolBBox><Defn x1="{bx1}" x2="{bx2}" y1="{by1}" y2="{by2}"/></SymbolBBox>')
            lines.append('        <IsPinNumbersVisible><Defn val="%d"/></IsPinNumbersVisible>'
                         % (1 if model.pin_numbers_visible else 0))
            lines.append('        <IsPinNamesRotated><Defn val="1"/></IsPinNamesRotated>')
            lines.append('        <IsPinNamesVisible><Defn val="%d"/></IsPinNamesVisible>'
                         % (1 if model.pin_names_visible else 0))
            lines.append('        <ContentsLibName><Defn name=""/></ContentsLibName>')
            lines.append('        <ContentsViewName><Defn name=""/></ContentsViewName>')
            lines.append('        <ContentsViewType><Defn type="0"/></ContentsViewType>')
            lines.append('        <PartValue><Defn name="%s"/></PartValue>' % _xml_escape(properties['MPN']))
            lines.append('        <Reference><Defn name="%s"/></Reference>' % _xml_escape(refdes))
            for primitive in model.graphics:
                _write_graphic(lines, primitive, caps)
            for position, (pin, conn, body) in enumerate(model.pins):
                _write_pin(lines, pin, position, conn, body, caps)
            lines.append('      </NormalView>')
            lines.append('      <PhysicalPart>')
            lines.append('        <Defn/>')
            for position, (pin, _conn, _body) in enumerate(model.pins):
                number = str(pin.number or position + 1)
                lines.append(f'        <PinNumber><Defn number="{_xml_escape(number)}" '
                             f'position="{position}"/></PinNumber>')
            lines.append('      </PhysicalPart>')
            lines.append('    </LibPart>')
        lines.append('  </Package>')
    lines.append('</Lib>')
    return '\n'.join(lines) + '\n'


_EDI2CAP_CONFIG = """;>------- Configuration parameters: -------<
;>------Check EDIF2CAP.PDF for details ----<

[OrCAD Writer]

SuppressWarnings = 0
ConvertOnlyLibs = 0
UnitMeasurement = default
PinToPin = 0
Grid = 0
EnableOffgridObjects = 0
GenerateIniFile = 1
OrcadConventions = 1
UseDesignatorsForPackaging = 1
DesignatorsEndOnLetters = 0
DesignatorsSameInHierarchy = 1
GeneratePinNumbers = 0
GeneratePortSymbols = 1
GenerateOffPageConnectors = 0
GenerationVisible = 1
CaptureLibsWithUserPackages = ""
SystemNetNamePrefix = ""
BackgroundTextScale = 0.8
DefaultNetNameScale = 0.3
StandardPageSize = 0
EliminatePageText = 0
SmashTitleBlock = 0
PinDisplayStyle = orcad
TopView = ""
ComponentsMode = 0
ReplacePartWithNoPinsWithTitleBlock = 0
ChangeBusBaseThatEndsOnDigit = 0
ProcessBackAnnotation = 1

[Mapper]
"""

_EDIF_PIN_SPACING = 20
_EDIF_PIN_STUB = 20
_EDIF_CHAR_WIDTH = 12
_EDIF_MIN_BODY = 40


def _edif_text(value) -> str:
    text = str(value or '').strip().replace('\r', ' ').replace('\n', ' ').replace('"', "'")
    return ''.join(ch if 32 <= ord(ch) < 127 else '?' for ch in text)


def _edif_identifier(value, fallback: str = 'SYMBOL') -> str:
    safe = '&' + ''.join(ch if ch.isascii() and (ch.isalnum() or ch == '_') else 'M'
                         for ch in str(value or ''))
    return safe if len(safe) > 1 else '&' + fallback


def _edif_pin_groups(symbol):
    groups = {'left': [], 'right': [], 'top': [], 'bottom': []}
    for unit in symbol.units:
        for item in unit.items:
            if not isinstance(item, Pin):
                continue
            dx = item.connection.x - item.body.x
            dy = item.connection.y - item.body.y
            if abs(dx) >= abs(dy):
                side = 'left' if dx <= 0 else 'right'
            else:
                side = 'top' if dy > 0 else 'bottom'
            groups[side].append(item)
    return groups


def _generate_edif(payloads: list[tuple[object, object, str, dict]], library_name: str) -> str:
    stamp = time.localtime()
    lib_ident = _edif_identifier(library_name, 'LIB')
    lines = ['', '(EDIF', f'  (rename {lib_ident} "{_edif_text(library_name)}")',
             '  (EDIFVersion 2 0 0)', '  (EDIFLevel 0)', '  (keywordMap (keywordLevel 0))',
             '  (status', '    (written',
             f'      (timestamp {stamp.tm_year} {stamp.tm_mon} {stamp.tm_mday} '
             f'{stamp.tm_hour} {stamp.tm_min} {stamp.tm_sec})',
             '      (program "LCSC3D")', '      (version "2.13")', '    )', '  )',
             '  (library', f'    (rename {lib_ident} "{_edif_text(library_name)}")',
             '    (EDIFLevel 0)', '    (technology',
             '      (numberDefinition (scale 1 (e 254 -6) (unit DISTANCE)))',
             '      (userData GRIDRESOLUTION (integer 50 50))']
    for name, width, height in (('DEFAULT', 1, 10), ('PROPERTY', 1, 9), ('PINNUMBER', 1, 9),
                                ('PINNAME', 1, 9), ('COMMENT', 1, 9), ('PIN', 1, 9), ('GRAPHIC', 1, 10)):
        lines.append(f'      (figureGroup {name} (pathWidth {width}) (textHeight {height}))')
    lines.append('    )')
    for component, symbol, cell_name, properties in payloads:
        groups = _edif_pin_groups(symbol)
        all_pins = [pin for unit in symbol.units for item in unit.items
                    if isinstance(item, Pin) for pin in [item]]
        # Deduplicate port names while preserving the original names and pin numbers.
        counts: dict[str, int] = {}
        for pin in all_pins:
            original = str(pin.name or pin.number or 'P').strip() or 'P'
            counts[original] = counts.get(original, 0) + 1
        seen: dict[str, int] = {}
        port_names: dict[int, str] = {}
        pin_indices: dict[int, int] = {}
        for index, pin in enumerate(all_pins):
            original = str(pin.name or pin.number or 'P').strip() or 'P'
            if counts[original] > 1:
                seen[original] = seen.get(original, 0) + 1
                original = f'{original}_{seen[original]}'
            port_names[index] = original
            pin_indices[id(pin)] = index

        max_vertical = max(len(groups['left']), len(groups['right']))
        max_horizontal = max(len(groups['top']), len(groups['bottom']))
        max_left_name = max((len(str(p.name or p.number or 'P')) for p in groups['left']), default=0)
        max_right_name = max((len(str(p.name or p.number or 'P')) for p in groups['right']), default=0)
        name_width = 0
        if groups['left'] and groups['right']:
            name_width = (max_left_name + max_right_name + 4) * _EDIF_CHAR_WIDTH
        elif groups['left']:
            name_width = (max_left_name + 2) * _EDIF_CHAR_WIDTH
        elif groups['right']:
            name_width = (max_right_name + 2) * _EDIF_CHAR_WIDTH
        body_width = max((max_horizontal + 1) * _EDIF_PIN_SPACING, name_width, _EDIF_MIN_BODY)
        body_height = max((max_vertical + 1) * _EDIF_PIN_SPACING, _EDIF_MIN_BODY)
        body_width = -(-body_width // _EDIF_PIN_SPACING) * _EDIF_PIN_SPACING
        body_height = -(-body_height // _EDIF_PIN_SPACING) * _EDIF_PIN_SPACING

        cell_ident = _edif_identifier(cell_name, 'CELL')
        lines.append('    (cell')
        lines.append(f'      (rename {cell_ident} "{_edif_text(cell_name)}")')
        lines.append('      (cellType GENERIC)')
        lines.append('      (view')
        lines.append('        (rename NORMAL "Normal")')
        lines.append('        (viewType SCHEMATIC)')
        lines.append('        (interface')
        lines.append('          (designator "%s")'
                     % _edif_text(str(symbol.reference or 'U').rstrip('?0123456789') or 'U'))
        lines.append('          (property (rename PACKAGENAME "PackageName") (string "%s"))'
                     % _edif_text(cell_name))
        for edif_key, display in (('LCSC', 'LCSC'), ('MPN', 'MPN'), ('MANUFACTURER', 'Manufacturer'),
                                  ('PCB_FOOTPRINT', 'PCB Footprint'), ('DATASHEET', 'Datasheet'),
                                  ('DESCRIPTION', 'Description'), ('SOURCE', 'Source')):
            text_value = _edif_text(properties.get(display, ''))
            if text_value:
                lines.append(f'          (property (rename {edif_key} "{display}") (string "{text_value}"))')
        lines.append('          (property (rename ISHETEROGENEOUS "IsHeterogeneous") (string "%s"))'
                     % ('True' if len(symbol.units) > 1 else 'False'))
        lines.append('          (property (rename DEVICESINVIEW "DevicesInView") (string "1"))')
        lines.append('          (property (rename DEVICESINPACKAGE "DevicesInPackage") (string "1"))')
        lines.append('          (property (rename DEVICEDESIGNATOR "DeviceDesignator") (string "A"))')
        lines.append('          (property (rename DEVICENUMBERING "DeviceNumbering") (string "%s"))'
                     % ('Numeric' if len(symbol.units) > 26 else 'Alpha'))
        lines.append('          (property (rename VALUE "Value") (string "%s"))'
                     % (_edif_text(properties.get('MPN', 'Value')) or 'Value'))
        for index, pin in enumerate(all_pins):
            lines.append('          (port')
            lines.append(f'            (rename {_edif_identifier(port_names[index], "PIN")} '
                         f'"{_edif_text(port_names[index])}")')
            lines.append(f'            (designator "{_edif_text(str(pin.number or index + 1))}")')
            lines.append(f'            (property (rename ORDER "Order") (string "{index}") (owner "OrCAD"))')
            lines.append('          )')
        lines.append('          (symbol')

        left_span = max(0, len(groups['left']) - 1) * _EDIF_PIN_SPACING
        right_span = max(0, len(groups['right']) - 1) * _EDIF_PIN_SPACING
        top_span = max(0, len(groups['top']) - 1) * _EDIF_PIN_SPACING
        bottom_span = max(0, len(groups['bottom']) - 1) * _EDIF_PIN_SPACING
        left_start = -((body_height - left_span) // 2)
        right_start = -((body_height - right_span) // 2)
        top_start = (body_width - top_span) // 2
        bottom_start = (body_width - bottom_span) // 2

        def emit_port(pin, connect_xy, body_xy):
            index = pin_indices[id(pin)]
            name = port_names[index]
            ident = _edif_identifier(name, 'PIN')
            lines.append('            (portImplementation')
            lines.append(f'              (name {ident} (display PINNAME))')
            lines.append('              (keywordDisplay DESIGNATOR (display PINNUMBER))')
            lines.append('              (figure PIN (path (pointList (pt %d %d) (pt %d %d))))'
                         % (connect_xy[0], connect_xy[1], body_xy[0], body_xy[1]))
            lines.append('              (connectLocation (figure GRAPHIC (dot (pt %d %d))))'
                         % (connect_xy[0], connect_xy[1]))
            lines.append('            )')

        y_pos = left_start
        for pin in groups['left']:
            emit_port(pin, (-_EDIF_PIN_STUB, y_pos), (0, y_pos))
            y_pos -= _EDIF_PIN_SPACING
        y_pos = right_start - right_span
        for pin in groups['right']:
            emit_port(pin, (body_width + _EDIF_PIN_STUB, y_pos), (body_width, y_pos))
            y_pos += _EDIF_PIN_SPACING
        x_pos = top_start + top_span
        for pin in groups['top']:
            emit_port(pin, (x_pos, _EDIF_PIN_STUB), (x_pos, 0))
            x_pos -= _EDIF_PIN_SPACING
        x_pos = bottom_start
        for pin in groups['bottom']:
            emit_port(pin, (x_pos, -(body_height + _EDIF_PIN_STUB)),
                      (x_pos, -body_height))
            x_pos += _EDIF_PIN_SPACING

        body_bottom = -body_height
        lines.extend([
            '            (figure GRAPHIC',
            '              (path',
            '                (pointList',
            '                  (pt 0 0)',
            f'                  (pt {body_width} 0)',
            f'                  (pt {body_width} {body_bottom})',
            f'                  (pt 0 {body_bottom})',
            '                  (pt 0 0)',
            '                )',
            '              )',
            '            )',
        ])
        label_x = body_width + 2
        lines.append('            (keywordDisplay DESIGNATOR (display PROPERTY (justify LOWERLEFT) '
                     f'(orientation R0) (origin (pt {label_x} 2))))')
        lines.append('            (propertyDisplay &VALUE (display PROPERTY (justify LOWERLEFT) '
                     f'(orientation R0) (origin (pt {label_x} -8))))')
        lines.extend(['          )', '        )', '      )', '    )'])
    lines.extend(['  )', ')'])
    return '\n'.join(lines) + '\n'


def _prepare_work_dir(work_dir) -> Path:
    if work_dir is None:
        local = os.environ.get('LOCALAPPDATA')
        root = Path(local) / 'LCSC3D' / 'work' if local else Path(tempfile.gettempdir()) / 'LCSC3D' / 'work'
        base = root / f'orcad-{os.getpid()}-{int(time.time() * 1000)}'
        try:
            base.mkdir(parents=True, exist_ok=True)
            base = base.resolve()
        except OSError:
            base = Path(tempfile.mkdtemp(prefix='lcsc3d-cadence-')).resolve()
    else:
        base = Path(work_dir)
        try:
            base.mkdir(parents=True, exist_ok=True)
            base = base.resolve()
        except OSError as exc:
            raise DownloadError('无法创建 Cadence 临时工作目录：' + str(exc)) from exc
    if _is_tcl_safe_path(base):
        return base
    # Convert non-ASCII / metacharacter paths via Windows short path or fall back to ASCII temp.
    short = _windows_short_path(base)
    if short and _is_tcl_safe_path(short):
        return short
    fallback_root = Path(tempfile.gettempdir())
    if not _is_tcl_safe_path(fallback_root):
        public = os.environ.get('PUBLIC') or os.environ.get('SystemDrive', 'C:') + '\\'
        fallback_root = Path(public) / 'LCSC3D'
    ascii_dir = fallback_root / ('lcsc3d_cadence_' + str(os.getpid()))
    try:
        ascii_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        ascii_dir = Path(os.environ.get('SystemDrive', 'C:') + '\\LCSC3D_Cadence_Temp')
        ascii_dir.mkdir(parents=True, exist_ok=True)
    return ascii_dir


def _is_tcl_safe_path(path: Path) -> bool:
    text = str(path).replace('\\', '/')
    return bool(text) and text.isascii() and not any(ch in text for ch in '"\r\n$[];{}')


def _windows_short_path(path: Path) -> Path | None:
    if os.name != 'nt':
        return None
    try:
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
        if length:
            short = Path(buffer.value)
            if short.exists():
                return short
    except Exception:
        pass
    return None


def _tcl_string(value) -> str:
    text = str(value).replace('\\', '/').replace('\r', ' ').replace('\n', ' ')
    escaped = ''.join('\\' + ch if ch in '\\"$[]' else ch for ch in text)
    return '"' + escaped + '"'


def _tcl_path(path: Path) -> str:
    return _tcl_string(str(path).replace('\\', '/'))


def _run_process(command, *, env, cwd, timeout):
    try:
        return subprocess.run(
            command, env=env, cwd=str(cwd), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=timeout, creationflags=subprocess_flags(), check=False)
    except subprocess.TimeoutExpired as exc:
        raise DownloadError(f'Cadence 工具执行超时（>{timeout} 秒）') from exc
    except OSError as exc:
        raise DownloadError('无法启动 Cadence 工具：' + str(exc)) from exc


def _tcl_env(install: CadenceInstall, work_dir: Path) -> dict[str, str]:
    home = work_dir / 'isolated_home'
    home.mkdir(parents=True, exist_ok=True)
    return cadence_process_env(install, home=home, temp_dir=work_dir)


def _list_olb_packages(install: CadenceInstall, olb_path: Path, work_dir: Path, timeout=_VERIFY_TIMEOUT):
    script_path = work_dir / 'list_olb_pkgs.tcl'
    dll = _tcl_path(install.db_dll)
    olb = _tcl_path(olb_path)
    script = (
        f'load {dll} DboTclWriteBasic\n'
        'set lSession [DboTclHelper_sCreateSession]\n'
        f'set lLibName [DboTclHelper_sMakeCString {olb}]\n'
        'set lStatus [DboState]\n'
        'set lLib [$lSession GetLib $lLibName $lStatus]\n'
        'if {$lLib == "NULL" || $lLib == ""} { puts stderr "OPEN_LIB_FAILED"; exit 2 }\n'
        'set iter [$lLib NewPackageNamesIter $lStatus]\n'
        'set pName [DboTclHelper_sMakeCString]\n'
        'set lStatus [$iter NextName $pName]\n'
        'while {[$lStatus Failed] != 1} {\n'
        '    puts "PKG:[DboTclHelper_sGetConstCharPtr $pName]"\n'
        '    set lStatus [$iter NextName $pName]\n'
        '}\n'
        'delete_DboLibPackageNamesIter $iter\n'
        'puts "OLB_LIST_END"\n'
        'exit 0\n'
    )
    script_path.write_text(script, encoding='utf-8', errors='replace')
    output = _run_process([str(install.tclsh_exe), str(script_path)],
                          env=_tcl_env(install, work_dir), cwd=work_dir, timeout=timeout)
    names = []
    for line in (output.stdout or '').splitlines():
        if line.startswith('PKG:'):
            name = line[4:].strip()
            if name:
                names.append(name)
    if output.returncode != 0 or not names:
        detail = ((output.stderr or '') + ' ' + (output.stdout or '')).strip()
        raise DownloadError('DboSession 校验 .olb 失败' + (f'：{_compact(detail)}' if detail else ''))
    return names


def _compact(text: str, limit: int = 360) -> str:
    cleaned = ' | '.join(line.strip() for line in str(text or '').splitlines() if line.strip())
    return cleaned[:limit] + ('...' if len(cleaned) > limit else '')


def _popen_process(command, *, env, cwd, stdout, stderr):
    return subprocess.Popen(
        command, env=env, cwd=str(cwd), stdin=subprocess.DEVNULL,
        stdout=stdout, stderr=stderr, creationflags=subprocess_flags())


def _stop_process(process) -> None:
    if process.poll() is not None:
        return
    try:
        process.terminate()
    except OSError:
        pass
    try:
        process.wait(timeout=3)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        process.kill()
        process.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _write_olb_via_xmatic(install: CadenceInstall, xml_path: Path, working_olb: Path,
                          append_flag: int, log_path: Path, script_path: Path,
                          work_dir: Path, timeout: int,
                          expected_names=()) -> tuple[bool, str, str, bool]:
    script = (
        f'set rc [catch {{load {_tcl_path(install.db_dll)} DboTclWriteBasic}} loadErr]\n'
        'if {$rc != 0} { puts stderr "LOAD_ERR: $loadErr"; exit 2 }\n'
        'if {[llength [info commands XMATIC_XML2OLB]] == 0} '
        '{ puts stderr "XML2OLB_UNAVAILABLE"; exit 5 }\n'
        f'set xrc [catch {{XMATIC_XML2OLB {_tcl_path(xml_path)} {_tcl_path(working_olb)} '
        f'{append_flag} {_tcl_path(log_path)} ""}} xres]\n'
        'if {$xrc != 0 && [regexp -nocase {(no matching function|wrong # args|overload)} $xres]} {\n'
        f'    set xrc [catch {{XMATIC_XML2OLB {_tcl_path(xml_path)} {_tcl_path(working_olb)} '
        f'{append_flag} {_tcl_path(log_path)}}} xres]\n'
        '}\n'
        'if {$xrc != 0 && [regexp -nocase {(no matching function|wrong # args|overload)} $xres]} {\n'
        f'    set xrc [catch {{XMATIC_XML2OLB {_tcl_path(xml_path)} {_tcl_path(working_olb)} '
        f'{append_flag}}} xres]\n'
        '}\n'
        f'if {{$xrc != 0 && {append_flag} == 0 && '
        '[regexp -nocase {(no matching function|wrong # args|overload)} $xres]} {\n'
        f'    set xrc [catch {{XMATIC_XML2OLB {_tcl_path(xml_path)} {_tcl_path(working_olb)}}} xres]\n'
        '}\n'
        'puts "XMATIC_RC=$xrc RES=$xres"\n'
        'if {$xrc != 0} { puts stderr "XML2OLB_ERR: $xres"; exit 3 }\n'
        'set dboFailed 0\n'
        'if {$xres ne "" && $xres ne "NULL"} {\n'
        '    if {[catch {set dboFailed [$xres Failed]}] != 0} { set dboFailed 0 }\n'
        '}\n'
        'if {$dboFailed == 1} { puts stderr "XML2OLB_DBO_FAILED: $xres"; exit 4 }\n'
        'exit 0\n'
    )
    script_path.write_text(script, encoding='utf-8', errors='replace')
    stdout_path = work_dir / 'xmatic.stdout.txt'
    stderr_path = work_dir / 'xmatic.stderr.txt'
    expected_upper = {str(name).upper() for name in expected_names}
    recovered_after_write = False
    timed_out = False
    snapshot_path = work_dir / 'verify_snapshot.olb'
    deadline = time.monotonic() + timeout
    last_signature = None
    stable_since = None
    last_probe = 0.0
    temp_home = work_dir / 'isolated_home'
    temp_home.mkdir(parents=True, exist_ok=True)
    env = cadence_process_env(install, home=temp_home, temp_dir=work_dir)
    with open(stdout_path, 'wb') as stdout_file, open(stderr_path, 'wb') as stderr_file:
        try:
            process = _popen_process([str(install.tclsh_exe), str(script_path)],
                                     env=env, cwd=work_dir, stdout=stdout_file, stderr=stderr_file)
        except OSError as exc:
            raise DownloadError('无法启动 Cadence tclsh：' + str(exc)) from exc
        while True:
            if process.poll() is not None:
                break
            now = time.monotonic()
            try:
                stat = working_olb.stat()
                signature = (stat.st_size, stat.st_mtime_ns)
            except OSError:
                signature = None
            if signature is not None and signature != last_signature:
                last_signature = signature
                stable_since = now
            elif signature is not None and stable_since is not None and now - stable_since >= 0.8 and now - last_probe >= 0.8:
                last_probe = now
                try:
                    shutil.copy2(working_olb, snapshot_path)
                    names = _list_olb_packages(install, snapshot_path, work_dir, timeout=12)
                except (OSError, DownloadError):
                    names = []
                if expected_upper and expected_upper.issubset({n.upper() for n in names}):
                    # SPB 24.1 XMATIC_XML2OLB writes a complete library then spins
                    # inside the DLL until the host's event loop is serviced. The
                    # staged file has already passed DboSession verification, so
                    # stop the stuck helper instead of waiting for the timeout.
                    recovered_after_write = True
                    _stop_process(process)
                    break
            if now >= deadline:
                timed_out = True
                _stop_process(process)
                break
            time.sleep(0.1)
    try:
        stdout_text = stdout_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        stdout_text = ''
    try:
        stderr_text = stderr_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        stderr_text = ''
    log_text = ''
    try:
        log_text = log_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        pass
    combined = '\n'.join((stdout_text, stderr_text, log_text))
    has_error = ('ERROR(SPSMI-' in combined or 'ERROR(ORDBDLL-' in combined or
                 'LOAD_ERR:' in combined or 'XML2OLB_ERR:' in combined or
                 'XML2OLB_DBO_FAILED:' in combined or 'XML2OLB_UNAVAILABLE' in combined)
    file_ready = working_olb.is_file() and working_olb.stat().st_size > 0
    if timed_out and not recovered_after_write:
        detail = _compact('\n'.join(part for part in (stdout_text, stderr_text, log_text) if part))
        return False, ('XMATIC_XML2OLB 执行超时' + (f'：{detail}' if detail else '')), log_text, False
    ok = file_ready and not has_error and (recovered_after_write or process.returncode == 0)
    detail = _compact('\n'.join(part for part in (stdout_text, stderr_text, log_text) if part))
    return ok, detail, log_text, recovered_after_write


def _fallback_edif(components, library_name: str, target_path: Path, warning: str,
                   check) -> OrcadBuildResult:
    payloads = []
    used: set[str] = set()
    for component in components:
        check()
        try:
            symbol = require_domain(component, 'symbol')
        except EdaError as exc:
            return OrcadBuildResult(False, 'edif', None, (), (), str(exc) or '器件没有可导出的符号')
        if not symbol.units:
            return OrcadBuildResult(False, 'edif', None, (), (), 'OrCAD 符号没有可导出的单元')
        symbol_name = _symbol_name_for(component, symbol, used)
        properties = _symbol_properties(component, symbol)
        payloads.append((component, symbol, symbol_name, properties))
    edif_path = target_path.with_suffix('.edf')
    cfg_path = target_path.parent / 'EDI2CAP.CFG'
    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        edif_path.write_text(_generate_edif(payloads, _library_identifier(library_name)),
                             encoding='ascii', errors='replace')
        cfg_path.write_text(_EDI2CAP_CONFIG, encoding='ascii')
    except OSError as exc:
        return OrcadBuildResult(False, 'edif', None, (), (warning,) if warning else (),
                                '写入 EDIF 降级文件失败：' + str(exc))
    return OrcadBuildResult(True, 'edif', edif_path, (edif_path, cfg_path),
                            (warning,) if warning else ())


def _olb_error_hint(detail: str) -> str:
    lower = detail.lower()
    hints = []
    if 'spsmi' in lower or 'xmLError' in detail or 'xml' in lower and 'error' in lower:
        hints.append('可能是 olb.xsd 版本与设备 XML 不兼容')
    if 'license' in lower or 'licen' in lower:
        hints.append('请确认 Cadence 许可证可用')
    if 'load_err' in lower:
        hints.append('请确认 orDb_Dll_Tcl 与 tclsh 位数匹配（16.6 为 32 位，17.2+ 为 64 位）')
    return '（' + '；'.join(hints) + '）' if hints else ''


def build_orcad_library(components, library_name, target_path, *, install=None,
                        append=False, work_dir=None, check=lambda: None,
                        footprint_names: dict[str, str] | None = None) -> OrcadBuildResult:
    """Build (or append) an OrCAD Capture .olb, falling back to EDIF when Cadence is absent."""
    target = Path(os.path.abspath(target_path))
    if not str(library_name or '').strip():
        library_name = target.stem or 'LCSC3D_LIB'
    if target.suffix.lower() != '.olb':
        target_olb = target.with_suffix('.olb')
    else:
        target_olb = target
    components = list(components)
    if not components:
        return OrcadBuildResult(False, 'olb', None, (), (), '没有可导出的器件')
    if footprint_names:
        components = [replace(component, footprint_name=footprint_names.get(component.part, component.footprint_name))
                      for component in components]
    if install is None:
        try:
            install = select_installation()
        except Exception:
            install = None

    warning = ''
    has_toolchain = bool(
        install is not None and install.tclsh_exe is not None and install.db_dll is not None and
        Path(install.tclsh_exe).is_file() and Path(install.db_dll).is_file())
    if not has_toolchain:
        if install is None:
            warning = ('未检测到本机 Cadence SPB/OrCAD 安装，原理图库已降级输出为 EDIF '
                       '(.edf + EDI2CAP.CFG)；安装 Cadence Capture 后可输出原生 .olb 文件。')
        else:
            warning = ('当前 Cadence 安装缺少可用的 tclsh.exe 或 orDb_Dll_Tcl 工具链，原理图库已降级输出为 '
                       'EDIF (.edf + EDI2CAP.CFG)；请安装完整版 Cadence Capture/SPB。')
        try:
            check()
        except Cancelled:
            raise
        return _fallback_edif(components, library_name, target_olb, warning, check)

    original_existed = target_olb.is_file()
    original_size = target_olb.stat().st_size if original_existed else 0
    is_append = bool(append and original_existed and original_size > 0)
    backup_path: Path | None = None
    latest_backup: Path | None = None
    created_target = False
    working_dir: Path | None = None
    try:
        check()
        if original_existed:
            try:
                with open(target_olb, 'r+b'):
                    pass
            except OSError as exc:
                code = getattr(exc, 'winerror', None) or getattr(exc, 'errno', None)
                if code in (32, 33):
                    return OrcadBuildResult(False, 'olb', None, (), (),
                                            '目标 .olb 文件正被其他程序占用，请关闭 OrCAD Capture 或占用进程后重试。')
                return OrcadBuildResult(False, 'olb', None, (), (),
                                        '目标 .olb 文件不可写：' + str(exc))
        working_dir = _prepare_work_dir(work_dir)
        xml_path = working_dir / 'library.xml'
        working_olb = working_dir / 'working.olb'
        log_path = working_dir / 'xml2olb.log'
        script_path = working_dir / 'build_olb.tcl'
        xml_path.write_text(generate_orcad_xml(components, library_name, install.xsd_path),
                            encoding='utf-8')
        for stale in (working_olb, log_path):
            try:
                stale.unlink()
            except OSError:
                pass
        if original_existed:
            backup_path = working_dir / 'rollback.olb.bak'
            shutil.copy2(target_olb, backup_path)
            latest_backup = target_olb.with_name(target_olb.name + '.bak')
            try:
                shutil.copy2(target_olb, latest_backup)
            except OSError:
                latest_backup = None
        if is_append:
            shutil.copy2(target_olb, working_olb)
        expected = []
        used: set[str] = set()
        for component in components:
            check()
            symbol = require_domain(component, 'symbol')
            expected.append(_symbol_name_for(component, symbol, used))
        check()
        ok, detail, log_text, recovered = _write_olb_via_xmatic(
            install, xml_path, working_olb, 1 if is_append else 0, log_path, script_path,
            working_dir, _DEFAULT_TIMEOUT, expected)
        if not ok:
            raise DownloadError('OrCAD .olb 编译失败：' + (detail or 'XMATIC_XML2OLB 未生成有效库文件') +
                                _olb_error_hint(detail))
        check()
        try:
            names = _list_olb_packages(install, working_olb, working_dir)
        except DownloadError as exc:
            raise DownloadError('OrCAD .olb 写入后校验失败：' + str(exc)) from exc
        found = {name.upper() for name in names}
        missing = [name for name in expected if name.upper() not in found]
        if missing:
            raise DownloadError('OrCAD .olb 校验缺少封装：' + ', '.join(missing))
        check()
        target_olb.parent.mkdir(parents=True, exist_ok=True)
        try:
            if original_existed:
                # Verify writability again right before replacement.
                with open(target_olb, 'r+b'):
                    pass
            shutil.copy2(working_olb, target_olb)
            created_target = not original_existed
        except OSError as exc:
            if backup_path and backup_path.is_file():
                try:
                    shutil.copy2(backup_path, target_olb)
                except OSError:
                    pass
            elif created_target or not original_existed:
                try:
                    target_olb.unlink()
                except OSError:
                    pass
            raise DownloadError('写入目标 .olb 失败，已保持原库不变：' + str(exc)) from exc
        warnings = []
        if recovered:
            # SPB 24.1 keeps XMATIC_XML2OLB spinning after writing; the staged
            # file already passed DboSession verification, so this is routine.
            log_event('INFO', 'export.cadence_orcad_helper_stopped', packages=len(expected),
                      verified=True)
        if log_text and ('ERROR' in log_text or 'Error' in log_text) and 'SPSMI-' not in log_text:
            snippet = _compact(log_text, 200)
            warnings.append('XMATIC_XML2OLB 日志包含提示，请检查生成结果：' + snippet)
        return OrcadBuildResult(True, 'olb', target_olb, (target_olb,), tuple(warnings))
    except Cancelled:
        raise
    except (DownloadError, EdaError, OSError, ValueError, KeyError) as exc:
        if original_existed:
            if backup_path and backup_path.is_file():
                try:
                    if not target_olb.is_file() or target_olb.read_bytes() != backup_path.read_bytes():
                        shutil.copy2(backup_path, target_olb)
                except OSError:
                    pass
        else:
            try:
                if target_olb.exists():
                    target_olb.unlink()
            except OSError:
                pass
        message = str(exc) or 'OrCAD 库导出失败'
        return OrcadBuildResult(False, 'olb', None, (), (), message + _olb_error_hint(message))
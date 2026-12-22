"""Cadence Allegro PCB footprint export (.dra/.psm/.pad/.ssm + optional STEP).

Builds a complete SKILL batch and runner script from the EDA IR, then runs
Allegro PCB Editor headlessly with an isolated HOME/pcbenv and a single-version
Cadence environment. Version compatibility:
* All SPB releases: package names are limited to 31 characters and use
  letters, digits, underscores and hyphens only.
* SPB 17.2+: STEP models use ``axlStepSet``.
* Older SPB releases without ``axlStepSet`` fall back to ``step pkg map``.
* User license hints (``allegro.ini`` and ``license_cache*.txt``) are copied
  into the isolated HOME so headless launches pick a licensed product instead
  of blocking on a license dialog.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from lcsc3d.core.app_logging import log_event
from lcsc3d.core.errors import Cancelled, DownloadError, EdaError
from lcsc3d.eda.eda_ir import (D, Point, Pad, Via, Graphic, check_via, check_extensions,
                               require_domain, decimal, graphic_paths)
from lcsc3d.eda.cadence_env import (CadenceInstall, cadence_process_env, select_installation,
                                    subprocess_flags)


_ALLEGRO_TIMEOUT = 60
_LICENSE_PROBE_TIMEOUT = 0.6
_LICENSE_FAILURE_MARKERS = (
    'no licenses available', 'cannot connect to license server',
    'license server machine is down', 'license file does not exist',
    'failed to check out license', 'unable to obtain license', 'license checkout failed',
)
_PACKAGE_LEGACY_LIMIT = 31
_PACKAGE_MODERN_LIMIT = 31

_PREFERRED_LEGACY_16X = (
    'Allegro_performance', 'Allegro_PCB_Design_GXL', 'PCB_design_expert',
    'PCB_design_studio', 'Allegro_PCB_Design_XL', 'Allegro_PCB_Design_L',
    'OrCAD_PCB_Designer', 'orcad_pcb_expert_suite', 'OrCAD_PCB_Designer_PSpice',
    'OrCAD_PCB_Editor_Basics', 'OrCAD_PCB_Designer_Basics', 'orcad_ee_expert_suite',
    'PCB_librarian_expert',
)
_PREFERRED_MODERN = (
    'Allegro_X_Platinum_Layout', 'Allegro_X_Professional_Layout',
    'Allegro_X_Designer_Layout_plus', 'Allegro_X_Designer_Layout',
    'OrCAD_X_PCB_Professional_Plus', 'OrCAD_X_Professional_Layout',
    'OrCAD_X_Standard_Layout',
    'Allegro_Venture_PCB_Designer', 'Allegro_Enterprise_PCB_Designe', 'Allegro_performance',
    'Allegro_PCB_Designer', 'Allegro_PCB_Performance',
    'OrCAD_PCB_Designer', 'OrCAD_PCB_Designer_Professional', 'OrCAD_PCB_Designer_Standard',
    'orcad_pcb_expert_suite', 'OrCAD_PCB_Designer_PSpice',
    'OrCAD_PCB_Editor_Basics', 'PCB_design_expert', 'PCB_design_studio',
    'Allegro_PCB_Design_GXL', 'OrCAD_PCB_Designer_Basics', 'orcad_ee_expert_suite',
    'PCB_librarian_expert',
)
_FALLBACK_PROBES_LEGACY_16X = (
    'Allegro_performance', 'Allegro_PCB_Design_GXL', 'PCB_design_expert',
    'PCB_design_studio', 'OrCAD_PCB_Designer', 'OrCAD_PCB_Editor_Basics',
)
_FALLBACK_PROBES_MODERN = (
    'Allegro_X_Designer_Layout_plus', 'Allegro_X_Designer_Layout',
    'Allegro_X_Professional_Layout', 'Allegro_X_Platinum_Layout',
    'OrCAD_X_PCB_Professional_Plus', 'OrCAD_X_Standard_Layout',
    'Allegro_Venture_PCB_Designer', 'Allegro_Enterprise_PCB_Designe', 'Allegro_performance',
    'OrCAD_PCB_Designer', 'OrCAD_PCB_Editor_Basics',
)
_LEGACY_TIER_FLAGS = ('-designer', '-expert', '-gxl', '-pcb')


@dataclass(frozen=True)
class AllegroBuildResult:
    success: bool
    files: tuple[Path, ...] = ()
    per_part: dict[str, dict] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    error: str = ''


@dataclass(frozen=True)
class _PadStackPlan:
    name: str
    kind: str  # smd | pth | npth_hole
    figure: str  # circle | rectangle | square | oblong_x | oblong_y | shape
    shape_symbol: str | None
    width: float
    height: float
    layer: str  # top | bottom | all
    drill: float = 0.0
    slot_length: float = 0.0
    slot_vertical: bool = False
    plated: bool = True
    mechanical: bool = False
    solder_margin: float = 0.0
    paste_margin: float = 0.0
    signature: str = ''


@dataclass(frozen=True)
class _ShapeSymbolPlan:
    name: str
    points: tuple[tuple[float, float], ...]
    signature: str


@dataclass(frozen=True)
class _GraphicsOp:
    lines: tuple[str, ...]  # formatted SKILL statements (without indentation)
    points: tuple[tuple[float, float], ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass
class _PackagePlan:
    name: str
    footprint_name: str
    parts: list[str]
    dra_name: str
    psm_name: str
    pins: list[dict]
    graphics: list[str]
    warnings: list[str]
    half_width: float
    half_height: float
    refdes: str
    step: dict | None = None
    legacy_step: bool = False
    index: int = 0


def _num(value, places: int = 4) -> str:
    number = float(value)
    if not math.isfinite(number):
        raise DownloadError('Allegro 封装坐标或尺寸无效')
    if abs(number) < 0.5 * 10 ** (-places):
        number = 0.0
    return f'{number:.{places}f}'


def _skill_text(value) -> str:
    text = str(value if value is not None else '')
    text = text.replace('\r', ' ').replace('\n', ' ').replace('\\', '\\\\').replace('"', '\\"')
    return ''.join(ch if ord(ch) >= 32 else ' ' for ch in text)


def _skill_string(value) -> str:
    return '"' + _skill_text(value) + '"'


def _skill_path(path: Path) -> str:
    return str(path).replace('\\', '/').replace('"', '')


def _skill_path_string(path: Path) -> str:
    return _skill_string(_skill_path(path))


def _skill_identifier(value, fallback: str = 'part', limit: int = 100) -> str:
    text = re.sub(r'[^A-Za-z0-9_\-]+', '_', str(value or '')).strip('._-')
    if not text:
        text = fallback
    if len(text) > limit:
        digest = hashlib.sha1(text.encode('utf-8')).hexdigest()[:6]
        text = text[:max(1, limit - 7)].rstrip('._-') + '_' + digest
    return text


class _NameRegistry:
    def __init__(self, limit: int):
        self.limit = limit
        self.names: dict[str, str] = {}

    def unique(self, base: str, signature: str, *, force_shorten: bool = False) -> str:
        safe = _skill_identifier(base, 'part', 1000)
        if len(safe) > self.limit or force_shorten:
            if len(safe) <= self.limit and not force_shorten:
                pass
            else:
                digest = hashlib.sha1(signature.encode('utf-8')).hexdigest()[:6]
                prefix = safe[:max(1, self.limit - 7)].rstrip('._-') or 'p'
                safe = (prefix + '_' + digest)[:self.limit]
        existing = self.names.get(safe)
        if existing is not None:
            if existing == signature:
                return safe
            for index in range(2, 10000):
                digest = hashlib.sha1((signature + ':' + str(index)).encode('utf-8')).hexdigest()[:6]
                suffix = digest if index == 2 else f'{digest[:4]}{index}'
                prefix = safe[:max(1, self.limit - len(suffix) - 1)].rstrip('._-') or 'p'
                candidate = (prefix + '_' + suffix)[:self.limit]
                if candidate not in self.names:
                    safe = candidate
                    break
                if self.names[candidate] == signature:
                    return candidate
            else:
                raise DownloadError('Allegro 名称冲突过多')
        self.names[safe] = signature
        return safe


def _package_signature(footprint, raw_name: str, check) -> str:
    item_signatures = []
    for item in footprint.items:
        check()
        if isinstance(item, Pad):
            item_signatures.append(('P', item.number, item.shape, item.center, item.copper_center,
                                    item.size, item.vertices, item.rotation, item.layer, item.drill,
                                    item.slot_length, item.drill_rotation, item.plated))
        elif isinstance(item, Via):
            item_signatures.append(('V', item.center, item.diameter, item.drill))
        elif isinstance(item, Graphic):
            item_signatures.append(('G', item.kind, item.layer, item.points, item.text, item.fill))
    return hashlib.sha1(raw_name.encode('utf-8')).hexdigest() + ':' + repr(item_signatures)


def allegro_package_names(components, *, check=lambda: None) -> dict[str, str]:
    """Plan the same safe package names used for Allegro and OrCAD footprint links."""
    registry = _NameRegistry(_PACKAGE_MODERN_LIMIT)
    names: dict[str, str] = {}
    for index, component in enumerate(components):
        try:
            footprint = require_domain(component, 'footprint')
        except EdaError:
            continue
        raw_name = str(footprint.name or component.footprint_name or component.part or f'FOOTPRINT_{index + 1}')
        part_key = str(component.part or f'PART{index + 1}')
        names[part_key] = registry.unique(raw_name, _package_signature(footprint, raw_name, check),
                                          force_shorten=False)
    return names


def _rotate_xy(x: float, y: float, degrees: float) -> tuple[float, float]:
    angle = math.radians(float(degrees))
    c, s = math.cos(angle), math.sin(angle)
    return x * c - y * s, x * s + y * c


def _polygon_signature(points: tuple[tuple[float, float], ...]) -> str:
    return ';'.join(f'{x:.4f},{y:.4f}' for x, y in points)


def _clean_polygon(points) -> tuple[tuple[float, float], ...]:
    cleaned: list[tuple[float, float]] = []
    for x, y in points:
        fx, fy = float(x), float(y)
        if not math.isfinite(fx) or not math.isfinite(fy):
            raise DownloadError('Allegro 多边形焊盘坐标无效')
        if not cleaned or abs(cleaned[-1][0] - fx) > 1e-7 or abs(cleaned[-1][1] - fy) > 1e-7:
            cleaned.append((fx, fy))
    if len(cleaned) > 1 and abs(cleaned[0][0] - cleaned[-1][0]) <= 1e-7 and abs(cleaned[0][1] - cleaned[-1][1]) <= 1e-7:
        cleaned.pop()
    if len(cleaned) < 3:
        raise DownloadError('Allegro 多边形焊盘顶点不足三个')
    area = sum(cleaned[i][0] * cleaned[(i + 1) % len(cleaned)][1] -
               cleaned[(i + 1) % len(cleaned)][0] * cleaned[i][1] for i in range(len(cleaned)))
    if abs(area) < 1e-9:
        raise DownloadError('Allegro 多边形焊盘面积为零')
    if area < 0:
        cleaned.reverse()
    return tuple(cleaned)


def _pad_local_polygon(pad: Pad) -> tuple[tuple[float, float], ...]:
    if pad.shape == 'polygon':
        if len(pad.vertices) < 3:
            raise DownloadError('多边形焊盘顶点不足三个')
        cx, cy = float(pad.copper_center.x), float(pad.copper_center.y)
        unrotated = []
        for vertex in pad.vertices:
            dx, dy = float(vertex.x) - cx, float(vertex.y) - cy
            unrotated.append(_rotate_xy(dx, dy, -float(pad.rotation)))
        return _clean_polygon(unrotated)
    if pad.shape == 'octagon':
        w, h = float(pad.size.x), float(pad.size.y)
        if w <= 0 or h <= 0:
            raise DownloadError('八边形焊盘尺寸无效')
        k = math.sqrt(2.0) - 1.0
        return _clean_polygon([
            (-k * w / 2, -h / 2), (k * w / 2, -h / 2),
            (w / 2, -k * h / 2), (w / 2, k * h / 2),
            (k * w / 2, h / 2), (-k * w / 2, h / 2),
            (-w / 2, k * h / 2), (-w / 2, -k * h / 2),
        ])
    return ()


def _figure_for_shape(shape: str, width: float, height: float) -> str:
    if shape == 'ellipse':
        if abs(width - height) < 0.005:
            return 'circle'
        return 'oblong_x' if width > height else 'oblong_y'
    if shape == 'oval':
        return 'oblong_x' if width >= height else 'oblong_y'
    if shape == 'rect':
        return 'square' if abs(width - height) < 0.005 else 'rectangle'
    if shape == 'polygon' or shape == 'octagon':
        return 'shape'
    raise DownloadError('Allegro 暂不支持焊盘形状：' + str(shape))


def _shape_figure_skill(figure: str, shape_symbol: str | None, width: float, height: float) -> tuple[str, str]:
    if figure == 'shape':
        return _skill_string(shape_symbol), f'list({_num(width)} {_num(height)})'
    quoted = "'" + {
        'circle': 'CIRCLE', 'rectangle': 'RECTANGLE', 'square': 'SQUARE',
        'oblong_x': 'OBLONG_X', 'oblong_y': 'OBLONG_Y',
    }[figure]
    return quoted, f'list({_num(width)} {_num(height)})'


def _plan_padstack(pad: Pad, shapes: dict[str, _ShapeSymbolPlan], shape_registry: _NameRegistry,
                   pad_registry: _NameRegistry, check) -> _PadStackPlan:
    check_extensions(pad)
    if pad.layer not in ('top_copper', 'bottom_copper', 'all_copper'):
        raise DownloadError('Allegro 焊盘图层不受支持：' + str(pad.layer))
    if min(pad.size.x, pad.size.y) < 0 and pad.shape not in ('polygon', 'octagon'):
        raise DownloadError('Allegro 焊盘尺寸无效')
    if pad.drill < 0 or pad.slot_length < 0:
        raise DownloadError('Allegro 焊盘钻孔尺寸无效')
    if pad.drill and pad.layer != 'all_copper':
        raise DownloadError('Allegro 钻孔焊盘必须使用 all_copper 图层')
    if not pad.drill and pad.shape not in ('polygon', 'octagon') and min(pad.size.x, pad.size.y) <= 0:
        raise DownloadError('Allegro 焊盘尺寸无效')
    if pad.drill == 0 and pad.layer == 'all_copper':
        raise DownloadError('Allegro 无孔焊盘不能使用 all_copper 图层')
    if pad.slot_length and (not pad.drill or pad.slot_length < pad.drill):
        raise DownloadError('Allegro 槽孔长度小于孔径或缺少孔径')
    if pad.mechanical_hole and pad.drill <= 0:
        raise DownloadError('Allegro 机械定位孔缺少有效孔径')

    polygon = _pad_local_polygon(pad) if pad.shape in ('polygon', 'octagon') else ()
    if polygon:
        figure = 'shape'
        width = max(p[0] for p in polygon) - min(p[0] for p in polygon)
        height = max(p[1] for p in polygon) - min(p[1] for p in polygon)
        if width <= 0 or height <= 0:
            raise DownloadError('Allegro 异形焊盘包围盒无效')
    else:
        width, height = float(pad.size.x), float(pad.size.y)
        figure = _figure_for_shape(pad.shape, width, height)

    layer = 'all' if pad.layer == 'all_copper' else ('bottom' if pad.layer == 'bottom_copper' else 'top')
    mechanical = bool(pad.mechanical_hole)
    kind = 'npth_hole' if mechanical else ('pth' if pad.drill else 'smd')
    if not pad.drill and pad.shape in ('polygon', 'octagon'):
        kind = 'smd'
    if pad.drill and kind == 'smd':
        kind = 'pth'
    relative_slot = (float(pad.drill_rotation) - float(pad.rotation)) % 180.0
    slot_vertical = bool(pad.slot_length) and 45.0 < relative_slot < 135.0
    solder = max(0.0, float(pad.solder_margin))
    paste = max(0.0, float(pad.paste_margin))
    if pad.copper_center != pad.center and not mechanical:
        # Kept as a warning by the caller through the footprint scan; geometry uses center.
        pass

    signature = json.dumps([
        kind, figure, layer, _num(width), _num(height), _num(pad.drill), _num(pad.slot_length),
        slot_vertical, bool(pad.plated), bool(mechanical), _num(solder), _num(paste),
        _polygon_signature(polygon),
    ])

    shape_symbol = None
    if polygon:
        shape_signature = _polygon_signature(polygon)
        existing = next((name for name, shape in shapes.items() if shape.signature == shape_signature), None)
        if existing is None:
            shape_name = shape_registry.unique('ssm_' + hashlib.sha1(shape_signature.encode()).hexdigest()[:8],
                                               shape_signature, force_shorten=False)
            shapes[shape_name] = _ShapeSymbolPlan(shape_name, polygon, shape_signature)
            existing = shape_name
        shape_symbol = existing

    if mechanical:
        base_name = f'npth_d{int(round(float(pad.drill) * 100))}'
        if pad.slot_length:
            base_name += f'_s{int(round(float(pad.slot_length) * 100))}'
    elif pad.drill:
        code = {'circle': 'c', 'rectangle': 'r', 'square': 'sq', 'oblong_x': 'ox',
                'oblong_y': 'oy', 'shape': 's'}[figure]
        base_name = (f'pth_{code}{int(round(width * 100))}x{int(round(height * 100))}'
                     f'_d{int(round(float(pad.drill) * 100))}')
        if pad.slot_length:
            base_name += f'_s{int(round(float(pad.slot_length) * 100))}'
        if not pad.plated:
            base_name = 'npth_' + base_name[4:]
    else:
        code = {'circle': 'c', 'rectangle': 'r', 'square': 'sq', 'oblong_x': 'ox',
                'oblong_y': 'oy', 'shape': 's'}[figure]
        layer_tag = 'b' if layer == 'bottom' else 't'
        base_name = f'smd_{layer_tag}_{code}{int(round(width * 100))}x{int(round(height * 100))}'
    padstack_name = pad_registry.unique(base_name, signature)
    return _PadStackPlan(
        name=padstack_name, kind=kind, figure=figure, shape_symbol=shape_symbol,
        width=width, height=height, layer=layer, drill=float(pad.drill),
        slot_length=float(pad.slot_length), slot_vertical=slot_vertical,
        plated=bool(pad.plated), mechanical=mechanical, solder_margin=solder,
        paste_margin=paste, signature=signature)


def _plan_via_padstack(via: Via, pad_registry: _NameRegistry) -> _PadStackPlan:
    check_via(via)
    width = max(float(via.diameter), 0.01)
    drill = max(float(via.drill), 0.01)
    signature = json.dumps(['via', _num(width), _num(drill)])
    name = pad_registry.unique(f'via_d{int(round(drill * 100))}', signature)
    return _PadStackPlan(
        name=name, kind='pth', figure='circle', shape_symbol=None, width=width,
        height=width, layer='all', drill=drill, plated=True, mechanical=False,
        signature=signature)


def _allegro_layer(layer: str) -> str | None:
    mapping = {
        'top_silk': 'PACKAGE GEOMETRY/SILKSCREEN_TOP',
        'bottom_silk': 'PACKAGE GEOMETRY/SILKSCREEN_BOTTOM',
        'top_assembly': 'PACKAGE GEOMETRY/ASSEMBLY_TOP',
        'bottom_assembly': 'PACKAGE GEOMETRY/ASSEMBLY_BOTTOM',
        'documentation': 'PACKAGE GEOMETRY/ASSEMBLY_TOP',
        'mechanical': 'PACKAGE GEOMETRY/ASSEMBLY_TOP',
        'component_shape': 'PACKAGE GEOMETRY/ASSEMBLY_TOP',
        'top_component_shape': 'PACKAGE GEOMETRY/ASSEMBLY_TOP',
        'top_component_mark': 'PACKAGE GEOMETRY/ASSEMBLY_TOP',
        'outline': 'PACKAGE GEOMETRY/PLACE_BOUND_TOP',
        'top_copper': 'ETCH/TOP',
        'bottom_copper': 'ETCH/BOTTOM',
        'top_mask': 'PACKAGE GEOMETRY/SOLDERMASK_TOP',
        'bottom_mask': 'PACKAGE GEOMETRY/SOLDERMASK_BOTTOM',
        'top_paste': 'PACKAGE GEOMETRY/PASTEMASK_TOP',
        'bottom_paste': 'PACKAGE GEOMETRY/PASTEMASK_BOTTOM',
    }
    return mapping.get(layer)


def _contours(item: Graphic, check) -> list[list[tuple[float, float]]]:
    if item.kind in ('path', 'region'):
        result = []
        for path in graphic_paths(item, check):
            points = [(float(point[0]), float(point[1])) for point in path]
            if len(points) >= 2:
                result.append(points)
        return result
    if item.kind in ('polyline', 'polygon'):
        return [[(float(p.x), float(p.y)) for p in item.points]]
    if item.kind == 'rect':
        start, size = item.points[0], item.size
        if size.x <= 0 or size.y <= 0:
            raise DownloadError('Allegro 封装矩形尺寸无效')
        x1, y1 = float(start.x), float(start.y)
        x2, y2 = x1 + float(size.x), y1 + float(size.y)
        return [[(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]]
    if item.kind == 'ellipse':
        center = item.points[0]
        rx, ry = abs(float(item.radius.x)), abs(float(item.radius.y))
        if rx <= 0 or ry <= 0:
            raise DownloadError('Allegro 椭圆半径必须大于零')
        count = 48
        cx, cy = float(center.x), float(center.y)
        pts = [(cx + rx * math.cos(i * 2 * math.pi / count),
                cy + ry * math.sin(i * 2 * math.pi / count)) for i in range(count)]
        pts.append(pts[0])
        return [pts]
    return []


def _emit_path(points: list[tuple[float, float]], width: float, layer: str, closed: bool = False) -> list[str]:
    if len(points) < 2:
        return []
    width_text = _num(max(width, 0.0))
    lines = []
    first = points[0]
    lines.append(f'path = axlPathStart(list({_num(first[0])}:{_num(first[1])}) {width_text})')
    for point in points[1:]:
        lines.append(f'axlPathLine(path {width_text} {_num(point[0])}:{_num(point[1])})')
    if closed and points[-1] != points[0]:
        lines.append(f'axlPathLine(path {width_text} {_num(first[0])}:{_num(first[1])})')
    lines.append(f'errset(axlDBCreatePath(path {_skill_string(layer)}))')
    return lines


def _emit_shape(points: list[tuple[float, float]], layer: str) -> list[str]:
    if len(points) < 3:
        return []
    cleaned = list(points)
    if cleaned[0] == cleaned[-1]:
        cleaned = cleaned[:-1]
    if len(cleaned) < 3:
        return []
    lines = []
    first = cleaned[0]
    lines.append(f'path = axlPathStart(list({_num(first[0])}:{_num(first[1])}))')
    for point in cleaned[1:]:
        lines.append(f'axlPathLine(path 0.0 {_num(point[0])}:{_num(point[1])})')
    lines.append(f'axlPathLine(path 0.0 {_num(first[0])}:{_num(first[1])})')
    lines.append(f'shp = car(errset(axlDBCreateShape(path t {_skill_string(layer)})))')
    return lines


_ALLEGRO_BODY_LAYERS = frozenset({'component_shape', 'top_component_shape', 'top_component_mark'})


def _graphics_ops(item: Graphic, check) -> _GraphicsOp:
    check_extensions(item)
    if not item.visible:
        return _GraphicsOp(())
    if item.kind == 'text':
        layer = _allegro_layer(item.layer)
        if layer is None:
            return _GraphicsOp((), warnings=(f'已跳过不支持的 Allegro 文字图层：{item.layer}',))
        x, y = float(item.points[0].x), float(item.points[0].y)
        justify = {'start': 'left', 'end': 'right', 'middle': 'center', 'center': 'center'}.get(
            str(item.justify).lower(), 'center')
        orientation = (f'make_axlTextOrientation(?textBlock "1" ?rotation {_num(item.rotation)} '
                       f'?mirrored {"t" if item.mirrored else "nil"} ?justify {_skill_string(justify)})')
        lines = (
            f'refOrient = {orientation}',
            f'errset(axlDBCreateText({_skill_string(item.text)} {_num(x)}:{_num(y)} '
            f'refOrient {_skill_string(layer)}))',
        )
        return _GraphicsOp(lines, points=((x, y),))
    layer = _allegro_layer(item.layer)
    if layer is None:
        return _GraphicsOp((), warnings=(f'已跳过不支持的 Allegro 图形图层：{item.layer}',))
    warnings = []
    body_cutout = (item.kind == 'region' and item.region_type == 'cutout'
                   and item.layer in _ALLEGRO_BODY_LAYERS)
    if item.kind == 'region' and item.region_type in ('cutout', 'npth') and not body_cutout:
        return _GraphicsOp((), warnings=(f'已跳过 Allegro 暂不支持的区域类型：{item.region_type}',))
    contours = _contours(item, check)
    if not contours:
        return _GraphicsOp((), warnings=(f'已跳过空的 Allegro 图形：{item.kind}',))
    lines: list[str] = []
    all_points: list[tuple[float, float]] = []
    filled = item.fill != 'none'
    width = max(float(item.stroke.width), 0.0)
    if width == 0 and not filled:
        width = 0.12
    if item.kind == 'ellipse' and not filled and abs(float(item.radius.x) - float(item.radius.y)) < 1e-4:
        center = item.points[0]
        radius = abs(float(item.radius.x))
        cx, cy = float(center.x), float(center.y)
        lines.append(f'errset(axlDBCreateCircle(list({_num(cx)}:{_num(cy)} {_num(radius)}) '
                     f'{_num(width)} {_skill_string(layer)}))')
        all_points.extend(((cx - radius, cy - radius), (cx + radius, cy + radius)))
        return _GraphicsOp(tuple(lines), points=tuple(all_points))
    if item.kind == 'rect' and float(getattr(item.radius, 'x', 0) or 0) != 0:
        warnings.append('Allegro 不支持圆角矩形，已按直角输出')
    for contour in contours:
        all_points.extend(contour)
        if body_cutout:
            lines.extend(_emit_path(contour, max(width, 0.05), layer, closed=True))
        elif item.kind in ('polygon', 'region') or filled:
            if item.kind == 'polyline' and not filled:
                lines.extend(_emit_path(contour, width, layer,
                                        closed=contour[0] == contour[-1]))
            else:
                closed = list(contour)
                if closed[0] != closed[-1]:
                    closed.append(closed[0])
                lines.extend(_emit_shape(closed, layer))
        else:
            closed = item.kind == 'rect' or (len(contour) > 2 and contour[0] == contour[-1])
            lines.extend(_emit_path(contour, width, layer, closed=closed))
    return _GraphicsOp(tuple(lines), points=tuple(all_points), warnings=tuple(warnings))


def _resolve_step_files(step_files, components):
    """Normalize step_files to a list of (path, rotation_xyz, offset_xyz) per component part."""
    result: dict[str, Path] = {}
    if step_files is None:
        return result
    if isinstance(step_files, dict):
        for key, value in step_files.items():
            if isinstance(value, (str, os.PathLike)):
                result[str(key)] = Path(value)
    elif isinstance(step_files, (list, tuple)):
        for index, value in enumerate(step_files):
            if isinstance(value, (str, os.PathLike)):
                path = Path(value)
                result[path.stem.casefold()] = path
                result[f'#{index}'] = path
    return result


def _lookup_step(component, step_files_norm: dict[str, Path], index: int) -> Path | None:
    keys = [str(component.part or ''), str(component.footprint_name or '')]
    if component.footprint is not None:
        keys.append(str(component.footprint.name or ''))
    for key in keys:
        if not key:
            continue
        if key in step_files_norm:
            return step_files_norm[key]
        lower = key.casefold()
        for map_key, value in step_files_norm.items():
            if map_key.casefold() == lower or map_key.casefold() == Path(key).stem.casefold():
                return value
    return step_files_norm.get(f'#{index}')


def _model_step_pose(component) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    model = next((m for m in getattr(component, 'models', ()) if m.transform), None)
    if model is None:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    try:
        from lcsc3d.models.model_geometry import euler_xyz
        scale = tuple(float(v) for v in model.scale) if model.scale else (1.0, 1.0, 1.0)
        if len(scale) != 3 or min(scale) <= 0:
            scale = (1.0, 1.0, 1.0)
        matrix = [[float(model.transform[i * 4 + j]) / scale[j] for j in range(3)] for i in range(3)]
        axes = euler_xyz(matrix)
        offset = (float(model.transform[3]), float(model.transform[7]), float(model.transform[11]))
        return tuple(float(v) for v in axes), offset
    except Exception:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)


def _package_bbox(pads, pin_locations, graphics_ops) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for pad in pads:
        cx, cy = float(pad.center.x), float(pad.center.y)
        if pad.shape in ('polygon', 'octagon') and pad.vertices:
            for vertex in pad.vertices:
                xs.append(float(vertex.x))
                ys.append(float(vertex.y))
        else:
            hw, hh = abs(float(pad.size.x)) / 2, abs(float(pad.size.y)) / 2
            xs.extend((cx - hw, cx + hw))
            ys.extend((cy - hh, cy + hh))
    for x, y in pin_locations:
        xs.append(float(x))
        ys.append(float(y))
    for op in graphics_ops:
        for x, y in op.points:
            xs.append(x)
            ys.append(y)
    if not xs or not ys:
        return -5.0, -5.0, 5.0, 5.0
    return min(xs), min(ys), max(xs), max(ys)


def _plan_component(component, index: int, legacy: bool, shapes: dict[str, _ShapeSymbolPlan],
                    padstacks: dict[str, _PadStackPlan], shape_registry: _NameRegistry,
                    pad_registry: _NameRegistry, package_registry: _NameRegistry,
                    bind_3d: bool, step_files_norm: dict[str, Path], step_dir: Path,
                    copy_step: bool, warnings: list[str], check,
                    package_name: str | None = None) -> _PackagePlan:
    footprint = require_domain(component, 'footprint')
    raw_name = str(footprint.name or component.footprint_name or component.part or f'FOOTPRINT_{index + 1}')
    if package_name is None:
        package_name = package_registry.unique(raw_name, _package_signature(footprint, raw_name, check),
                                               force_shorten=False)

    pins: list[dict] = []
    graphics: list[str] = []
    package_warnings: list[str] = []
    pin_locations: list[tuple[float, float]] = []
    pads_in_order: list[Pad] = []
    for item in footprint.items:
        check()
        check_extensions(item)
        if isinstance(item, Pad):
            pads_in_order.append(item)
            plan = _plan_padstack(item, shapes, shape_registry, pad_registry, check)
            padstacks.setdefault(plan.name, plan)
            if item.copper_center != item.center and not item.mechanical_hole:
                package_warnings.append(f'焊盘 {item.number or "?"} 的铜皮偏移未单独建模，已按钻孔/焊盘中心定位')
            if plan.kind == 'npth_hole':
                pins.append({'padstack': plan.name, 'x': float(item.center.x), 'y': float(item.center.y),
                             'rotation': 0.0, 'number': None, 'mechanical': True})
            else:
                number = str(item.number or '')
                pins.append({'padstack': plan.name, 'x': float(item.center.x), 'y': float(item.center.y),
                             'rotation': float(item.rotation), 'number': number, 'mechanical': False})
            pin_locations.append((float(item.center.x), float(item.center.y)))
        elif isinstance(item, Via):
            plan = _plan_via_padstack(item, pad_registry)
            padstacks.setdefault(plan.name, plan)
            pins.append({'padstack': plan.name, 'x': float(item.center.x), 'y': float(item.center.y),
                         'rotation': 0.0, 'number': None, 'mechanical': True})
            pin_locations.append((float(item.center.x), float(item.center.y)))
            package_warnings.append('封装过孔已按无编号镀通孔焊盘导出')
        elif isinstance(item, Graphic):
            op = _graphics_ops(item, check)
            if op.lines:
                graphics.extend(op.lines)
            for warning in op.warnings:
                if warning not in package_warnings:
                    package_warnings.append(warning)
    if not pads_in_order and not pins:
        raise DownloadError('官方封装没有可导出的焊盘')

    min_x, min_y, max_x, max_y = _package_bbox(pads_in_order, pin_locations, [])
    for item in footprint.items:
        if isinstance(item, Graphic) and item.visible and item.kind != 'text':
            try:
                op = _graphics_ops(item, check)
            except DownloadError:
                continue
            for x, y in op.points:
                min_x, min_y = min(min_x, x), min(min_y, y)
                max_x, max_y = max(max_x, x), max(max_y, y)
    half_width = max(abs(min_x), abs(max_x)) + 5.0
    half_height = max(abs(min_y), abs(max_y)) + 5.0

    reference = 'U'
    if component.symbol is not None:
        reference = str(component.symbol.reference or 'U').rstrip('?0123456789') or 'U'
    reference = _skill_text(reference)

    step_plan = None
    if bind_3d:
        step_source = _lookup_step(component, step_files_norm, index)
        if step_source is None:
            package_warnings.append('已勾选绑定 3D 模型，但未提供该器件的 STEP 文件，已跳过 3D 绑定')
        elif not step_source.is_file():
            package_warnings.append('STEP 文件不存在，已跳过 3D 绑定：' + str(step_source))
        else:
            step_name = re.sub(r'[^A-Za-z0-9_.\-]+', '_', step_source.name)
            if not step_name.lower().endswith(('.step', '.stp')):
                step_name += '.step'
            target_step = step_dir / step_name
            try:
                step_dir.mkdir(parents=True, exist_ok=True)
                if step_source.resolve() != target_step.resolve():
                    shutil.copy2(step_source, target_step)
            except OSError as exc:
                package_warnings.append('复制 STEP 文件失败，已跳过 3D 绑定：' + str(exc))
            else:
                axes, offset = _model_step_pose(component)
                step_plan = {
                    'name': step_name,
                    'path': target_step,
                    'rotation': axes,
                    'offset': offset,
                }
    return _PackagePlan(
        name=package_name, footprint_name=raw_name, parts=[str(component.part or f'PART{index + 1}')],
        dra_name=f'{package_name}.dra', psm_name=f'{package_name}.psm',
        pins=pins, graphics=graphics, warnings=package_warnings,
        half_width=half_width, half_height=half_height, refdes=reference,
        step=step_plan, legacy_step=bool(legacy and step_plan is not None), index=index)


def _render_skill_bind_step() -> str:
    return (
        "procedure( _lcsc3dBindStep(stepFile rx ry rz ox oy oz)\n"
        "  let((res g scale)\n"
        "    res = car(errset(axlStepSet('primary nil stepFile list('rotation_x rx 'rotation_y ry 'rotation_z rz 'offset_x ox 'offset_y oy 'offset_z oz))))\n"
        "    when(res && isCallable('axlStepGet)\n"
        "      g = car(errset(axlStepGet(nil 'primary nil)))\n"
        "      when(g\n"
        "        scale = nil\n"
        "        cond(\n"
        "          (abs(ox) >= abs(oy) && abs(ox) >= abs(oz) && abs(ox) > 0.005 && numberp(g->offset_x) && abs(g->offset_x) > 1e-6\n"
        "            scale = ox / g->offset_x)\n"
        "          (abs(oy) >= abs(oz) && abs(oy) > 0.005 && numberp(g->offset_y) && abs(g->offset_y) > 1e-6\n"
        "            scale = oy / g->offset_y)\n"
        "          (abs(oz) > 0.005 && numberp(g->offset_z) && abs(g->offset_z) > 1e-6\n"
        "            scale = oz / g->offset_z)\n"
        "        )\n"
        "        when(scale && abs(scale - 1.0) > 0.05 && scale > 0.01 && scale < 1000.0\n"
        "          res = car(errset(axlStepSet('primary nil stepFile list('rotation_x rx 'rotation_y ry 'rotation_z rz 'offset_x (ox * scale) 'offset_y (oy * scale) 'offset_z (oz * scale)))))\n"
        "        )\n"
        "      )\n"
        "    )\n"
        "    res\n"
        "  )\n"
        ")\n"
    )


def _emit_padstack_skill(lines: list[str], plan: _PadStackPlan):
    sm = max(0.0, 2.0 * plan.solder_margin)
    pm = max(0.0, 2.0 * plan.paste_margin)
    if plan.figure == 'shape':
        fig_expr, fig_size = _shape_figure_skill('shape', plan.shape_symbol, plan.width, plan.height)
        sm_fig, sm_size = fig_expr, f'list({_num(plan.width + sm)} {_num(plan.height + sm)})'
        pm_fig, pm_size = fig_expr, f'list({_num(plan.width + pm)} {_num(plan.height + pm)})'
    else:
        fig_expr, fig_size = _shape_figure_skill(plan.figure, None, plan.width, plan.height)
        sm_fig, sm_size = fig_expr, f'list({_num(plan.width + sm)} {_num(plan.height + sm)})'
        pm_fig, pm_size = fig_expr, f'list({_num(plan.width + pm)} {_num(plan.height + pm)})'
    drilling = plan.kind in ('pth', 'npth_hole')
    if drilling:
        plating = "'PLATED" if plan.plated and plan.kind != 'npth_hole' else "'NON_PLATED"
        if plan.slot_length:
            if plan.slot_vertical:
                sx, sy, dfigure = plan.drill, plan.slot_length, "'OBLONG_Y"
            else:
                sx, sy, dfigure = plan.slot_length, plan.drill, "'OBLONG_X"
            lines.append(
                f'    drillData = make_axlPadStackDrill(?holeType \'OVAL_SLOT '
                f'?slotSize list({_num(sx)} {_num(sy)}) ?figure {dfigure} '
                f'?figureSize list({_num(sx)} {_num(sy)}) ?plating {plating})')
            hole_w, hole_h = sx, sy
        else:
            d = max(plan.drill, 0.1)
            lines.append(
                f'    drillData = make_axlPadStackDrill(?holeType \'CIRCLE_DRILL '
                f'?drillDiameter {_num(d)} ?figure \'CIRCLE ?figureSize list({_num(d)} {_num(d)}) '
                f'?plating {plating})')
            hole_w = hole_h = d
        if plan.kind == 'npth_hole':
            sm_size = f'list({_num(hole_w + 0.1)} {_num(hole_h + 0.1)})'
            sm_fig, _ = _shape_figure_skill(plan.figure if plan.figure != 'shape' else 'circle',
                                            plan.shape_symbol, hole_w, hole_h)
            if plan.slot_length:
                sm_fig = "'OBLONG_Y" if plan.slot_vertical else "'OBLONG_X"
            lines.append('    padList = list(')
            lines.append(f'      make_axlPadStackPad(?layer "SOLDERMASK_TOP" ?type \'REGULAR ?figure {sm_fig} ?figureSize {sm_size})')
            lines.append(f'      make_axlPadStackPad(?layer "SOLDERMASK_BOTTOM" ?type \'REGULAR ?figure {sm_fig} ?figureSize {sm_size})')
            lines.append('    )')
            lines.append(f'    errset(axlDBCreatePadStack({_skill_string(plan.name)} drillData padList t))')
        else:
            lines.append('    padList = list(')
            lines.append(f'      make_axlPadStackPad(?layer "TOP" ?type \'REGULAR ?figure {fig_expr} ?figureSize {fig_size})')
            lines.append(f'      make_axlPadStackPad(?layer "DEFAULT INTERNAL" ?type \'REGULAR ?figure {fig_expr} ?figureSize {fig_size})')
            lines.append(f'      make_axlPadStackPad(?layer "BOTTOM" ?type \'REGULAR ?figure {fig_expr} ?figureSize {fig_size})')
            lines.append(f'      make_axlPadStackPad(?layer "SOLDERMASK_TOP" ?type \'REGULAR ?figure {sm_fig} ?figureSize {sm_size})')
            lines.append(f'      make_axlPadStackPad(?layer "SOLDERMASK_BOTTOM" ?type \'REGULAR ?figure {sm_fig} ?figureSize {sm_size})')
            lines.append('    )')
            lines.append(f'    errset(axlDBCreatePadStack({_skill_string(plan.name)} drillData padList t))')
    else:
        if plan.layer == 'bottom':
            etch, sm_layer, pm_layer = 'BOTTOM', 'SOLDERMASK_BOTTOM', 'PASTEMASK_BOTTOM'
        else:
            etch, sm_layer, pm_layer = 'TOP', 'SOLDERMASK_TOP', 'PASTEMASK_TOP'
        lines.append('    padList = list(')
        lines.append(f'      make_axlPadStackPad(?layer {_skill_string(etch)} ?type \'REGULAR ?figure {fig_expr} ?figureSize {fig_size})')
        lines.append(f'      make_axlPadStackPad(?layer {_skill_string(sm_layer)} ?type \'REGULAR ?figure {sm_fig} ?figureSize {sm_size})')
        lines.append(f'      make_axlPadStackPad(?layer {_skill_string(pm_layer)} ?type \'REGULAR ?figure {pm_fig} ?figureSize {pm_size})')
        lines.append('    )')
        lines.append(f'    errset(axlDBCreatePadStack({_skill_string(plan.name)} nil padList t))')
    lines.append(f'    errset(axlPadstackToDisk({_skill_string(plan.name)}))')


def _emit_package_skill(lines: list[str], plan: _PackagePlan, pcb_out: Path, work_dir: Path):
    dra_path = pcb_out / plan.dra_name
    lines.append(f'procedure( lcsc3dBuildPkg_{plan.index}()')
    lines.append('  let((pinTextOrient pinText refOrient path shp stepRes)')
    lines.append('    _lcsc3dInitEnv()')
    lines.append(f'    _lcsc3dSetupMm({_num(plan.half_width, 2)} {_num(plan.half_height, 2)})')
    lines.append('    pinTextOrient = make_axlTextOrientation(?textBlock "1" ?rotation 0.0 ?mirrored nil ?justify "center")')
    for pin in plan.pins:
        if pin['mechanical'] or pin['number'] is None:
            lines.append(f'    errset(axlDBCreatePin({_skill_string(pin["padstack"])} {_num(pin["x"])}:{_num(pin["y"])} nil 0.0))')
        else:
            lines.append(f'    pinText = make_axlPinText(?number {_skill_string(pin["number"])} ?offset 0:0 ?text pinTextOrient)')
            lines.append(f'    errset(axlDBCreatePin({_skill_string(pin["padstack"])} {_num(pin["x"])}:{_num(pin["y"])} '
                         f'pinText {_num(pin["rotation"], 2)}))')
    for statement in plan.graphics:
        lines.append('    ' + statement)
    min_x, min_y, max_x, max_y = -plan.half_width, -plan.half_height, plan.half_width, plan.half_height
    ref_x = 0.0
    ref_y = plan.half_height + 1.0
    lines.append('    refOrient = make_axlTextOrientation(?textBlock "2" ?rotation 0.0 ?mirrored nil ?justify "center")')
    lines.append(f'    errset(axlDBCreateText({_skill_string(plan.refdes + "*")} {_num(ref_x)}:{_num(ref_y)} '
                 'refOrient "REF DES/SILKSCREEN_TOP"))')
    lines.append(f'    errset(axlDBCreateText({_skill_string(plan.refdes + "*")} {_num(ref_x)}:{_num(ref_y)} '
                 'refOrient "REF DES/ASSEMBLY_TOP"))')
    part_key = plan.parts[0] if plan.parts else plan.name
    if plan.step is not None and not plan.legacy_step:
        (rx, ry, rz), (ox, oy, oz) = plan.step['rotation'], plan.step['offset']
        lines.append('    when(isCallable(\'axlStepSet)')
        lines.append(f'      stepRes = _lcsc3dBindStep({_skill_string(plan.step["name"])} '
                     f'{_num(rx, 2)} {_num(ry, 2)} {_num(rz, 2)} {_num(ox, 4)} {_num(oy, 4)} {_num(oz, 4)})')
        lines.append(f'      if(stepRes then _lcsc3dLog({_skill_string("STEP:" + part_key + "=OK")}) '
                     f'else _lcsc3dLog({_skill_string("STEP:" + part_key + "=FAIL")}))')
        lines.append('    )')
    compile_call = f'    compileRes = _lcsc3dCompileSymbol({_skill_string(plan.name)} "package")'
    save_call = f'    saveRes = _lcsc3dSaveDesign({_skill_path_string(dra_path)})'
    compile_log = (f'    if(compileRes then _lcsc3dLog({_skill_string("COMPILE:" + part_key + "=OK")}) '
                   f'else _lcsc3dLog({_skill_string("COMPILE:" + part_key + "=FAIL")}))')
    save_log = (f'    if(saveRes then _lcsc3dLog({_skill_string("SAVE:" + part_key + "=OK")}) '
                f'else _lcsc3dLog({_skill_string("SAVE:" + part_key + "=FAIL")}))')
    package_log = (f'    if(compileRes && saveRes then _lcsc3dLog({_skill_string("PKG:" + part_key + "=DONE")}) '
                   f'else _lcsc3dLog({_skill_string("PKG:" + part_key + "=FAIL")}))')
    if plan.legacy_step:
        lines.append(f'    _lcsc3dSaveDesign({_skill_path_string(dra_path)})')
        lines.append('  )')
        lines.append(')')
        lines.append('')
        lines.append(f'procedure( lcsc3dFinishPkg_{plan.index}()')
        lines.append('  let((g compileRes saveRes)')
        lines.append('    when(isCallable(\'axlStepGet)')
        lines.append('      g = car(errset(axlStepGet(nil \'primary nil)))')
        lines.append(f'      if(g then _lcsc3dLog({_skill_string("STEP:" + part_key + "=OK")}) '
                     f'else _lcsc3dLog({_skill_string("STEP:" + part_key + "=FAIL")}))')
        lines.append('    )')
        lines.append(compile_call)
        lines.append(compile_log)
        lines.append(save_call)
        lines.append(save_log)
        lines.append(package_log)
        lines.append('  )')
        lines.append(')')
    else:
        lines.append(compile_call)
        lines.append(compile_log)
        lines.append(save_call)
        lines.append(save_log)
        lines.append(package_log)
        lines.append('  )')
        lines.append(')')
    lines.append('')


def _render_batch_skill(pcb_out: Path, step_dir: Path, work_dir: Path,
                        shapes: dict[str, _ShapeSymbolPlan], padstacks: dict[str, _PadStackPlan],
                        packages: list[_PackagePlan], receipt_path: Path) -> str:
    lines = ['; LCSC3D Allegro Batch Builder (SPB 16.6+)']
    lines.append('procedure( _lcsc3dLog(line)')
    lines.append('  let((p)')
    lines.append(f'    p = outfile({_skill_path_string(receipt_path)} "a")')
    lines.append('    when(p fprintf(p "%s\\n" line) close(p))')
    lines.append('  )')
    lines.append(')')
    lines.append('')
    lines.append('procedure( _lcsc3dInitEnv()')
    lines.append('  let((padPath psmPath stepPath maxLen)')
    lines.append('    errset(axlSetVariable("allegro_long_name_size" 255))')
    lines.append('    maxLen = car(errset(axlDBControl(\'maxNameLength)))')
    lines.append('    when(numberp(maxLen) && maxLen < 255')
    lines.append('      errset(axlDBControl(\'maxNameLength 255))')
    lines.append('    )')
    lines.append('    padPath = car(errset(axlGetVariableList("PADPATH")))')
    lines.append('    unless(listp(padPath)')
    lines.append('      padPath = axlGetVariable("PADPATH")')
    lines.append('      when(stringp(padPath) padPath = parseString(padPath " "))')
    lines.append('    )')
    lines.append(f'    axlSetVariable("PADPATH" cons({_skill_path_string(pcb_out)} padPath))')
    lines.append('    psmPath = car(errset(axlGetVariableList("PSMPATH")))')
    lines.append('    unless(listp(psmPath)')
    lines.append('      psmPath = axlGetVariable("PSMPATH")')
    lines.append('      when(stringp(psmPath) psmPath = parseString(psmPath " "))')
    lines.append('    )')
    lines.append(f'    axlSetVariable("PSMPATH" cons({_skill_path_string(pcb_out)} psmPath))')
    lines.append('    stepPath = car(errset(axlGetVariableList("STEPPATH")))')
    lines.append('    unless(listp(stepPath)')
    lines.append('      stepPath = axlGetVariable("STEPPATH")')
    lines.append('      when(stringp(stepPath) stepPath = parseString(stepPath " "))')
    lines.append('    )')
    lines.append(f'    axlSetVariable("STEPPATH" cons({_skill_path_string(step_dir)} stepPath))')
    lines.append('  )')
    lines.append(')')
    lines.append('')
    lines.append('procedure( _lcsc3dCompileSymbol(symName symType)')
    lines.append('  let((r)')
    lines.append('    r = errset(axlCompileSymbol(?symbol symName ?type symType ?silent t ?silentOnOverwrite t))')
    lines.append('    unless(r')
    lines.append('      r = errset(axlCompileSymbol(?symbol symName ?type symType ?silent t))')
    lines.append('    )')
    lines.append('    when(r car(r))')
    lines.append('  )')
    lines.append(')')
    lines.append('')
    lines.append('procedure( _lcsc3dSaveDesign(designPath)')
    lines.append('  let((r)')
    lines.append('    r = errset(axlSaveDesign(?design designPath ?noConfirm t ?noMru t))')
    lines.append('    unless(r')
    lines.append('      r = errset(axlSaveDesign(?design designPath ?noConfirm t))')
    lines.append('    )')
    lines.append('    when(r car(r))')
    lines.append('  )')
    lines.append(')')
    lines.append('')
    lines.append('procedure( _lcsc3dExit()')
    lines.append('  when(isCallable(\'axlKillDesign) errset(axlKillDesign()))')
    lines.append('  t')
    lines.append(')')
    lines.append('')
    lines.append('procedure( _lcsc3dSetupMm(halfW halfH)')
    lines.append('  let((w h)')
    lines.append('    w = max(halfW 50.0)')
    lines.append('    h = max(halfH 50.0)')
    lines.append('    axlDBChangeDesignUnits("millimeters" 4)')
    lines.append('    axlDBChangeDesignExtents(list(list(-w -h) list(w h)))')
    lines.append('  )')
    lines.append(')')
    lines.append('')
    lines.append(_render_skill_bind_step())

    ordered_shapes = list(shapes.values())
    for index, shape in enumerate(ordered_shapes):
        shape_dra = work_dir / f'shape_{shape.name}.dra'
        lines.append(f'procedure( lcsc3dBuildShape_{index}()')
        lines.append('  let((path)')
        lines.append('    _lcsc3dInitEnv()')
        lines.append('    _lcsc3dSetupMm(25.0 25.0)')
        first = shape.points[0]
        lines.append(f'    path = axlPathStart(list({_num(first[0])}:{_num(first[1])}))')
        for x, y in shape.points[1:]:
            lines.append(f'    axlPathLine(path 0.0 {_num(x)}:{_num(y)})')
        lines.append(f'    axlPathLine(path 0.0 {_num(first[0])}:{_num(first[1])})')
        lines.append('    errset(axlDBCreateShape(path t "ETCH/TOP"))')
        lines.append(f'    _lcsc3dCompileSymbol({_skill_string(shape.name)} "shape")')
        lines.append(f'    _lcsc3dSaveDesign({_skill_path_string(shape_dra)})')
        lines.append('  )')
        lines.append(')')
        lines.append('')

    scratch_dra = work_dir / '_lcsc3d_pad_scratch.dra'
    lines.append('procedure( lcsc3dBuildAllPadstacks()')
    lines.append('  let((drillData padList)')
    lines.append('    _lcsc3dInitEnv()')
    lines.append('    _lcsc3dSetupMm(50.0 50.0)')
    for plan in padstacks.values():
        _emit_padstack_skill(lines, plan)
    lines.append(f'    _lcsc3dSaveDesign({_skill_path_string(scratch_dra)})')
    lines.append('  )')
    lines.append(')')
    lines.append('')
    for package in packages:
        _emit_package_skill(lines, package, pcb_out, work_dir)
    return '\n'.join(lines) + '\n'


def _render_runner_scr(pcb_out: Path, work_dir: Path, skill_path: Path,
                       shapes: dict[str, _ShapeSymbolPlan], packages: list[_PackagePlan]) -> str:
    lines = ['setwindow pcb', 'set noconfirm', 'set allegro_long_name_size = 255',
             f'skill load({_skill_path_string(skill_path)})']
    for index, shape in enumerate(shapes.values()):
        shape_dra = work_dir / f'shape_{shape.name}.dra'
        lines.append('new')
        lines.append(f'newdrawfillin {_skill_path_string(shape_dra)} "Shape symbol"')
        lines.append(f'skill lcsc3dBuildShape_{index}()')
    scratch_dra = work_dir / '_lcsc3d_pad_scratch.dra'
    lines.append('new')
    lines.append(f'newdrawfillin {_skill_path_string(scratch_dra)} "Package symbol"')
    lines.append('skill lcsc3dBuildAllPadstacks()')
    for package in packages:
        dra_path = pcb_out / package.dra_name
        lines.append('new')
        lines.append(f'newdrawfillin {_skill_path_string(dra_path)} "Package symbol"')
        lines.append(f'skill lcsc3dBuildPkg_{package.index}()')
        if package.legacy_step and package.step is not None:
            (rx, ry, rz), (ox, oy, oz) = package.step['rotation'], package.step['offset']
            lines.append('step pkg map')
            lines.append('setwindow form.pkgmap3d')
            lines.append(f'FORM pkgmap3d stplist {_skill_path(package.step["name"])}')
            lines.append(f'FORM pkgmap3d rotation_x {_num(rx, 2)}')
            lines.append(f'FORM pkgmap3d rotation_y {_num(ry, 2)}')
            lines.append(f'FORM pkgmap3d rotation_z {_num(rz, 2)}')
            lines.append(f'FORM pkgmap3d offset_x {_num(ox, 4)}')
            lines.append(f'FORM pkgmap3d offset_y {_num(oy, 4)}')
            lines.append(f'FORM pkgmap3d offset_z {_num(oz, 4)}')
            lines.append('FORM pkgmap3d use_step_color YES')
            lines.append('FORM pkgmap3d save_current')
            lines.append('FORM pkgmap3d done')
            lines.append('setwindow pcb')
            lines.append(f'skill lcsc3dFinishPkg_{package.index}()')
    lines.append('skill errset(_lcsc3dExit())')
    lines.append('exit')
    return '\n'.join(lines) + '\n'


def _render_manifest(install: CadenceInstall | None, target_dir: Path, work_dir: Path,
                     shapes: dict[str, _ShapeSymbolPlan], padstacks: dict[str, _PadStackPlan],
                     packages: list[_PackagePlan], legacy: bool) -> str:
    payload = {
        'generator': 'LCSC3D',
        'cadence_version': install.version if install else '',
        'legacy_166': bool(legacy),
        'target_dir': str(target_dir),
        'work_dir': str(work_dir),
        'shapes': [{'name': s.name, 'file': s.name + '.ssm',
                    'points': [[round(x, 4), round(y, 4)] for x, y in s.points]}
                   for s in shapes.values()],
        'padstacks': [{'name': p.name, 'file': p.name + '.pad', 'kind': p.kind,
                       'figure': p.figure, 'width_mm': round(p.width, 4),
                       'height_mm': round(p.height, 4), 'layer': p.layer,
                       'drill_mm': round(p.drill, 4), 'slot_length_mm': round(p.slot_length, 4),
                       'plated': p.plated, 'mechanical': p.mechanical}
                      for p in padstacks.values()],
        'packages': [{'name': p.name, 'footprint': p.footprint_name,
                      'parts': p.parts,
                      'dra': p.dra_name, 'psm': p.psm_name,
                      'pins': p.pins,
                      'step': (p.step['name'] if p.step else None),
                      'legacy_step': p.legacy_step}
                     for p in packages],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _default_work_dir(tag: str) -> Path:
    base = os.environ.get('LOCALAPPDATA')
    root = Path(base) / 'LCSC3D' if base else Path(tempfile.gettempdir()) / 'LCSC3D'
    path = root / 'work' / f'{tag}-{os.getpid()}-{int(time.time() * 1000)}'
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        path = Path(tempfile.mkdtemp(prefix=f'lcsc3d-{tag}-'))
    return path.resolve()


def _is_ascii_script_path(path: Path) -> bool:
    return str(path).isascii() and not any(ch in str(path) for ch in '"\r\n')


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


def _prepare_script_dir(work_dir) -> Path:
    if work_dir is None:
        return _default_work_dir('allegro')
    path = Path(work_dir)
    try:
        path.mkdir(parents=True, exist_ok=True)
        path = path.resolve()
    except OSError as exc:
        raise DownloadError('无法创建 Allegro 临时工作目录：' + str(exc)) from exc
    if _is_ascii_script_path(path):
        return path
    short = _windows_short_path(path)
    if short and _is_ascii_script_path(short):
        return short
    return _default_work_dir('allegro')


def _path_for_script(path: Path) -> Path:
    if _is_ascii_script_path(path):
        return path
    short = _windows_short_path(path)
    return short or path


def _parse_receipt(path: Path) -> dict[str, str]:
    values = {}
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return values
    for line in text.splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip()
    return values


def _journal_errors(path: Path) -> str:
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return ''
    errors = [line.strip() for line in lines
              if line.strip().startswith(('E-', 'E (', 'ERROR(', 'E ('))]
    if not errors:
        return ''
    return ' | '.join(errors[-3:])[:360]


def _compact(text: str, limit: int = 320) -> str:
    cleaned = ' | '.join(line.strip() for line in str(text or '').splitlines() if line.strip())
    return cleaned[:limit] + ('...' if len(cleaned) > limit else '')


def _allegro_failure_message(exit_code, stdout: str, stderr: str, jrl_errors: str,
                             tried_labels: list[str], timed_out: bool = False,
                             timeout: int = _ALLEGRO_TIMEOUT) -> str:
    combined = (stdout + '\n' + stderr + '\n' + jrl_errors).lower()
    parts = []
    if timed_out:
        parts.append(f'Allegro 批处理执行超时（>{timeout} 秒）')
    else:
        parts.append(f'Allegro 执行失败（退出码 {exit_code}）')
    if 'cadence license server unreachable' in combined:
        parts.append('Cadence 许可证服务器未运行或不可达，无法启动 Allegro 导出 .dra/.psm；'
                     '请先启动 Cadence License Manager（许可证服务）或检查 CDS_LIC_FILE 后重试')
    elif 'no licenses available' in combined or 'license' in combined or exit_code == 2:
        parts.append('未检出当前 Cadence 版本可用的 Allegro/OrCAD PCB 许可证；请确认许可证已配置'
                     '（环境变量 CDS_LIC_FILE 或 Cadence License Manager），并能正常启动 Allegro PCB Editor')
    elif timed_out and 'copyright' in combined:
        parts.append('Allegro 启动后未执行批处理脚本，可能受许可证检出、隐藏初始化窗口或当前版本的'
                     '无头模式限制；请先确认可正常启动并退出 Allegro PCB Editor')
    elif exit_code == -1073741819:
        parts.append('0xC0000005 常见于多版本 Cadence 的 32/64 位 DLL 冲突或透明加密软件拦截无头模式，'
                     '请确认选择了正确的 Cadence 版本并关闭多版本 PATH 混用')
    elif exit_code == -1073741701:
        parts.append('0xC000007B 通常为多版本 Cadence 的 32/64 位 DLL 冲突，请切换至目标 Cadence 版本')
    elif exit_code == 1:
        parts.append('请检查 Cadence 环境变量、许可证与安装完整性')
    detail_bits = []
    if stdout.strip():
        detail_bits.append('stdout=' + _compact(stdout, 220))
    if stderr.strip():
        detail_bits.append('stderr=' + _compact(stderr, 220))
    if jrl_errors:
        detail_bits.append('journal=' + _compact(jrl_errors, 220))
    if tried_labels:
        detail_bits.append('tried=[' + ', '.join(tried_labels) + ']')
    if detail_bits:
        parts.append('；'.join(detail_bits))
    return '：'.join(parts[:1]) + ('：' + '；'.join(parts[1:]) if len(parts) > 1 else '')


def _should_retry(output_code, stdout: str, stderr: str) -> bool:
    if output_code != 2:
        return False
    combined = (stdout + '\n' + stderr).lower()
    if 'copyright' in combined:
        return False
    for fatal in ('cannot connect to license server', 'license server machine is down',
                  'license file does not exist'):
        if fatal in combined:
            return False
    return True


def _terminate_process_tree(process) -> None:
    if os.name == 'nt':
        try:
            subprocess.run(
                ['taskkill', '/PID', str(process.pid), '/T', '/F'],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=15,
                creationflags=subprocess_flags(), check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            process.terminate()
        except OSError:
            pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _license_file_endpoints(path: Path) -> list[tuple[str, int]]:
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    endpoints = []
    for raw in text.splitlines()[:256]:
        line = raw.strip()
        if not line.upper().startswith('SERVER '):
            continue
        parts = line.split()
        if len(parts) >= 4 and parts[1] and parts[3].isdigit():
            port = int(parts[3])
            if 0 < port < 65536:
                endpoints.append((parts[1], port))
    return endpoints


def _license_server_endpoints(env: dict[str, str]) -> list[tuple[str, int]]:
    endpoints: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    keys = ('CDS_LIC_FILE', 'CADENCE_LIC_FILE')
    if not any(str(env.get(key) or '').strip() for key in keys):
        keys = ('LM_LICENSE_FILE',)
    for key in keys:
        value = str(env.get(key) or '')
        for raw in value.split(';'):
            item = raw.strip().strip('"')
            if not item:
                continue
            match = re.fullmatch(r'(\d{2,5})@([^\s@;]+)', item)
            candidates = ([(match.group(2), int(match.group(1)))] if match and 0 < int(match.group(1)) < 65536
                          else _license_file_endpoints(Path(item)))
            for host, port in candidates:
                identity = (host.casefold(), port)
                if identity not in seen:
                    seen.add(identity)
                    endpoints.append((host, port))
    return endpoints


def _license_server_reachable(host: str, port: int, timeout: float = _LICENSE_PROBE_TIMEOUT) -> bool:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        infos = []
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    if host.casefold() in ('localhost', '127.0.0.1', '::1'):
        try:
            local = socket.gethostbyname(socket.gethostname())
            if local not in addresses:
                addresses.append(local)
        except OSError:
            pass
    for address in addresses:
        try:
            with socket.create_connection((address, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def _unreachable_license_servers(env: dict[str, str]) -> list[tuple[str, int]]:
    endpoints = _license_server_endpoints(env)
    if not endpoints:
        return []
    if any(_license_server_reachable(host, port) for host, port in endpoints):
        return []
    return endpoints


def _run_allegro_attempt(allegro_exe: Path, args_prefix: list[str], work_dir: Path,
                         jrl_path: Path, runner_path: Path, env: dict[str, str], timeout: int):
    unreachable = _unreachable_license_servers(env)
    if unreachable:
        servers = '、'.join(f'{host}:{port}' for host, port in unreachable)
        log_event('WARNING', 'export.cadence_allegro_license_unreachable',
                  endpoints=len(unreachable), host=unreachable[0][0][:80], port=unreachable[0][1])
        return 1, '', f'Cadence license server unreachable: {servers}', False
    command = [str(allegro_exe)] + args_prefix + ['-j', str(jrl_path), '-s', str(runner_path)]
    stdout_path = jrl_path.with_name('allegro_stdout.log')
    stderr_path = jrl_path.with_name('allegro_stderr.log')
    try:
        with stdout_path.open('wb') as out_stream, stderr_path.open('wb') as err_stream:
            process = subprocess.Popen(
                command, cwd=str(work_dir), env=env, stdin=subprocess.DEVNULL,
                stdout=out_stream, stderr=err_stream, creationflags=subprocess_flags())
    except OSError as exc:
        return None, '', str(exc), False
    deadline = time.monotonic() + max(1, int(timeout))
    timed_out = False
    last_license_probe = time.monotonic()
    while process.poll() is None:
        now = time.monotonic()
        if now >= deadline:
            timed_out = True
            _terminate_process_tree(process)
            break
        if now - last_license_probe >= 0.5:
            last_license_probe = now
            try:
                output = (stdout_path.read_text(encoding='utf-8', errors='replace') + '\n' +
                          stderr_path.read_text(encoding='utf-8', errors='replace')).casefold()
            except OSError:
                output = ''
            if any(marker in output for marker in _LICENSE_FAILURE_MARKERS):
                _terminate_process_tree(process)
                break
        time.sleep(0.1)
    if process.poll() is None:
        _terminate_process_tree(process)

    def read_log(path: Path) -> str:
        try:
            return path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            return ''

    return process.returncode, read_log(stdout_path), read_log(stderr_path), timed_out


_REGISTRY_CADENCE_KEY = r'Software\Cadence Design Systems'


def _capture_registry_tree() -> dict | None:
    """Snapshot HKCU Cadence settings so headless startup cannot leave UI layout changes behind."""
    if sys.platform != 'win32':
        return None
    try:
        import winreg
    except ImportError:
        return None
    tree: dict[str, tuple[dict, list[str]]] = {}

    def walk(path: str):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                values = {}
                index = 0
                while True:
                    try:
                        name, value, kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    values[name] = (kind, value)
                subs = []
                index = 0
                while True:
                    try:
                        subs.append(winreg.EnumKey(key, index))
                    except OSError:
                        break
                    index += 1
                tree[path.casefold()] = (values, subs)
                for sub in subs:
                    walk(path + '\\' + sub)
        except OSError:
            return

    walk(_REGISTRY_CADENCE_KEY)
    if _REGISTRY_CADENCE_KEY.casefold() not in tree:
        return None
    return {'root': _REGISTRY_CADENCE_KEY, 'nodes': tree}


def _restore_registry_tree(snapshot) -> None:
    if not snapshot or sys.platform != 'win32':
        return
    try:
        import winreg
    except ImportError:
        return
    root = snapshot['root']
    expected = snapshot['nodes']
    current: dict[str, tuple[dict, list[str]]] = {}

    def walk(path: str):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                values = {}
                index = 0
                while True:
                    try:
                        name, value, kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    values[name] = (kind, value)
                subs = []
                index = 0
                while True:
                    try:
                        subs.append(winreg.EnumKey(key, index))
                    except OSError:
                        break
                    index += 1
                current[path.casefold()] = (values, subs)
                for sub in subs:
                    walk(path + '\\' + sub)
        except OSError:
            return

    try:
        walk(root)
        for key in sorted(current, key=lambda item: item.count('\\'), reverse=True):
            if key not in expected:
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
                except OSError:
                    pass
        for key in sorted(expected, key=lambda item: item.count('\\')):
            if key not in current:
                try:
                    winreg.CreateKey(winreg.HKEY_CURRENT_USER, key)
                except OSError:
                    continue
            values, _subs = expected[key]
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_ALL_ACCESS) as regkey:
                    current_values = current.get(key, ({}, []))[0]
                    for name in list(current_values):
                        if name not in values:
                            try:
                                winreg.DeleteValue(regkey, name)
                            except OSError:
                                pass
                    for name, (kind, value) in values.items():
                        if current_values.get(name) != (kind, value):
                            try:
                                winreg.SetValueEx(regkey, name, 0, kind, value)
                            except OSError:
                                pass
            except OSError:
                pass
    except Exception:
        pass


def _parse_major_minor(text) -> tuple[int, int] | None:
    match = re.search(r'(?<!\d)(\d{1,2})\.(\d+)(?!\d)', str(text or ''))
    if not match:
        return None
    major, minor = int(match.group(1)), int(match.group(2))
    if not 10 <= major <= 99:
        return None
    return major, minor


def _valid_product_name(value) -> bool:
    return bool(re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,63}', str(value or '')))


def _modern_only_product(name) -> bool:
    lowered = str(name or '').casefold()
    return lowered in {
        'allegro_venture_pcb_designer', 'allegro_enterprise_pcb_designe',
    } or lowered.startswith(('allegro_x_', 'orcad_x_'))


def _parse_allegro_ini(text: str) -> tuple[tuple[int, int] | None, str | None]:
    version = None
    base_license = None
    in_allegro = True
    for raw in str(text or '').splitlines():
        line = raw.strip()
        if not line or line.startswith(('#', ';')):
            continue
        if line.startswith('[') and line.endswith(']'):
            in_allegro = line[1:-1].strip().casefold() == 'allegro'
            continue
        if not in_allegro or '=' not in line:
            continue
        key, value = (part.strip() for part in line.split('=', 1))
        if key.casefold() == 'version' and version is None:
            version = _parse_major_minor(value)
        elif key.casefold() == 'base_license' and base_license is None and _valid_product_name(value):
            base_license = value
    return version, base_license


def _parse_license_cache_entries(text: str, legacy: bool) -> tuple[list[str], list[str]]:
    preferred = _PREFERRED_LEGACY_16X if legacy else _PREFERRED_MODERN
    available: list[str] = []
    denied: list[str] = []
    for raw in str(text or '').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        product, flag = parts[0], parts[1].casefold()
        if flag == 'yes':
            available.append(product)
        elif flag == 'no':
            denied.append(product)
    ordered = []
    seen = set()
    for preference in preferred:
        found = next((item for item in available if item.casefold() == preference.casefold()), None)
        if found and found.casefold() not in seen:
            seen.add(found.casefold())
            ordered.append(found)
    return ordered, denied


def _candidate_pcbenv_dirs(install: CadenceInstall, base_env=None) -> list[Path]:
    env = os.environ if base_env is None else base_env
    homes: list[Path] = []
    for key in ('HOME', 'CDSHOME'):
        value = env.get(key)
        if value:
            homes.append(Path(value))
    root = Path(install.root)
    if root.parent != root:
        homes.append(root.parent / 'SPB_Data')
    if root.anchor:
        homes.append(Path(root.anchor) / 'SPB_Data')
    for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA'):
        value = env.get(key)
        if value:
            base = Path(value)
            homes.append(base)
            homes.append(base / 'SPB_Data')
    if env.get('HOMEDRIVE') and env.get('HOMEPATH'):
        homes.append(Path(str(env['HOMEDRIVE']) + str(env['HOMEPATH'])))
    dirs: list[Path] = []
    seen = set()
    explicit = env.get('ALLEGRO_PCBENV')
    if explicit:
        candidate = Path(explicit)
        if candidate.is_dir():
            seen.add(os.path.normcase(str(candidate)))
            dirs.append(candidate)
    for home in homes:
        source = home / 'pcbenv'
        key = os.path.normcase(str(source))
        if key in seen or not source.is_dir():
            continue
        seen.add(key)
        dirs.append(source)
    return dirs


def _discover_license_hints(pcbenv_dirs: list[Path], install: CadenceInstall):
    legacy = bool(install.legacy_166)
    target_version = _parse_major_minor(install.version)
    matching_ini: Path | None = None
    ordered_products: list[str] = []
    seen_products: set[str] = set()
    version_denied: set[str] = set()
    caches = []
    for source in pcbenv_dirs:
        ini_path = source / 'allegro.ini'
        if ini_path.is_file():
            try:
                parsed_version, base_license = _parse_allegro_ini(
                    ini_path.read_text(encoding='utf-8', errors='replace'))
            except OSError:
                parsed_version, base_license = None, None
            else:
                version_ok = not (target_version and parsed_version and target_version != parsed_version)
                product_ok = not (legacy and parsed_version is None and _modern_only_product(base_license))
                if version_ok and product_ok:
                    if matching_ini is None:
                        matching_ini = ini_path
                    if base_license:
                        key = base_license.casefold()
                        if key not in seen_products:
                            seen_products.add(key)
                            ordered_products.append(base_license)
        try:
            entries = list(source.iterdir())
        except OSError:
            entries = []
        for path in entries:
            if not path.is_file():
                continue
            lower = path.name.casefold()
            if lower.startswith('license_cache') and lower.endswith('.txt'):
                cache_version = _parse_major_minor(lower)
                caches.append({
                    'name': path.name,
                    'path': path,
                    'version_matches': target_version is not None and cache_version == target_version,
                    'version_untagged': cache_version is None,
                    'is_allegro': lower.startswith('license_cache_allegro'),
                })
    caches.sort(key=lambda item: (
        not item['version_matches'], not item['is_allegro'],
        not item['version_untagged'], item['name'].casefold()))
    matching_cache_files: list[tuple[str, Path]] = []
    seen_cache_names: set[str] = set()
    for cache in caches:
        if (target_version is None or cache['version_matches'] or cache['version_untagged']) \
                and cache['name'].casefold() not in seen_cache_names:
            seen_cache_names.add(cache['name'].casefold())
            matching_cache_files.append((cache['name'], cache['path']))
        try:
            text = cache['path'].read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        yes_products, no_products = _parse_license_cache_entries(text, legacy)
        if cache['version_matches'] and cache['is_allegro']:
            version_denied.update(item.casefold() for item in no_products)
        for product in yes_products:
            if not cache['version_matches'] and (
                    product.casefold() in version_denied
                    or (legacy and _modern_only_product(product))):
                continue
            key = product.casefold()
            if key not in seen_products:
                seen_products.add(key)
                ordered_products.append(product)
    return matching_ini, matching_cache_files, ordered_products, version_denied


def _append_launch_spec(plan: list[tuple[str, list[str]]], seen: set[tuple[str, ...]],
                        *, safe: bool, product: str | None = None, flag: str | None = None):
    args = []
    if safe:
        args.append('-safe')
    if product:
        args.extend(('-product', product))
    elif flag:
        args.append(flag)
    args.append('-nographic')
    key = tuple(args)
    if key in seen:
        return
    seen.add(key)
    plan.append((' '.join(args) or 'default', args))


def _seed_isolated_pcbenv_and_plan(isolated_pcbenv: Path, pcbenv_dirs: list[Path],
                                   install: CadenceInstall) -> list[tuple[str, list[str]]]:
    legacy = bool(install.legacy_166)
    matching_ini, cache_files, ordered_products, version_denied = _discover_license_hints(
        pcbenv_dirs, install)
    if matching_ini is not None:
        try:
            shutil.copyfile(matching_ini, isolated_pcbenv / 'allegro.ini')
        except OSError:
            pass
    for name, path in cache_files:
        try:
            shutil.copyfile(path, isolated_pcbenv / name)
        except OSError:
            pass
    plan: list[tuple[str, list[str]]] = []
    seen: set[tuple[str, ...]] = set()
    for product in ordered_products:
        _append_launch_spec(plan, seen, safe=True, product=product)
    probes = _FALLBACK_PROBES_LEGACY_16X if legacy else _FALLBACK_PROBES_MODERN
    for product in probes:
        if product.casefold() not in version_denied:
            _append_launch_spec(plan, seen, safe=True, product=product)
    if legacy:
        for flag in _LEGACY_TIER_FLAGS:
            _append_launch_spec(plan, seen, safe=True, flag=flag)
    if ordered_products:
        _append_launch_spec(plan, seen, safe=False, product=ordered_products[0])
    _append_launch_spec(plan, seen, safe=False)
    return plan


def _copy_staged_outputs(staging_pcb: Path, staging_root: Path, target_dir: Path,
                         packages: list[_PackagePlan], shapes: dict[str, _ShapeSymbolPlan],
                         padstacks: dict[str, _PadStackPlan], step_dir: Path,
                         bind_3d: bool) -> tuple[list[Path], list[str]]:
    target_dir.mkdir(parents=True, exist_ok=True)
    final_step_dir = target_dir / 'step'
    search_roots = [staging_pcb, staging_root]
    copied: list[Path] = []
    missing: list[str] = []
    expected: list[tuple[str, Path]] = []
    for package in packages:
        expected.append((package.dra_name, target_dir / package.dra_name))
        expected.append((package.psm_name, target_dir / package.psm_name))
    for name in padstacks:
        expected.append((name + '.pad', target_dir / (name + '.pad')))
    for name in shapes:
        expected.append((name + '.ssm', target_dir / (name + '.ssm')))
    for filename, destination in expected:
        source = next((root / filename for root in search_roots if (root / filename).is_file()), None)
        if source is None or source.stat().st_size <= 0:
            missing.append(filename)
            continue
        try:
            shutil.copy2(source, destination)
            copied.append(destination)
        except OSError as exc:
            missing.append(f'{filename}（复制失败：{exc}）')
    if bind_3d:
        staging_step = staging_root / 'step'
        if staging_step.is_dir():
            try:
                final_step_dir.mkdir(parents=True, exist_ok=True)
                for item in staging_step.iterdir():
                    if item.is_file():
                        destination = final_step_dir / item.name
                        shutil.copy2(item, destination)
                        copied.append(destination)
            except OSError as exc:
                missing.append('STEP 目录复制失败：' + str(exc))
    return copied, missing


def build_allegro_library(components, target_dir, *, install=None, bind_3d=False,
                          step_files=None, work_dir=None, check=lambda: None,
                          package_names: dict[str, str] | None = None) -> AllegroBuildResult:
    """Build Allegro PCB footprints; returns success=False with scripts retained when Cadence is absent."""
    components = list(components)
    if not components:
        return AllegroBuildResult(False, (), {}, (), '没有可导出的器件')
    target = Path(os.path.abspath(target_dir))
    warnings: list[str] = []
    per_part: dict[str, dict] = {}
    if install is None:
        try:
            install = select_installation()
        except Exception:
            install = None
    legacy = bool(install is not None and install.legacy_166)
    try:
        script_dir = _prepare_script_dir(work_dir)
    except DownloadError as exc:
        return AllegroBuildResult(False, (), {}, (), str(exc))
    staging_pcb = script_dir / 'pcb_out'
    staging_step = script_dir / 'step'
    try:
        staging_pcb.mkdir(parents=True, exist_ok=True)
        staging_step.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return AllegroBuildResult(False, (), {}, (), '无法创建 Allegro 输出暂存目录：' + str(exc))

    shapes: dict[str, _ShapeSymbolPlan] = {}
    padstacks: dict[str, _PadStackPlan] = {}
    packages: list[_PackagePlan] = []
    package_by_footprint: dict[str, _PackagePlan] = {}
    shape_registry = _NameRegistry(60)
    pad_registry = _NameRegistry(31)
    package_registry = _NameRegistry(_PACKAGE_LEGACY_LIMIT if legacy else _PACKAGE_MODERN_LIMIT)
    step_files_norm = _resolve_step_files(step_files, components)
    failed_parts = []
    try:
        for index, component in enumerate(components):
            check()
            part_key = str(component.part or f'PART{index + 1}')
            if part_key in per_part:
                part_key = f'{part_key}#{index + 1}'
            try:
                footprint = require_domain(component, 'footprint')
                raw_name = str(footprint.name or component.footprint_name or component.part or f'FOOTPRINT_{index + 1}')
                existing = package_by_footprint.get(raw_name.casefold())
                if existing is not None:
                    existing.parts.append(part_key)
                    per_part[part_key] = {
                        'status': 'reused_in_batch',
                        'dra': target / existing.dra_name,
                        'psm': target / existing.psm_name,
                        'step_bound': False,
                        'warning': '',
                        'package': existing.name,
                    }
                    continue
                override = (package_names or {}).get(str(component.part or f'PART{index + 1}'))
                plan = _plan_component(
                    component, len(packages), legacy, shapes, padstacks, shape_registry,
                    pad_registry, package_registry, bind_3d, step_files_norm, staging_step,
                    True, warnings, check, package_name=override)
                plan.parts = [part_key]
                packages.append(plan)
                package_by_footprint[raw_name.casefold()] = plan
                per_part[part_key] = {
                    'status': 'planned',
                    'dra': target / plan.dra_name,
                    'psm': target / plan.psm_name,
                    'step_bound': False,
                    'warning': '',
                    'package': plan.name,
                }
                for text in plan.warnings:
                    warning = f'{component.part}: {text}'
                    warnings.append(warning)
                    if per_part[part_key].get('warning'):
                        per_part[part_key]['warning'] += '；' + text
                    else:
                        per_part[part_key]['warning'] = text
            except Cancelled:
                raise
            except (DownloadError, EdaError, ValueError, KeyError, IndexError) as exc:
                message = str(exc) or 'Allegro 封装数据无效'
                failed_parts.append(part_key)
                per_part[part_key] = {
                    'status': 'failed', 'dra': None, 'psm': None,
                    'step_bound': False, 'warning': message, 'package': '',
                }
                warnings.append(f'{component.part}: {message}')
        check()
    except Cancelled:
        raise

    try:
        skill_path = script_dir / 'build_all.il'
        runner_path = script_dir / 'runner.scr'
        receipt_path = script_dir / 'allegro_receipt.txt'
        jrl_path = script_dir / 'allegro_batch.jrl'
        skill_source = _render_batch_skill(
            _path_for_script(staging_pcb), _path_for_script(staging_step), script_dir,
            shapes, padstacks, packages, _path_for_script(receipt_path))
        runner_source = _render_runner_scr(
            _path_for_script(staging_pcb), script_dir, _path_for_script(skill_path),
            shapes, packages)
        skill_path.write_text(skill_source, encoding='utf-8')
        runner_path.write_text(runner_source, encoding='utf-8')
        manifest_path = script_dir / 'manifest.json'
        manifest_path.write_text(
            _render_manifest(install, target, script_dir, shapes, padstacks, packages, legacy),
            encoding='utf-8')
    except OSError as exc:
        return AllegroBuildResult(False, (), per_part, tuple(warnings),
                                  '写入 Allegro 构建脚本失败：' + str(exc))

    if not packages:
        message = ('没有可生成的 Allegro 封装：' + '；'.join(failed_parts or ['全部器件封装无效']) +
                   '。构建脚本与清单位于：' + str(script_dir))
        warnings.append(message)
        return AllegroBuildResult(False, (), per_part, tuple(warnings), message)

    has_allegro = bool(install is not None and install.allegro_exe is not None and
                       Path(install.allegro_exe).is_file())
    if not has_allegro:
        message = ('未检测到可用的 Cadence Allegro PCB Editor，无法生成正式封装库；'
                   '已在工作目录生成构建脚本与清单供检查：' + str(script_dir) +
                   '。请安装 Cadence SPB（含 Allegro PCB Editor）并确认版本后重试。')
        for key, value in per_part.items():
            if value['status'] == 'planned':
                value['status'] = 'planned_no_cadence'
                value['dra'] = None
                value['psm'] = None
        warnings.append(message)
        return AllegroBuildResult(False, (), per_part, tuple(warnings), message)

    isolated_home = script_dir / 'isolated_home'
    isolated_pcbenv = isolated_home / 'pcbenv'
    try:
        isolated_pcbenv.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return AllegroBuildResult(False, (), per_part, tuple(warnings),
                                  '无法创建隔离的 Allegro HOME 目录：' + str(exc))
    base_pcbenv_dirs = _candidate_pcbenv_dirs(install, os.environ)
    plan = _seed_isolated_pcbenv_and_plan(isolated_pcbenv, base_pcbenv_dirs, install)
    env = cadence_process_env(install, home=isolated_home, temp_dir=script_dir)
    env['ALLEGRO_PCBENV'] = str(isolated_pcbenv)
    env['PADPATH'] = str(staging_pcb)
    env['PSMPATH'] = str(staging_pcb)
    env['STEPPATH'] = str(staging_step)
    log_event('INFO', 'export.cadence_allegro_prepare',
              pcbenv_sources=len(base_pcbenv_dirs),
              ini_seeded=(isolated_pcbenv / 'allegro.ini').is_file(),
              caches_seeded=len(list(isolated_pcbenv.glob('license_cache*.txt'))),
              candidates=len(plan),
              products=[args[args.index('-product') + 1] for _, args in plan
                        if '-product' in args][:8])
    tried: list[str] = []
    output_code = None
    stdout = stderr = ''
    timed_out = False
    registry_snapshot = _capture_registry_tree()
    try:
        for label, args_prefix in plan:
            pending: list[tuple[str, list[str]]] = [(label, list(args_prefix))]
            while pending:
                current_label, current_args = pending.pop(0)
                if current_label in tried:
                    continue
                tried.append(current_label)
                try:
                    jrl_path.unlink()
                except OSError:
                    pass
                output_code, stdout, stderr, timed_out = _run_allegro_attempt(
                    Path(install.allegro_exe), current_args, staging_pcb, jrl_path, runner_path,
                    env, _ALLEGRO_TIMEOUT)
                if timed_out:
                    break
                if '-safe' in current_args:
                    combined = (stdout + '\n' + stderr).casefold()
                    if '-safe' in combined and any(
                            token in combined for token in ('unknown', 'invalid', 'illegal', 'unrecognized')):
                        no_safe = [item for item in current_args if item != '-safe']
                        retry_label = ' '.join(no_safe) or 'default'
                        if retry_label not in tried:
                            pending.insert(0, (retry_label, no_safe))
                            continue
                break
            if timed_out:
                break
            if not _should_retry(output_code, stdout, stderr):
                break
    finally:
        _restore_registry_tree(registry_snapshot)
    jrl_errors = _journal_errors(jrl_path)
    receipt_map = _parse_receipt(receipt_path)

    for key, value in per_part.items():
        if value['status'] == 'planned':
            value['status'] = 'failed'
            value['dra'] = None
            value['psm'] = None

    any_created = False
    failures = []
    for package in packages:
        dra_source = staging_pcb / package.dra_name
        psm_source = staging_pcb / package.psm_name
        dra_ok = dra_source.is_file() and dra_source.stat().st_size > 0
        psm_ok = psm_source.is_file() and psm_source.stat().st_size > 0
        first_part = package.parts[0] if package.parts else package.name
        step_bound = False
        if package.step is not None:
            step_key = f'STEP:{first_part}'
            if receipt_map.get(step_key) == 'OK':
                step_bound = True
        if dra_ok and psm_ok:
            any_created = True
            status = 'created_with_3d' if (package.step and step_bound) else 'created'
            for part_key in package.parts:
                per_part[part_key].update({
                    'status': status, 'dra': target / package.dra_name,
                    'psm': target / package.psm_name, 'step_bound': bool(step_bound),
                })
            if package.step is not None and not step_bound:
                warning_text = '3D STEP 模型未成功绑定到封装'
                warnings.append(f'{package.name}: {warning_text}')
                for part_key in package.parts:
                    current = per_part[part_key].get('warning') or ''
                    per_part[part_key]['warning'] = (current + '；' if current else '') + warning_text
        else:
            if dra_ok:
                compile_state = receipt_map.get(f'COMPILE:{first_part}')
                if compile_state == 'FAIL':
                    reason = 'Allegro 编译封装失败，未生成 .psm（.dra 为未完成中间文件，未导出）'
                else:
                    reason = '仅生成 .dra，未生成 .psm（.dra 为未完成中间文件，未导出）'
                if jrl_errors:
                    reason += '；' + _compact(jrl_errors, 180)
            else:
                reason = '未生成 .dra/.psm 文件'
            for part_key in package.parts:
                per_part[part_key].update({
                    'status': 'partial' if dra_ok else 'failed',
                    'dra': None, 'psm': None,
                    'step_bound': False, 'warning': reason,
                })
            failures.append(f'{package.name}: {reason}')

    if not any_created:
        note = _allegro_failure_message(output_code, stdout, stderr, jrl_errors, tried,
                                        timed_out, _ALLEGRO_TIMEOUT)
        for value in per_part.values():
            if value.get('status') == 'failed':
                value['warning'] = note
        log_event('WARNING', 'export.cadence_allegro_launch_failed',
                  exit_code=output_code, timed_out=bool(timed_out), attempts=len(tried),
                  jrl_error=bool(jrl_errors), receipt_entries=len(receipt_map),
                  stdout_chars=len(stdout), stderr_chars=len(stderr))
        warnings.append('已保留构建脚本与运行日志供排查：' + str(script_dir))
        error = note + '；' + ('；'.join(failed_parts) if failed_parts else '') if failed_parts else note
        return AllegroBuildResult(False, (), per_part, tuple(warnings), error)

    complete_packages = [
        package for package in packages
        if (staging_pcb / package.dra_name).is_file() and (staging_pcb / package.dra_name).stat().st_size > 0
        and (staging_pcb / package.psm_name).is_file() and (staging_pcb / package.psm_name).stat().st_size > 0
    ]
    copied_files, missing_files = _copy_staged_outputs(
        staging_pcb, script_dir, target, complete_packages, shapes, padstacks, staging_step, bind_3d)
    if missing_files:
        failures.append('缺少或复制失败的文件：' + ', '.join(missing_files[:8]))
    success = not failures and not timed_out and not failed_parts
    error = ''
    if not success:
        if timed_out:
            error = _allegro_failure_message(output_code, stdout, stderr, jrl_errors, tried,
                                             True, _ALLEGRO_TIMEOUT)
        elif failures:
            error = '；'.join(failures)
        elif failed_parts:
            error = '部分器件封装无效：' + '；'.join(failed_parts)
        else:
            error = _allegro_failure_message(output_code, stdout, stderr, jrl_errors, tried,
                                             False, _ALLEGRO_TIMEOUT)
        if error and not timed_out:
            detail = _allegro_failure_message(output_code, stdout, stderr, jrl_errors, tried,
                                              timed_out, _ALLEGRO_TIMEOUT)
            if detail and detail not in error and output_code not in (0, None):
                error += '；' + detail
    else:
        # Add journal warning diagnostics only when everything still succeeded.
        if jrl_errors and 'error' in jrl_errors.lower():
            warnings.append('Allegro 日志包含提示：' + _compact(jrl_errors, 240))
    return AllegroBuildResult(success, tuple(copied_files), per_part, tuple(warnings), error)
"""Deterministic footprint geometry checks and IPC-7351 nominal comparison.

The checker works on the target-independent IR, so it validates the same
geometry that is exported to Altium Designer and KiCad. Severities are:
``error`` (likely wrong footprint), ``warning`` (needs datasheet review) and
``info`` (context only). All dimensions are millimetres.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re

from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.eda.eda_ir import Component, Footprint, Graphic, Pad, Pin, Symbol
from lcsc3d.eda.datasheet_check import compare_footprint_datasheet

# IPC-7351B nominal density (level B) reference land patterns for two-terminal
# chip components. Keys are EIA imperial codes. ``pitch`` is the distance
# between pad centres, ``length`` the pad size along the axis joining the pads
# and ``width`` the size across that axis. Manufacturer datasheet land
# patterns always take precedence over these nominal references.
IPC_CHIP_NOMINAL = {
    '0201': {'metric': '0603', 'pitch': 0.55, 'length': 0.35, 'width': 0.35},
    '0402': {'metric': '1005', 'pitch': 1.00, 'length': 0.60, 'width': 0.65},
    '0603': {'metric': '1608', 'pitch': 1.65, 'length': 0.90, 'width': 0.95},
    '0805': {'metric': '2012', 'pitch': 1.95, 'length': 1.025, 'width': 1.40},
    '1206': {'metric': '3216', 'pitch': 3.15, 'length': 1.15, 'width': 1.80},
    '1210': {'metric': '3225', 'pitch': 3.15, 'length': 1.15, 'width': 2.70},
    '1812': {'metric': '4532', 'pitch': 4.15, 'length': 1.15, 'width': 3.40},
    '2010': {'metric': '5025', 'pitch': 4.95, 'length': 1.15, 'width': 2.70},
    '2512': {'metric': '6332', 'pitch': 6.35, 'length': 1.15, 'width': 3.40},
}
# Metric codes are only accepted when explicitly marked as metric (e.g. KiCad's
# "R_0603_1608Metric"), because "0603" alone means the imperial size in EDA.
_METRIC_TO_IMPERIAL = {
    '0603': '0201', '1005': '0402', '1608': '0603', '2012': '0805', '3216': '1206',
    '3225': '1210', '4532': '1812', '5025': '2010', '6332': '2512',
}
_IMPERIAL_TOKEN = re.compile(r'(?<![0-9])(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?![0-9])')
_METRIC_TOKEN = re.compile(r'(?<![0-9])(\d{4})\s*metric', re.I)

IPC_WARN = 0.20
IPC_ERROR = 0.40
MIN_ANNULAR_RING = 0.05
OVERLAP_TOLERANCE = 0.02
MAX_OVERLAP_PADS = 300
NAMES_LIMIT = 12
_SEVERITY_RANK = {'error': 0, 'warning': 1, 'info': 2}


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class FootprintReport:
    part: str = ''
    package: str = ''
    family: str = ''
    pad_count: int = 0
    pin_count: int = 0
    ipc: dict | None = None
    findings: tuple[Finding, ...] = ()
    datasheet: dict | None = None

    @property
    def errors(self):
        return sum(f.severity == 'error' for f in self.findings)

    @property
    def warnings(self):
        return sum(f.severity == 'warning' for f in self.findings)

    @property
    def passed(self):
        return self.errors == 0 and self.warnings == 0

    def summary(self):
        if self.errors and self.warnings:
            return ui_message('封装检查：{0} 项错误、{1} 项提醒', self.errors, self.warnings)
        if self.errors:
            return ui_message('封装检查：{0} 项错误', self.errors)
        if self.warnings:
            return ui_message('封装检查：{0} 项提醒', self.warnings)
        if self.ipc is not None and self.ipc.get('passed'):
            return ui_text('封装检查通过 · 阻容感已比对 IPC-7351 标称值')
        return ui_text('封装检查通过')

    def to_dict(self):
        return {
            'part': self.part, 'package': self.package, 'family': self.family,
            'pad_count': self.pad_count, 'pin_count': self.pin_count,
            'errors': self.errors, 'warnings': self.warnings, 'passed': self.passed,
            'ipc': self.ipc, 'summary': str(self.summary()),
            'findings': [{'severity': f.severity, 'code': f.code, 'message': str(f.message)}
                         for f in self.findings],
            'datasheet': self.datasheet,
        }


def _mm(value):
    text = f'{float(value):.3f}'.rstrip('0').rstrip('.')
    return text if text not in ('', '-0') else '0'


def _natural_key(value):
    return [(0, int(part)) if part.isdigit() else (1, part) for part in re.split(r'(\d+)', str(value))]


def _names(values):
    ordered = sorted(values, key=_natural_key)
    shown = '、'.join(ordered[:NAMES_LIMIT])
    if len(ordered) > NAMES_LIMIT:
        return ui_message('{0} 等 {1} 个', shown, len(ordered))
    return shown


def pad_polygon(pad):
    """Return pad copper outline as a convex polygon in local mm."""
    if pad.vertices and len(pad.vertices) >= 3:
        return [(float(p.x), float(p.y)) for p in pad.vertices]
    cx, cy = float(pad.copper_center.x), float(pad.copper_center.y)
    half_x, half_y = abs(float(pad.size.x)) / 2, abs(float(pad.size.y)) / 2
    if pad.shape == 'circle':
        radius = min(half_x, half_y)
        if radius > 0:
            return [(cx + radius * math.cos(math.radians(a)), cy + radius * math.sin(math.radians(a)))
                    for a in range(0, 360, 30)]
    angle = math.radians(float(pad.rotation))
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    corners = ((-half_x, -half_y), (half_x, -half_y), (half_x, half_y), (-half_x, half_y))
    return [(cx + x * cos_a - y * sin_a, cy + x * sin_a + y * cos_a) for x, y in corners]


def _bounds(points):
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap_depth(first, second):
    """Minimum penetration depth of two convex polygons; <= 0 means separated."""
    depth = None
    for polygon in (first, second):
        for index, a in enumerate(polygon):
            b = polygon[(index + 1) % len(polygon)]
            axis_x, axis_y = -(b[1] - a[1]), b[0] - a[0]
            length = (axis_x * axis_x + axis_y * axis_y) ** 0.5
            if length <= 1e-12:
                continue
            axis_x, axis_y = axis_x / length, axis_y / length
            first_proj = [p[0] * axis_x + p[1] * axis_y for p in first]
            second_proj = [p[0] * axis_x + p[1] * axis_y for p in second]
            overlap = min(max(first_proj), max(second_proj)) - max(min(first_proj), min(second_proj))
            if overlap <= 0:
                return overlap
            depth = overlap if depth is None else min(depth, overlap)
    return depth if depth is not None else 0.0


def _chip_size(component, package):
    for text in (package or '', component.footprint_name or ''):
        if not text:
            continue
        metric = _METRIC_TOKEN.search(text)
        if metric and metric.group(1) in _METRIC_TO_IMPERIAL:
            return _METRIC_TO_IMPERIAL[metric.group(1)]
        imperial = _IMPERIAL_TOKEN.search(text)
        if imperial:
            return imperial.group(1)
    return None


def _chip_candidate(component, package):
    reference = (component.symbol.reference if component.symbol else '').strip().rstrip('?').strip().upper()
    if reference in ('R', 'C', 'L'):
        return True
    name = (package or component.footprint_name or '').strip()
    return bool(re.match(r'^(?:R|C|L|RES|CAP|IND)[-_ ]?\d', name, re.I)
                or re.search(r'(?:^|[_\-\s])(?:RES|CAP|IND|CHIP)[_\-\s]', name, re.I))


def _ipc_check(component, package, copper):
    size = _chip_size(component, package)
    if not size or not _chip_candidate(component, package):
        return None, []
    if len(copper) != 2 or any(float(pad.drill) != 0 for pad in copper):
        return None, []
    first, second = copper
    if first.layer != second.layer or first.layer not in ('top_copper', 'bottom_copper'):
        return None, []
    polygons = (pad_polygon(first), pad_polygon(second))
    centers = [(float(pad.copper_center.x), float(pad.copper_center.y)) for pad in copper]
    dx = centers[1][0] - centers[0][0]
    dy = centers[1][1] - centers[0][1]
    horizontal = abs(dx) >= abs(dy)
    pitch = abs(dx) if horizontal else abs(dy)
    extents = [(max(p[0] for p in poly) - min(p[0] for p in poly),
                max(p[1] for p in poly) - min(p[1] for p in poly)) for poly in polygons]
    length = ((extents[0][0] if horizontal else extents[0][1]) +
              (extents[1][0] if horizontal else extents[1][1])) / 2
    width = ((extents[0][1] if horizontal else extents[0][0]) +
             (extents[1][1] if horizontal else extents[1][0])) / 2
    nominal = IPC_CHIP_NOMINAL[size]
    measured = {'pitch': pitch, 'length': length, 'width': width}
    deviation = {key: (measured[key] - nominal[key]) / nominal[key] for key in measured}
    worst = max(abs(value) for value in deviation.values())
    label = f'{size}/{nominal["metric"]}'
    info = {
        'size': size, 'metric': nominal['metric'], 'label': label,
        'nominal': {key: nominal[key] for key in measured},
        'measured': {key: round(value, 3) for key, value in measured.items()},
        'deviation': {key: round(value, 4) for key, value in deviation.items()},
        'worst': round(worst, 4),
        'density': 'B',
        'passed': worst <= IPC_WARN,
    }
    args = (label, _mm(pitch), _mm(nominal['pitch']), _mm(length), _mm(nominal['length']),
            _mm(width), _mm(nominal['width']))
    if worst <= IPC_WARN:
        message = ui_message('封装与 IPC-7351 {0} 标称参考值相符：间距 {1}/{2} mm，长 {3}/{4} mm，宽 {5}/{6} mm', *args)
        return info, [Finding('info', 'ipc_chip_ok', message)]
    if worst <= IPC_ERROR:
        message = ui_message('封装偏离 IPC-7351 {0} 标称参考值约 {1}%：间距 {2}/{3} mm，长 {4}/{5} mm，宽 {6}/{7} mm',
                             label, round(worst * 100), *args[1:])
        return info, [Finding('warning', 'ipc_chip_deviation', message)]
    message = ui_message('封装与 IPC-7351 {0} 标称参考值严重不符（最大偏差 {1}%）：间距 {2}/{3} mm，长 {4}/{5} mm，宽 {6}/{7} mm；请核对封装是否选错',
                         label, round(worst * 100), *args[1:])
    return info, [Finding('error', 'ipc_chip_mismatch', message)]


def _python_check_footprint(component: Component, package: str = '') -> FootprintReport:
    package = package or component.footprint_name
    footprint: Footprint | None = component.footprint
    if footprint is None:
        return FootprintReport(part=component.part, package=package, findings=(
            Finding('error', 'footprint_missing', ui_text('器件缺少封装数据')),))
    pads = [item for item in footprint.items if isinstance(item, Pad)]
    copper = [pad for pad in pads if pad.number and not pad.mechanical_hole]
    findings = []

    pin_numbers = set()
    if component.symbol is not None:
        for unit in component.symbol.units:
            for item in unit.items:
                if isinstance(item, Pin) and item.number:
                    pin_numbers.add(str(item.number))
    pad_numbers = {}
    for pad in copper:
        pad_numbers.setdefault(str(pad.number), []).append(pad)

    if not copper:
        findings.append(Finding('error', 'no_copper_pads', ui_text('封装中没有带编号的焊盘')))
    elif pin_numbers:
        missing = pin_numbers - set(pad_numbers)
        extra = set(pad_numbers) - pin_numbers
        if missing:
            findings.append(Finding('error', 'pin_without_pad',
                ui_message('符号引脚 {0} 在封装中没有对应焊盘', _names(missing))))
        if extra:
            findings.append(Finding('warning', 'pad_without_pin',
                ui_message('封装焊盘 {0} 在符号中没有对应引脚', _names(extra))))

    for pad in copper:
        if not pad.vertices and (float(pad.size.x) <= 0 or float(pad.size.y) <= 0):
            findings.append(Finding('error', 'pad_size_invalid',
                ui_message('焊盘 {0} 尺寸无效（{1} × {2} mm）', pad.number, _mm(pad.size.x), _mm(pad.size.y))))
        drill = float(pad.drill)
        if drill > 0:
            min_dim = min(float(pad.size.x), float(pad.size.y))
            max_dim = max(float(pad.size.x), float(pad.size.y))
            if drill >= min_dim:
                findings.append(Finding('error', 'drill_exceeds_pad',
                    ui_message('焊盘 {0} 钻孔 φ{1} mm 不小于焊盘尺寸 {2} mm', pad.number, _mm(drill), _mm(min_dim))))
            else:
                ring = (min_dim - drill) / 2
                if ring < MIN_ANNULAR_RING - 1e-9:
                    findings.append(Finding('warning', 'annular_ring_small',
                        ui_message('焊盘 {0} 孔环仅 {1} mm，低于 {2} mm 建议值', pad.number, _mm(ring), _mm(MIN_ANNULAR_RING))))
            slot = float(pad.slot_length)
            if slot > 0 and slot > max_dim + 1e-9:
                findings.append(Finding('error', 'slot_exceeds_pad',
                    ui_message('焊盘 {0} 槽孔长度 {1} mm 超出焊盘尺寸 {2} mm', pad.number, _mm(slot), _mm(max_dim))))
            if pad.layer in ('top_copper', 'bottom_copper'):
                findings.append(Finding('warning', 'drill_outside_multilayer',
                    ui_message('焊盘 {0} 含钻孔但仅位于单层铜箔', pad.number)))
        elif pad.layer == 'all_copper':
            findings.append(Finding('error', 'multilayer_pad_without_drill',
                ui_message('焊盘 {0} 为多层焊盘但缺少钻孔', pad.number)))

    if copper:
        shapes = [pad_polygon(pad) for pad in copper[:MAX_OVERLAP_PADS]]
        reported = set()
        for index, first in enumerate(shapes):
            first_bounds = _bounds(first)
            for second_index in range(index + 1, len(shapes)):
                a, b = copper[index], copper[second_index]
                if str(a.number) == str(b.number):
                    continue
                pair = tuple(sorted((str(a.number), str(b.number)), key=_natural_key))
                if pair in reported:
                    continue
                second_bounds = _bounds(shapes[second_index])
                if (first_bounds[2] <= second_bounds[0] + OVERLAP_TOLERANCE
                        or second_bounds[2] <= first_bounds[0] + OVERLAP_TOLERANCE
                        or first_bounds[3] <= second_bounds[1] + OVERLAP_TOLERANCE
                        or second_bounds[3] <= first_bounds[1] + OVERLAP_TOLERANCE):
                    continue
                depth = _overlap_depth(first, shapes[second_index])
                if depth > OVERLAP_TOLERANCE:
                    reported.add(pair)
                    findings.append(Finding('error', 'pad_overlap',
                        ui_message('焊盘 {0} 与焊盘 {1} 重叠约 {2} mm', a.number, b.number, _mm(depth))))
        if len(copper) > MAX_OVERLAP_PADS:
            findings.append(Finding('info', 'overlap_check_skipped',
                ui_message('焊盘数量超过 {0} 个，已跳过焊盘重叠检查', MAX_OVERLAP_PADS)))
        outline = [point for polygon in shapes for point in polygon]
        min_x, min_y, max_x, max_y = _bounds(outline)
        span_x, span_y = max_x - min_x, max_y - min_y
        if max(span_x, span_y) > 150:
            findings.append(Finding('warning', 'footprint_extent_large',
                ui_message('焊盘分布范围 {0} × {1} mm 异常偏大，请核对单位或封装', _mm(span_x), _mm(span_y))))
        elif max(span_x, span_y) < 0.2:
            findings.append(Finding('warning', 'footprint_extent_small',
                ui_message('焊盘分布范围仅 {0} × {1} mm，请核对尺寸单位', _mm(span_x), _mm(span_y))))

    has_silk = any(isinstance(item, Graphic) and item.visible and item.layer in ('top_silk', 'bottom_silk')
                   for item in footprint.items)
    if not has_silk:
        findings.append(Finding('info', 'no_silkscreen',
            ui_text('封装没有丝印图形，请在 PCB 上确认 1 脚或极性标识')))

    duplicate_groups = sum(len(items) > 1 for items in pad_numbers.values())
    if duplicate_groups:
        findings.append(Finding('info', 'duplicate_pad_numbers',
            ui_message('封装有 {0} 组共用编号的焊盘（如散热或并联焊盘）', duplicate_groups)))

    ipc, ipc_findings = _ipc_check(component, package, copper)
    findings.extend(ipc_findings)
    findings.sort(key=lambda finding: _SEVERITY_RANK.get(finding.severity, 3))
    return FootprintReport(part=component.part, package=package,
                           family=('chip:' + ipc['size']) if ipc else '',
                           pad_count=len(copper), pin_count=len(pin_numbers),
                           ipc=ipc, findings=tuple(findings))

def _component_payload(component: Component, package: str) -> dict:
    payload = {
        'part': component.part or '',
        'package': package or '',
        'footprint_name': component.footprint_name or '',
        'footprint': None,
        'symbol': None,
    }
    if component.footprint is not None:
        items = []
        for item in component.footprint.items:
            if isinstance(item, Pad):
                items.append({
                    'type': 'pad',
                    'number': item.number or '',
                    'shape': item.shape or 'rect',
                    'layer': item.layer or 'top_copper',
                    'ccx': float(item.copper_center.x), 'ccy': float(item.copper_center.y),
                    'sx': float(item.size.x), 'sy': float(item.size.y),
                    'rotation': float(item.rotation), 'drill': float(item.drill),
                    'slot': float(item.slot_length), 'mechanical': bool(item.mechanical_hole),
                    'vertices': [{'x': float(point.x), 'y': float(point.y)} for point in item.vertices],
                })
            elif isinstance(item, Graphic):
                items.append({'type': 'graphic', 'visible': bool(item.visible), 'layer': item.layer or ''})
            else:
                items.append({'type': 'other'})
        payload['footprint'] = {'items': items}
    if component.symbol is not None:
        pins = []
        for unit in component.symbol.units:
            for item in unit.items:
                if isinstance(item, Pin) and item.number:
                    pins.append(str(item.number))
        payload['symbol'] = {'reference': component.symbol.reference or '', 'pins': pins}
    return payload


def _native_message(code, params):
    if code == 'footprint_missing':
        return ui_text('器件缺少封装数据')
    if code == 'no_copper_pads':
        return ui_text('封装中没有带编号的焊盘')
    if code == 'pin_without_pad':
        return ui_message('符号引脚 {0} 在封装中没有对应焊盘', _names(set(params.get('names', ()))))
    if code == 'pad_without_pin':
        return ui_message('封装焊盘 {0} 在符号中没有对应引脚', _names(set(params.get('names', ()))))
    if code == 'pad_size_invalid':
        return ui_message('焊盘 {0} 尺寸无效（{1} × {2} mm）', params.get('number', ''),
                          _mm(params.get('x', 0)), _mm(params.get('y', 0)))
    if code == 'drill_exceeds_pad':
        return ui_message('焊盘 {0} 钻孔 φ{1} mm 不小于焊盘尺寸 {2} mm', params.get('number', ''),
                          _mm(params.get('drill', 0)), _mm(params.get('min_dim', 0)))
    if code == 'annular_ring_small':
        return ui_message('焊盘 {0} 孔环仅 {1} mm，低于 {2} mm 建议值', params.get('number', ''),
                          _mm(params.get('ring', 0)), _mm(params.get('minimum', MIN_ANNULAR_RING)))
    if code == 'slot_exceeds_pad':
        return ui_message('焊盘 {0} 槽孔长度 {1} mm 超出焊盘尺寸 {2} mm', params.get('number', ''),
                          _mm(params.get('slot', 0)), _mm(params.get('max_dim', 0)))
    if code == 'drill_outside_multilayer':
        return ui_message('焊盘 {0} 含钻孔但仅位于单层铜箔', params.get('number', ''))
    if code == 'multilayer_pad_without_drill':
        return ui_message('焊盘 {0} 为多层焊盘但缺少钻孔', params.get('number', ''))
    if code == 'pad_overlap':
        return ui_message('焊盘 {0} 与焊盘 {1} 重叠约 {2} mm', params.get('a', ''), params.get('b', ''),
                          _mm(params.get('depth', 0)))
    if code == 'overlap_check_skipped':
        return ui_message('焊盘数量超过 {0} 个，已跳过焊盘重叠检查', int(params.get('limit', MAX_OVERLAP_PADS)))
    if code == 'footprint_extent_large':
        return ui_message('焊盘分布范围 {0} × {1} mm 异常偏大，请核对单位或封装',
                          _mm(params.get('span_x', 0)), _mm(params.get('span_y', 0)))
    if code == 'footprint_extent_small':
        return ui_message('焊盘分布范围仅 {0} × {1} mm，请核对尺寸单位',
                          _mm(params.get('span_x', 0)), _mm(params.get('span_y', 0)))
    if code == 'no_silkscreen':
        return ui_text('封装没有丝印图形，请在 PCB 上确认 1 脚或极性标识')
    if code == 'duplicate_pad_numbers':
        return ui_message('封装有 {0} 组共用编号的焊盘（如散热或并联焊盘）',
                          int(params.get('groups', 0)))
    values = (_mm(params.get('pitch', 0)), _mm(params.get('nominal_pitch', 0)),
              _mm(params.get('length', 0)), _mm(params.get('nominal_length', 0)),
              _mm(params.get('width', 0)), _mm(params.get('nominal_width', 0)))
    label = params.get('label', '')
    if code == 'ipc_chip_ok':
        return ui_message('封装与 IPC-7351 {0} 标称参考值相符：间距 {1}/{2} mm，长 {3}/{4} mm，宽 {5}/{6} mm',
                          label, *values)
    if code == 'ipc_chip_deviation':
        return ui_message('封装偏离 IPC-7351 {0} 标称参考值约 {1}%：间距 {2}/{3} mm，长 {4}/{5} mm，宽 {6}/{7} mm',
                          label, round(float(params.get('worst', 0)) * 100), *values)
    if code == 'ipc_chip_mismatch':
        return ui_message('封装与 IPC-7351 {0} 标称参考值严重不符（最大偏差 {1}%）：间距 {2}/{3} mm，长 {4}/{5} mm，宽 {6}/{7} mm；请核对封装是否选错',
                          label, round(float(params.get('worst', 0)) * 100), *values)
    return code


def _ipc_info_from_native(raw):
    size = raw.get('size') if isinstance(raw, dict) else None
    nominal = IPC_CHIP_NOMINAL.get(size)
    if nominal is None:
        return None
    keys = ('pitch', 'length', 'width')
    measured_raw = raw.get('measured') or {}
    measured = {key: float(measured_raw.get(key, 0.0)) for key in keys}
    deviation = {key: (measured[key] - nominal[key]) / nominal[key] for key in keys}
    worst = max(abs(value) for value in deviation.values())
    return {
        'size': size, 'metric': nominal['metric'], 'label': f'{size}/{nominal["metric"]}',
        'nominal': {key: nominal[key] for key in keys},
        'measured': {key: round(value, 3) for key, value in measured.items()},
        'deviation': {key: round(value, 4) for key, value in deviation.items()},
        'worst': round(worst, 4),
        'density': 'B',
        'passed': worst <= IPC_WARN,
    }


def _report_from_native(component: Component, package: str, result: dict) -> FootprintReport:
    effective_package = package or component.footprint_name
    findings = tuple(Finding(item.get('severity', 'error'), item.get('code', ''),
                             _native_message(item.get('code', ''), item.get('params') or {}))
                     for item in result.get('findings', ()))
    ipc = _ipc_info_from_native(result.get('ipc'))
    return FootprintReport(part=component.part, package=effective_package,
                           family=('chip:' + ipc['size']) if ipc else '',
                           pad_count=int(result.get('pad_count', 0)),
                           pin_count=int(result.get('pin_count', 0)),
                           ipc=ipc, findings=findings)


def _apply_datasheet_findings(component: Component, report: FootprintReport,
                              baseline) -> FootprintReport:
    if baseline is None:
        return report
    ds_findings, meta = compare_footprint_datasheet(component, baseline)
    extra = tuple(Finding(item.severity, item.code, item.message) for item in ds_findings)
    findings = tuple(sorted(report.findings + extra,
                            key=lambda finding: _SEVERITY_RANK.get(finding.severity, 3)))
    return replace(report, findings=findings, datasheet=meta)


def check_footprint(component: Component, package: str = '', baseline=None) -> FootprintReport:
    """Run the native checker when available, then optional datasheet comparison."""
    from lcsc3d.core import native_core
    report = None
    if native_core.available():
        try:
            result = native_core.check_footprint(_component_payload(component, package))
            report = _report_from_native(component, package, result)
        except native_core.NativeCoreError as exc:
            from lcsc3d.core.app_logging import log_event
            log_event('WARNING', 'footprint.native_fallback', code=exc.code, reason=exc.detail[:120])
    if report is None:
        report = _python_check_footprint(component, package)
    return _apply_datasheet_findings(component, report, baseline)

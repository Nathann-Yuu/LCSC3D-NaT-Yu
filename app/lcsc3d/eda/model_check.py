"""Deterministic 3D model versus footprint geometry consistency checks.

The check compares the LCSC/EasyEDA library OBJ envelope (millimetres,
transformed by the source placement) with the footprint's copper pad extent and
any explicit package/model-name dimensions (L/W/H). It does not read datasheet
PDFs or fetch manufacturer CAD models, and cannot judge visual likeness or pin
appearance; those still require a datasheet or product-photo review.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re

from lcsc3d.core.errors import DownloadError
from lcsc3d.core.i18n import text as ui_text, message as ui_message
from lcsc3d.eda.eda_ir import Pad
from lcsc3d.eda.footprint_check import pad_polygon
from lcsc3d.eda.datasheet_check import compare_model_datasheet
from lcsc3d.models.model_geometry import rotation_zxy

MAX_OBJ_VERTICES = 1_000_000
_DIMENSION = re.compile(r'(?i)(?<![a-z0-9])([lwh])\s*[=:]?\s*(\d+(?:\.\d+)?)')
_LEAD_SPAN = re.compile(r'(?i)(?<![a-z0-9])LS\s*[=:]?\s*(\d+(?:\.\d+)?)')


@dataclass(frozen=True)
class ModelFinding:
    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class ModelCheckReport:
    part: str = ''
    model_name: str = ''
    state: str = 'ok'
    model_bounds: tuple | None = None
    placed_bounds: tuple | None = None
    footprint_bounds: tuple | None = None
    nominal: dict | None = None
    findings: tuple[ModelFinding, ...] = ()
    datasheet: dict | None = None

    @property
    def errors(self):
        return sum(finding.severity == 'error' for finding in self.findings)

    @property
    def warnings(self):
        return sum(finding.severity == 'warning' for finding in self.findings)

    @property
    def passed(self):
        return self.errors == 0 and self.warnings == 0

    def summary(self):
        if self.errors and self.warnings:
            return ui_message('3D 模型校对：{0} 项异常、{1} 项提醒', self.errors, self.warnings)
        if self.errors:
            return ui_message('3D 模型校对：{0} 项异常', self.errors)
        if self.warnings:
            return ui_message('3D 模型校对：{0} 项提醒', self.warnings)
        return ui_text('当前 3D 模型与封装及名称标注范围相符')

    def to_dict(self):
        return {
            'part': self.part, 'model_name': self.model_name, 'state': self.state,
            'errors': self.errors, 'warnings': self.warnings, 'passed': self.passed,
            'model_bounds': list(self.model_bounds) if self.model_bounds else None,
            'placed_bounds': list(self.placed_bounds) if self.placed_bounds else None,
            'footprint_bounds': list(self.footprint_bounds) if self.footprint_bounds else None,
            'nominal': self.nominal, 'summary': str(self.summary()),
            'findings': [{'severity': item.severity, 'code': item.code, 'message': item.message}
                         for item in self.findings],
            'datasheet': self.datasheet,
        }


def obj_bounds(raw):
    """Scan only ``v``/``f`` records for the LCSC/EasyEDA OBJ envelope."""
    if not isinstance(raw, str) or not raw or len(raw) > 64 * 1024 * 1024:
        raise DownloadError('3D 模型 OBJ 数据不可用')
    low, high = [math.inf] * 3, [-math.inf] * 3
    vertices = faces = 0
    for original in raw.splitlines():
        line = original.partition('#')[0].strip()
        if not line:
            continue
        fields = line.split()
        keyword = fields[0]
        if keyword == 'v':
            if len(fields) < 4:
                raise DownloadError('3D 模型顶点数据无效')
            try:
                point = (float(fields[1]), float(fields[2]), float(fields[3]))
            except ValueError as exc:
                raise DownloadError('3D 模型顶点数据无效') from exc
            if not all(math.isfinite(value) and abs(value) <= 1e9 for value in point):
                raise DownloadError('3D 模型顶点数据无效')
            for index, value in enumerate(point):
                low[index] = min(low[index], value)
                high[index] = max(high[index], value)
            vertices += 1
            if vertices > MAX_OBJ_VERTICES:
                raise DownloadError('3D 模型顶点数量超出支持范围')
        elif keyword == 'f':
            if len(fields) >= 4:
                faces += 1
    if vertices < 3 or any(not math.isfinite(value) for value in (*low, *high)) or low == high:
        raise DownloadError('3D 模型缺少有效几何')
    return {'min': tuple(low), 'max': tuple(high),
            'size': tuple(high[i] - low[i] for i in range(3)), 'vertices': vertices, 'faces': faces}


def nominal_dimensions(*names):
    found = {}
    for name in names:
        if not isinstance(name, str):
            continue
        for match in _DIMENSION.finditer(name):
            axis, value = match.group(1).upper(), float(match.group(2))
            if axis in found or not math.isfinite(value) or not 0.02 <= value <= 500:
                continue
            found[axis] = value
        for match in _LEAD_SPAN.finditer(name):
            value = float(match.group(1))
            if 'LS' in found or not math.isfinite(value) or not 0.02 <= value <= 500:
                continue
            found['LS'] = value
    return found or None


def _name_envelope_expectations(nominal, size, covered):
    """Map name annotations to the 3D envelope axes.

    When a footprint name declares a lead span (``LS``), the perpendicular
    envelope axis includes the leads and must not be compared with the body
    width ``W``.
    """
    length, width, height = nominal.get('L'), nominal.get('W'), nominal.get('H')
    lead_span = nominal.get('LS')
    axes = {'X': size[0], 'Y': size[1], 'Z': size[2]}
    expected = []
    if lead_span is not None and length is not None:
        if width is not None and abs(length - width) < 1e-6 and lead_span > length + 1e-6:
            expected = [('X', lead_span, 'LS'), ('Y', lead_span, 'LS')]
        else:
            direct = max(abs(axes['X'] - length), abs(axes['Y'] - lead_span))
            rotated = max(abs(axes['X'] - lead_span), abs(axes['Y'] - length))
            expected = ([('X', lead_span, 'LS'), ('Y', length, 'L')]
                        if rotated < direct else
                        [('X', length, 'L'), ('Y', lead_span, 'LS')])
    else:
        if length is not None:
            expected.append(('X', length, 'L'))
        if width is not None:
            expected.append(('Y', width, 'W'))
    if height is not None:
        expected.append(('Z', height, 'H'))
    return [(axis, value, label) for axis, value, label in expected
            if f'body_{axis.lower()}' not in covered]


def _footprint_bounds(component):
    footprint = getattr(component, 'footprint', None)
    if footprint is None:
        return None
    points = []
    for item in getattr(footprint, 'items', ()):
        if isinstance(item, Pad) and item.number and not item.mechanical_hole:
            points.extend(pad_polygon(item))
    if not points:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _transform_bounds(bounds, model):
    low, high = bounds['min'], bounds['max']
    if model is None or model.placement is None:
        return tuple(low) + tuple(high), False
    placement = model.placement
    try:
        rotation = rotation_zxy(tuple(float(value) for value in placement.angles))
        position = tuple(float(value) for value in placement.position)
    except (TypeError, ValueError):
        return tuple(low) + tuple(high), False
    anchor = (((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2])
              if placement.convention == 'source-anchor-zxy' else (0.0, 0.0, 0.0))
    offset = tuple(position[i] - sum(rotation[i][j] * anchor[j] for j in range(3)) for i in range(3))
    corners = [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
    points = [tuple(sum(rotation[i][j] * corner[j] for j in range(3)) + offset[i] for i in range(3))
              for corner in corners]
    return tuple(min(point[i] for point in points) for i in range(3)) + \
        tuple(max(point[i] for point in points) for i in range(3)), True


def _mm(value):
    text = f'{float(value):.2f}'.rstrip('0').rstrip('.')
    return text if text not in ('', '-0') else '0'


def check_model(component, obj_raw=None, *, model_name='', obj_error='', baseline=None):
    part = getattr(component, 'part', '') or ''
    findings = []
    model = None
    for item in getattr(component, 'models', ()) or ():
        if item.placement is not None:
            model = item
            break
    if model is None and getattr(component, 'models', None):
        model = component.models[0]
    name = model_name or (model.name if model is not None else '')
    if not getattr(component, 'models', None):
        findings.append(ModelFinding('warning', 'model_missing', ui_text('立创 EDA 库没有关联 3D 模型')))
    elif model is not None and model.placement is None:
        findings.append(ModelFinding('warning', 'model_placement_missing',
                                     ui_text('3D 模型缺少有效放置参数，无法核对位置与朝向')))
    has_model = bool(getattr(component, 'models', None)) or bool(obj_raw) or bool(obj_error)
    bounds = None
    if not has_model:
        pass
    elif obj_error:
        findings.append(ModelFinding('error', 'model_geometry_invalid', obj_error))
    elif obj_raw is not None:
        try:
            bounds = obj_bounds(obj_raw)
        except DownloadError as exc:
            findings.append(ModelFinding('error', 'model_geometry_invalid', str(exc)))
    else:
        findings.append(ModelFinding('error', 'model_geometry_invalid', ui_text('立创 EDA 3D 模型不可用')))
    placed = None
    if bounds is not None:
        if bounds['faces'] <= 0:
            findings.append(ModelFinding('error', 'model_faces_missing', ui_text('3D 模型没有可显示的三角面')))
        if bounds['size'][2] <= 0.01:
            findings.append(ModelFinding('warning', 'model_flat', ui_text('3D 模型缺少有效高度')))
        transformed, has_placement = _transform_bounds(bounds, model)
        placed = transformed
        if not has_placement:
            placed = None
        footprint_bounds = _footprint_bounds(component)
        nominal = nominal_dimensions(
            getattr(component, 'footprint_name', ''),
            getattr(getattr(component, 'footprint', None), 'name', ''),
            getattr(component, 'package', ''), name)
        # Fall back to the raw envelope when no usable placement exists.
        compare = placed or tuple(bounds['min']) + tuple(bounds['max'])
        cmin, cmax = compare[:3], compare[3:]
        csize = tuple(cmax[i] - cmin[i] for i in range(3))
        if footprint_bounds:
            px0, py0, px1, py1 = footprint_bounds
            pad_w, pad_h = max(px1 - px0, 1e-6), max(py1 - py0, 1e-6)
            model_w, model_h = max(csize[0], 1e-6), max(csize[1], 1e-6)
            rx, ry = model_w / pad_w, model_h / pad_h
            if rx < 0.25 and ry < 0.25:
                findings.append(ModelFinding('error', 'model_scale_small',
                    ui_message('3D 模型远小于封装焊盘范围（{0} × {1} mm，焊盘范围 {2} × {3} mm）',
                               _mm(model_w), _mm(model_h), _mm(pad_w), _mm(pad_h))))
            elif rx < 0.4 and ry < 0.4:
                findings.append(ModelFinding('warning', 'model_scale_small',
                    ui_message('3D 模型小于封装焊盘范围（{0} × {1} mm），请核对模型比例',
                               _mm(model_w), _mm(model_h))))
            if rx > 8 or ry > 8:
                findings.append(ModelFinding('error', 'model_scale_large',
                    ui_message('3D 模型远大于封装焊盘范围（{0} × {1} mm，焊盘范围 {2} × {3} mm）',
                               _mm(model_w), _mm(model_h), _mm(pad_w), _mm(pad_h))))
            elif (rx > 5 or ry > 5) or (rx > 3 and ry > 3):
                findings.append(ModelFinding('warning', 'model_scale_large',
                    ui_message('3D 模型明显超出封装焊盘范围（{0} × {1} mm），请核对模型比例',
                               _mm(model_w), _mm(model_h))))
            overlap_x = max(0.0, min(cmax[0], px1) - max(cmin[0], px0))
            overlap_y = max(0.0, min(cmax[1], py1) - max(cmin[1], py0))
            overlap = overlap_x * overlap_y
            if overlap <= 0:
                findings.append(ModelFinding('error', 'model_offset_no_overlap',
                                             ui_text('3D 模型与封装焊盘没有重叠，请核对原点或封装关联')))
            else:
                ratio = overlap / max(model_w * model_h, 1e-9)
                if ratio < 0.05:
                    findings.append(ModelFinding('warning', 'model_offset',
                                                 ui_text('3D 模型与封装焊盘重叠很少，请核对模型原点')))
            if rx > 0 and ry > 0 and abs(math.log(pad_w / pad_h)) > 0.35:
                direct = abs(math.log(rx)) + abs(math.log(ry))
                swapped = abs(math.log(model_w / pad_h)) + abs(math.log(model_h / pad_w))
                if swapped + 0.35 < direct and 0.4 <= model_w / pad_h <= 3 and 0.4 <= model_h / pad_w <= 3:
                    findings.append(ModelFinding('warning', 'model_orientation',
                                                 ui_text('3D 模型与封装方向可能相差约 90°，请核对放置旋转')))
        covered = set()
        datasheet_meta = None
        if baseline is not None:
            center_offset = None
            if placed and footprint_bounds:
                px0, py0, px1, py1 = footprint_bounds
                center_offset = ((cmin[0] + cmax[0]) / 2 - (px0 + px1) / 2,
                                 (cmin[1] + cmax[1]) / 2 - (py0 + py1) / 2)
            ds_findings, datasheet_meta = compare_model_datasheet(
                baseline, {'L': csize[0], 'W': csize[1], 'H': csize[2]}, center_offset,
                lead_span=(nominal or {}).get('LS'))
            findings.extend(ModelFinding(item.severity, item.code, item.message) for item in ds_findings)
            covered = set((datasheet_meta or {}).get('compared') or ())
        if nominal:
            for axis, expected, label in _name_envelope_expectations(nominal, csize, covered):
                actual = {'X': csize[0], 'Y': csize[1], 'Z': csize[2]}[axis]
                difference = abs(actual - expected)
                shown = ui_message('LS {0}', _mm(expected)) if label == 'LS' else _mm(expected)
                if difference > max(0.8, 0.35 * expected):
                    findings.append(ModelFinding('error', 'model_dimension_mismatch',
                        ui_message('3D 模型 {0} 方向尺寸 {1} mm 与名称标注 {2} mm 严重不符',
                                   axis, _mm(actual), shown)))
                elif difference > max(0.25, 0.12 * expected):
                    findings.append(ModelFinding('warning', 'model_dimension_deviation',
                        ui_message('3D 模型 {0} 方向尺寸 {1} mm 与名称标注 {2} mm 有偏差',
                                   axis, _mm(actual), shown)))
        report = ModelCheckReport(
            part=part, model_name=name,
            state='error' if any(f.severity == 'error' for f in findings)
            else 'warning' if any(f.severity == 'warning' for f in findings) else 'ok',
            model_bounds=bounds['size'], placed_bounds=csize if placed else None,
            footprint_bounds=footprint_bounds, nominal=nominal,
            findings=tuple(_ordered(findings)), datasheet=datasheet_meta)
        return report
    datasheet_meta = None
    if baseline is not None:
        ds_findings, datasheet_meta = compare_model_datasheet(baseline, None, None)
        findings.extend(ModelFinding(item.severity, item.code, item.message) for item in ds_findings)
    report = ModelCheckReport(
        part=part, model_name=name,
        state='error' if any(f.severity == 'error' for f in findings)
        else 'warning' if any(f.severity == 'warning' for f in findings) else 'ok',
        model_bounds=None, placed_bounds=None, footprint_bounds=_footprint_bounds(component),
        nominal=None, findings=tuple(_ordered(findings)), datasheet=datasheet_meta)
    return report


def _ordered(findings):
    rank = {'error': 0, 'warning': 1, 'info': 2}
    return sorted(findings, key=lambda item: rank.get(item.severity, 3))

"""Split a single-unit official symbol into editable multi-unit symbols."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, ROUND_CEILING
import json
import re
from xml.sax.saxutils import escape

from lcsc3d.core.app_logging import log_event, record_error, safe_part
from lcsc3d.core.app_paths import data_directory
from lcsc3d.core.file_io import atomic_write
from lcsc3d.domain import D
from lcsc3d.eda.eda_ir import Graphic, Pin, Point, Stroke, SymbolUnit

PITCH = D('2.54')
PIN_LENGTH = D('2.54')
EASYEDA_UNIT = D('0.254')
CONFIG_FILE = 'symbol-splits.json'
CLOCK_GROUP = '时钟'
POWER_GROUP = '电源'
SYSTEM_GROUP = '系统'
OTHER_GROUP = '其他'


def natural_key(value):
    return tuple(int(part) if part.isdigit() else part.casefold() for part in re.split(r'(\d+)', str(value)))


def function_group_name(pin_name):
    name = str(pin_name or '').strip().upper()
    if not name:
        return OTHER_GROUP
    if 'OSC' in name or 'XTAL' in name or re.match(r'^(XIN|XOUT|CLK|MCLK|SCLK|PLL)', name):
        return CLOCK_GROUP
    port = re.match(r'^(P[A-Z])\d', name)
    if port:
        return port.group(1)
    if re.match(r'^(VDD|VSS|VBAT|VCAP|VDDA|VSSA|VREF|VCC|GND|AVCC|DVCC|IOVDD|AGND|DGND)', name):
        return POWER_GROUP
    if re.match(r'^(NRST|NRSTB|BOOT\d*|PDR|RESET|RST|USB|33USB|NC)', name):
        return SYSTEM_GROUP
    prefix = re.match(r'^([A-Z][A-Z0-9]*?)(?=\d|[_\-\s]|$)', name)
    if prefix and len(prefix.group(1)) >= 2:
        return prefix.group(1)[:16]
    return OTHER_GROUP


def _group_order(name):
    return ({CLOCK_GROUP: 1000, POWER_GROUP: 1001, SYSTEM_GROUP: 1002,
             OTHER_GROUP: 1003}.get(name, 0), natural_key(name))


def symbol_pins(symbol):
    return [item for unit in symbol.units for item in unit.items if isinstance(item, Pin)]


def auto_groups(symbol):
    grouped = {}
    for pin in symbol_pins(symbol):
        label = function_group_name(pin.name)
        grouped.setdefault(label, []).append(str(pin.number))
    return [{'name': label, 'pins': sorted(grouped[label], key=natural_key)}
            for label in sorted(grouped, key=_group_order)]


def normalize_groups(symbol, groups):
    pins = symbol_pins(symbol)
    known = {str(pin.number) for pin in pins}
    result, seen = [], set()
    for entry in groups if isinstance(groups, list) else []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get('name') or '').strip()[:32] or f'单元 {len(result) + 1}'
        numbers = []
        for value in entry.get('pins') if isinstance(entry.get('pins'), list) else []:
            number = str(value)
            if number in known and number not in seen:
                numbers.append(number)
                seen.add(number)
        if numbers:
            result.append({'name': name, 'pins': numbers})
    if not result:
        return auto_groups(symbol)
    missing = [str(pin.number) for pin in pins if str(pin.number) not in seen]
    if missing:
        by_name = {group['name']: group for group in result}
        for pin in pins:
            number = str(pin.number)
            if number not in missing:
                continue
            label = function_group_name(pin.name)
            target = by_name.get(label)
            if target is None:
                target = {'name': label, 'pins': []}
                result.append(target)
                by_name[label] = target
            target['pins'].append(number)
    return result


def _config_path():
    return data_directory() / CONFIG_FILE


def _read_configs():
    path = _config_path()
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        record_error(exc, 'symbol_split.config_read_failed', level='WARNING')
        return {}
    parts = value.get('parts') if isinstance(value, dict) else None
    return parts if isinstance(parts, dict) else {}


def _entry_parts(entry):
    if isinstance(entry, dict):
        groups = entry.get('groups')
        pin_names = entry.get('pin_names')
    elif isinstance(entry, list):
        groups, pin_names = entry, {}
    else:
        groups, pin_names = None, {}
    groups = groups if isinstance(groups, list) else None
    names = {}
    if isinstance(pin_names, dict):
        for number, name in pin_names.items():
            text = str(name or '').strip()[:160]
            if str(number) and text:
                names[str(number)] = text
    return groups, names


def load_split_config(part):
    entry = _read_configs().get(str(part or '').strip().upper())
    return _entry_parts(entry)[0]


def load_pin_names(part):
    entry = _read_configs().get(str(part or '').strip().upper())
    return _entry_parts(entry)[1]


def save_split_config(part, groups, pin_names=None):
    part = str(part or '').strip().upper()
    if not part:
        raise ValueError('part is required')
    parts = dict(_read_configs())
    if pin_names is None:
        pin_names = _entry_parts(parts.get(part))[1]
    clean_names = {}
    if isinstance(pin_names, dict):
        for number, name in pin_names.items():
            text = str(name or '').strip()[:160]
            if str(number) and text:
                clean_names[str(number)] = text
    parts[part] = {'groups': groups, 'pin_names': clean_names}
    payload = json.dumps({'version': 1, 'parts': parts}, ensure_ascii=False, indent=2) + '\n'
    atomic_write(_config_path(), payload.encode('utf-8'))
    log_event('INFO', 'symbol_split.saved', part=safe_part(part), units=len(groups),
              pins=sum(len(group.get('pins') or []) for group in groups if isinstance(group, dict)),
              pin_names=len(clean_names))


def valid_pin_names(symbol, pin_names):
    if symbol is None or not isinstance(pin_names, dict):
        return {}
    result = {}
    for pin in symbol_pins(symbol):
        original = str(pin.name or '')
        number = str(pin.number)
        override = str(pin_names.get(number) or '').strip()[:160]
        if override and original and override != original and override.startswith(original):
            result[number] = override
    return result


def apply_pin_name_overrides(component, pin_names):
    if component is None or component.symbol is None:
        return component
    overrides = valid_pin_names(component.symbol, pin_names)
    if not overrides:
        return component
    changed = False
    units = []
    for unit in component.symbol.units:
        items = []
        for item in unit.items:
            if isinstance(item, Pin):
                override = overrides.get(str(item.number))
                if override and override != item.name:
                    item = replace(item, name=override)
                    changed = True
            items.append(item)
        units.append(replace(unit, items=tuple(items)))
    if not changed:
        return component
    return replace(component, symbol=replace(component.symbol, units=tuple(units)))


def split_groups_for(part, symbol):
    if symbol is None or len(symbol.units) != 1:
        return []
    saved = load_split_config(part)
    if saved is not None:
        normalized = normalize_groups(symbol, saved)
        if len(normalized) >= 2:
            return normalized
    return auto_groups(symbol)


def _frame_style(symbol):
    for item in symbol.units[0].items if symbol.units else ():
        if isinstance(item, Graphic) and item.kind == 'rect':
            return item.stroke, item.fill
    return Stroke(D('0.254'), '#880000'), 'none'


def _label_width(pin):
    if not pin.name_visible or not pin.name:
        return D('0')
    height = pin.name_style.height or D('2.822222222222222222222222222')
    factor = D('0.72') if pin.name_style.bold else D('0.68')
    return D(str(len(pin.name))) * height * factor + D('2.4')


def _body_width(left, right):
    left_width = max((_label_width(pin) for pin in left), default=D('0'))
    right_width = max((_label_width(pin) for pin in right), default=D('0'))
    raw = max(left_width + right_width + D('1.27'), D('12.7'))
    steps = (raw / PITCH).to_integral_value(rounding=ROUND_CEILING)
    return max(D('12.7'), steps * PITCH)


def _layout_unit(number, pins, stroke, fill):
    if not pins:
        return SymbolUnit(number, ())
    left_count = (len(pins) + 1) // 2
    left, right = pins[:left_count], pins[left_count:]
    rows = max(len(left), len(right))
    width = _body_width(left, right)
    height = max(D('5.08'), D(str(rows - 1)) * PITCH + D('5.08'))
    half_w, half_h = width / 2, height / 2
    items = [Graphic('rect', (Point(-half_w, -half_h),), Point(width, height),
                     stroke=stroke, fill=fill)]
    top = D(str(rows - 1)) * PITCH / 2
    for side, side_pins in (('left', left), ('right', right)):
        for index, pin in enumerate(side_pins):
            y = top - index * PITCH
            if side == 'left':
                connection = Point(-half_w - PIN_LENGTH, y)
                body = Point(-half_w, y)
                name_position = Point(-half_w + D('0.94'), y - D('1.016'))
                number_position = Point(-half_w - D('0.127'), y + D('0.254'))
            else:
                connection = Point(half_w + PIN_LENGTH, y)
                body = Point(half_w, y)
                name_position = Point(half_w - D('0.94'), y - D('1.016'))
                number_position = Point(half_w + D('0.127'), y + D('0.254'))
            items.append(replace(pin, connection=connection, body=body,
                                 name_position=name_position, number_position=number_position))
    return SymbolUnit(number, tuple(items))


def apply_symbol_split(component, groups=None):
    symbol = component.symbol
    if symbol is None or len(symbol.units) != 1:
        return component
    normalized = normalize_groups(symbol, groups) if groups is not None else auto_groups(symbol)
    if len(normalized) <= 1:
        return component
    pins = {str(pin.number): pin for pin in symbol_pins(symbol)}
    stroke, fill = _frame_style(symbol)
    units = tuple(_layout_unit(index, [pins[number] for number in group['pins'] if number in pins], stroke, fill)
                  for index, group in enumerate(normalized, 1))
    return replace(component, symbol=replace(symbol, units=units))


def split_groups_for_component(part, component):
    groups = split_groups_for(part, component.symbol if component is not None else None)
    if not groups or len(groups) <= 1:
        return []
    return groups


def _svg_color(value, fallback='#000000'):
    text = str(value or '').strip()
    return text if re.match(r'^#[0-9a-fA-F]{3,8}$', text) else fallback


def _svg_number(value):
    rounded = round(float(value), 4)
    return ('0' if rounded == 0 else f'{rounded:.4f}').rstrip('0').rstrip('.')


def _text_attr(value, fallback=''):
    return escape(str(value or fallback), {'"': '&quot;'})


def _unit_svg(unit):
    pins = [item for item in unit.items if isinstance(item, Pin)]
    frame = next((item for item in unit.items if isinstance(item, Graphic) and item.kind == 'rect'), None)
    xs, ys = [], []
    for pin in pins:
        xs.extend((pin.connection.x, pin.body.x))
        ys.extend((pin.connection.y, pin.body.y))
    if frame is not None:
        x0, y0 = frame.points[0].x, frame.points[0].y
        xs.extend((x0, x0 + frame.size.x))
        ys.extend((y0, y0 + frame.size.y))
    if not xs:
        return b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>'
    pad = D('3.81')
    min_x, max_x = min(xs) - pad, max(xs) + pad
    min_y, max_y = min(ys) - pad, max(ys) + pad
    width = (max_x - min_x) / EASYEDA_UNIT
    height = (max_y - min_y) / EASYEDA_UNIT
    width_text, height_text = _svg_number(width), _svg_number(height)

    def sx(value):
        return _svg_number((value - min_x) / EASYEDA_UNIT)

    def sy(value):
        return _svg_number((max_y - value) / EASYEDA_UNIT)

    def length(value):
        return _svg_number(value / EASYEDA_UNIT)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_text}" height="{height_text}" '
        f'viewBox="0 0 {width_text} {height_text}">',
        '<style type="text/css">path, polyline, polygon {stroke-linejoin:round;} '
        'rect, circle, ellipse, polyline, line, polygon, path {shape-rendering:crispEdges;}</style>',
        f'<rect x="0" y="0" width="{width_text}" height="{height_text}" fill="#FFFFFF" stroke="none"/>',
    ]
    for index, pin in enumerate(pins, 1):
        color = _svg_color(pin.color, '#880000')
        conn_x, conn_y = sx(pin.connection.x), sy(pin.connection.y)
        body_x, body_y = sx(pin.body.x), sy(pin.body.y)
        left = pin.connection.x < pin.body.x
        rotation = '180' if left else '0'
        group_id = f'pin_{escape(str(pin.number or index))}'
        number_text = escape(str(pin.number or ''))
        parts.append(
            f'<g c_partid="part_pin" c_etype="pinpart" c_shapetype="group" c_show="show" c_elec="0" '
            f'c_spicepin="{number_text}" c_origin="{conn_x},{conn_y}" id="{group_id}" c_rotation="{rotation}">')
        parts.append(f'<circle c_pindot="true" class="pindot" cx="{conn_x}" cy="{conn_y}" r="2" '
                     'fill="#4F4F4F" stroke="none"/>')
        parts.append(f'<path d="M {conn_x} {conn_y} L {body_x} {body_y}" fill="none" '
                     f'stroke="{color}" stroke-width="1"/>')
        if pin.name_visible and pin.name:
            name_x, name_y = sx(pin.name_position.x), sy(pin.name_position.y)
            name_anchor = 'start' if left else 'end'
            parts.append(
                f'<text x="{name_x}" y="{name_y}" font-family="{_text_attr(pin.name_style.family, "Verdana")}" '
                f'font-size="{length(pin.name_style.height)}" '
                f'fill="{_svg_color(pin.name_style.color, color)}" text-anchor="{name_anchor}">'
                f'{escape(str(pin.name))}</text>')
        if pin.number_visible and pin.number:
            number_x, number_y = sx(pin.number_position.x), sy(pin.number_position.y)
            number_anchor = 'end' if left else 'start'
            parts.append(
                f'<text x="{number_x}" y="{number_y}" font-family="{_text_attr(pin.number_style.family, "Verdana")}" '
                f'font-size="{length(pin.number_style.height)}" '
                f'fill="{_svg_color(pin.number_style.color, color)}" text-anchor="{number_anchor}">'
                f'{escape(str(pin.number))}</text>')
        bubble_x = _svg_number(float(body_x) + (-3 if left else 3))
        parts.append(f'<circle cx="{bubble_x}" cy="{body_y}" r="3" stroke="{color}" fill="none" '
                     f'stroke-width="1" display="{"inline" if pin.inverted else "none"}"/>')
        clock_tip = _svg_number(float(body_x) + (3 if left else -3))
        parts.append(f'<path d="M {body_x} {_svg_number(float(body_y) - 3)} L {clock_tip} {body_y} '
                     f'L {body_x} {_svg_number(float(body_y) + 3)}" fill="none" stroke="{color}" '
                     f'stroke-width="1" display="{"inline" if pin.clock else "none"}"/>')
        parts.append('</g>')
    if frame is not None:
        x0, y0 = frame.points[0].x, frame.points[0].y
        stroke = _svg_color(frame.stroke.color, '#880000')
        fill = _svg_color(frame.fill, 'none') if str(frame.fill).lower() != 'none' and str(frame.fill).strip() else 'none'
        parts.append(
            f'<rect id="body" x="{sx(x0)}" y="{sy(y0 + frame.size.y)}" rx="2" ry="2" '
            f'width="{length(frame.size.x)}" height="{length(frame.size.y)}" stroke="{stroke}" '
            f'stroke-width="1" fill="{fill}" c_shapetype="line"/>')
    parts.append('</svg>')
    return ''.join(parts).encode('utf-8')


def single_symbol_preview(component):
    if component is None or component.symbol is None or len(component.symbol.units) != 1:
        return None
    unit = component.symbol.units[0]
    return sum(isinstance(item, Pin) for item in unit.items), _unit_svg(unit)


def split_preview_symbols(component, groups=None):
    if component is None or component.symbol is None or len(component.symbol.units) != 1:
        return []
    split = apply_symbol_split(component, groups)
    if split.symbol is component.symbol or len(split.symbol.units) <= 1:
        return []
    normalized = normalize_groups(component.symbol, groups) if groups is not None else auto_groups(component.symbol)
    names = [group['name'] for group in normalized]
    return [(names[index - 1] if index - 1 < len(names) else f'单元 {index}',
             sum(isinstance(item, Pin) for item in unit.items), _unit_svg(unit))
            for index, unit in enumerate(split.symbol.units, 1)]

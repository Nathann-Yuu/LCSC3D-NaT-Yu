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


def load_split_config(part):
    entry = _read_configs().get(str(part or '').strip().upper())
    groups = entry.get('groups') if isinstance(entry, dict) else entry
    return groups if isinstance(groups, list) else None


def save_split_config(part, groups):
    part = str(part or '').strip().upper()
    if not part:
        raise ValueError('part is required')
    parts = dict(_read_configs())
    parts[part] = {'groups': groups}
    payload = json.dumps({'version': 1, 'parts': parts}, ensure_ascii=False, indent=2) + '\n'
    atomic_write(_config_path(), payload.encode('utf-8'))
    log_event('INFO', 'symbol_split.saved', part=safe_part(part), units=len(groups),
              pins=sum(len(group.get('pins') or []) for group in groups if isinstance(group, dict)))


def split_groups_for(part, symbol):
    if symbol is None or len(symbol.units) != 1:
        return []
    saved = load_split_config(part)
    return normalize_groups(symbol, saved) if saved is not None else auto_groups(symbol)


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
                name_position = Point(-half_w + D('0.8'), y - D('0.8'))
                number_position = Point(-half_w - D('1.4'), y + D('0.8'))
            else:
                connection = Point(half_w + PIN_LENGTH, y)
                body = Point(half_w, y)
                name_position = Point(half_w - D('0.8'), y - D('0.8'))
                number_position = Point(half_w + D('1.4'), y + D('0.8'))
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


def _unit_svg(unit):
    pins = [item for unit_item in (unit.items,) for item in unit_item if isinstance(item, Pin)]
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
    pad = D('2.54')
    min_x, max_x = min(xs) - pad, max(xs) + pad
    min_y, max_y = min(ys) - pad, max(ys) + pad
    width, height = max_x - min_x, max_y - min_y
    def sx(v):
        return _svg_number(v - min_x)
    def sy(v):
        return _svg_number(max_y - v)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_svg_number(width)} {_svg_number(height)}">']
    if frame is not None:
        x = sx(frame.points[0].x)
        y = sy(frame.points[0].y + frame.size.y)
        stroke = _svg_color(frame.stroke.color, '#880000')
        fill = _svg_color(frame.fill, 'none') if str(frame.fill).lower() != 'none' else 'none'
        parts.append(f'<rect x="{x}" y="{y}" width="{_svg_number(frame.size.x)}" height="{_svg_number(frame.size.y)}" '
                     f'fill="{fill}" stroke="{stroke}" stroke-width="{_svg_number(frame.stroke.width)}"/>')
    for pin in pins:
        color = _svg_color(pin.color)
        stroke_width = _svg_number(pin.name_style.height * D('0.1'))
        parts.append(f'<line x1="{sx(pin.connection.x)}" y1="{sy(pin.connection.y)}" '
                     f'x2="{sx(pin.body.x)}" y2="{sy(pin.body.y)}" stroke="{color}" '
                     f'stroke-width="{stroke_width}" stroke-linecap="round"/>')
        if pin.name_visible and pin.name:
            anchor = 'start' if pin.name_position.x < 0 else 'end'
            parts.append(f'<text x="{sx(pin.name_position.x)}" y="{sy(pin.name_position.y)}" '
                         f'font-family="{escape(pin.name_style.family or "Verdana")}" '
                         f'font-size="{_svg_number(pin.name_style.height)}" fill="{_svg_color(pin.name_style.color, color)}" '
                         f'text-anchor="{anchor}" dominant-baseline="middle">{escape(pin.name)}</text>')
        if pin.number_visible and pin.number:
            anchor = 'end' if pin.number_position.x < 0 else 'start'
            parts.append(f'<text x="{sx(pin.number_position.x)}" y="{sy(pin.number_position.y)}" '
                         f'font-family="{escape(pin.number_style.family or "Verdana")}" '
                         f'font-size="{_svg_number(pin.number_style.height)}" fill="{_svg_color(pin.number_style.color, color)}" '
                         f'text-anchor="{anchor}" dominant-baseline="middle">{escape(pin.number)}</text>')
    parts.append('</svg>')
    return ''.join(parts).encode('utf-8')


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


def relayout_units_for_groups(component, groups):
    """Return a component whose symbol units follow edited groups."""
    return apply_symbol_split(component, groups)
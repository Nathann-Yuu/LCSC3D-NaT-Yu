"""Read-only merged symbol / footprint / 3D view with cross-linked pin selection."""
from __future__ import annotations

import copy
import json
import math
import re
import threading
import time
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from PySide6.QtCore import (QEasingCurve, QByteArray, QPointF, QRectF, Qt, QThread, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QHBoxLayout, QPushButton, QSizePolicy, QSplitter,
                               QStackedWidget, QVBoxLayout, QWidget)

from lcsc3d.core.app_logging import (contextual, current_context, log_context,
                                    log_event, log_script_error, new_context,
                                    record_error, safe_part)
from lcsc3d.core.assets import RESOURCE_ROOT
from lcsc3d.core.errors import Cancelled
from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.eda.eda_ir import Pad, Pin
from lcsc3d.eda.easyeda_import import parse_component
from lcsc3d.models.model3d import model_reference, read_obj
from lcsc3d.services.backend import NetworkApi
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.ui.library_preview import (LibraryPreview, VectorPreview, apply_split_symbol_preview,
                                       build_library_preview)
from lcsc3d.ui.localized_widgets import QComboBox, QDialog, QLabel, QPushButton
from lcsc3d.ui.ui_components import StableSplitterHandle, surface
from lcsc3d.ui.webview_host import WebViewPage, WebViewProfile, WebViewWidget, webview_available

SYMBOL_BACKGROUND = '#ffffff'
FOOTPRINT_BACKGROUND = '#000000'
SELECTION_COLOR = '#00A651'
_TRACK_DURATION_MS = 280
_PULSE_DURATION = 0.95
_TRACK_TARGET_PX = {'symbol': 44.0, 'footprint': 68.0}
_GEOMETRY_MARGIN = 0.2
_MAX_PIN_LABEL = 24
SVG_NAMESPACE = 'http://www.w3.org/2000/svg'
ET.register_namespace('', SVG_NAMESPACE)
ET.register_namespace('xlink', 'http://www.w3.org/1999/xlink')


def _local(tag):
    return str(tag).rsplit('}', 1)[-1]


def _float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _view_box(root):
    raw = root.get('viewBox')
    if isinstance(raw, str):
        parts = raw.replace(',', ' ').split()
        if len(parts) == 4:
            try:
                values = [float(part) for part in parts]
                if values[2] > 0 and values[3] > 0:
                    return QRectF(*values)
            except ValueError:
                pass
    def dimension(value):
        match = re.match(r'\s*([0-9]+(?:\.[0-9]+)?)', str(value or ''))
        return float(match.group(1)) if match else 0.0
    width, height = dimension(root.get('width')), dimension(root.get('height'))
    if width > 0 and height > 0:
        return QRectF(0, 0, width, height)
    return QRectF(0, 0, 100, 100)


def _parse_declarations(text):
    props = []
    for declaration in str(text).split(';'):
        if ':' not in declaration:
            continue
        key, value = declaration.split(':', 1)
        key, value = key.strip().lower(), value.strip()
        if key and value:
            props.append((key, value))
    return props


def _extract_styles(root):
    layer_rules, pad_rules = {}, {}
    hole_circle, hole_polyline = None, None
    for parent in list(root.iter()):
        for child in list(parent):
            if _local(child.tag).lower() != 'style':
                continue
            body = ''.join(child.itertext())
            parent.remove(child)
            for match in re.finditer(
                    r'\*\s*\[\s*layerid\s*=\s*["\']([^"\']+)["\']\s*\]\s*\{([^}]*)\}',
                    body):
                props = [(key, value) for key, value in _parse_declarations(match.group(2))
                         if key in ('stroke', 'fill', 'stroke-opacity', 'fill-opacity',
                                    'stroke-width', 'stroke-dasharray')]
                if props:
                    layer_rules.setdefault(match.group(1), []).extend(props)
            for match in re.finditer(
                    r'g\s*\[\s*c_partid\s*=\s*["\']part_pad["\']\s*\]\s*'
                    r'\[\s*layerid\s*=\s*["\']([^"\']+)["\']\s*\]\s*'
                    r'(ellipse|polygon|polyline|circle)\s*'
                    r'(?::\s*not\s*\(\s*\[\s*c_padid\s*\]\s*\))?\s*\{([^}]*)\}',
                    body):
                props = [(key, value) for key, value in _parse_declarations(match.group(3))
                         if key in ('fill', 'stroke', 'fill-opacity', 'stroke-opacity', 'stroke-width')]
                if props:
                    pad_rules.setdefault((match.group(1), match.group(2).lower()), []).extend(props)
            for match in re.finditer(
                    r'(circle|polyline)\s*\[\s*c_padhole\s*\]\s*\{([^}]*)\}', body):
                declarations = dict(_parse_declarations(match.group(2)))
                if match.group(1) == 'circle' and 'fill' in declarations:
                    hole_circle = declarations['fill']
                if match.group(1) == 'polyline' and 'stroke' in declarations:
                    hole_polyline = declarations['stroke']
    return layer_rules, pad_rules, hole_circle, hole_polyline


def _sanitize_geometry(root):
    for parent in list(root.iter()):
        for child in list(parent):
            tag = _local(child.tag).lower()
            invalid = False
            if tag == 'ellipse':
                attributes = ('rx', 'ry')
            elif tag == 'circle':
                attributes = ('r',)
            elif tag in ('rect', 'image', 'use'):
                attributes = ('width', 'height')
            else:
                continue
            for attribute in attributes:
                value = child.get(attribute)
                if value is None:
                    continue
                try:
                    if float(value) < 0:
                        invalid = True
                        break
                except ValueError:
                    invalid = True
                    break
            if invalid:
                parent.remove(child)


def _style_tree(root, kind):
    layer_rules, pad_rules, hole_circle, hole_polyline = _extract_styles(root)
    _sanitize_geometry(root)
    if kind != 'footprint':
        return

    def visit(node, pad_layer=None):
        tag = _local(node.tag).lower()
        layer = node.get('layerid')
        node_pad_layer = pad_layer
        if node.get('c_partid') == 'part_pad' and layer:
            node_pad_layer = layer
        if layer is not None and layer in layer_rules:
            for key, value in layer_rules[layer]:
                if node.get(key) is None:
                    node.set(key, value)
        if node_pad_layer is not None and node.get('c_padid') is None:
            for key, value in pad_rules.get((node_pad_layer, tag), ()):
                node.set(key, value)
        if tag == 'circle' and node.get('c_padhole') is not None and hole_circle:
            node.set('fill', hole_circle)
        if tag == 'polyline' and node.get('c_padhole') is not None and hole_polyline:
            node.set('stroke', hole_polyline)
        for child in list(node):
            visit(child, node_pad_layer)

    visit(root)


def _add_pad_numbers(root):
    """Overlay numbered pad labels, matching the separate WebView2 preview."""
    labels = ET.SubElement(root, f'{{{SVG_NAMESPACE}}}g',
                           {'data-pad-numbers': 'true', 'pointer-events': 'none'})
    for node in list(root.iter()):
        if node.get('c_partid') != 'part_pad':
            continue
        number = str(node.get('number') or '').strip()
        if not number:
            continue
        if any(_local(child.tag).lower() == 'text' for child in node.iter()):
            continue
        origin = str(node.get('c_origin') or '').replace(',', ' ').split()
        try:
            x, y = float(origin[0]), float(origin[1])
        except (IndexError, ValueError):
            continue
        # QtSvg treats fractional font-size below 1 as pixel size 0 and floods warnings.
        font_size = 1.0
        attrs = {
            'x': f'{x:.4f}',
            'y': f'{y + font_size * 0.35:.4f}',
            'text-anchor': 'middle',
            'font-family': 'Consolas',
            'font-size': f'{font_size:.4f}',
            'fill': '#FFFFFF',
            'stroke': '#000000',
            'stroke-width': '0.02',
        }
        text = ET.SubElement(labels, f'{{{SVG_NAMESPACE}}}text', attrs)
        text.text = number
    if len(labels) == 0:
        root.remove(labels)


def _svg_bytes(root):
    return ET.tostring(root, encoding='utf-8', xml_declaration=False)


@dataclass(frozen=True)
class SvgHotspot:
    number: str
    bounds: QRectF
    name: str = ''
    element_id: str = ''
    hit_bounds: QRectF | None = None


@dataclass(frozen=True)
class SvgScene:
    renderer: QSvgRenderer
    viewbox: QRectF
    hotspots: dict[str, SvgHotspot]
    order: tuple[str, ...] = ()
    root: object = field(default=None, repr=False)

    def name(self, number):
        item = self.hotspots.get(str(number))
        return item.name if item is not None else ''


def _pin_texts(node):
    texts = []
    for child in node.iter():
        if _local(child.tag) == 'text':
            value = ''.join(child.itertext()).strip()
            if value:
                texts.append(value)
    return texts


def _valid_bounds(bounds, viewbox):
    return (not bounds.isEmpty() and bounds.width() > 0 and bounds.height() > 0
            and bounds.width() < viewbox.width() * 0.92
            and bounds.height() < viewbox.height() * 0.92
            and bounds.intersects(viewbox))


def _fallback_bounds(node, viewbox):
    raw = str(node.get('c_origin') or '').replace(',', ' ').split()
    try:
        cx, cy = float(raw[0]), float(raw[1])
    except (IndexError, ValueError):
        return QRectF()
    size = max(4.0, min(viewbox.width(), viewbox.height()) * 0.04)
    return QRectF(cx - size, cy - size, size * 2, size * 2)


def _element_id(node, prefix, index):
    identity = node.get('id')
    if not identity:
        identity = f'__lcsc_{prefix}_{index}'
        node.set('id', identity)
    return identity


def _pin_anchor_bounds(children, renderer, viewbox):
    """Bounds of a pin's drawn line/dot, excluding name text inside the body."""
    graphics = QRectF()
    for child, child_id in children:
        tag = _local(child.tag).lower()
        if tag in ('text', 'tspan', 'title', 'desc'):
            continue
        if child.get('display') == 'none' or child.get('visibility') == 'hidden':
            continue
        if tag not in ('path', 'line', 'polyline', 'polygon', 'rect', 'circle', 'ellipse'):
            continue
        bounds = renderer.boundsOnElement(child_id)
        if bounds.isEmpty():
            continue
        graphics = bounds if graphics.isEmpty() else graphics.united(bounds)
    if graphics.isEmpty():
        return graphics
    # Ensure thin pin lines remain visible enough for a lock-on box.
    minimum = max(viewbox.width(), viewbox.height()) * 0.035
    center = graphics.center()
    if graphics.width() < minimum:
        graphics.setLeft(center.x() - minimum / 2)
        graphics.setRight(center.x() + minimum / 2)
    if graphics.height() < minimum:
        graphics.setTop(center.y() - minimum / 2)
        graphics.setBottom(center.y() + minimum / 2)
    return graphics


def prepare_svg(svg_bytes, kind):
    """Build a QtSvg renderer and pin/pad hotspots from an official SVG."""
    if isinstance(svg_bytes, str):
        svg_bytes = svg_bytes.encode('utf-8')
    if not isinstance(svg_bytes, (bytes, bytearray)) or not bytes(svg_bytes).strip():
        raise ValueError('empty SVG')
    root = ET.fromstring(bytes(svg_bytes))
    if _local(root.tag) != 'svg':
        raise ValueError('document is not SVG')
    viewbox = _view_box(root)
    _style_tree(root, kind)
    if kind == 'footprint':
        _add_pad_numbers(root)
    # QSvgRenderer snapshots the XML at construction, so assign stable element
    # IDs before building the renderer used to query element bounds.
    pin_children = {}
    for index, node in enumerate(root.iter()):
        if node.get('c_partid') == 'part_pin' and kind == 'symbol':
            _element_id(node, 'pin', index)
            pin_children[index] = [
                (child, _element_id(child, f'pin{index}_{child_index}', child_index))
                for child_index, child in enumerate(list(node))]
        elif node.get('c_partid') == 'part_pad' and kind == 'footprint':
            _element_id(node, 'pad', index)
    renderer = QSvgRenderer(QByteArray(_svg_bytes(root)))
    if not renderer.isValid():
        raise ValueError('SVG renderer is invalid')
    hotspots = {}
    order = []
    if kind == 'symbol':
        for index, node in enumerate(root.iter()):
            if node.get('c_partid') != 'part_pin':
                continue
            texts = _pin_texts(node)
            number = str(node.get('c_spicepin') or '').strip()
            if not number:
                number = texts[-1] if texts else ''
            if not number:
                continue
            name = texts[0] if texts and texts[0] != number else ''
            if name == number:
                name = ''
            element_id = _element_id(node, 'pin', index)
            full_bounds = renderer.boundsOnElement(element_id)
            if not _valid_bounds(full_bounds, viewbox):
                full_bounds = _fallback_bounds(node, viewbox)
            if full_bounds.isEmpty():
                continue
            bounds = _pin_anchor_bounds(pin_children.get(index, ()), renderer, viewbox)
            if not _valid_bounds(bounds, viewbox):
                bounds = full_bounds
            if number not in hotspots:
                order.append(number)
            hotspots[number] = SvgHotspot(number, bounds, name, element_id, full_bounds)
    else:
        for index, node in enumerate(root.iter()):
            if node.get('c_partid') != 'part_pad':
                continue
            number = str(node.get('number') or '').strip()
            if not number:
                continue
            width = _float(node.get('c_width'))
            height = _float(node.get('c_height'))
            raw_origin = str(node.get('c_origin') or '').replace(',', ' ').split()
            try:
                cx, cy = float(raw_origin[0]), float(raw_origin[1])
            except (IndexError, ValueError):
                cx = cy = None
            bounds = QRectF()
            if cx is not None and width > 0 and height > 0:
                half_w = (width + _GEOMETRY_MARGIN * 2) / 2
                half_h = (height + _GEOMETRY_MARGIN * 2) / 2
                angle = math.radians(_float(node.get('c_rotation')))
                cos_a, sin_a = abs(math.cos(angle)), abs(math.sin(angle))
                box_w = 2 * (half_w * cos_a + half_h * sin_a)
                box_h = 2 * (half_w * sin_a + half_h * cos_a)
                bounds = QRectF(cx - box_w / 2, cy - box_h / 2, box_w, box_h)
            element_id = _element_id(node, 'pad', index)
            if not _valid_bounds(bounds, viewbox):
                candidate = renderer.boundsOnElement(element_id)
                bounds = candidate if _valid_bounds(candidate, viewbox) else QRectF()
            if bounds.isEmpty():
                continue
            if number not in hotspots:
                order.append(number)
            hotspots[number] = SvgHotspot(number, bounds, '', element_id)
    return SvgScene(renderer, viewbox, hotspots, tuple(order), root)


def _find_element(root, element_id):
    for node in root.iter():
        if node.get('id') == element_id:
            return node
    return None


def _highlight_pin(node, color):
    for element in node.iter():
        if element is node:
            continue
        if element.get('display') == 'none' or element.get('visibility') == 'hidden':
            continue
        tag = _local(element.tag).lower()
        if tag == 'text':
            element.set('fill', color)
            element.set('fill-opacity', '1')
            continue
        if tag not in ('path', 'rect', 'circle', 'ellipse', 'polygon', 'polyline', 'line'):
            continue
        fill, stroke = element.get('fill'), element.get('stroke')
        if fill is not None and fill.lower() != 'none':
            element.set('fill', color)
            element.set('fill-opacity', '1')
        if stroke is not None and stroke.lower() != 'none':
            element.set('stroke', color)
            element.set('stroke-opacity', '1')
        if fill is None and stroke is None:
            if tag in ('circle', 'rect', 'ellipse', 'polygon'):
                element.set('fill', color)
                element.set('fill-opacity', '1')
            else:
                element.set('stroke', color)
                element.set('stroke-opacity', '1')


def _highlight_pad(node, color):
    children = [child for child in node if _local(child.tag).lower()
                in ('path', 'rect', 'circle', 'ellipse', 'polygon', 'polyline', 'line')
                and child.get('c_padhole') is None]
    own = [child for child in children if child.get('layerid') is None]
    if not own:
        layer = node.get('layerid')
        own = [child for child in children if layer is not None and child.get('layerid') == layer]
    if not own:
        own = children
    for element in own:
        tag = _local(element.tag).lower()
        if tag in ('ellipse', 'circle', 'rect', 'polygon'):
            element.set('fill', color)
            element.set('fill-opacity', '1')
            if 'stroke' in element.attrib and element.get('stroke', '').lower() != 'none':
                element.set('stroke', color)
                element.set('stroke-opacity', '1')
        else:
            stroke = element.get('stroke')
            if stroke is None or stroke.lower() != 'none':
                element.set('stroke', color)
                element.set('stroke-opacity', '1')
            fill = element.get('fill')
            if fill is not None and fill.lower() != 'none':
                element.set('fill', color)
                element.set('fill-opacity', '1')
    for element in node.iter():
        if element is node or element.get('c_padhole') is None:
            continue
        element.set('fill-opacity', '1')
        element.set('stroke-opacity', '1')


def selection_renderer(scene, kind, number):
    """Clone the styled SVG and recolor the real pin/pad element for selection."""
    if scene is None or scene.root is None:
        return None
    hotspot = scene.hotspots.get(str(number))
    if hotspot is None or not hotspot.element_id:
        return None
    color = SELECTION_COLOR
    root = copy.deepcopy(scene.root)
    target = _find_element(root, hotspot.element_id)
    if target is None:
        return None
    if kind == 'footprint':
        _highlight_pad(target, color)
    else:
        _highlight_pin(target, color)
    renderer = QSvgRenderer(QByteArray(_svg_bytes(root)))
    return renderer if renderer.isValid() else None


class MergedSvgPanel(QWidget):
    """Interactive QtSvg canvas that highlights and reports selected pins/pads."""
    pinClicked = Signal(str)

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind = 'footprint' if kind == 'footprint' else 'symbol'
        self.background = FOOTPRINT_BACKGROUND if self.kind == 'footprint' else SYMBOL_BACKGROUND
        self.document = None
        self.scene = None
        self.message = ''
        self.selected_number = ''
        self.hovered_number = ''
        self._selected_renderer = None
        self._selected_renderer_for = ''
        self.zoom = 1.0
        self.pan = QPointF(0.0, 0.0)
        self._track_animation = None
        self._track_pulse = False
        self._track_start_zoom = 1.0
        self._track_end_zoom = 1.0
        self._track_start_pan = QPointF(0.0, 0.0)
        self._track_end_pan = QPointF(0.0, 0.0)
        self._pulse_started = None
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(16)
        self._pulse_timer.timeout.connect(self._pulse_tick)
        self._press = None
        self._press_button = None
        self._drag_moved = False
        self._last = QPointF()
        self.setMouseTracking(True)
        self.setMinimumSize(240, 260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName(ui_text('符号' if self.kind == 'symbol' else '封装'))
        theme_manager().changed.connect(self._theme_changed)

    def _theme_changed(self):
        self.update()

    def set_document(self, document, error=''):
        self._stop_tracking_animation()
        self._stop_pulse()
        self.document = document if isinstance(document, VectorPreview) else None
        self.selected_number = ''
        self.hovered_number = ''
        self._selected_renderer = None
        self._selected_renderer_for = ''
        self.zoom = 1.0
        self.pan = QPointF(0.0, 0.0)
        self.message = ''
        self.scene = None
        if error or self.document is None or self.document.error or not self.document.svg:
            self.message = error or (self.document.error if self.document is not None else '')
            if not self.message:
                self.message = ui_text('此器件预览暂不可用')
            self.setAccessibleName(ui_text('符号' if self.kind == 'symbol' else '封装'))
            self.update()
            return False
        try:
            self.scene = prepare_svg(self.document.svg, self.kind)
        except (ValueError, ET.ParseError) as exc:
            record_error(exc, 'merged_view.svg_parse_failed', viewer=self.kind)
            self.message = ui_message('官方{0} SVG 无法显示', ui_text('符号' if self.kind == 'symbol' else '封装'))
            self.update()
            return False
        self.update()
        return True

    def clear(self, message=''):
        self._stop_tracking_animation()
        self._stop_pulse()
        self.document = None
        self.scene = None
        self.selected_number = ''
        self.hovered_number = ''
        self._selected_renderer = None
        self._selected_renderer_for = ''
        self.message = message
        self.update()

    def set_selected(self, number):
        value = '' if number is None else str(number).strip()
        if value and self.scene is not None and value not in self.scene.hotspots:
            value = ''
        if value != self.selected_number:
            self._stop_tracking_animation()
            self._stop_pulse()
            self.selected_number = value
            self._refresh_selection_renderer()
            self.update()

    def _refresh_selection_renderer(self):
        if not self.selected_number or self.scene is None:
            self._selected_renderer = None
            self._selected_renderer_for = ''
            return
        if self.selected_number == self._selected_renderer_for:
            return
        self._selected_renderer = None
        self._selected_renderer_for = ''
        try:
            renderer = selection_renderer(self.scene, self.kind, self.selected_number)
        except (ValueError, ET.ParseError) as exc:
            record_error(exc, 'merged_view.selection_style_failed', viewer=self.kind)
            return
        if renderer is not None:
            self._selected_renderer = renderer
            self._selected_renderer_for = self.selected_number

    def reset_view(self):
        self._stop_tracking_animation()
        self._stop_pulse()
        self.zoom = 1.0
        self.pan = QPointF(0.0, 0.0)
        self.update()

    def zoom_by(self, factor):
        self._stop_tracking_animation()
        self.zoom = min(12.0, max(0.4, self.zoom * factor))
        self.update()

    def _stop_tracking_animation(self):
        animation = self._track_animation
        self._track_animation = None
        if animation is not None:
            try:
                animation.stop()
                animation.deleteLater()
            except RuntimeError:
                pass

    def _stop_pulse(self):
        self._pulse_started = None
        if self._pulse_timer.isActive():
            self._pulse_timer.stop()

    def _start_pulse(self):
        self._pulse_started = time.monotonic()
        if not self._pulse_timer.isActive():
            self._pulse_timer.start()
        self.update()

    def _pulse_tick(self):
        if self._pulse_started is None or time.monotonic() - self._pulse_started >= _PULSE_DURATION:
            self._stop_pulse()
        self.update()

    def tracking_pulse_active(self):
        return (self._pulse_started is not None
                and time.monotonic() - self._pulse_started < _PULSE_DURATION)

    def locate_hotspot(self, number, *, pulse=True):
        if self.scene is None or self.width() <= 0 or self.height() <= 0:
            return False
        value = str(number)
        hotspot = self.scene.hotspots.get(value)
        if hotspot is None:
            return False
        viewbox = self.scene.viewbox
        if viewbox.width() <= 0 or viewbox.height() <= 0:
            return False
        margin = 16.0
        available_w = max(1.0, self.width() - margin * 2)
        available_h = max(1.0, self.height() - margin * 2)
        base_scale = min(available_w / viewbox.width(), available_h / viewbox.height())
        bounds = hotspot.bounds
        short_side = min(bounds.width(), bounds.height())
        desired_zoom = self.zoom
        if short_side > 0:
            current_px = short_side * base_scale * self.zoom
            target_px = _TRACK_TARGET_PX['footprint' if self.kind == 'footprint' else 'symbol']
            if current_px < target_px:
                desired_zoom = min(12.0, max(0.4, target_px / (short_side * base_scale)))
        scale = base_scale * desired_zoom
        center = bounds.center()
        end_pan = QPointF((viewbox.center().x() - center.x()) * scale,
                          (viewbox.center().y() - center.y()) * scale)
        start_zoom, start_pan = self.zoom, QPointF(self.pan)
        self._stop_tracking_animation()
        self._stop_pulse()
        self._track_pulse = bool(pulse)
        self._track_start_zoom, self._track_end_zoom = start_zoom, desired_zoom
        self._track_start_pan, self._track_end_pan = start_pan, end_pan
        if (abs(desired_zoom - start_zoom) < 1e-3
                and abs(end_pan.x() - start_pan.x()) < 0.5
                and abs(end_pan.y() - start_pan.y()) < 0.5):
            self.zoom, self.pan = desired_zoom, end_pan
            self.update()
            if self._track_pulse:
                self._start_pulse()
            return True
        animation = QVariantAnimation(self)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setDuration(_TRACK_DURATION_MS)
        animation.setEasingCurve(QEasingCurve(QEasingCurve.OutCubic))
        animation.valueChanged.connect(lambda value, a=animation: self._track_tick(a, float(value)))
        animation.finished.connect(lambda a=animation: self._track_finished(a))
        self._track_animation = animation
        animation.start()
        return True

    def _track_tick(self, animation, progress):
        if animation is not self._track_animation:
            return
        self.zoom = self._track_start_zoom + (self._track_end_zoom - self._track_start_zoom) * progress
        self.pan = QPointF(
            self._track_start_pan.x() + (self._track_end_pan.x() - self._track_start_pan.x()) * progress,
            self._track_start_pan.y() + (self._track_end_pan.y() - self._track_start_pan.y()) * progress)
        self.update()

    def _track_finished(self, animation):
        if animation is not self._track_animation:
            return
        self._track_animation = None
        self.zoom, self.pan = self._track_end_zoom, QPointF(self._track_end_pan)
        try:
            animation.deleteLater()
        except RuntimeError:
            pass
        if self._track_pulse:
            self._start_pulse()
        self.update()

    def hotspot_numbers(self):
        return self.scene.order if self.scene is not None else ()

    def _transform(self):
        scene = self.scene
        if scene is None:
            return None
        margin = 16.0
        available_w = max(1.0, self.width() - margin * 2)
        available_h = max(1.0, self.height() - margin * 2)
        base_scale = min(available_w / scene.viewbox.width(), available_h / scene.viewbox.height())
        scale = base_scale * self.zoom
        center_x = self.width() / 2 + self.pan.x() - scene.viewbox.center().x() * scale
        center_y = self.height() / 2 + self.pan.y() - scene.viewbox.center().y() * scale
        return scale, center_x, center_y

    def _widget_rect(self, bounds):
        transform = self._transform()
        if transform is None:
            return QRectF()
        scale, tx, ty = transform
        return QRectF(tx + bounds.x() * scale, ty + bounds.y() * scale,
                      bounds.width() * scale, bounds.height() * scale)

    def hotspot_rect(self, number):
        if self.scene is None or str(number) not in self.scene.hotspots:
            return QRectF()
        return self._widget_rect(self.scene.hotspots[str(number)].bounds)

    def hotspot_center(self, number):
        rect = self.hotspot_rect(number)
        return rect.center() if not rect.isEmpty() else QPointF()

    def hit_test(self, position):
        if self.scene is None:
            return ''
        direct_number, direct_area = '', None
        nearby_number, nearby_key = '', None
        for number in self.scene.order:
            hotspot = self.scene.hotspots[number]
            rect = self._widget_rect(hotspot.hit_bounds if hotspot.hit_bounds is not None else hotspot.bounds)
            if rect.contains(position):
                area = rect.width() * rect.height()
                if direct_area is None or area < direct_area:
                    direct_number, direct_area = number, area
                continue
            if direct_number:
                continue
            if rect.adjusted(-3, -3, 3, 3).contains(position):
                delta = position - rect.center()
                key = (delta.x() * delta.x() + delta.y() * delta.y(),
                       rect.width() * rect.height())
                if nearby_key is None or key < nearby_key:
                    nearby_number, nearby_key = number, key
        return direct_number or nearby_number

    def mousePressEvent(self, event):
        if event.button() in (Qt.LeftButton, Qt.MiddleButton, Qt.RightButton) and self.scene is not None:
            self._stop_tracking_animation()
            self._press = event.position()
            self._last = event.position()
            self._press_button = event.button()
            self._drag_moved = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is not None and event.buttons() & (Qt.LeftButton | Qt.MiddleButton | Qt.RightButton):
            delta = event.position() - self._last
            if (event.position() - self._press).manhattanLength() > 3:
                self._drag_moved = True
            if self._drag_moved:
                self.pan += delta
                self._last = event.position()
                self.setCursor(Qt.ClosedHandCursor)
                self.update()
            event.accept()
            return
        hovered = self.hit_test(event.position())
        if hovered != self.hovered_number:
            self.hovered_number = hovered
            self.update()
        if hovered:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._press is None:
            super().mouseReleaseEvent(event)
            return
        was_drag, button = self._drag_moved, self._press_button
        self._press = None
        self._press_button = None
        self._drag_moved = False
        self.unsetCursor()
        if button == Qt.LeftButton and not was_drag:
            number = self.hit_test(event.position())
            self.pinClicked.emit(number)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.reset_view()
        event.accept()

    def wheelEvent(self, event):
        if self.scene is None:
            event.ignore()
            return
        delta = event.angleDelta().y()
        if not delta:
            event.ignore()
            return
        self._stop_tracking_animation()
        transform = self._transform()
        factor = 1.15 if delta > 0 else 1 / 1.15
        new_zoom = min(12.0, max(0.4, self.zoom * factor))
        if transform is not None:
            scale, tx, ty = transform
            point = event.position()
            base_scale = scale / self.zoom
            svg_x = (point.x() - tx) / scale
            svg_y = (point.y() - ty) / scale
            new_scale = base_scale * new_zoom
            self.pan = QPointF(
                point.x() - self.width() / 2 - (svg_x - self.scene.viewbox.center().x()) * new_scale,
                point.y() - self.height() / 2 - (svg_y - self.scene.viewbox.center().y()) * new_scale)
        self.zoom = new_zoom
        self.update()
        event.accept()

    def leaveEvent(self, event):
        if self.hovered_number:
            self.hovered_number = ''
            self.update()
        self.unsetCursor()
        super().leaveEvent(event)

    def paintEvent(self, event):
        tokens = theme_manager().tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        border = QColor(tokens['border'])
        frame = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
        clip = QPainterPath()
        clip.addRoundedRect(frame, 8, 8)
        painter.save()
        painter.setClipPath(clip)
        painter.fillPath(clip, QColor(self.background))
        if self.scene is not None:
            transform = self._transform()
            if transform is not None:
                scale, tx, ty = transform
                target = QRectF(tx + self.scene.viewbox.x() * scale,
                                ty + self.scene.viewbox.y() * scale,
                                self.scene.viewbox.width() * scale,
                                self.scene.viewbox.height() * scale)
                active = self._selected_renderer or self.scene.renderer
                active.render(painter, target)
                if self.selected_number and self._pulse_started is not None:
                    pulse_rect = self.hotspot_rect(self.selected_number)
                    if not pulse_rect.isEmpty():
                        self._paint_tracking_pulse(painter, pulse_rect)
        else:
            dark = self.background.lower() == FOOTPRINT_BACKGROUND
            color = QColor('#94a3b8' if dark else tokens['muted'])
            painter.setPen(QPen(color))
            font = painter.font()
            font.setPixelSize(13)
            painter.setFont(font)
            painter.drawText(QRectF(16, 16, max(1, self.width() - 32), max(1, self.height() - 32)),
                             int(Qt.AlignCenter | Qt.TextWordWrap), self.message)
        painter.restore()
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border, 1.2))
        painter.drawPath(clip)
        painter.end()

    def _paint_tracking_pulse(self, painter, rect):
        if self._pulse_started is None:
            return
        elapsed = time.monotonic() - self._pulse_started
        if elapsed < 0 or elapsed >= _PULSE_DURATION:
            return
        progress = elapsed / _PULSE_DURATION
        color = QColor(SELECTION_COLOR)
        # Lock-on brackets expand slightly, while a crosshair diffuses from the target center.
        grow = 2.0 + progress * 7.0
        box = rect.adjusted(-grow, -grow, grow, grow)
        fade = max(0.0, 1.0 - progress)
        bracket = QColor(color)
        bracket.setAlpha(int(235 * fade))
        outline = QColor(color)
        outline.setAlpha(int(150 * fade))
        painter.save()
        painter.setBrush(Qt.NoBrush)
        base = outline
        painter.setPen(QPen(base, 1.1))
        painter.drawRect(rect.adjusted(-1.0, -1.0, 1.0, 1.0))
        corner = max(3.0, min(10.0, min(box.width(), box.height()) * 0.38))
        pen = QPen(bracket, 1.9)
        pen.setCapStyle(Qt.SquareCap)
        painter.setPen(pen)
        left, top, right, bottom = box.left(), box.top(), box.right(), box.bottom()
        painter.drawLine(QPointF(left, top + corner), QPointF(left, top))
        painter.drawLine(QPointF(left, top), QPointF(left + corner, top))
        painter.drawLine(QPointF(right - corner, top), QPointF(right, top))
        painter.drawLine(QPointF(right, top), QPointF(right, top + corner))
        painter.drawLine(QPointF(right, bottom - corner), QPointF(right, bottom))
        painter.drawLine(QPointF(right, bottom), QPointF(right - corner, bottom))
        painter.drawLine(QPointF(left + corner, bottom), QPointF(left, bottom))
        painter.drawLine(QPointF(left, bottom), QPointF(left, bottom - corner))
        spread = min(1.0, progress * 1.45)
        center = rect.center()
        half_w = max(box.width(), 24.0) * 0.85 * spread
        half_h = max(box.height(), 24.0) * 0.85 * spread
        halo = QColor(color)
        halo.setAlpha(int(70 * fade))
        painter.setPen(QPen(halo, 4.2, Qt.SolidLine, Qt.RoundCap))
        for start, end in ((QPointF(center.x() - half_w, center.y()), QPointF(center.x() + half_w, center.y())),
                           (QPointF(center.x(), center.y() - half_h), QPointF(center.x(), center.y() + half_h))):
            painter.drawLine(start, end)
        line = QColor(color).lighter(125)
        line.setAlpha(int(220 * fade))
        painter.setPen(QPen(line, 1.4, Qt.SolidLine, Qt.RoundCap))
        for start, end in ((QPointF(center.x() - half_w, center.y()), QPointF(center.x() + half_w, center.y())),
                           (QPointF(center.x(), center.y() - half_h), QPointF(center.x(), center.y() + half_h))):
            painter.drawLine(start, end)
        painter.restore()


class MergedViewerPage(WebViewPage):
    state = Signal(str, str)

    def javaScriptConsoleMessage(self, level, message, line, source):
        if message.startswith('LCSC3D_STATE:'):
            try:
                info = json.loads(message[len('LCSC3D_STATE:'):])
                self.state.emit(str(info.get('status') or ''), str(info.get('message') or ''))
            except (ValueError, TypeError, KeyError) as exc:
                record_error(exc, 'merged_view.state_parse_failed', viewer='3d')
        elif getattr(level, 'value', 0) >= 1:
            with log_context(getattr(self, 'diagnostic_context', {})):
                log_script_error(level, message, line, 'merged_3d')


class MergedModelPane(QWidget):
    """Lazy WebView2 3D pane using the existing local viewer page."""
    state_changed = Signal(str, str)

    def __init__(self, part, parent=None, profile=None, payload=None):
        super().__init__(parent)
        self.part = str(part or '').strip().upper()
        self.profile = profile if profile is not None else WebViewProfile(self)
        self.payload = payload
        self.web = None
        self.page = None
        self.shell_ready = False
        self.revision = 1
        self.state = ('idle', '')
        self._shutdown_done = False
        self.diagnostic_context = current_context()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.stack = QStackedWidget(self)
        self.placeholder = QLabel(ui_text('正在加载 3D 模型…'), self.stack)
        self.placeholder.setObjectName('previewHint')
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.stack.addWidget(self.placeholder)
        layout.addWidget(self.stack)
        theme_manager().changed.connect(self._apply_appearance)
        if self.payload is not None:
            QTimer.singleShot(0, self._prepare_from_payload)

    def set_placeholder(self, message):
        self.placeholder.setText(message)

    def set_error(self, message):
        self.placeholder.setText(message or ui_text('3D 模型不可用'))
        if self.web is None:
            self.stack.setCurrentWidget(self.placeholder)
        self.state = ('error', message or ui_text('3D 模型不可用'))
        self.state_changed.emit(*self.state)

    def set_payload(self, payload, part=None):
        if part is not None and str(part).strip().upper() != self.part:
            return
        self.payload = payload
        self._prepare_from_payload()

    def _prepare_from_payload(self):
        if self._shutdown_done or self.payload is None:
            return
        if not webview_available():
            with log_context(self.diagnostic_context):
                log_event('WARNING', 'merged_view.webview_unavailable')
            self.set_error(ui_text('3D 预览组件不可用'))
            return
        if self.web is None:
            self._create_web()
        self._flush_payload()

    def _create_web(self):
        try:
            html = (RESOURCE_ROOT / 'viewer.html').read_text(encoding='utf-8')
        except OSError as exc:
            record_error(exc, 'merged_view.viewer_page_missing')
            self.set_error(ui_text('3D 预览页面不可用'))
            return
        html = html.replace('__PART_JSON__', json.dumps(self.part)).replace(
            '__REVISION_JSON__', str(self.revision))
        self.web = WebViewWidget(self)
        self.web.setContextMenuPolicy(Qt.NoContextMenu)
        page = MergedViewerPage(self.profile, self.web)
        page.diagnostic_context = self.diagnostic_context
        self.page = page
        self.web.setPage(page)
        page.setBackgroundColor(QColor(theme_manager().tokens['field']))
        page.state.connect(self._on_state)
        self.web.loadFinished.connect(self._on_loaded)
        self.stack.addWidget(self.web)
        self.stack.setCurrentWidget(self.web)
        self.web.setHtml(html)

    def _on_loaded(self, ok):
        if self._shutdown_done:
            return
        self.shell_ready = bool(ok)
        if not ok:
            with log_context(self.diagnostic_context):
                log_event('ERROR', 'merged_view.model_canvas_failed', viewer='3d')
            self.set_error(ui_text('3D 画布加载失败'))
            return
        self._apply_appearance()
        self._flush_payload()

    def _apply_appearance(self):
        if self.web is None or not self.shell_ready or self._shutdown_done:
            return
        appearance = dict(theme_manager().tokens,
                          language=getattr(theme_manager().preferences, 'language', 'zh_CN') or 'zh_CN')
        self.web.page().runJavaScript(
            'window.setAppearance && window.setAppearance(' + json.dumps(appearance) + ')')

    def _flush_payload(self):
        if self.web is None or not self.shell_ready or self._shutdown_done or self.payload is None:
            return
        payload = (self.payload if isinstance(self.payload, str)
                   else json.dumps(self.payload, separators=(',', ':')))
        args = json.dumps(self.part) + ',' + str(self.revision)
        self.web.page().runJavaScript(
            ui_message('window.showMesh && window.showMesh({0},{1})', payload, args))

    def _on_state(self, status, message):
        if self._shutdown_done:
            return
        with log_context(self.diagnostic_context):
            if status == 'error':
                log_event('ERROR', 'merged_view.model_render_failed', viewer='3d')
            elif status == 'ready':
                log_event('DEBUG', 'merged_view.model_render_ready')
        self.state = (status, message)
        self.state_changed.emit(status, message)

    def shutdown(self):
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self.payload = None
        try:
            theme_manager().changed.disconnect(self._apply_appearance)
        except (RuntimeError, TypeError):
            pass
        web, self.web = self.web, None
        self.page = None
        if web is not None:
            try:
                web.shutdown()
                web.deleteLater()
            except RuntimeError:
                pass


class MergedViewWorker(QThread):
    library_loaded = Signal(str, object)
    library_failed = Signal(str, str)
    component_loaded = Signal(str, object)
    component_failed = Signal(str, str)
    model_loaded = Signal(str, object)
    model_failed = Signal(str, str)

    def __init__(self, part, *, need_library=True, need_model=True, parent=None,
                 api_factory=NetworkApi, split_symbols=False):
        super().__init__(parent)
        self.part = str(part or '').strip().upper()
        self.need_library = bool(need_library)
        self.need_model = bool(need_model)
        self.split_symbols = bool(split_symbols)
        self.api_factory = api_factory
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='merged_view', part=safe_part(self.part))

    @contextual
    def run(self):
        api = None
        cad = None
        try:
            api = self.api_factory(self.cancelled)
            if self.need_library:
                try:
                    log_event('DEBUG', 'merged_view.library_started')
                    data = api.get_svg_data_of_component(self.part)
                    api.check_cancelled()
                    preview = build_library_preview(data, self.part)
                    api.check_cancelled()
                    try:
                        preview = apply_split_symbol_preview(
                            preview, self.part, api, api.check_cancelled,
                            split_symbols=self.split_symbols)
                    except Cancelled:
                        raise
                    except Exception as exc:
                        record_error(exc, 'merged_view.symbol_split_failed', level='WARNING')
                    api.check_cancelled()
                    log_event('DEBUG', 'merged_view.library_completed', symbols=len(preview.symbols))
                    self.library_loaded.emit(self.part, preview)
                except Cancelled:
                    raise
                except Exception as exc:
                    if not self.cancelled.is_set():
                        record_error(exc, 'merged_view.library_failed')
                        self.library_failed.emit(self.part, str(exc) or type(exc).__name__)
            api.check_cancelled()
            try:
                log_event('DEBUG', 'merged_view.component_started')
                resolver = getattr(api, 'get_cad_data_with_model_fallback', None)
                cad = resolver(self.part) if callable(resolver) else api.get_cad_data_of_component(self.part)
                api.check_cancelled()
                component = parse_component(cad, self.part, api.check_cancelled,
                                            domains=('symbol', 'footprint'))
                api.check_cancelled()
                log_event('DEBUG', 'merged_view.component_completed')
                self.component_loaded.emit(self.part, component)
            except Cancelled:
                raise
            except Exception as exc:
                if not self.cancelled.is_set():
                    record_error(exc, 'merged_view.component_failed')
                    self.component_failed.emit(self.part, str(exc) or type(exc).__name__)
            if not self.need_model:
                return
            api.check_cancelled()
            try:
                if cad is None:
                    resolver = getattr(api, 'get_cad_data_with_model_fallback', None)
                    cad = resolver(self.part) if callable(resolver) else api.get_cad_data_of_component(self.part)
                    api.check_cancelled()
                model = model_reference(cad)
                if model is None:
                    raise ValueError(ui_text('立创 EDA 库没有关联的 3D 模型'))
                raw = api.get_raw_3d_model_obj(model.uuid)
                api.check_cancelled()
                if not raw:
                    raise ValueError(ui_text('立创 EDA 库没有可预览的 OBJ 模型'))
                mesh = read_obj(raw, api.check_cancelled, packed=True)
                api.check_cancelled()
                payload = mesh.preview_transfer(api.check_cancelled)
                del mesh, raw
                self.model_loaded.emit(self.part, payload)
                log_event('DEBUG', 'merged_view.model_completed')
            except Cancelled:
                raise
            except Exception as exc:
                if not self.cancelled.is_set():
                    record_error(exc, 'merged_view.model_failed', level='WARNING')
                    self.model_failed.emit(self.part, str(exc) or type(exc).__name__)
        except Cancelled:
            log_event('INFO', 'merged_view.load_cancelled')
        except Exception as exc:
            if not self.cancelled.is_set():
                record_error(exc, 'merged_view.worker_failed')
                message = str(exc) or type(exc).__name__
                if self.need_library:
                    self.library_failed.emit(self.part, message)
                self.component_failed.emit(self.part, message)
                if self.need_model:
                    self.model_failed.emit(self.part, message)


def _count_pins(component):
    if component is None or component.symbol is None:
        return 0
    return sum(1 for unit in component.symbol.units for item in unit.items if isinstance(item, Pin))


def _count_pads(component):
    if component is None or component.footprint is None:
        return 0
    return len({str(item.number) for item in component.footprint.items
                if isinstance(item, Pad) and item.number and not item.mechanical_hole})


class PaneSplitter(QSplitter):
    def createHandle(self):
        return StableSplitterHandle(self.orientation(), self)


class MergedViewDialog(QDialog):
    """Non-modal, non-topmost popup comparing symbol, footprint and 3D model."""
    closed = Signal(str)

    def initialize_page(self, owner):
        self._page_owner = owner
        self._page_host = None
        self._page_finished = False

    def __init__(self, part, parent=None, *, profile=None, initial_preview=None,
                 initial_model=None, auto_load=True, api_factory=NetworkApi,
                 split_symbols=False):
        self._owner_window = parent
        super().__init__(None)
        self.part = str(part or '').strip().upper()
        self.profile = profile
        self.api_factory = api_factory
        self.split_symbols = bool(split_symbols)
        self.auto_load = bool(auto_load)
        self.worker = None
        self.preview = initial_preview if isinstance(initial_preview, LibraryPreview) else None
        self._has_initial_model = initial_model is not None
        self.component = None
        self.pin_names = {}
        self.pad_map = {}
        self.selected_pin = ''
        self._closed = False
        self._started = False
        self._unit_index = 0
        self._split_balanced = False
        self.setObjectName('mergedViewDialog')
        self.setWindowTitle(ui_message('合并视图 · {0}', self.part))
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                            | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, False)
        self.setAttribute(Qt.WA_StyledBackground, True)
        icon_path = RESOURCE_ROOT / 'assets' / 'app.ico'
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        screen = parent.screen() if parent is not None and hasattr(parent, 'screen') else None
        if screen is None:
            from PySide6.QtWidgets import QApplication
            screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        if available is not None:
            width = min(1320, max(940, available.width() - 160))
            height = min(760, max(580, available.height() - 160))
            width = min(width, max(720, available.width() - 40))
            height = min(height, max(500, available.height() - 40))
        else:
            width, height = 1280, 720
        self.resize(width, height)
        self.setMinimumSize(min(900, width), min(540, height))
        if parent is not None and hasattr(parent, 'frameGeometry'):
            center = parent.frameGeometry().center()
            self.move(max(0, center.x() - width // 2), max(0, center.y() - height // 2))
        self._build_ui()
        if self.preview is not None:
            self.set_library_preview(self.part, self.preview)
        if initial_model is not None:
            self.model_pane.set_payload(initial_model, self.part)
        if initial_model is not None or self.auto_load:
            self.model_status.setText(ui_text('正在加载'))
        if self.auto_load:
            QTimer.singleShot(0, self.start_loading)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(10)
        heading = QLabel(ui_message('合并视图 · {0}', self.part))
        heading.setObjectName('reviewSectionTitle')
        header.addWidget(heading, 0, Qt.AlignVCenter)
        subtitle = QLabel(ui_text('符号 / 封装 / 3D 模型并排对照；点击引脚或焊盘联动高亮'))
        subtitle.setObjectName('muted')
        subtitle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        header.addWidget(subtitle, 1, Qt.AlignVCenter)
        root.addLayout(header)
        splitter = PaneSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        symbol_card, symbol_layout = surface()
        symbol_layout.setContentsMargins(10, 10, 10, 8)
        symbol_layout.setSpacing(7)
        symbol_head = QHBoxLayout()
        symbol_head.setSpacing(8)
        symbol_title = QLabel(ui_text('符号'))
        symbol_title.setObjectName('reviewSectionTitle')
        symbol_head.addWidget(symbol_title)
        self.symbol_count = QLabel('')
        self.symbol_count.setObjectName('muted')
        symbol_head.addWidget(self.symbol_count)
        symbol_head.addStretch(1)
        self.unit_box = QComboBox()
        self.unit_box.setAccessibleName(ui_text('选择符号单元'))
        self.unit_box.currentIndexChanged.connect(self.show_symbol_unit)
        self.unit_box.fit_content_width(minimum=80, maximum=140)
        self.unit_box.hide()
        symbol_head.addWidget(self.unit_box)
        symbol_layout.addLayout(symbol_head)
        self.symbol_panel = MergedSvgPanel('symbol', symbol_card)
        self.symbol_panel.pinClicked.connect(lambda number: self.select_pin(number, 'symbol'))
        symbol_layout.addWidget(self.symbol_panel, 1)
        symbol_layout.addLayout(self._canvas_tools(self.symbol_panel))
        splitter.addWidget(symbol_card)
        footprint_card, footprint_layout = surface()
        footprint_layout.setContentsMargins(10, 10, 10, 8)
        footprint_layout.setSpacing(7)
        footprint_head = QHBoxLayout()
        footprint_head.setSpacing(8)
        footprint_title = QLabel(ui_text('封装'))
        footprint_title.setObjectName('reviewSectionTitle')
        footprint_head.addWidget(footprint_title)
        self.footprint_count = QLabel('')
        self.footprint_count.setObjectName('muted')
        footprint_head.addWidget(self.footprint_count)
        footprint_head.addStretch(1)
        footprint_layout.addLayout(footprint_head)
        self.footprint_panel = MergedSvgPanel('footprint', footprint_card)
        self.footprint_panel.pinClicked.connect(lambda number: self.select_pin(number, 'footprint'))
        footprint_layout.addWidget(self.footprint_panel, 1)
        footprint_layout.addLayout(self._canvas_tools(self.footprint_panel))
        splitter.addWidget(footprint_card)
        model_card, model_layout = surface()
        model_layout.setContentsMargins(10, 10, 10, 8)
        model_layout.setSpacing(7)
        model_head = QHBoxLayout()
        model_head.setSpacing(8)
        model_title = QLabel(ui_text('3D 模型'))
        model_title.setObjectName('reviewSectionTitle')
        model_head.addWidget(model_title)
        model_head.addStretch(1)
        self.model_status = QLabel(ui_text('等待加载'))
        self.model_status.setObjectName('muted')
        model_head.addWidget(self.model_status)
        model_layout.addLayout(model_head)
        self.model_pane = MergedModelPane(self.part, model_card, profile=self.profile)
        self.model_pane.state_changed.connect(self._model_state_changed)
        model_layout.addWidget(self.model_pane, 1)
        model_hint = QLabel(ui_text('拖动旋转 · 滚轮缩放 · 右键平移 · 双击适应窗口'))
        model_hint.setObjectName('muted')
        model_hint.setWordWrap(True)
        model_layout.addWidget(model_hint)
        splitter.addWidget(model_card)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 1)
        for card in (symbol_card, footprint_card, model_card):
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.model_pane.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.splitter = splitter
        root.addWidget(splitter, 1)
        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.status_label = QLabel(ui_text('点击左侧引脚或中间焊盘联动高亮对应位置'))
        self.status_label.setObjectName('muted')
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)
        self.close_button = QPushButton(ui_text('关闭'))
        self.close_button.setObjectName('compactButton')
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(lambda checked=False: self.close())
        footer.addWidget(self.close_button)
        root.addLayout(footer)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._split_balanced:
            self._split_balanced = True
            QTimer.singleShot(0, self._balance_splitter)

    def _balance_splitter(self):
        try:
            width = self.splitter.width() - self.splitter.handleWidth() * 2
            each = max(1, width // 3)
            self.splitter.setSizes([each, each, max(1, width - each * 2)])
        except RuntimeError:
            pass

    def _canvas_tools(self, panel):
        row = QHBoxLayout()
        row.setSpacing(6)
        hint = QLabel(ui_text('点击引脚 / 焊盘联动高亮'))
        hint.setObjectName('muted')
        row.addWidget(hint)
        row.addStretch(1)
        zoom_out = QPushButton('−')
        zoom_out.setObjectName('compactButton')
        zoom_out.setAccessibleName(ui_text('缩小'))
        zoom_out.setAutoDefault(False)
        zoom_out.clicked.connect(lambda checked=False: panel.zoom_by(1 / 1.25))
        row.addWidget(zoom_out)
        zoom_in = QPushButton('+')
        zoom_in.setObjectName('compactButton')
        zoom_in.setAccessibleName(ui_text('放大'))
        zoom_in.setAutoDefault(False)
        zoom_in.clicked.connect(lambda checked=False: panel.zoom_by(1.25))
        row.addWidget(zoom_in)
        fit = QPushButton(ui_text('适应窗口'))
        fit.setObjectName('compactButton')
        fit.setAutoDefault(False)
        fit.clicked.connect(lambda checked=False: panel.reset_view())
        row.addWidget(fit)
        return row

    def _model_state_changed(self, status, message):
        if status == 'ready':
            self.model_status.setText(ui_text('已加载'))
            self.model_status.setToolTip('')
        elif status == 'error':
            text = message or ui_text('加载失败')
            self.model_status.setText(ui_text('加载失败'))
            self.model_status.setToolTip(text)
        elif status == 'loading':
            self.model_status.setText(ui_text('正在加载'))
        else:
            self.model_status.setText(ui_text('等待加载'))

    def start_loading(self):
        if self._closed or self._started or not self.auto_load:
            return
        self._started = True
        need_library = self.preview is None
        need_model = not self._has_initial_model
        with log_context(new_context(feature='merged_view', part=safe_part(self.part))):
            worker = MergedViewWorker(self.part, need_library=need_library,
                                      need_model=need_model, parent=self,
                                      api_factory=self.api_factory,
                                      split_symbols=self.split_symbols)
            self.worker = worker
            worker.library_loaded.connect(self._library_loaded)
            worker.library_failed.connect(self._library_failed)
            worker.component_loaded.connect(self._component_loaded)
            worker.component_failed.connect(self._component_failed)
            worker.model_loaded.connect(self._model_loaded)
            worker.model_failed.connect(self._model_failed)
            worker.finished.connect(lambda w=worker: self._worker_finished(w))
            log_event('INFO', 'merged_view.opened', part=safe_part(self.part),
                      initial_preview=self.preview is not None)
            if need_library:
                self.symbol_panel.clear(ui_text('正在加载符号…'))
                self.footprint_panel.clear(ui_text('正在加载封装…'))
                self.symbol_count.setText('')
                self.footprint_count.setText('')
            worker.start()

    def _worker_finished(self, worker):
        if self.worker is worker:
            self.worker = None
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    def worker_running(self):
        return self.worker is not None and self.worker.isRunning()

    def _library_loaded(self, part, preview):
        if self._closed or part != self.part:
            return
        self.set_library_preview(part, preview)

    def _library_failed(self, part, message):
        if self._closed or part != self.part:
            return
        text = message or ui_text('商城官方符号和封装 SVG 获取失败')
        self.symbol_panel.clear(text)
        self.footprint_panel.clear(text)
        self.symbol_count.setText('')
        self.footprint_count.setText('')

    def _component_loaded(self, part, component):
        if self._closed or part != self.part:
            return
        self.set_component(part, component)

    def _component_failed(self, part, message):
        if self._closed or part != self.part:
            return
        log_event('WARNING', 'merged_view.component_unavailable', part=safe_part(part))

    def _model_loaded(self, part, payload):
        if self._closed or part != self.part:
            return
        self.model_pane.set_payload(payload, part)

    def _model_failed(self, part, message):
        if self._closed or part != self.part:
            return
        self.model_pane.set_error(message or ui_text('3D 模型不可用'))

    def set_library_preview(self, part, preview):
        if str(part).strip().upper() != self.part or not isinstance(preview, LibraryPreview):
            return
        self.preview = preview
        self.unit_box.blockSignals(True)
        self.unit_box.clear()
        for index in range(len(preview.symbols)):
            self.unit_box.addItem(ui_message('单元 {0}', index + 1))
        self.unit_box.blockSignals(False)
        self.unit_box.fit_content_width(minimum=80, maximum=140)
        self.unit_box.setVisible(len(preview.symbols) > 1)
        self._unit_index = 0
        self._show_symbol_document()
        footprint = preview.footprint
        if footprint is not None and not footprint.error and footprint.svg:
            self.footprint_panel.set_document(footprint)
        else:
            self.footprint_panel.set_document(None, footprint.error if footprint is not None else '')
        self.symbol_count.setText(ui_message('{0} 个引脚', len(self.symbol_panel.hotspot_numbers()))
                                  if self.symbol_panel.hotspot_numbers() else '')
        self.footprint_count.setText(ui_message('{0} 个焊盘', len(self.footprint_panel.hotspot_numbers()))
                                     if self.footprint_panel.hotspot_numbers() else '')
        if self.selected_pin:
            self.select_pin(self.selected_pin, 'refresh')

    def _show_symbol_document(self):
        if self.preview is None or not self.preview.symbols:
            self.symbol_panel.set_document(None, ui_text('官方库中没有符号 SVG 数据'))
            return
        index = max(0, min(self._unit_index, len(self.preview.symbols) - 1))
        document = self.preview.symbols[index]
        self.symbol_panel.set_document(document)

    def show_symbol_unit(self, index):
        index = max(0, int(index if index is not None else 0))
        if self.preview is not None and self.preview.symbols:
            index = min(index, len(self.preview.symbols) - 1)
        if index == self._unit_index and self.symbol_panel.scene is not None:
            return
        self._unit_index = index
        self._show_symbol_document()
        count = len(self.symbol_panel.hotspot_numbers())
        self.symbol_count.setText(ui_message('{0} 个引脚', count) if count else '')
        if self.selected_pin:
            self.select_pin(self.selected_pin, 'refresh', switch_unit=False)

    def set_component(self, part, component):
        if str(part).strip().upper() != self.part:
            return
        self.component = component
        self.pin_names = {}
        self.pad_map = {}
        if component is not None and component.symbol is not None:
            for unit in component.symbol.units:
                for item in unit.items:
                    if isinstance(item, Pin) and item.number:
                        name = str(item.name or '').strip()
                        self.pin_names.setdefault(str(item.number), name)
        if component is not None and component.footprint is not None:
            for item in component.footprint.items:
                if isinstance(item, Pad) and item.number and not item.mechanical_hole:
                    self.pad_map.setdefault(str(item.number), item)
        if self.selected_pin:
            self._update_status()

    def _pin_name(self, number):
        name = self.pin_names.get(str(number), '')
        if not name and self.symbol_panel.scene is not None:
            name = self.symbol_panel.scene.name(number)
        return name

    def _format_pad(self, pad):
        outer = f'{float(pad.size.x):.2f} × {float(pad.size.y):.2f} mm'
        text = ui_message('焊盘外沿 {0}', outer)
        drill = float(pad.drill)
        if drill > 0:
            text = text + ' · ' + ui_message('内孔 {0} mm', f'{drill:.2f}')
        return text

    def select_pin(self, number, source='', *, switch_unit=True):
        value = '' if number is None else str(number).strip()
        if switch_unit and value and self.preview is not None and self.symbol_panel.scene is not None:
            if value not in self.symbol_panel.scene.hotspots:
                # Pins can live on another symbol unit; try selecting that unit.
                for index, document in enumerate(self.preview.symbols):
                    if document is None or document.error or not document.svg:
                        continue
                    try:
                        scene = prepare_svg(document.svg, 'symbol')
                    except (ValueError, ET.ParseError):
                        continue
                    if value in scene.hotspots:
                        self._unit_index = index
                        self.unit_box.blockSignals(True)
                        self.unit_box.setCurrentIndex(index)
                        self.unit_box.blockSignals(False)
                        self._show_symbol_document()
                        count = len(self.symbol_panel.hotspot_numbers())
                        self.symbol_count.setText(ui_message('{0} 个引脚', count) if count else '')
                        break
        self.selected_pin = value
        self.symbol_panel.set_selected(value)
        self.footprint_panel.set_selected(value)
        if value:
            if source == 'symbol':
                self.footprint_panel.locate_hotspot(value)
            elif source == 'footprint':
                self.symbol_panel.locate_hotspot(value)
        self._update_status()
        if source in ('symbol', 'footprint'):
            with log_context(new_context(feature='merged_view', part=safe_part(self.part))):
                clean = re.sub(r'[^A-Za-z0-9_+#.-]', '', value)[:_MAX_PIN_LABEL]
                log_event('DEBUG', 'merged_view.pin_selected', source=source,
                          pin=clean, has_pad=value in self.pad_map)

    def _update_status(self):
        value = self.selected_pin
        if not value:
            self.status_label.setText(ui_text('点击左侧引脚或中间焊盘联动高亮对应位置'))
            return
        pieces = [ui_message('已选引脚 {0}', value)]
        name = self._pin_name(value)
        if name:
            pieces.append(name)
        pad = self.pad_map.get(value)
        if pad is not None:
            pieces.append(self._format_pad(pad))
        elif self.footprint_panel.scene is not None:
            if value in self.footprint_panel.scene.hotspots:
                pieces.append(ui_message('焊盘 {0}', value))
            else:
                pieces.append(ui_text('封装中无对应焊盘'))
        self.status_label.setText(' · '.join(str(piece) for piece in pieces))

    def selected_pin_text(self):
        return self.status_label.text()

    def _shutdown(self):
        if self._closed:
            return
        self._closed = True
        worker = self.worker
        if worker is not None:
            worker.cancelled.set()
        if self.model_pane is not None:
            self.model_pane.shutdown()
        with log_context(new_context(feature='merged_view', part=safe_part(self.part))):
            log_event('INFO', 'merged_view.closed', part=safe_part(self.part))
        self.closed.emit(self.part)

    def closeEvent(self, event):
        self._shutdown()
        super().closeEvent(event)

    def reject(self):
        self._shutdown()
        super().reject()

    def force_close(self):
        self._shutdown()
        if self.isVisible():
            self.close()
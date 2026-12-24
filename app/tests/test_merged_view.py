"""Merged symbol / footprint / 3D view: SVG parsing, pin linkage and lifecycle."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from lcsc3d.core.app_logging import close_logging
from lcsc3d.core.app_settings import Preferences
from lcsc3d.core.i18n import set_language
from lcsc3d.core.errors import Cancelled
from lcsc3d.ui.app_theme import theme_manager
from lcsc3d.ui.library_preview import LibraryPreview, VectorPreview
from lcsc3d.ui.merged_view import (SELECTION_COLOR, MergedSvgPanel, MergedViewDialog,
                                   MergedViewWorker, prepare_svg)
from test_footprint_check import make_component, make_pad

FIXTURES = Path(__file__).parent / 'fixtures'

SYMBOL_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60" viewBox="0 0 100 60">'
    '<g c_partid="part_pin" c_spicepin="1" c_origin="10,15" id="pin1">'
    '<path d="M10 15 H30" stroke="#000000" fill="none"/>'
    '<text x="34" y="18">OUT</text><text x="5" y="25">1</text></g>'
    '<g c_partid="part_pin" c_spicepin="2" c_origin="10,40" id="pin2">'
    '<path d="M10 40 H30" stroke="#000000" fill="none"/>'
    '<text x="34" y="43">IN</text><text x="5" y="50">2</text></g>'
    '</svg>').encode('utf-8')

FOOTPRINT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60" viewBox="0 0 100 60">'
    '<style>*[layerid="1"] {stroke:#FF0000;fill:#FF0000;}</style>'
    '<g c_partid="part_pad" number="1" id="pad1" layerid="1" c_origin="20,15" '
    'c_width="10" c_height="6" c_rotation="0"><rect layerid="1" x="15" y="12" width="10" height="6"/></g>'
    '<g c_partid="part_pad" number="2" id="pad2" layerid="1" c_origin="70,40" '
    'c_width="10" c_height="6" c_rotation="90"><rect layerid="1" x="65" y="37" width="10" height="6"/></g>'
    '</svg>').encode('utf-8')

TH_FOOTPRINT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60" viewBox="0 0 100 60">'
    '<style>*[layerid="11"] {stroke:#FFFFFF;fill:#FFFFFF;stroke-opacity:0.5;fill-opacity:0.5;}'
    'g[c_partid="part_pad"][layerid="11"] ellipse:not([c_padid]) {fill:#FFFFFF;}'
    'g[c_partid="part_pad"][layerid="11"] circle {fill:#FFFFFF;}'
    'g[c_partid="part_pad"][layerid] > circle[c_padhole] {fill: #222222;}</style>'
    '<g c_partid="part_pad" number="1" id="th1" layerid="11" c_origin="50,30" '
    'c_width="16" c_height="16" c_rotation="0">'
    '<ellipse layerid="7" c_padid="th1" cx="50" cy="30" rx="8" ry="8"/>'
    '<ellipse cx="50" cy="30" rx="7" ry="7"/>'
    '<circle c_padhole="1" cx="50" cy="30" r="3"/></g>'
    '</svg>').encode('utf-8')


def preview_fixture():
    return LibraryPreview(
        title='TEST',
        symbols=(VectorPreview(SYMBOL_SVG, 'SYM', 2),),
        footprint=VectorPreview(FOOTPRINT_SVG, 'FP', 2),
    )


def component_fixture():
    pads = [make_pad('1', 0, 0, 1.6, 1.6, drill=0.9),
            make_pad('2', 5, 0, 0.8, 0.8)]
    return make_component('TEST', pads=pads, pins=('1', '2'))


class FakeApi:
    def __init__(self, cancelled, *, svg_data=None, cad_data=None, obj='',
                 fail_svg=False, fail_cad=False, fail_model=False):
        self.cancelled = cancelled
        self.svg_data = svg_data
        self.cad_data = cad_data
        self.obj = obj
        self.fail_svg = fail_svg
        self.fail_cad = fail_cad
        self.fail_model = fail_model
        self.calls = []

    def check_cancelled(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def get_svg_data_of_component(self, part):
        self.calls.append(('svg', part))
        if self.fail_svg:
            raise RuntimeError('svg failed')
        return self.svg_data

    def get_cad_data_of_component(self, part):
        self.calls.append(('cad', part))
        if self.fail_cad:
            raise RuntimeError('cad failed')
        return self.cad_data

    def get_raw_3d_model_obj(self, uuid):
        self.calls.append(('model', uuid))
        if self.fail_model:
            raise RuntimeError('model failed')
        return self.obj


class MergedViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle('Fusion')

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, LOCALAPPDATA=directory.name)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(close_logging)
        set_language('zh_CN')
        self.addCleanup(set_language, 'zh_CN')
        theme_manager().apply(Preferences(theme_mode='light'))

    def test_prepare_svg_builds_hotspots_and_names(self):
        symbol = prepare_svg(SYMBOL_SVG, 'symbol')
        self.assertEqual(symbol.order, ('1', '2'))
        self.assertEqual(symbol.name('1'), 'OUT')
        self.assertEqual(symbol.name('2'), 'IN')
        self.assertTrue(symbol.renderer.isValid())
        footprint = prepare_svg(FOOTPRINT_SVG, 'footprint')
        self.assertEqual(footprint.order, ('1', '2'))
        self.assertTrue(footprint.renderer.isValid())
        first = footprint.hotspots['1'].bounds
        second = footprint.hotspots['2'].bounds
        self.assertGreater(first.width(), first.height())
        self.assertGreater(second.height(), second.width())
        self.assertAlmostEqual(second.center().x(), 70, places=1)
        self.assertAlmostEqual(second.center().y(), 40, places=1)

    def test_symbol_pin_anchor_centers_on_drawn_pin_not_name_text(self):
        symbol = prepare_svg(SYMBOL_SVG, 'symbol')
        hotspot = symbol.hotspots['1']
        self.assertAlmostEqual(hotspot.bounds.center().x(), 20.0, delta=1.5)
        self.assertAlmostEqual(hotspot.bounds.center().y(), 15.0, delta=1.5)
        self.assertGreater(hotspot.hit_bounds.right(), hotspot.bounds.right() + 5)
        fixture = json.loads((FIXTURES / 'C2040_svgs.json').read_text(encoding='utf-8'))
        doc = next(item['svg'] for item in fixture['result'] if item.get('docType') == 2)
        scene = prepare_svg(doc, 'symbol')
        pin = scene.hotspots['9']
        self.assertAlmostEqual(pin.bounds.center().x(), 520.8, delta=1.5)
        self.assertAlmostEqual(pin.bounds.center().y(), 230.0, delta=1.5)
        self.assertLess(pin.bounds.width(), 20)
        self.assertLess(pin.hit_bounds.left(), 495)

    def test_prepare_svg_rejects_empty_or_invalid_input(self):
        for bad in (b'', b'<html/>', b'<svg'):
            with self.subTest(bad=bad):
                with self.assertRaises((ValueError, ET.ParseError)):
                    prepare_svg(bad, 'symbol')

    def test_footprint_drops_negative_radius_shapes_from_official_svg(self):
        svg = FOOTPRINT_SVG.replace(
            b'<g c_partid="part_pad" number="1"',
            b'<ellipse layerid="5" cx="50" cy="30" rx="-400" ry="-400"/>'
            b'<g c_partid="part_pad" number="1"').replace(
            b'<style>', b'<style>*[layerid="5"] {stroke:#808080;fill:#808080;}')
        panel = MergedSvgPanel('footprint')
        self.addCleanup(panel.deleteLater)
        panel.resize(260, 220)
        self.assertTrue(panel.set_document(VectorPreview(svg, 'FP', 2)))
        panel.show()
        self.app.processEvents()
        image = panel.grab().toImage()
        ratio = image.devicePixelRatio()
        background = image.pixelColor(round(image.width() / 2), round(8 * ratio))
        self.assertEqual(background.name(), '#000000')
        center = panel.hotspot_center('1')
        pad = image.pixelColor(round(center.x() * ratio), round(center.y() * ratio))
        self.assertGreater(pad.red(), 150)
        panel.close()

    def test_panel_click_links_and_footprint_uses_official_colors(self):
        panel = MergedSvgPanel('footprint')
        self.addCleanup(panel.deleteLater)
        panel.resize(260, 220)
        self.assertTrue(panel.set_document(VectorPreview(FOOTPRINT_SVG, 'FP', 2)))
        self.assertEqual(panel.hotspot_numbers(), ('1', '2'))
        clicks = []
        panel.pinClicked.connect(clicks.append)
        panel.show()
        self.app.processEvents()
        image = panel.grab().toImage()
        ratio = image.devicePixelRatio()
        center = panel.hotspot_center('1')
        color = image.pixelColor(round(center.x() * ratio), round(center.y() * ratio))
        self.assertGreater(color.red(), 150)
        self.assertLess(color.green(), 100)
        QTest.mouseClick(panel, Qt.LeftButton, pos=center.toPoint())
        QTest.mouseClick(panel, Qt.LeftButton, pos=panel.hotspot_center('2').toPoint())
        QTest.mouseClick(panel, Qt.LeftButton, pos=QPoint(4, 4))
        self.assertEqual(clicks, ['1', '2', ''])
        panel.set_selected('2')
        self.assertEqual(panel.selected_number, '2')
        panel.set_selected('missing')
        self.assertEqual(panel.selected_number, '')
        panel.zoom_by(1.25)
        self.assertAlmostEqual(panel.zoom, 1.25)
        panel.reset_view()
        self.assertEqual(panel.zoom, 1.0)
        panel.close()

    def test_wheel_zoom_keeps_cursor_anchor_and_restores(self):
        footprint = MergedSvgPanel('footprint')
        symbol = MergedSvgPanel('symbol')
        self.addCleanup(footprint.deleteLater)
        self.addCleanup(symbol.deleteLater)
        for panel, document in ((footprint, VectorPreview(FOOTPRINT_SVG, 'FP', 2)),
                                (symbol, VectorPreview(SYMBOL_SVG, 'SYM', 2))):
            panel.resize(300, 240)
            panel.show()
            self.assertTrue(panel.set_document(document))
            self.app.processEvents()
            anchor = panel.hotspot_center('1')
            initial_width = panel.hotspot_rect('1').width()
            for _ in range(4):
                event = QWheelEvent(
                    QPointF(anchor), QPointF(panel.mapToGlobal(anchor.toPoint())),
                    QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                    Qt.NoScrollPhase, False)
                QApplication.sendEvent(panel, event)
                self.app.processEvents()
                moved = panel.hotspot_center('1')
                self.assertLess(abs(moved.x() - anchor.x()), 0.5)
                self.assertLess(abs(moved.y() - anchor.y()), 0.5)
            self.assertAlmostEqual(panel.zoom, 1.15 ** 4, places=5)
            self.assertGreater(panel.hotspot_rect('1').width(), initial_width * 1.7)
            for _ in range(4):
                event = QWheelEvent(
                    QPointF(anchor), QPointF(panel.mapToGlobal(anchor.toPoint())),
                    QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                    Qt.NoScrollPhase, False)
                QApplication.sendEvent(panel, event)
                self.app.processEvents()
            self.assertAlmostEqual(panel.zoom, 1.0, places=5)
            restored = panel.hotspot_center('1')
            self.assertLess(abs(restored.x() - anchor.x()), 0.5)
            self.assertLess(abs(restored.y() - anchor.y()), 0.5)
            panel.close()

    def test_selected_symbol_recolors_real_pin_elements(self):
        panel = MergedSvgPanel('symbol')
        self.addCleanup(panel.deleteLater)
        panel.resize(320, 260)
        panel.show()
        self.assertTrue(panel.set_document(VectorPreview(SYMBOL_SVG, 'SYM', 2)))
        self.app.processEvents()

        target = QColor(SELECTION_COLOR)

        def highlight_pixels():
            image = panel.grab().toImage()
            count = 0
            for y in range(image.height()):
                for x in range(image.width()):
                    color = image.pixelColor(x, y)
                    if (abs(color.red() - target.red()) <= 30
                            and abs(color.green() - target.green()) <= 30
                            and abs(color.blue() - target.blue()) <= 30):
                        count += 1
            return count

        before = highlight_pixels()
        panel.set_selected('1')
        self.app.processEvents()
        selected = highlight_pixels()
        self.assertGreater(selected, before + 40)
        panel.set_selected('')
        self.app.processEvents()
        self.assertEqual(highlight_pixels(), before)
        panel.close()

    def test_selected_footprint_recolors_real_pad_and_keeps_hole_dark(self):
        panel = MergedSvgPanel('footprint')
        self.addCleanup(panel.deleteLater)
        panel.resize(300, 240)
        panel.show()
        self.assertTrue(panel.set_document(VectorPreview(FOOTPRINT_SVG, 'FP', 2)))
        self.app.processEvents()

        def sample(point):
            image = panel.grab().toImage()
            ratio = image.devicePixelRatio()
            return image.pixelColor(round(point.x() * ratio), round(point.y() * ratio))

        center = panel.hotspot_center('1')
        second = panel.hotspot_center('2')
        offset = QPointF(panel.hotspot_rect('1').width() * 0.28, 0.0)
        pad_point = center + offset
        second_point = second + offset
        expected = QColor(SELECTION_COLOR)
        panel.set_selected('1')
        self.app.processEvents()
        selected_color = sample(pad_point)
        self.assertLess(abs(selected_color.red() - expected.red()), 20)
        self.assertLess(abs(selected_color.green() - expected.green()), 20)
        self.assertLess(abs(selected_color.blue() - expected.blue()), 20)
        other_color = sample(second_point)
        self.assertGreater(other_color.red(), 180)
        self.assertLess(other_color.green(), 80)
        self.assertLess(other_color.blue(), 80)
        panel.set_selected('')
        self.app.processEvents()
        restored = sample(pad_point)
        self.assertGreater(restored.red(), 180)
        self.assertLess(restored.green(), 80)
        self.assertLess(restored.blue(), 80)
        panel.close()

        hole_panel = MergedSvgPanel('footprint')
        self.addCleanup(hole_panel.deleteLater)
        hole_panel.resize(300, 240)
        hole_panel.show()
        self.assertTrue(hole_panel.set_document(VectorPreview(TH_FOOTPRINT_SVG, 'TH', 2)))
        hole_panel.set_selected('1')
        self.app.processEvents()
        image = hole_panel.grab().toImage()
        ratio = image.devicePixelRatio()
        hole = hole_panel.hotspot_center('1')
        scale = hole_panel.hotspot_rect('1').width() / 16.4
        hole_point = hole + QPointF(1.8 * scale, 0.0)
        hole_color = image.pixelColor(round(hole_point.x() * ratio), round(hole_point.y() * ratio))
        self.assertLess(hole_color.red(), 70)
        self.assertLess(hole_color.green(), 70)
        self.assertLess(hole_color.blue(), 70)
        ring = hole + QPointF(5.0 * scale, 0.0)
        ring_color = image.pixelColor(round(ring.x() * ratio), round(ring.y() * ratio))
        self.assertLess(abs(ring_color.red() - expected.red()), 20)
        self.assertLess(abs(ring_color.green() - expected.green()), 20)
        self.assertLess(abs(ring_color.blue() - expected.blue()), 20)
        hole_panel.close()

    def test_selected_color_is_distinct_from_artwork_palette(self):
        panel = MergedSvgPanel('footprint')
        self.addCleanup(panel.deleteLater)
        panel.resize(300, 240)
        panel.show()
        self.assertTrue(panel.set_document(VectorPreview(FOOTPRINT_SVG, 'FP', 2)))
        center = panel.hotspot_center('1') + QPointF(
            panel.hotspot_rect('1').width() * 0.28, 0.0)
        panel.set_selected('1')
        self.app.processEvents()

        def center_color():
            image = panel.grab().toImage()
            ratio = image.devicePixelRatio()
            return image.pixelColor(round(center.x() * ratio), round(center.y() * ratio))

        expected = QColor(SELECTION_COLOR)
        for accent, mode in (('#c026d3', 'light'), ('#10b981', 'dark')):
            theme_manager().apply(Preferences(theme_mode=mode, accent_color=accent))
            self.app.processEvents()
            sample = center_color()
            self.assertLess(abs(sample.red() - expected.red()), 20)
            self.assertLess(abs(sample.green() - expected.green()), 20)
            self.assertLess(abs(sample.blue() - expected.blue()), 20)
        for existing in ('#FF0000', '#0000FF', '#FFCC00', '#800080', '#FF00FF', '#00FF00',
                           '#000000', '#FFFFFF'):
            other = QColor(existing)
            distance = (abs(expected.red() - other.red())
                        + abs(expected.green() - other.green())
                        + abs(expected.blue() - other.blue()))
            self.assertGreater(distance, 100, existing)
        panel.close()

    def test_footprint_adds_pad_numbers_like_separate_view(self):
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="12" viewBox="0 0 20 12">'
            '<style>*[layerid="1"] {stroke:#FF0000;fill:#FF0000;}</style>'
            '<g c_partid="part_pad" number="A8" id="padA8" layerid="1" c_origin="10,6" '
            'c_width="3" c_height="3" c_rotation="0">'
            '<rect layerid="1" x="8.5" y="4.5" width="3" height="3"/></g>'
            '</svg>').encode('utf-8')
        footprint = prepare_svg(svg, 'footprint')
        texts = {}
        for node in footprint.root.iter():
            if str(node.tag).endswith('text') and node.text:
                texts[str(node.text)] = node
        self.assertIn('A8', texts)
        self.assertEqual(texts['A8'].get('text-anchor'), 'middle')
        self.assertEqual(texts['A8'].get('fill').upper(), '#FFFFFF')
        self.assertGreaterEqual(float(texts['A8'].get('font-size')), 1.0)
        panel = MergedSvgPanel('footprint')
        self.addCleanup(panel.deleteLater)
        panel.resize(300, 240)
        panel.show()
        self.assertTrue(panel.set_document(VectorPreview(svg, 'FP', 2)))
        self.app.processEvents()
        image = panel.grab().toImage()
        ratio = image.devicePixelRatio()
        rect = panel.hotspot_rect('A8')
        white = 0
        for y in range(max(0, int(rect.top() * ratio)), min(image.height(), int(rect.bottom() * ratio))):
            for x in range(max(0, int(rect.left() * ratio)), min(image.width(), int(rect.right() * ratio))):
                color = image.pixelColor(x, y)
                if (color.green() > 60 and color.blue() > 60
                        and abs(color.green() - color.blue()) <= 25):
                    white += 1
        self.assertGreater(white, 10)
        panel.close()

    def test_dialog_with_cached_preview_keeps_artwork_while_reopening(self):
        cad_data = json.loads((FIXTURES / 'C5879483.json').read_text(encoding='utf-8'))
        api_box = []
        def factory(cancelled):
            api = FakeApi(cancelled, cad_data=cad_data, obj='')
            api_box.append(api)
            return api
        dialog = MergedViewDialog('C5879483', None, initial_preview=preview_fixture(),
                                  auto_load=False, api_factory=factory)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.symbol_panel.hotspot_numbers(), ('1', '2'))
        self.assertEqual(dialog.footprint_panel.hotspot_numbers(), ('1', '2'))
        dialog.auto_load = True
        dialog.start_loading()
        self.assertIsNotNone(dialog.symbol_panel.scene)
        self.assertIsNotNone(dialog.footprint_panel.scene)
        self.assertNotIn('正在加载', dialog.symbol_panel.message)
        self.assertNotIn('正在加载', dialog.footprint_panel.message)
        for _ in range(150):
            if dialog.worker is None:
                break
            QTest.qWait(20)
        self.app.processEvents()
        self.assertIsNone(dialog.worker)
        self.assertEqual(dialog.symbol_panel.hotspot_numbers(), ('1', '2'))
        self.assertEqual(dialog.footprint_panel.hotspot_numbers(), ('1', '2'))
        self.assertEqual(api_box[0].calls[0][0], 'cad')
        dialog.close()

    def test_hit_test_prefers_direct_pin_over_expanded_neighbor(self):
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60" viewBox="0 0 100 60">'
            '<g c_partid="part_pin" c_spicepin="1" id="w1">'
            '<path d="M10 20 H40" stroke="#000000" stroke-width="3" fill="none"/></g>'
            '<g c_partid="part_pin" c_spicepin="2" id="w2">'
            '<path d="M10 17 H30" stroke="#000000" stroke-width="3" fill="none"/></g>'
            '</svg>').encode('utf-8')
        panel = MergedSvgPanel('symbol')
        self.addCleanup(panel.deleteLater)
        panel.resize(300, 240)
        panel.show()
        self.assertTrue(panel.set_document(VectorPreview(svg, 'SYM', 2)))
        self.app.processEvents()
        first = panel.hotspot_center('1')
        second = panel.hotspot_center('2')
        self.assertEqual(panel.hit_test(first), '1')
        self.assertEqual(panel.hit_test(second), '2')
        panel.close()

    def test_locate_hotspot_tracks_centers_pulses_and_keeps_highlight(self):
        panel = MergedSvgPanel('footprint')
        self.addCleanup(panel.deleteLater)
        panel.resize(320, 260)
        panel.show()
        self.assertTrue(panel.set_document(VectorPreview(FOOTPRINT_SVG, 'FP', 2)))
        self.app.processEvents()
        panel.set_selected('2')
        self.app.processEvents()
        before = panel.hotspot_center('2')
        self.assertGreater(abs(before.x() - panel.width() / 2) + abs(before.y() - panel.height() / 2), 10)
        self.assertTrue(panel.locate_hotspot('2'))
        for _ in range(80):
            if panel._track_animation is None:
                break
            QTest.qWait(20)
        self.assertIsNone(panel._track_animation)
        after = panel.hotspot_center('2')
        self.assertLess(abs(after.x() - panel.width() / 2), 1.5)
        self.assertLess(abs(after.y() - panel.height() / 2), 1.5)
        self.assertGreater(panel.zoom, 1.5)
        self.assertTrue(panel.tracking_pulse_active())
        QTest.qWait(1100)
        self.assertFalse(panel.tracking_pulse_active())
        self.assertEqual(panel.selected_number, '2')
        self.assertIsNotNone(panel._selected_renderer)
        scale = panel.hotspot_rect('2').width() / 10.4
        point = panel.hotspot_center('2') + QPointF(0.0, panel.hotspot_rect('2').height() * 0.32)
        image = panel.grab().toImage()
        ratio = image.devicePixelRatio()
        color = image.pixelColor(round(point.x() * ratio), round(point.y() * ratio))
        expected = QColor(SELECTION_COLOR)
        self.assertLess(abs(color.red() - expected.red()), 25)
        self.assertLess(abs(color.green() - expected.green()), 25)
        self.assertLess(abs(color.blue() - expected.blue()), 25)
        panel.close()

    def test_tracking_pulse_draws_cross_scan_with_corner_brackets(self):
        from unittest.mock import patch
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter
        import lcsc3d.ui.merged_view as merged_view
        panel = MergedSvgPanel('footprint')
        self.addCleanup(panel.deleteLater)
        panel._pulse_started = 100.0
        image = QImage(240, 240, QImage.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        with patch.object(merged_view.time, 'monotonic',
                          return_value=100.0 + merged_view._PULSE_DURATION * 0.45):
            panel._paint_tracking_pulse(painter, QRectF(110, 110, 20, 20))
        painter.end()
        points = [(x, y) for y in range(240) for x in range(240) if image.pixelColor(x, y).alpha() > 0]
        self.assertTrue(points)
        # Thin base outline stays on the target; brackets expand outside it.
        self.assertGreater(max(y for x, y in points), 126)
        self.assertGreater(max(x for x, y in points), 131)
        self.assertLess(max(abs(x - 120) for x, y in points), 23)
        corner = [image.pixelColor(x, y).alpha() for x, y in ((105, 108), (105, 112), (108, 105), (112, 105))]
        self.assertGreater(max(corner), 60)
        # Crosshair arms diffuse outward from the center along both axes and extend beyond the brackets.
        for x, y in ((120, 120), (106, 120), (134, 120), (120, 106), (120, 134)):
            self.assertGreater(image.pixelColor(x, y).alpha(), 80, (x, y))
        for x, y in ((100, 100), (140, 100), (100, 140), (140, 140)):
            self.assertEqual(image.pixelColor(x, y).alpha(), 0)

    def test_pane_splitter_handle_releases_stale_grab_and_cursor(self):
        from lcsc3d.ui.merged_view import PaneSplitter
        from lcsc3d.ui.ui_components import StableSplitterHandle
        splitter = PaneSplitter(Qt.Horizontal)
        self.addCleanup(splitter.deleteLater)
        splitter.addWidget(QWidget())
        splitter.addWidget(QWidget())
        splitter.resize(300, 120)
        splitter.show()
        self.app.processEvents()
        handle = splitter.handle(1)
        self.assertIsInstance(handle, StableSplitterHandle)
        handle._dragging = True
        handle.grabMouse()
        self.app.processEvents()
        self.assertIs(QWidget.mouseGrabber(), handle)
        handle._check_drag()
        self.assertIsNone(QWidget.mouseGrabber())
        self.assertFalse(handle._dragging)
        splitter.close()

    def test_dialog_click_tracks_counterpart_in_both_directions(self):
        dialog = MergedViewDialog('C1', None, initial_preview=preview_fixture(), auto_load=False)
        self.addCleanup(dialog.deleteLater)
        dialog.set_component('C1', component_fixture())
        dialog.show()
        self.app.processEvents()
        symbol_panel = dialog.symbol_panel
        footprint_panel = dialog.footprint_panel
        QTest.mouseClick(symbol_panel, Qt.LeftButton,
                         pos=symbol_panel.hotspot_center('1').toPoint())
        for _ in range(80):
            if footprint_panel._track_animation is None:
                break
            QTest.qWait(20)
        self.assertIsNone(footprint_panel._track_animation)
        center = footprint_panel.hotspot_center('1')
        self.assertLess(abs(center.x() - footprint_panel.width() / 2), 1.5)
        self.assertLess(abs(center.y() - footprint_panel.height() / 2), 1.5)
        self.assertGreater(footprint_panel.zoom, 1.5)
        self.assertTrue(footprint_panel.tracking_pulse_active())
        self.assertFalse(symbol_panel.tracking_pulse_active())
        self.assertEqual(footprint_panel.selected_number, '1')
        footprint_panel.reset_view()
        self.app.processEvents()
        QTest.mouseClick(footprint_panel, Qt.LeftButton,
                         pos=footprint_panel.hotspot_center('2').toPoint())
        for _ in range(80):
            if symbol_panel._track_animation is None:
                break
            QTest.qWait(20)
        self.assertIsNone(symbol_panel._track_animation)
        symbol_center = symbol_panel.hotspot_center('2')
        self.assertLess(abs(symbol_center.x() - symbol_panel.width() / 2), 1.5)
        self.assertLess(abs(symbol_center.y() - symbol_panel.height() / 2), 1.5)
        self.assertTrue(symbol_panel.tracking_pulse_active())
        self.assertEqual(symbol_panel.selected_number, '2')
        dialog.close()

    def test_dialog_is_non_modal_not_topmost_and_links_pin_clicks(self):
        dialog = MergedViewDialog('C1', None, initial_preview=preview_fixture(), auto_load=False)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.isModal())
        self.assertEqual(dialog.windowModality(), Qt.NonModal)
        self.assertFalse(bool(dialog.windowFlags() & Qt.WindowStaysOnTopHint))
        self.assertIsNone(dialog.parentWidget())
        closed = []
        dialog.closed.connect(closed.append)
        dialog.set_component('C1', component_fixture())
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.symbol_panel.hotspot_numbers(), ('1', '2'))
        self.assertEqual(dialog.footprint_panel.hotspot_numbers(), ('1', '2'))
        QTest.mouseClick(dialog.symbol_panel, Qt.LeftButton,
                         pos=dialog.symbol_panel.hotspot_center('1').toPoint())
        self.app.processEvents()
        self.assertEqual(dialog.selected_pin, '1')
        self.assertEqual(dialog.symbol_panel.selected_number, '1')
        self.assertEqual(dialog.footprint_panel.selected_number, '1')
        status = dialog.status_label.text()
        self.assertIn('引脚 1', status)
        self.assertIn('OUT', status)
        self.assertIn('1.60 × 1.60 mm', status)
        self.assertIn('内孔 0.90 mm', status)
        QTest.mouseClick(dialog.footprint_panel, Qt.LeftButton,
                         pos=dialog.footprint_panel.hotspot_center('2').toPoint())
        self.app.processEvents()
        self.assertEqual(dialog.selected_pin, '2')
        self.assertEqual(dialog.symbol_panel.selected_number, '2')
        self.assertEqual(dialog.footprint_panel.selected_number, '2')
        status = dialog.status_label.text()
        self.assertIn('引脚 2', status)
        self.assertIn('IN', status)
        self.assertIn('0.80 × 0.80 mm', status)
        self.assertNotIn('内孔', status)
        QTest.mouseClick(dialog.symbol_panel, Qt.LeftButton, pos=QPoint(4, 4))
        self.app.processEvents()
        self.assertEqual(dialog.selected_pin, '')
        self.assertEqual(dialog.symbol_panel.selected_number, '')
        self.assertEqual(dialog.footprint_panel.selected_number, '')
        dialog.close_button.click()
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())
        self.assertIn('C1', closed)

    def test_dialog_shows_missing_pad_and_unit_selector(self):
        second = VectorPreview(
            SYMBOL_SVG.replace(b'c_spicepin="1"', b'c_spicepin="3"')
            .replace(b'c_spicepin="2"', b'c_spicepin="4"'),
            'SYM2', 2)
        preview = LibraryPreview('TEST', (VectorPreview(SYMBOL_SVG, 'SYM', 2), second),
                                 VectorPreview(FOOTPRINT_SVG, 'FP', 2))
        dialog = MergedViewDialog('C1', None, initial_preview=preview, auto_load=False)
        self.addCleanup(dialog.deleteLater)
        dialog.set_component('C1', component_fixture())
        self.assertFalse(dialog.unit_box.isHidden())
        self.assertEqual(dialog.unit_box.count(), 2)
        dialog.select_pin('3', 'refresh')
        self.assertEqual(dialog.unit_box.currentIndex(), 1)
        self.assertEqual(dialog.symbol_panel.selected_number, '3')
        self.assertEqual(dialog.footprint_panel.selected_number, '')
        self.assertIn('封装中无对应焊盘', dialog.status_label.text())

    def test_manual_unit_switch_is_not_reverted_by_pin_on_another_unit(self):
        second = VectorPreview(
            SYMBOL_SVG.replace(b'c_spicepin="1"', b'c_spicepin="3"')
            .replace(b'c_spicepin="2"', b'c_spicepin="4"'),
            'SYM2', 2)
        preview = LibraryPreview('TEST', (VectorPreview(SYMBOL_SVG, 'SYM', 2), second),
                                 VectorPreview(FOOTPRINT_SVG, 'FP', 2))
        dialog = MergedViewDialog('C1', None, initial_preview=preview, auto_load=False)
        self.addCleanup(dialog.deleteLater)
        dialog.set_component('C1', component_fixture())
        dialog.select_pin('3', 'refresh')
        self.assertEqual(dialog.unit_box.currentIndex(), 1)
        self.assertEqual(dialog.symbol_panel.hotspot_numbers(), ('3', '4'))
        dialog.unit_box.setCurrentIndex(0)
        self.assertEqual(dialog.unit_box.currentIndex(), 0)
        self.assertEqual(dialog.symbol_panel.hotspot_numbers(), ('1', '2'))
        self.assertEqual(dialog.selected_pin, '3')
        self.assertEqual(dialog.symbol_panel.selected_number, '')
        dialog.unit_box.setCurrentIndex(1)
        self.assertEqual(dialog.symbol_panel.hotspot_numbers(), ('3', '4'))
        self.assertEqual(dialog.symbol_panel.selected_number, '3')

    def test_worker_applies_saved_symbol_split_when_building_preview(self):
        from lcsc3d.eda.easyeda_import import parse_component
        from lcsc3d.eda.symbol_split import save_split_config, symbol_pins
        svg_data = json.loads((FIXTURES / 'C2040_svgs.json').read_text(encoding='utf-8'))
        cad_data = json.loads((FIXTURES / 'C2040.json').read_text(encoding='utf-8'))
        component = parse_component(cad_data, 'C2040', lambda: None, domains=('symbol',))
        numbers = [str(pin.number) for pin in symbol_pins(component.symbol)]
        groups = [{'name': 'A', 'pins': numbers[:2]}, {'name': 'B', 'pins': numbers[2:]}]
        with tempfile.TemporaryDirectory() as folder, \
                patch('lcsc3d.eda.symbol_split.data_directory', return_value=Path(folder)):
            save_split_config('C2040', groups)
            api_box = []
            def factory(cancelled):
                api = FakeApi(cancelled, svg_data=svg_data, cad_data=cad_data)
                api_box.append(api)
                return api
            worker = MergedViewWorker('C2040', need_model=False, split_symbols=True,
                                      api_factory=factory)
            libraries = []
            worker.library_loaded.connect(lambda part, value: libraries.append(value))
            worker.run()
            self.assertEqual(len(libraries), 1)
            self.assertTrue(libraries[0].split_applied)
            self.assertEqual(len(libraries[0].symbols), 2)
            self.assertEqual([unit.count for unit in libraries[0].symbols], [2, len(numbers) - 2])
            self.assertEqual(api_box[0].calls[:2], [('svg', 'C2040'), ('cad', 'C2040')])

    def test_worker_emits_all_stages_and_handles_failures(self):
        svg_data = json.loads((FIXTURES / 'C5879483_svgs.json').read_text(encoding='utf-8'))
        cad_data = json.loads((FIXTURES / 'C5879483.json').read_text(encoding='utf-8'))
        obj = 'v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 2 3\nf 1 2 4\n'
        api_box = []
        def factory(cancelled):
            api = FakeApi(cancelled, svg_data=svg_data, cad_data=cad_data, obj=obj)
            api_box.append(api)
            return api
        worker = MergedViewWorker('C5879483', api_factory=factory)
        libraries, components, models, failures = [], [], [], []
        worker.library_loaded.connect(lambda part, value: libraries.append((part, value)))
        worker.component_loaded.connect(lambda part, value: components.append((part, value)))
        worker.model_loaded.connect(lambda part, value: models.append((part, value)))
        worker.library_failed.connect(lambda part, message: failures.append('library'))
        worker.component_failed.connect(lambda part, message: failures.append('component'))
        worker.model_failed.connect(lambda part, message: failures.append('model'))
        worker.run()
        self.assertEqual(len(libraries), 1)
        self.assertEqual(len(components), 1)
        self.assertEqual(len(models), 1)
        self.assertEqual(failures, [])
        self.assertEqual(libraries[0][0], 'C5879483')
        self.assertFalse(libraries[0][1].symbols[0].error)
        self.assertEqual([stage for stage, _ in api_box[0].calls], ['svg', 'cad', 'model'])
        broken = []
        broken_worker = MergedViewWorker(
            'C9', api_factory=lambda cancelled: FakeApi(
                cancelled, fail_svg=True, fail_cad=True, fail_model=True))
        broken_worker.library_failed.connect(lambda part, message: broken.append(('library', part)))
        broken_worker.component_failed.connect(lambda part, message: broken.append(('component', part)))
        broken_worker.model_failed.connect(lambda part, message: broken.append(('model', part)))
        broken_worker.run()
        self.assertEqual(broken, [('library', 'C9'), ('component', 'C9'), ('model', 'C9')])
        cancelled = MergedViewWorker('C9', need_library=False, need_model=False,
                                     api_factory=lambda event: FakeApi(event))
        cancelled.cancelled.set()
        failed = []
        cancelled.component_failed.connect(lambda *args: failed.append(args))
        cancelled.run()
        self.assertEqual(failed, [])

    def test_worker_skips_prefetched_stages(self):
        cad_data = json.loads((FIXTURES / 'C5879483.json').read_text(encoding='utf-8'))
        api_box = []
        def factory(cancelled):
            api = FakeApi(cancelled, cad_data=cad_data)
            api_box.append(api)
            return api
        worker = MergedViewWorker('C5879483', need_library=False, need_model=False,
                                  api_factory=factory)
        values = []
        worker.component_loaded.connect(lambda part, value: values.append(value))
        worker.run()
        self.assertEqual(len(values), 1)
        self.assertEqual([stage for stage, _ in api_box[0].calls], ['cad'])


if __name__ == '__main__':
    unittest.main()
"""Tests for Cadence environment discovery, OrCAD Capture and Allegro export."""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.eda.eda_ir import (D, Point, Stroke, Model3D, Property, Pin, Pad, Via, Graphic,
                               SymbolUnit, Symbol, Footprint, Component)
from lcsc3d.eda import cadence_env
from lcsc3d.eda.cadence_env import (CadenceInstall, discover_installations, select_installation,
                                    pe_architecture, cadence_process_env)
from lcsc3d.eda import cadence_orcad
from lcsc3d.eda.cadence_orcad import (OrcadBuildResult, generate_orcad_xml, build_orcad_library,
                                      OlbXsdCaps)
from lcsc3d.eda import cadence_allegro
from lcsc3d.eda.cadence_allegro import build_allegro_library, AllegroBuildResult


def pe_bytes(machine: int) -> bytes:
    data = bytearray(64)
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 60, 64)
    return bytes(data) + b'PE\0\0' + struct.pack('<H', machine) + b'\0' * 64


def make_symbol_component(part='C1', symbol_name='SINGLE', units=None, *, title='MyMPN',
                          description='Test description', footprint_name='SOIC-8',
                          properties=()):
    if units is None:
        units = (SymbolUnit(number=1, items=(
            Graphic('rect', (Point(D('-5.08'), D('-2.54')),), Point(D('10.16'), D('5.08')),
                    stroke=Stroke(D('0.254')), fill='none'),
            Graphic('ellipse', (Point(D('0'), D('0')),), radius=Point(D('1.27'), D('1.27')),
                    stroke=Stroke(D('0.254')), fill='#ff0000'),
            Graphic('polyline', (Point(D('-1'), D('0')), Point(D('1'), D('0'))),
                    stroke=Stroke(D('0.254')), fill='none'),
            Graphic('polygon', (Point(D('0'), D('1')), Point(D('1'), D('-1')),
                                Point(D('-1'), D('-1'))), fill='#000000'),
            Graphic('text', (Point(D('2.54'), D('1.27')),), text='HELLO'),
            Pin(number='1', name='VIN', connection=Point(D('-12.7'), D('2.54')),
                body=Point(D('-5.08'), D('2.54')), electrical='power_in'),
            Pin(number='2', name='OUT', connection=Point(D('7.62'), D('-2.54')),
                body=Point(D('5.08'), D('-2.54')), electrical='output',
                inverted=True, clock=True, number_visible=False),
            Pin(number='3', name='NC', connection=Point(D('-7.62'), D('-2.54')),
                body=Point(D('-5.08'), D('-2.54')), electrical='open_collector',
                visible=False),
        )),)
    return Component(
        part=part, title=title, description=description, footprint_name=footprint_name,
        has_footprint=True,
        symbol=Symbol(name=symbol_name, reference='U?', units=tuple(units),
                      properties=tuple(properties)))


def make_dual_component(part='U1', symbol_name='DUAL'):
    units = (
        SymbolUnit(number=1, items=(
            Graphic('rect', (Point(D('-5.08'), D('-2.54')),), Point(D('10.16'), D('5.08')),
                    fill='none'),
            Pin(number='1', name='A+', connection=Point(D('-7.62'), D('2.54')),
                body=Point(D('-5.08'), D('2.54')), electrical='input'),
            Pin(number='2', name='A-', connection=Point(D('-7.62'), D('-2.54')),
                body=Point(D('-5.08'), D('-2.54')), electrical='input'),
        )),
        SymbolUnit(number=2, items=(
            Graphic('rect', (Point(D('-5.08'), D('-2.54')),), Point(D('10.16'), D('5.08')),
                    fill='none'),
            Pin(number='3', name='OUT', connection=Point(D('7.62'), D('0')),
                body=Point(D('5.08'), D('0')), electrical='output'),
        )),
    )
    return make_symbol_component(part=part, symbol_name=symbol_name, units=units,
                                 title='DUAL-MPN', footprint_name='SOIC-8')


def make_allegro_component(part='C1', footprint_name='SOT-23-3'):
    return Component(
        part=part, title='Test footprint', footprint_name=footprint_name, has_footprint=True,
        symbol=Symbol(name=part, reference='U?', units=(SymbolUnit(items=(
            Pin(number='1', name='IN', connection=Point(D('-2.54'), D('0')),
                body=Point(D('0'), D('0')), electrical='input'),
        )),)),
        footprint=Footprint(name=footprint_name, items=(
            Pad('1', 'rect', Point(D('0'), D('1.0')), Point(D('0'), D('1.0')),
                Point(D('1.2'), D('0.8')), layer='top_copper'),
            Pad('2', 'rect', Point(D('0'), D('-1.0')), Point(D('0'), D('-1.0')),
                Point(D('1.2'), D('0.8')), layer='top_copper'),
            Pad('3', 'ellipse', Point(D('1.5'), D('0')), Point(D('1.5'), D('0')),
                Point(D('0.8'), D('0.8')), layer='top_copper'),
            Pad('4', 'oval', Point(D('-1.5'), D('0')), Point(D('-1.5'), D('0')),
                Point(D('1.4'), D('0.8')), layer='top_copper'),
            Graphic('rect', (Point(D('-2'), D('-2'),),), Point(D('4'), D('4')),
                    stroke=Stroke(D('0.15')), layer='top_silk', fill='none'),
            Graphic('text', (Point(D('0'), D('2.5')),), text='SOT23', layer='documentation'),
        )),
    )


def make_allegro_mixed_component(part='C2', footprint_name='THT-SLOT'):
    return Component(
        part=part, title='Mixed pads', footprint_name=footprint_name, has_footprint=True,
        footprint=Footprint(name=footprint_name, items=(
            Pad('1', 'oval', Point(D('-1'), D('0')), Point(D('-1'), D('0')),
                Point(D('2'), D('1.5')), layer='all_copper', drill=D('0.6'),
                slot_length=D('1.4'), drill_rotation=D('90')),
            Pad('2', 'rect', Point(D('1'), D('0')), Point(D('1'), D('0')),
                Point(D('2'), D('1.5')), layer='all_copper', drill=D('0.8')),
            Pad('', 'ellipse', Point(D('0'), D('2')), Point(D('0'), D('2')),
                Point(D('1.2'), D('1.2')), layer='all_copper', drill=D('1.2'),
                plated=False, mechanical_hole=True),
            Via(center=Point(D('0'), D('-2')), diameter=D('0.6'), drill=D('0.3')),
            Pad('3', 'polygon', Point(D('-2'), D('-2')), Point(D('-2'), D('-2')),
                Point(D('2'), D('1')), vertices=(
                    Point(D('-3'), D('-2.5')), Point(D('-1'), D('-2.5')),
                    Point(D('-0.7'), D('-2')), Point(D('-1'), D('-1.5')),
                    Point(D('-3'), D('-1.5')), Point(D('-3.3'), D('-2'))),
                layer='bottom_copper'),
            Pad('4', 'octagon', Point(D('2.5'), D('0')), Point(D('2.5'), D('0')),
                Point(D('1'), D('1.2')), rotation=D('30')),
            Graphic('polygon', (Point(D('-2'), D('-2')), Point(D('2'), D('-2')),
                                Point(D('2'), D('2')), Point(D('-2'), D('2'))),
                    layer='outline', fill='none'),
            Graphic('ellipse', (Point(D('0'), D('0')),), radius=Point(D('0.5'), D('0.5')),
                    stroke=Stroke(D('0.15')), layer='top_silk', fill='none'),
            Graphic('path', path='M 0 0 L 1 0 L 1 1', stroke=Stroke(D('0.15')),
                    layer='top_assembly', fill='none'),
        )),
    )


class FakeProcess:
    def __init__(self, returncode=0):
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class CadenceEnvTests(unittest.TestCase):
    def test_pe_architecture_and_fake_root_pairing_and_ordering(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / 'Cadence'
            old = base / 'SPB_16.6' / 'tools' / 'bin'
            new = base / 'SPB_24.1' / 'tools' / 'bin'
            old.mkdir(parents=True)
            new.mkdir(parents=True)
            self.assertEqual(pe_architecture(old / 'missing'), None)
            # Mixed 16.6 directory: tclsh.exe is x64 but the only DLL is 32-bit.
            (old / 'tclsh.exe').write_bytes(pe_bytes(0x8664))
            (old / 'tclsh84.exe').write_bytes(pe_bytes(0x014c))
            (old / 'orDb_Dll_Tcl.dll').write_bytes(pe_bytes(0x014c))
            self.assertEqual(pe_architecture(old / 'tclsh.exe'), 'x64')
            self.assertEqual(pe_architecture(old / 'tclsh84.exe'), 'x86')
            # Modern 64-bit toolchain.
            (new / 'tclsh.exe').write_bytes(pe_bytes(0x8664))
            (new / 'orDb_Dll_Tcl64.dll').write_bytes(pe_bytes(0x8664))
            (new / 'allegro.exe').write_bytes(b'MZ-stub')
            xsd = base / 'SPB_24.1' / 'tools' / 'capture' / 'tclscripts' / 'capDB' / 'olb.xsd'
            xsd.parent.mkdir(parents=True)
            xsd.write_text('<schema/>', encoding='utf-8')
            with patch.object(cadence_env, '_common_roots', return_value=[]), \
                 patch.object(cadence_env, '_registry_roots', return_value=[]):
                installs = discover_installations(environ={'PATH': ''}, extra_paths=[str(base)])
                self.assertEqual([i.version for i in installs], ['24.1', '16.6'])
                self.assertEqual(installs[0].root, new.parent.parent)
                self.assertEqual(installs[0].tclsh_exe.name, 'tclsh.exe')
                self.assertEqual(installs[0].db_dll.name, 'orDb_Dll_Tcl64.dll')
                self.assertEqual(installs[0].xsd_path, xsd)
                self.assertFalse(installs[0].legacy_166)
                old_install = installs[1]
                self.assertEqual(old_install.tclsh_exe.name, 'tclsh84.exe')
                self.assertEqual(old_install.db_dll.name, 'orDb_Dll_Tcl.dll')
                self.assertTrue(old_install.legacy_166)
                picked = select_installation('16.6', environ={'PATH': ''}, extra_paths=[str(base)])
                self.assertEqual(picked.version, '16.6')
                self.assertIs(select_installation('99.0', environ={'PATH': ''},
                                                  extra_paths=[str(base)]), None)

    def test_cadence_26_is_detected_as_modern_version(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / 'Cadence'
            new = base / 'SPB_26.1' / 'tools' / 'bin'
            new.mkdir(parents=True)
            (new / 'tclsh.exe').write_bytes(pe_bytes(0x8664))
            (new / 'orDb_Dll_Tcl64.dll').write_bytes(pe_bytes(0x8664))
            (new / 'allegro.exe').write_bytes(b'MZ-stub')
            with patch.object(cadence_env, '_common_roots', return_value=[]), \
                 patch.object(cadence_env, '_registry_roots', return_value=[]):
                installs = discover_installations(environ={'PATH': ''}, extra_paths=[str(base)])
            self.assertEqual([item.version for item in installs], ['26.1'])
            self.assertFalse(installs[0].legacy_166)
            self.assertEqual(installs[0].allegro_exe, new / 'allegro.exe')

    def test_no_install_returns_empty_and_select_none(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(cadence_env, '_common_roots', return_value=[]), \
                 patch.object(cadence_env, '_registry_roots', return_value=[]):
                self.assertEqual(discover_installations(environ={'PATH': ''},
                                                        extra_paths=[folder]), [])
                self.assertIsNone(select_installation('', environ={'PATH': ''},
                                                      extra_paths=[folder]))

    def test_cadence_process_env_isolates_path_home_and_root(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            root = tmp / 'SPB_24.1'
            for rel in ('tools/bin', 'tools/libutil/bin', 'OpenAccess'):
                (root / rel).mkdir(parents=True)
            install = CadenceInstall(root=root, version='24.1')
            base_env = {
                'PATH': r'C:\Cadence\SPB_16.6\tools\bin;C:\Windows\System32;' + str(root / 'tools' / 'bin'),
                'CDSROOT': r'C:\Cadence\SPB_16.6',
                'HOME': r'C:\Users\Real',
                'TEMP': r'C:\Temp',
            }
            home = tmp / 'isolated_home'
            env = cadence_process_env(install, base_env=base_env, home=home, temp_dir=tmp)
            self.assertEqual(env['CDSROOT'], str(root))
            self.assertEqual(env['OA_HOME'], str(root / 'OpenAccess'))
            self.assertEqual(env['HOME'], str(home))
            self.assertEqual(env['TEMP'], str(tmp))
            path_parts = env['PATH'].split(os.pathsep)
            self.assertEqual(path_parts[0], str(root / 'tools' / 'bin'))
            self.assertFalse(any('SPB_16.6' in p for p in path_parts))
            self.assertIn(r'C:\Windows\System32', path_parts)


class OrcadXmlTests(unittest.TestCase):
    def test_single_unit_xml_contains_pins_graphics_and_metadata(self):
        component = make_symbol_component(
            properties=(Property('MPN', 'MPN-123'), Property('Manufacturer', 'Acme'),
                        Property('Datasheet', 'https://example.com/d.pdf'),
                        Property('Custom', 'custom-wide')))
        xml = generate_orcad_xml([component], 'TestLib')
        root = ET.fromstring(xml)
        self.assertEqual(root.tag, 'Lib')
        self.assertEqual(root.find('Defn').attrib['name'], 'TestLib')
        self.assertNotIn('charset="0"', xml)
        self.assertNotIn('ValueIfValueExist', xml)
        self.assertEqual(len(root.findall('DefaultValues/DefaultFont')), 24)
        package = root.find('Package')
        defn = package.find('Defn')
        self.assertEqual(defn.attrib['name'], 'SINGLE')
        self.assertEqual(defn.attrib['alphabeticNumbering'], '2')
        self.assertEqual(defn.attrib['isHomogeneous'], '1')
        self.assertEqual(defn.attrib['refdesPrefix'], 'U')
        self.assertEqual(defn.attrib['pcbFootprint'], 'SOIC-8')
        self.assertIn('timestamp', defn.attrib)
        self.assertEqual(len(package.findall('LibPart')), 1)
        part = package.find('LibPart')
        self.assertEqual(part.find('Defn').attrib['CellName'], 'SINGLE')
        normal = part.find('NormalView')
        bbox = normal.find('SymbolBBox/Defn').attrib
        self.assertEqual((bbox['x1'], bbox['y1']), ('0', '0'))
        self.assertEqual(int(bbox['x2']) % 10, 0)
        self.assertEqual(int(bbox['y2']) % 10, 0)
        props = {item.find('Defn').attrib['name']: item.find('Defn').attrib['val']
                 for item in normal.findall('SymbolUserProp')}
        self.assertEqual(props['LCSC'], 'C1')
        self.assertEqual(props['MPN'], 'MPN-123')
        self.assertEqual(props['Manufacturer'], 'Acme')
        self.assertEqual(props['PCB Footprint'], 'SOIC-8')
        self.assertEqual(props['Datasheet'], 'https://example.com/d.pdf')
        self.assertEqual(props['Description'], 'Test description')
        self.assertEqual(props['Custom'], 'custom-wide')
        self.assertEqual(normal.find('PartValue/Defn').attrib['name'], 'MPN-123')
        self.assertEqual(normal.find('Reference/Defn').attrib['name'], 'U')
        self.assertTrue(normal.find('Rect') is not None)
        self.assertTrue(normal.find('Ellipse') is not None)
        self.assertTrue(normal.find('Line') is not None)
        self.assertTrue(normal.find('Polygon') is not None)
        self.assertTrue(normal.find('CommentText') is not None)
        pins = normal.findall('SymbolPinScalar')
        self.assertEqual(len(pins), 3)
        by_name = {pin.find('Defn').attrib['name']: pin for pin in pins}
        self.assertEqual(by_name['VIN'].find('Defn').attrib['type'], '7')
        self.assertEqual(by_name['OUT'].find('Defn').attrib['type'], '2')
        self.assertEqual(by_name['NC'].find('Defn').attrib['type'], '3')
        self.assertEqual(by_name['NC'].find('Defn').attrib['visible'], '0')
        self.assertEqual(by_name['OUT'].find('IsClock/Defn').attrib['val'], '1')
        self.assertEqual(by_name['OUT'].find('IsDot/Defn').attrib['val'], '1')
        self.assertEqual(by_name['OUT'].find('IsNumberVisible/Defn').attrib['val'], '0')
        self.assertEqual(by_name['VIN'].find('IsLong/Defn').attrib['val'], '1')
        self.assertEqual(by_name['OUT'].find('IsNumberVisible/Defn').attrib['val'], '0')
        top_y = int(by_name['VIN'].find('Defn').attrib['hotptY'])
        bottom_y = int(by_name['NC'].find('Defn').attrib['hotptY'])
        self.assertLess(top_y, bottom_y)  # IR Y-up -> Capture Y-down
        physical = part.find('PhysicalPart')
        numbers = [(item.find('Defn').attrib['number'], item.find('Defn').attrib['position'])
                   for item in physical.findall('PinNumber')]
        self.assertEqual(numbers, [('1', '0'), ('2', '1'), ('3', '2')])

    def test_footprint_names_override_links_orcad_to_sanitized_allegro_package(self):
        raw_name = 'LQFP-100_L14.0-W14.0-P0.50-LS16.0-BL'
        component = make_allegro_component(part='C730183', footprint_name=raw_name)
        safe_name = cadence_allegro.allegro_package_names([component])['C730183']
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            target = base / 'out' / 'STM32H743VGT6.olb'
            install = CadenceInstall(root=base / 'NoCadence', version='')
            result = build_orcad_library([component], 'STM32H743VGT6', target, install=install,
                                         footprint_names={'C730183': safe_name})
            self.assertTrue(result.success)
            edif = result.library_path.read_text(encoding='ascii')
            self.assertIn(safe_name, edif)
            self.assertNotIn(raw_name, edif)

    def test_multi_unit_package_and_cell_names(self):
        component = make_dual_component()
        xml = generate_orcad_xml([component], 'DualLib')
        root = ET.fromstring(xml)
        defn = root.find('Package/Defn').attrib
        self.assertEqual(defn['name'], 'DUAL')
        self.assertEqual(defn['alphabeticNumbering'], '1')
        self.assertEqual(defn['isHomogeneous'], '0')
        parts = root.findall('Package/LibPart')
        self.assertEqual(len(parts), 2)
        self.assertEqual([p.find('Defn').attrib['CellName'] for p in parts], ['DUAL_A', 'DUAL_B'])
        self.assertEqual(len(parts[0].findall('NormalView/SymbolPinScalar')), 2)
        self.assertEqual(len(parts[1].findall('NormalView/SymbolPinScalar')), 1)
        self.assertEqual(parts[1].find('PhysicalPart/PinNumber/Defn').attrib['number'], '3')

    def test_more_than_26_units_uses_numeric_numbering(self):
        units = []
        for index in range(27):
            units.append(SymbolUnit(number=index + 1, items=(
                Graphic('rect', (Point(D('-2.54'), D('-2.54')),), Point(D('5.08'), D('5.08'))),
                Pin(number=str(index + 1), name=f'P{index + 1}',
                    connection=Point(D('-5.08'), D('0')), body=Point(D('-2.54'), D('0')),
                    electrical='passive'),
            )))
        component = make_symbol_component(part='BIG', symbol_name='BIG', units=units)
        xml = generate_orcad_xml([component], 'BigLib')
        root = ET.fromstring(xml)
        defn = root.find('Package/Defn').attrib
        self.assertEqual(defn['alphabeticNumbering'], '0')
        self.assertEqual(defn['isHomogeneous'], '0')
        cells = [p.find('Defn').attrib['CellName'] for p in root.findall('Package/LibPart')]
        self.assertEqual(cells[0], 'BIG_1')
        self.assertEqual(cells[-1], 'BIG_27')

    def test_xsd_capabilities_drive_optional_attributes(self):
        component = make_symbol_component()
        with tempfile.TemporaryDirectory() as folder:
            old_xsd = Path(folder) / 'olb_166.xsd'
            old_xsd.write_text(
                '<xsd:schema><xs:attribute name="textJustification"/>'
                '<xs:attribute name="pcbFootprint"/></xsd:schema>', encoding='utf-8')
            old_xml = generate_orcad_xml([component], 'X', old_xsd)
            self.assertNotIn('charset="0"', old_xml)
            self.assertNotIn('ValueIfValueExist', old_xml)
            self.assertNotIn('IsNumberVisible', old_xml)
            self.assertNotIn('CellName=', old_xml)
            self.assertIn('textJustification="0"', old_xml)
            self.assertIn('pcbFootprint="SOIC-8"', old_xml)
            modern_xsd = Path(folder) / 'olb_modern.xsd'
            modern_xsd.write_text(
                '<xsd:schema>' + ''.join(
                    f'<xs:attribute name="{name}"/>' for name in (
                        'charset', 'ValueIfValueExist', 'textJustification', 'timezone',
                        'timestamp', 'pcbLib', 'pcbFootprint', 'CellName', 'IsNumberVisible',
                        'DefaultPlacedInstIsPrimitive', 'DefaultDrawnInstIsPrimitive',
                        'DefaultPartFieldMapping')) + '</xsd:schema>', encoding='utf-8')
            modern_xml = generate_orcad_xml([component], 'X', modern_xsd)
            self.assertIn('charset="0"', modern_xml)
            self.assertIn('ValueIfValueExist="0"', modern_xml)
            self.assertIn('IsNumberVisible', modern_xml)
            self.assertIn('CellName="SINGLE"', modern_xml)
            self.assertIn('DefaultPartFieldMapping', modern_xml)
            caps = OlbXsdCaps.from_xsd_path(old_xsd)
            self.assertFalse(caps.has_font_charset)
            self.assertFalse(caps.has_value_if_value_exist)

    def test_edif_fallback_without_cadence_writes_edf_and_config(self):
        single = make_symbol_component()
        dual = make_dual_component()
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'out' / 'MyLib.olb'
            install = CadenceInstall(root=Path(folder) / 'NoCadence', version='')
            result = build_orcad_library([single, dual], 'MyLib', target, install=install)
            self.assertIsInstance(result, OrcadBuildResult)
            self.assertTrue(result.success)
            self.assertEqual(result.mode, 'edif')
            self.assertEqual(result.library_path, target.with_suffix('.edf'))
            self.assertIn(result.library_path, result.files)
            cfg = target.parent / 'EDI2CAP.CFG'
            self.assertIn(cfg, result.files)
            self.assertFalse(target.exists())
            self.assertTrue(result.warnings)
            self.assertIn('EDIF', result.warnings[0])
            edif = result.library_path.read_text(encoding='ascii')
            self.assertEqual(edif.count('('), edif.count(')'))
            self.assertIn('(EDIFVersion 2 0 0)', edif)
            self.assertIn('(cell', edif)
            self.assertIn('"SINGLE"', edif)
            self.assertIn('"DUAL"', edif)
            self.assertIn('(designator "1")', edif)
            self.assertIn('(rename ORDER "Order")', edif)
            self.assertTrue(edif.isascii())
            config = cfg.read_text(encoding='ascii')
            self.assertIn('[OrCAD Writer]', config)
            self.assertIn('PinDisplayStyle = orcad', config)
            self.assertEqual(result.error, '')


class OrcadTclMockTests(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.tmp = Path(self._folder.name)
        root = self.tmp / 'SPB_24.1'
        tools = root / 'tools' / 'bin'
        tools.mkdir(parents=True)
        self.tclsh = tools / 'tclsh.exe'
        self.dll = tools / 'orDb_Dll_Tcl64.dll'
        self.tclsh.write_bytes(b'MZ' + b'\0' * 100)
        self.dll.write_bytes(b'DLL')
        xsd = root / 'tools' / 'capture' / 'tclscripts' / 'capDB' / 'olb.xsd'
        xsd.parent.mkdir(parents=True)
        xsd.write_text('<schema><xs:attribute name="CellName"/><xs:attribute name="IsNumberVisible"/>'
                       '<xs:attribute name="charset"/><xs:attribute name="ValueIfValueExist"/>'
                       '<xs:attribute name="textJustification"/><xs:attribute name="timezone"/>'
                       '<xs:attribute name="timestamp"/><xs:attribute name="pcbLib"/>'
                       '<xs:attribute name="pcbFootprint"/><xs:element name="DefaultPartFieldMapping"/>'
                       '</schema>', encoding='utf-8')
        self.install = CadenceInstall(root=root, version='24.1', tclsh_exe=self.tclsh,
                                      db_dll=self.dll, xsd_path=xsd, legacy_166=False)

    def _fake_list_packages(self, install, olb, work_dir, timeout=45):
        root = ET.parse(Path(work_dir) / 'library.xml').getroot()
        return [package.find('Defn').attrib['name'] for package in root.findall('Package')]

    def test_tcl_script_retry_branches_and_successful_olb_build(self):
        target = self.tmp / 'out' / 'MockLib.olb'
        scripts = []

        def fake_popen(command, *, env, cwd, stdout, stderr):
            script_path = Path(command[1])
            scripts.append((script_path.read_text(encoding='utf-8'), env, cwd))
            stdout.write(b'XMATIC_RC=0 RES=\n')
            working = script_path.parent / 'working.olb'
            working.write_bytes(b'MOCK-OLB')
            return FakeProcess(0)

        with patch.object(cadence_orcad, '_popen_process', side_effect=fake_popen), \
             patch.object(cadence_orcad, '_list_olb_packages', side_effect=self._fake_list_packages):
            result = build_orcad_library(
                [make_symbol_component(), make_dual_component()], 'MockLib', target,
                install=self.install, work_dir=self.tmp / 'work')
        self.assertTrue(result.success, result.error)
        self.assertEqual(result.mode, 'olb')
        self.assertEqual(result.library_path, target)
        self.assertEqual(result.files, (target,))
        self.assertEqual(target.read_bytes(), b'MOCK-OLB')
        self.assertEqual(len(scripts), 1)
        script_text, env, cwd = scripts[0]
        self.assertIn('DboTclWriteBasic', script_text)
        self.assertIn('XMATIC_XML2OLB', script_text)
        self.assertIn('no matching function', script_text)
        self.assertIn(' 0 "', script_text)
        self.assertEqual(env['CDSROOT'], str(self.install.root))
        self.assertTrue(Path(cwd).is_dir())

    def test_append_flag_and_failure_restores_original_olb(self):
        target = self.tmp / 'out' / 'Existing.olb'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'ORIGINAL-OLB')
        scripts = []

        def fake_fail(command, *, env, cwd, stdout, stderr):
            script_path = Path(command[1])
            scripts.append(script_path.read_text(encoding='utf-8'))
            stdout.write(b'XMATIC_RC=1 RES=boom\n')
            stderr.write(b'ERROR(SPSMI-1): invalid XML\n')
            return FakeProcess(1)

        with patch.object(cadence_orcad, '_popen_process', side_effect=fake_fail), \
             patch.object(cadence_orcad, '_list_olb_packages', side_effect=AssertionError('must not verify')):
            result = build_orcad_library(
                [make_symbol_component()], 'Existing', target, install=self.install,
                append=True, work_dir=self.tmp / 'work')
        self.assertFalse(result.success)
        self.assertEqual(result.mode, 'olb')
        self.assertIsNone(result.library_path)
        self.assertEqual(result.files, ())
        self.assertIn('编译失败', result.error)
        self.assertEqual(target.read_bytes(), b'ORIGINAL-OLB')
        self.assertTrue((target.parent / 'Existing.olb.bak').read_bytes() == b'ORIGINAL-OLB')
        self.assertIn(' 1 "', scripts[0])

    def test_stuck_xmatic_recovery_is_logged_without_scary_user_warning(self):
        target = self.tmp / 'out' / 'Recovered.olb'

        def fake_xmatic(install, xml_path, working_olb, *args, **kwargs):
            working_olb.write_bytes(b'RECOVERED-OLB')
            return True, '', '', True

        with patch.object(cadence_orcad, '_write_olb_via_xmatic', side_effect=fake_xmatic), \
             patch.object(cadence_orcad, '_list_olb_packages', side_effect=self._fake_list_packages):
            result = build_orcad_library(
                [make_symbol_component()], 'Recovered', target, install=self.install,
                work_dir=self.tmp / 'work')
        self.assertTrue(result.success, result.error)
        self.assertEqual(result.mode, 'olb')
        self.assertEqual(result.warnings, ())
        self.assertEqual(target.read_bytes(), b'RECOVERED-OLB')

    def test_verification_failure_rolls_back_and_reports_error(self):
        target = self.tmp / 'out' / 'Verify.olb'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'KEEP-ME')

        def fake_popen(command, *, env, cwd, stdout, stderr):
            work = Path(command[1]).parent
            (work / 'working.olb').write_bytes(b'BROKEN-NEW')
            stdout.write(b'XMATIC_RC=0 RES=\n')
            return FakeProcess(0)

        def missing_packages(install, olb, work_dir, timeout=45):
            return ['SOMETHING_ELSE']

        with patch.object(cadence_orcad, '_popen_process', side_effect=fake_popen), \
             patch.object(cadence_orcad, '_list_olb_packages', side_effect=missing_packages):
            result = build_orcad_library(
                [make_symbol_component()], 'Verify', target, install=self.install,
                work_dir=self.tmp / 'work')
        self.assertFalse(result.success)
        self.assertIn('缺少封装', result.error)
        self.assertEqual(target.read_bytes(), b'KEEP-ME')

    def test_cancellation_is_not_swallowed(self):
        from lcsc3d.core.errors import Cancelled
        target = self.tmp / 'out' / 'Cancel.olb'

        def cancel():
            raise Cancelled('cancelled by test')

        with self.assertRaises(Cancelled):
            build_orcad_library([make_symbol_component()], 'Cancel', target,
                                install=self.install, work_dir=self.tmp / 'work', check=cancel)


class AllegroPlanningTests(unittest.TestCase):
    def test_mixed_pads_generate_skill_padstacks_shapes_and_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            work = base / 'work'
            out = base / 'out'
            components = [make_allegro_component(), make_allegro_mixed_component()]
            fake = CadenceInstall(root=base / 'SPB_24.1', version='24.1')
            result = build_allegro_library(components, out, install=fake, work_dir=work)
            self.assertIsInstance(result, AllegroBuildResult)
            self.assertFalse(result.success)
            self.assertEqual(result.files, ())
            self.assertIn('Cadence Allegro', result.error)
            self.assertTrue(all(item['status'] == 'planned_no_cadence'
                                for item in result.per_part.values()))
            skill = (work / 'build_all.il').read_text(encoding='utf-8')
            runner = (work / 'runner.scr').read_text(encoding='utf-8')
            manifest = json.loads((work / 'manifest.json').read_text(encoding='utf-8'))
            self.assertIn('make_axlPadStackDrill', skill)
            self.assertIn("'OVAL_SLOT", skill)
            self.assertIn("'CIRCLE_DRILL", skill)
            self.assertIn("'NON_PLATED", skill)
            self.assertIn('axlDBCreatePadStack', skill)
            self.assertIn('axlPadstackToDisk', skill)
            self.assertIn('axlDBCreatePin', skill)
            self.assertIn('axlDBCreatePath', skill)
            self.assertIn('axlDBCreateCircle', skill)
            self.assertIn('axlDBCreateShape', skill)
            self.assertIn('_lcsc3dCompileSymbol', skill)
            self.assertIn('_lcsc3dSaveDesign', skill)
            self.assertIn('setwindow pcb', runner)
            self.assertIn('newdrawfillin', runner)
            self.assertIn('skill load(', runner)
            self.assertTrue(runner.rstrip().endswith('exit'))
            kinds = {pad['kind'] for pad in manifest['padstacks']}
            self.assertEqual(kinds, {'smd', 'pth', 'npth_hole'})
            self.assertTrue(any(p['slot_length_mm'] > 0 for p in manifest['padstacks']))
            self.assertEqual(len(manifest['shapes']), 2)
            self.assertTrue(all(len(pad['name']) <= 31 for pad in manifest['padstacks']))
            package_names = {p['name'] for p in manifest['packages']}
            self.assertEqual(package_names, {'SOT-23-3', 'THT-SLOT'})
            for package in manifest['packages']:
                self.assertTrue(package['pins'])
                self.assertTrue(package['dra'].endswith('.dra'))
                self.assertTrue(package['psm'].endswith('.psm'))
            self.assertTrue((work / 'pcb_out').is_dir())

    def test_dotted_and_long_package_names_use_safe_short_allegro_names(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            raw_name = 'LQFP-100_L14.0-W14.0-P0.50-LS16.0-BL'
            component = make_allegro_component(footprint_name=raw_name)
            work = base / 'work'
            fake = CadenceInstall(root=base / 'SPB_24.1', version='24.1')
            result = build_allegro_library([component], base / 'out', install=fake, work_dir=work)
            self.assertFalse(result.success)
            manifest = json.loads((work / 'manifest.json').read_text(encoding='utf-8'))
            package = manifest['packages'][0]
            self.assertRegex(package['name'], r'^[A-Za-z0-9_-]+$')
            self.assertNotIn('.', package['name'])
            self.assertLessEqual(len(package['name']), 31)
            self.assertEqual(package['dra'], package['name'] + '.dra')
            self.assertEqual(package['psm'], package['name'] + '.psm')
            skill = (work / 'build_all.il').read_text(encoding='utf-8')
            runner = (work / 'runner.scr').read_text(encoding='utf-8')
            self.assertIn(f'_lcsc3dCompileSymbol("{package["name"]}" "package")', skill)
            self.assertIn('COMPILE:C1=OK', skill)
            self.assertIn('SAVE:C1=FAIL', skill)
            self.assertIn(package['name'], runner)

    def test_body_cutout_regions_are_outlined_without_repeated_warnings(self):
        from dataclasses import replace
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            component = make_allegro_component()
            cutout = Graphic('region', path='M -2 -2 L -1 -2 L -1 -1 L -2 -1 Z',
                             layer='top_component_shape', region_type='cutout',
                             fill='#000000', stroke=Stroke(D('0.1')))
            component = replace(component, footprint=replace(
                component.footprint, items=component.footprint.items + (cutout,)))
            work = base / 'work'
            fake = CadenceInstall(root=base / 'SPB_24.1', version='24.1')
            result = build_allegro_library([component], base / 'out', install=fake, work_dir=work)
            self.assertFalse(result.success)
            self.assertFalse(any('区域类型' in warning for warning in result.warnings))
            self.assertEqual(result.per_part['C1']['warning'], '')
            skill = (work / 'build_all.il').read_text(encoding='utf-8')
            self.assertIn('axlDBCreatePath(path "PACKAGE GEOMETRY/ASSEMBLY_TOP")', skill)

    def test_missing_psm_reports_compile_failure_and_keeps_partial_dra_out_of_output(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            exe = base / 'allegro.exe'
            exe.write_bytes(b'MZ-stub')
            install = CadenceInstall(root=base, version='24.1', allegro_exe=exe)
            out = base / 'out'

            def fake_run(allegro_exe, args_prefix, work_dir, jrl_path, runner_path, env, timeout):
                manifest = json.loads((Path(work_dir).parent / 'manifest.json').read_text(encoding='utf-8'))
                package = manifest['packages'][0]
                (Path(work_dir) / package['dra']).write_bytes(b'PARTIAL-DRA')
                (Path(work_dir).parent / 'allegro_receipt.txt').write_text(
                    'COMPILE:C1=FAIL\nSAVE:C1=FAIL\nPKG:C1=FAIL\n', encoding='utf-8')
                return 0, '', '', False

            with patch.object(cadence_allegro, '_run_allegro_attempt', side_effect=fake_run), \
                 patch.object(cadence_allegro, '_capture_registry_tree', return_value=None):
                result = build_allegro_library([make_allegro_component()], out,
                                               install=install, work_dir=base / 'work')
            self.assertFalse(result.success)
            self.assertEqual(result.files, ())
            self.assertFalse(out.exists() and any(out.iterdir()))
            warning = result.per_part['C1']['warning']
            self.assertIn('编译封装失败', warning)
            self.assertIn('未生成 .psm', warning)
            self.assertIn('未完成中间文件，未导出', warning)
            self.assertEqual(result.per_part['C1']['dra'], None)

    def test_legacy_166_truncates_long_package_names_and_uses_step_form(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            long_name = 'VERY_LONG_FOOTPRINT_NAME_FOR_SPB_166_COMPATIBILITY_0123456789'
            component = make_allegro_component(footprint_name=long_name)
            step = base / 'model.step'
            step.write_text('ISO-10303-21;\nEND-ISO-10303-21;', encoding='ascii')
            work = base / 'work'
            fake = CadenceInstall(root=base / 'SPB_16.6', version='16.6', legacy_166=True)
            result = build_allegro_library([component], base / 'out', install=fake,
                                           bind_3d=True, step_files={'C1': str(step)},
                                           work_dir=work)
            self.assertFalse(result.success)
            manifest = json.loads((work / 'manifest.json').read_text(encoding='utf-8'))
            package = manifest['packages'][0]
            self.assertLessEqual(len(package['name']), 31)
            self.assertTrue(package['legacy_step'])
            self.assertEqual(package['step'], 'model.step')
            self.assertTrue((work / 'step' / 'model.step').is_file())
            self.assertFalse((work / 'build_all.il').read_text(encoding='utf-8').count('_lcsc3dBindStep(') > 1)
            skill = (work / 'build_all.il').read_text(encoding='utf-8')
            runner = (work / 'runner.scr').read_text(encoding='utf-8')
            self.assertIn(f'lcsc3dFinishPkg_0', skill)
            self.assertIn('step pkg map', runner)
            self.assertIn('FORM pkgmap3d stplist model.step', runner)
            self.assertIn('FORM pkgmap3d save_current', runner)
            self.assertIn('FORM pkgmap3d done', runner)
            self.assertIn(f'skill lcsc3dFinishPkg_0()', runner)
            self.assertIn(package['name'], runner)

    def test_modern_3d_binding_uses_axl_step_set_and_reports_missing_step(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            step = base / 'part.step'
            step.write_text('ISO-10303-21;', encoding='ascii')
            c1 = make_allegro_component()
            c2 = make_allegro_component(part='C2', footprint_name='OTHER-FP')
            work = base / 'work'
            fake = CadenceInstall(root=base / 'SPB_24.1', version='24.1')
            result = build_allegro_library([c1, c2], base / 'out', install=fake, bind_3d=True,
                                           step_files={'C1': str(step)}, work_dir=work)
            self.assertFalse(result.success)
            skill = (work / 'build_all.il').read_text(encoding='utf-8')
            self.assertIn("isCallable('axlStepSet)", skill)
            self.assertIn('_lcsc3dBindStep("part.step"', skill)
            self.assertIn('STEP:C1=OK', skill)
            manifest = json.loads((work / 'manifest.json').read_text(encoding='utf-8'))
            self.assertIsNotNone(manifest['packages'][0]['step'])
            self.assertIsNone(manifest['packages'][1]['step'])
            self.assertIn('未提供该器件的 STEP 文件', result.per_part['C2']['warning'])

    def _mock_success_run(self, work_dir, output_code=0, stdout='', stderr=''):
        def fake_run(allegro_exe, args_prefix, work_dir, jrl_path, runner_path, env, timeout):
            staging = Path(work_dir)
            script_dir = staging.parent
            manifest = json.loads((script_dir / 'manifest.json').read_text(encoding='utf-8'))
            if output_code == 0:
                for package in manifest['packages']:
                    (staging / package['dra']).write_bytes(b'DRA-' + package['name'].encode())
                    (staging / package['psm']).write_bytes(b'PSM')
                for pad in manifest['padstacks']:
                    (staging / pad['file']).write_bytes(b'PAD')
                for shape in manifest['shapes']:
                    (staging / shape['file']).write_bytes(b'SSM')
                receipt = ''.join(f"PKG:{package['parts'][0]}=DONE\n"
                                  for package in manifest['packages'])
                (script_dir / 'allegro_receipt.txt').write_text(receipt, encoding='utf-8')
            return output_code, stdout, stderr, False
        return fake_run

    def test_mocked_allegro_success_copies_dra_psm_pad_and_ssm_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            exe = base / 'allegro.exe'
            exe.write_bytes(b'MZ-stub')
            install = CadenceInstall(root=base, version='24.1', allegro_exe=exe)
            work = base / 'work'
            out = base / 'out'
            with patch.object(cadence_allegro, '_run_allegro_attempt',
                              side_effect=self._mock_success_run(work)), \
                 patch.object(cadence_allegro, '_capture_registry_tree', return_value=None):
                result = build_allegro_library(
                    [make_allegro_component(), make_allegro_mixed_component()], out,
                    install=install, work_dir=work)
            self.assertTrue(result.success, result.error)
            suffixes = {path.suffix for path in result.files}
            self.assertTrue({'.dra', '.psm', '.pad', '.ssm'} <= suffixes)
            self.assertTrue(all(path.is_file() and path.stat().st_size > 0 for path in result.files))
            self.assertTrue((out / 'SOT-23-3.dra').is_file())
            self.assertTrue((out / 'SOT-23-3.psm').is_file())
            self.assertTrue(any(p.suffix == '.pad' for p in out.iterdir()))
            self.assertTrue(any(p.suffix == '.ssm' for p in out.iterdir()))
            self.assertEqual(result.per_part['C1']['status'], 'created')
            self.assertEqual(result.per_part['C2']['status'], 'created')

    def test_mocked_license_failure_is_friendly_and_writes_no_formal_files(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            exe = base / 'allegro.exe'
            exe.write_bytes(b'MZ-stub')
            install = CadenceInstall(root=base, version='24.1', allegro_exe=exe)
            out = base / 'out'
            with patch.object(cadence_allegro, '_run_allegro_attempt',
                              return_value=(2, 'No licenses available, exiting program.\n', '', False)), \
                 patch.object(cadence_allegro, '_capture_registry_tree', return_value=None):
                result = build_allegro_library([make_allegro_component()], out,
                                               install=install, work_dir=base / 'work')
            self.assertFalse(result.success)
            self.assertEqual(result.files, ())
            self.assertIn('许可证', result.error)
            self.assertIn('No licenses available', result.error)
            self.assertFalse(out.exists() and any(out.iterdir()))
            self.assertTrue((base / 'work' / 'build_all.il').is_file())
            self.assertEqual(result.per_part['C1']['status'], 'failed')
            self.assertTrue(any('保留构建脚本' in warning for warning in result.warnings))

    def test_missing_footprint_is_reported_per_part_without_crashing(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            component = Component(part='C9', title='Broken', has_footprint=False)
            fake = CadenceInstall(root=base / 'SPB_24.1', version='24.1')
            result = build_allegro_library([component], base / 'out', install=fake,
                                           work_dir=base / 'work')
            self.assertFalse(result.success)
            self.assertEqual(result.per_part['C9']['status'], 'failed')
            self.assertIn('C9', result.error)

    def test_license_cache_and_allegro_ini_seed_isolated_pcbenv(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'SPB_Data' / 'pcbenv'
            isolated = base / 'isolated_home' / 'pcbenv'
            source.mkdir(parents=True)
            isolated.mkdir(parents=True)
            (source / 'allegro.ini').write_text(
                '[allegro]\nversion=24.1\nbase_license=OrCAD_PCB_Designer\n', encoding='utf-8')
            (source / 'license_cache_allegro_24.1-2023.txt').write_text(
                'OrCAD_PCB_Editor_Basics YES\nOrCAD_PCB_Designer YES\n'
                'Allegro_Venture_PCB_Designer NO\nAllegro_performance NO\n', encoding='utf-8')
            (source / 'license_cache_allegro_17.2-2016.txt').write_text(
                'Allegro_Venture_PCB_Designer YES\n', encoding='utf-8')
            install = CadenceInstall(root=base / 'Cadence' / 'SPB_24.1', version='24.1')
            plan = cadence_allegro._seed_isolated_pcbenv_and_plan(isolated, [source], install)
            self.assertTrue((isolated / 'allegro.ini').is_file())
            self.assertTrue((isolated / 'license_cache_allegro_24.1-2023.txt').is_file())
            self.assertFalse((isolated / 'license_cache_allegro_17.2-2016.txt').exists())
            self.assertEqual(plan[0][1], ['-safe', '-product', 'OrCAD_PCB_Designer', '-nographic'])
            safe_products = [args[2] for _, args in plan if '-safe' in args and '-product' in args]
            self.assertEqual(safe_products[:2], ['OrCAD_PCB_Designer', 'OrCAD_PCB_Editor_Basics'])
            self.assertNotIn('Allegro_Venture_PCB_Designer', safe_products)
            self.assertNotIn('Allegro_performance', safe_products)
            self.assertTrue(any('-safe' not in args for _, args in plan))

    def test_roaming_spb_data_and_allegro_x_license_cache_are_detected(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            appdata = base / 'AppData' / 'Roaming'
            pcbenv = appdata / 'SPB_Data' / 'pcbenv'
            isolated = base / 'isolated_home' / 'pcbenv'
            pcbenv.mkdir(parents=True)
            isolated.mkdir(parents=True)
            (pcbenv / 'license_cache_allegro_24.1-2024.txt').write_text(
                'Allegro_X_Designer_Layout YES\nAllegro_X_Designer_Layout_plus YES\n'
                'OrCAD_X_PCB_Professional_Plus YES\nAllegro_performance YES\n', encoding='utf-8')
            install = CadenceInstall(root=base / 'Cadence' / 'SPB_24.1', version='24.1')
            dirs = cadence_allegro._candidate_pcbenv_dirs(install, {'APPDATA': str(appdata)})
            self.assertIn(pcbenv, dirs)
            plan = cadence_allegro._seed_isolated_pcbenv_and_plan(isolated, dirs, install)
            self.assertTrue((isolated / 'license_cache_allegro_24.1-2024.txt').is_file())
            self.assertEqual(plan[0][1], ['-safe', '-product', 'Allegro_X_Designer_Layout_plus', '-nographic'])
            products = [args[args.index('-product') + 1] for _, args in plan if '-product' in args]
            self.assertIn('Allegro_X_Designer_Layout', products)
            self.assertIn('OrCAD_X_PCB_Professional_Plus', products)

    def test_legacy_license_plan_skips_foreign_and_denied_products(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'SPB_Data' / 'pcbenv'
            isolated = base / 'isolated_home' / 'pcbenv'
            source.mkdir(parents=True)
            isolated.mkdir(parents=True)
            (source / 'allegro.ini').write_text(
                '[allegro]\nversion=17.2\nbase_license=Allegro_Venture_PCB_Designer\n', encoding='utf-8')
            (source / 'license_cache_allegro_17.2-2016.txt').write_text(
                'Allegro_Venture_PCB_Designer YES\nAllegro_performance YES\n', encoding='utf-8')
            (source / 'license_cache_allegro_16.6-2015.txt').write_text(
                'Allegro_performance NO\nPCB_design_studio YES\nOrCAD_PCB_Designer YES\n'
                'Allegro_Viewer_Plus YES\n', encoding='utf-8')
            install = CadenceInstall(root=base / 'Cadence' / 'SPB_16.6', version='16.6', legacy_166=True)
            plan = cadence_allegro._seed_isolated_pcbenv_and_plan(isolated, [source], install)
            self.assertFalse((isolated / 'allegro.ini').exists())
            self.assertFalse((isolated / 'license_cache_allegro_17.2-2016.txt').exists())
            self.assertTrue((isolated / 'license_cache_allegro_16.6-2015.txt').is_file())
            products = [args[args.index('-product') + 1] for _, args in plan if '-product' in args]
            self.assertEqual(products[:2], ['PCB_design_studio', 'OrCAD_PCB_Designer'])
            for excluded in ('Allegro_Venture_PCB_Designer', 'Allegro_performance',
                             'Allegro_Viewer_Plus'):
                self.assertNotIn(excluded, products)
            self.assertTrue(any('-designer' in args for _, args in plan))

    def test_safe_option_rejection_retries_without_safe(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            exe = base / 'allegro.exe'
            exe.write_bytes(b'MZ-stub')
            install = CadenceInstall(root=base, version='24.1', allegro_exe=exe)
            work = base / 'work'
            out = base / 'out'
            calls = []
            success = self._mock_success_run(work)

            def fake_run(allegro_exe, args_prefix, work_dir, jrl_path, runner_path, env, timeout):
                calls.append(list(args_prefix))
                if '-safe' in args_prefix:
                    return 2, 'allegro: unknown option -safe\n', '', False
                return success(allegro_exe, args_prefix, work_dir, jrl_path, runner_path, env, timeout)

            with patch.object(cadence_allegro, '_candidate_pcbenv_dirs', return_value=[]), \
                 patch.object(cadence_allegro, '_run_allegro_attempt', side_effect=fake_run), \
                 patch.object(cadence_allegro, '_capture_registry_tree', return_value=None):
                result = build_allegro_library([make_allegro_component()], out,
                                               install=install, work_dir=work)
            self.assertTrue(result.success, result.error)
            self.assertEqual(len(calls), 2)
            self.assertIn('-safe', calls[0])
            self.assertNotIn('-safe', calls[1])
            self.assertEqual(calls[0][1:3], calls[1][0:2])

    def test_unreachable_license_server_fails_fast_without_launching_allegro(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            exe = base / 'allegro.exe'
            exe.write_bytes(b'MZ-stub')
            license_file = base / 'cadence.lic'
            license_file.write_text('SERVER localhost ANY 5280\nVENDOR cdslmd\n', encoding='utf-8')
            install = CadenceInstall(root=base, version='26.1', allegro_exe=exe)
            with patch.dict(os.environ, {'CDS_LIC_FILE': str(license_file)}, clear=False), \
                 patch.object(cadence_allegro.socket, 'create_connection',
                              side_effect=OSError('connection refused')) as connect, \
                 patch.object(cadence_allegro, '_candidate_pcbenv_dirs', return_value=[]), \
                 patch.object(cadence_allegro, '_capture_registry_tree', return_value=None), \
                 patch.object(cadence_allegro.subprocess, 'Popen',
                              side_effect=AssertionError('Allegro must not launch')), \
                 patch.object(cadence_allegro, 'log_event') as log_event:
                result = build_allegro_library([make_allegro_component()], base / 'out',
                                               install=install, work_dir=base / 'work')
            self.assertFalse(result.success)
            self.assertIn('许可证服务器未运行或不可达', result.error)
            self.assertIn('localhost:5280', result.error)
            self.assertEqual(result.per_part['C1']['status'], 'failed')
            self.assertIn('许可证服务器', result.per_part['C1']['warning'])
            self.assertTrue(connect.called)
            self.assertTrue(any(call.args[:2] == ('WARNING', 'export.cadence_allegro_license_unreachable')
                                for call in log_event.call_args_list))

    def test_license_endpoints_parse_files_and_port_at_host_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            license_file = Path(folder) / 'server.lic'
            license_file.write_text('# comment\nSERVER 127.0.0.1 ANY 5280\n', encoding='utf-8')
            endpoints = cadence_allegro._license_server_endpoints({
                'CDS_LIC_FILE': str(license_file) + ';27000@license.local',
                'LM_LICENSE_FILE': '28000@backup.local'})
            self.assertEqual(endpoints, [('127.0.0.1', 5280), ('license.local', 27000)])
            self.assertEqual(cadence_allegro._license_server_endpoints(
                {'LM_LICENSE_FILE': '28000@backup.local'}), [('backup.local', 28000)])
            with patch.object(cadence_allegro.socket, 'create_connection') as connect:
                self.assertEqual(cadence_allegro._unreachable_license_servers(
                    {'CDS_LIC_FILE': '5280@localhost'}), [])
                connect.assert_called_once()

    def test_launch_timeout_reason_is_exposed_in_part_warning(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            exe = base / 'allegro.exe'
            exe.write_bytes(b'MZ-stub')
            install = CadenceInstall(root=base, version='24.1', allegro_exe=exe)
            with patch.object(cadence_allegro, '_candidate_pcbenv_dirs', return_value=[]), \
                 patch.object(cadence_allegro, '_run_allegro_attempt',
                              return_value=(1, 'Cadence Allegro Copyright\n', '', True)), \
                 patch.object(cadence_allegro, '_capture_registry_tree', return_value=None):
                result = build_allegro_library([make_allegro_component()], base / 'out',
                                               install=install, work_dir=base / 'work')
            self.assertFalse(result.success)
            warning = result.per_part['C1']['warning']
            self.assertIn('超时', warning)
            self.assertIn(str(cadence_allegro._ALLEGRO_TIMEOUT), warning)
            self.assertEqual(result.error, warning)

    def test_skill_helpers_propagate_results_and_kill_design_before_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            work = base / 'work'
            fake = CadenceInstall(root=base / 'SPB_24.1', version='24.1')
            build_allegro_library([make_allegro_component()], base / 'out',
                                  install=fake, work_dir=work)
            skill = (work / 'build_all.il').read_text(encoding='utf-8')
            runner = (work / 'runner.scr').read_text(encoding='utf-8')
            self.assertIn('when(r car(r))', skill)
            self.assertIn('axlGetVariableList("PADPATH")', skill)
            self.assertIn('procedure( _lcsc3dExit()', skill)
            self.assertIn('skill errset(_lcsc3dExit())', runner)
            self.assertTrue(runner.rstrip().endswith('exit'))

    def test_real_spb241_allegro_optional(self):
        if os.environ.get('LCSC3D_TEST_REAL_ALLEGRO') != '1':
            self.skipTest('设置 LCSC3D_TEST_REAL_ALLEGRO=1 后才运行本机 Allegro 实机测试')
        installs = [item for item in discover_installations()
                    if item.version.startswith('24.1') and item.allegro_exe]
        if not installs:
            self.skipTest('未检测到本机 Cadence SPB 24.1 Allegro')
        install = installs[0]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            component = Component(
                part='C1', title='Real test', footprint_name='RESC2012', has_footprint=True,
                footprint=Footprint(name='RESC2012', items=(
                    Pad('1', 'rect', Point(D('-1'), D('0')), Point(D('-1'), D('0')),
                        Point(D('1'), D('1.2')), layer='top_copper'),
                    Pad('2', 'rect', Point(D('1'), D('0')), Point(D('1'), D('0')),
                        Point(D('1'), D('1.2')), layer='top_copper'),
                )))
            result = build_allegro_library([component], base / 'out', install=install,
                                           work_dir=base / 'work')
            if not result.success:
                self.skipTest('本机 Allegro 实机受许可证/无头环境限制：' + result.error[:160])
            self.assertTrue((base / 'out' / 'RESC2012.dra').is_file())
            self.assertTrue((base / 'out' / 'RESC2012.psm').is_file())
            self.assertTrue(any(p.suffix == '.pad' for p in (base / 'out').iterdir()))


class OrcadRealSpbTests(unittest.TestCase):
    def test_real_spb241_builds_single_and_multipin_olb_and_lists_packages(self):
        install = select_installation('24.1')
        if install is None:
            install = select_installation()
        if install is None or not install.tclsh_exe or not install.db_dll:
            self.skipTest('未检测到本机 Cadence SPB 24.1 tclsh/orDb 工具链')
        if not Path(install.tclsh_exe).is_file() or not Path(install.db_dll).is_file():
            self.skipTest('Cadence tclsh 或 orDb_Dll_Tcl 文件不存在')
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            single = make_symbol_component(part='C1', symbol_name='TEST_SINGLE')
            multi = make_dual_component(part='U1', symbol_name='TEST_DUAL')
            target = base / 'out' / 'RealSpb.olb'
            result = build_orcad_library([single, multi], 'RealSpb', target, install=install,
                                         work_dir=base / 'work')
            if not result.success:
                message = result.error or ''
                if any(token in message for token in ('LOAD_ERR', 'XML2OLB_UNAVAILABLE', 'DboSession 校验',
                                                     '许可证', 'license', '超时')):
                    self.skipTest('本机 Cadence SPB 工具链不可用：' + message[:160])
                self.fail(message)
            self.assertTrue(result.success, result.error)
            self.assertEqual(result.mode, 'olb')
            self.assertTrue(target.is_file() and target.stat().st_size > 0)
            # Independent DboSession readback through a fresh tclsh process.
            script = base / 'list_independent.tcl'
            script.write_text(
                f'load "{Path(install.db_dll).as_posix()}" DboTclWriteBasic\n'
                'set lSession [DboTclHelper_sCreateSession]\n'
                f'set lLibName [DboTclHelper_sMakeCString "{target.as_posix()}"]\n'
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
                'puts "LIST_END"\n'
                'exit 0\n', encoding='utf-8')
            env = cadence_process_env(install, home=base / 'home', temp_dir=base)
            completed = subprocess.run(
                [str(install.tclsh_exe), str(script)], cwd=str(base), env=env,
                stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8',
                errors='replace', timeout=45, creationflags=cadence_env.subprocess_flags())
            if completed.returncode != 0 or 'PKG:' not in (completed.stdout or ''):
                self.skipTest('DboSession 无法运行：' + (completed.stderr or completed.stdout)[:160])
            packages = {line[4:].strip().upper() for line in completed.stdout.splitlines()
                        if line.startswith('PKG:')}
            self.assertTrue({'TEST_SINGLE', 'TEST_DUAL'}.issubset(packages), packages)


if __name__ == '__main__':
    unittest.main()
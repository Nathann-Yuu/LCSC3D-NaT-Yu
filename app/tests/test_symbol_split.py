"""Split single-unit symbols into editable multi-unit symbols and previews."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QApplication

from lcsc3d.domain import D
from lcsc3d.eda.eda_ir import Component, Graphic, Pin, Point, Stroke, Symbol, SymbolUnit
from lcsc3d.eda.kicad import symbol_definition
from lcsc3d.eda.symbol_split import (apply_pin_name_overrides, apply_symbol_split, auto_groups,
                                     function_group_name, load_pin_names, load_split_config,
                                     natural_key, normalize_groups, save_split_config,
                                     single_symbol_preview, split_groups_for_component,
                                     split_preview_symbols, symbol_pins)
from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.services.backend import Options, download_part
from lcsc3d.ui.library_preview import LibraryPreview, VectorPreview
from lcsc3d.ui.symbol_split_ui import SymbolSplitDialog


def make_symbol():
    names = [('1', 'PA0'), ('2', 'PA1'), ('3', 'PA2'), ('4', 'PB0'), ('5', 'PB1'),
             ('6', 'PC14-OSC32_IN'), ('7', 'VDD'), ('8', 'VSS'), ('9', 'NRST'), ('10', 'BOOT0')]
    items = [Graphic('rect', (Point(D('-5'), D('-5')),), Point(D('10'), D('10')),
                     stroke=Stroke(D('0.254'), '#880000'), fill='none')]
    items += [Pin(number=number, name=name, connection=Point(D('10'), D('0')),
                  body=Point(D('5'), D('0')), electrical='bidirectional') for number, name in names]
    return Symbol(name='TEST', reference='U?', units=(SymbolUnit(1, tuple(items)),))


def make_component():
    return Component(part='C1', title='TEST', symbol=make_symbol())


class SymbolSplitTests(unittest.TestCase):
    def test_prefix_and_function_grouping(self):
        self.assertEqual(function_group_name('PA12'), 'PA')
        self.assertEqual(function_group_name('PB0'), 'PB')
        self.assertEqual(function_group_name('PH0-OSC_IN'), '时钟')
        self.assertEqual(function_group_name('VDDA'), '电源')
        self.assertEqual(function_group_name('NRST'), '系统')
        groups = auto_groups(make_symbol())
        self.assertEqual([group['name'] for group in groups], ['PA', 'PB', '时钟', '电源', '系统'])
        by_name = {group['name']: group['pins'] for group in groups}
        self.assertEqual(by_name['PA'], ['1', '2', '3'])
        self.assertEqual(by_name['PB'], ['4', '5'])
        self.assertEqual(by_name['时钟'], ['6'])
        self.assertEqual(by_name['电源'], ['7', '8'])
        self.assertEqual(by_name['系统'], ['9', '10'])

    def test_apply_split_preserves_all_pins_and_builds_valid_units(self):
        component = make_component()
        split = apply_symbol_split(component)
        self.assertGreater(len(split.symbol.units), 1)
        original_numbers = {item.number for item in component.symbol.units[0].items if isinstance(item, Pin)}
        numbers = [item.number for unit in split.symbol.units for item in unit.items if isinstance(item, Pin)]
        self.assertEqual(sorted(numbers), sorted(original_numbers))
        self.assertEqual(len(numbers), len(set(numbers)))
        for unit in split.symbol.units:
            frame = next(item for item in unit.items if isinstance(item, Graphic) and item.kind == 'rect')
            left, bottom = frame.points[0].x, frame.points[0].y
            right, top = left + frame.size.x, bottom + frame.size.y
            for pin in (item for item in unit.items if isinstance(item, Pin)):
                self.assertTrue(left <= pin.body.x <= right)
                self.assertTrue(bottom <= pin.body.y <= top)
                self.assertNotEqual(pin.connection.x, pin.body.x)
                self.assertEqual(pin.connection.y, pin.body.y)
        text = symbol_definition(split, 'TEST')
        for unit in split.symbol.units:
            self.assertIn(f'(symbol "TEST_{unit.number}_1"', text)

    def test_normalize_groups_reorders_and_recovers_missing_pins(self):
        symbol = make_symbol()
        groups = normalize_groups(symbol, [{'name': 'X', 'pins': ['10', '7']},
                                           {'name': 'Y', 'pins': ['1']}])
        self.assertEqual(groups[0], {'name': 'X', 'pins': ['10', '7']})
        assigned = [number for group in groups for number in group['pins']]
        self.assertEqual(len(assigned), 10)
        self.assertEqual(set(assigned), {str(index) for index in range(1, 11)})

    def test_saved_groups_round_trip_and_apply(self):
        component = make_component()
        groups = [{'name': 'Port A', 'pins': ['3', '1', '2']},
                  {'name': 'Rest', 'pins': ['4', '5', '6', '7', '8', '9', '10']}]
        with tempfile.TemporaryDirectory() as folder, \
                patch('lcsc3d.eda.symbol_split.data_directory', return_value=Path(folder)):
            save_split_config('C1', groups)
            stored = load_split_config('C1')
            self.assertEqual(stored, groups)
            raw = json.loads((Path(folder) / 'symbol-splits.json').read_text(encoding='utf-8'))
            self.assertEqual(raw['version'], 1)
            self.assertIn('C1', raw['parts'])
            resolved = split_groups_for_component('C1', component)
            self.assertEqual(resolved, groups)
            split = apply_symbol_split(component, resolved)
            self.assertEqual(len(split.symbol.units), 2)
            labels = split_preview_symbols(component, resolved)
            self.assertEqual([label for label, _, _ in labels], ['Port A', 'Rest'])
            for _, count, svg in labels:
                root = ET.fromstring(svg)
                ns = '{http://www.w3.org/2000/svg}'
                self.assertEqual(root.tag.rsplit('}', 1)[-1], 'svg')
                self.assertEqual(len(root.findall(f'.//{ns}text')), count * 2)
                groups = [node for node in root.iter(f'{ns}g') if node.get('c_partid') == 'part_pin']
                self.assertEqual(len(groups), count)
                self.assertEqual(len(root.findall(f'.//{ns}circle[@c_pindot="true"]')), count)
                for group in groups:
                    shaft = next(node for node in group if node.tag == f'{ns}path')
                    self.assertEqual(shaft.get('stroke-width'), '1')
                    self.assertEqual(len([node for node in group if node.tag == f'{ns}text']), 2)
                self.assertIn(b'stroke-width="1"', svg)

    def test_backend_download_applies_saved_split_only_when_enabled(self):
        import lcsc3d.services.backend as backend
        class Api:
            def check_cancelled(self):
                pass
            def get_cad_data_of_component(self, part):
                return {'title': 'TEST', 'lcsc': {'id': 1}}
        groups = [{'name': 'Port A', 'pins': ['1', '2', '3']},
                  {'name': 'Rest', 'pins': ['4', '5', '6', '7', '8', '9', '10']}]
        exported = []
        def fake_export(component, *args, **kwargs):
            exported.append(component)
            return b'SchLib'
        with tempfile.TemporaryDirectory() as folder, \
                patch('lcsc3d.eda.symbol_split.data_directory', return_value=Path(folder)), \
                patch.object(backend, 'parse_component', return_value=make_component()), \
                patch.object(backend, 'model_reference', return_value=None), \
                patch.object(backend, 'export_schlib', side_effect=fake_export):
            save_split_config('C1', groups, {'1': 'PA0/SCL/USB_DP/TIM3_CH1'})
            enabled = download_part('C1', Options(Path(folder), ('SCHLIB',), bind_3d_models=False,
                                                 split_symbols=True), Api())
            disabled = download_part('C1', Options(Path(folder), ('SCHLIB',), bind_3d_models=False,
                                                  split_symbols=False), Api())
        self.assertEqual(enabled.status, '成功')
        self.assertEqual(disabled.status, '成功')
        self.assertEqual(len(exported[0].symbol.units), 2)
        self.assertEqual(len(exported[1].symbol.units), 1)
        for snapshot in exported:
            names = {pin.number: pin.name for pin in symbol_pins(snapshot.symbol)}
            self.assertEqual(names['1'], 'PA0/SCL/USB_DP/TIM3_CH1')
            self.assertEqual(names['2'], 'PA1')


    def test_official_multipart_preview_and_dialog_reject_second_split(self):
        symbol = make_symbol()
        preview = LibraryPreview('MULTI', (VectorPreview(b'<svg/>', 'A'), VectorPreview(b'<svg/>', 'B')),
                                 VectorPreview(), split_applied=False)
        self.assertTrue(preview.official_multipart)
        split_preview = LibraryPreview('MULTI', (VectorPreview(b'<svg/>', 'A'), VectorPreview(b'<svg/>', 'B')),
                                       VectorPreview(), split_applied=True)
        self.assertFalse(split_preview.official_multipart)
        second = SymbolUnit(2, symbol.units[0].items)
        multi = Symbol(name='MULTI', reference='U?', units=(symbol.units[0], second))
        dialog = SymbolSplitDialog('C1', symbol=multi)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.units_list.isEnabled())
        self.assertFalse(dialog.pins_table.isEnabled())
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertTrue(all(not button.isEnabled() for button in dialog.unit_buttons + dialog.pin_buttons))
        self.assertIn('2 个符号单元', dialog.hint.text())

    def test_dialog_edit_reorder_merge_split_and_save(self):
        app = QApplication.instance() or QApplication([])
        component = make_component()
        with tempfile.TemporaryDirectory() as folder, \
                patch('lcsc3d.eda.symbol_split.data_directory', return_value=Path(folder)):
            dialog = SymbolSplitDialog('C1', symbol=component.symbol)
            self.addCleanup(dialog.deleteLater)
            self.assertIsNone(dialog._page_host)
            self.assertTrue(dialog.isWindow())
            self.assertTrue(bool(dialog.windowFlags() & Qt.Dialog))
            self.assertEqual([group['name'] for group in dialog.groups], ['PA', 'PB', '时钟', '电源', '系统'])
            self.assertEqual(dialog.units_list.count(), 6)
            self.assertEqual(dialog.units_list.currentRow(), 1)
            dialog.units_list.setCurrentRow(0)
            self.assertEqual(dialog.pins_table.rowCount(), 10)
            # Selecting a unit on the left shows only that unit's pins.
            clock_row = 1 + next(index for index, group in enumerate(dialog.groups) if group['name'] == '时钟')
            dialog.units_list.setCurrentRow(clock_row)
            self.assertEqual(dialog.pins_table.rowCount(), 1)
            self.assertEqual(dialog.pins_table.item(0, 0).text(), '6')
            dialog.units_list.setCurrentRow(1)
            dialog.move_unit(1)
            self.assertEqual([group['name'] for group in dialog.groups][:2], ['PB', 'PA'])
            dialog.units_list.setCurrentRow(1)
            dialog.units_list.item(1).setSelected(True)
            dialog.units_list.item(2).setSelected(True)
            dialog.merge_selected()
            self.assertEqual(len(dialog.groups), 4)
            self.assertIn('1', dialog.groups[0]['pins'])
            self.assertIn('4', dialog.groups[0]['pins'])
            dialog.restore_auto()
            model = dialog.pins_table.model()
            dialog.pins_table.selectionModel().select(
                model.index(0, 0), QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
            moved_pin = dialog.pins_table.item(0, 0).text()
            target = next(index for index, group in enumerate(dialog.groups) if group['name'] == '系统')
            dialog.units_list.setCurrentRow(target + 1)
            dialog.move_pins_to_current()
            self.assertIn(moved_pin, dialog.groups[target]['pins'])
            dialog.restore_auto()
            dialog.pins_table.selectionModel().select(
                model.index(0, 0), QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
            dialog.split_selected_pins()
            self.assertEqual(len(dialog.groups), 6)
            self.assertTrue(dialog.save_button.isEnabled())
            dialog.save()
            self.assertTrue(dialog.saved)
            saved = load_split_config('C1')
            self.assertEqual(len(saved), 6)
            self.assertEqual(sum(len(group['pins']) for group in saved), 10)
            app.processEvents()

    def test_dialog_pin_name_aliases_double_click_rename_and_unchecked_single_group(self):
        app = QApplication.instance() or QApplication([])
        component = make_component()
        all_pins = sorted((str(pin.number) for pin in symbol_pins(component.symbol)), key=natural_key)
        with tempfile.TemporaryDirectory() as folder, \
                patch('lcsc3d.eda.symbol_split.data_directory', return_value=Path(folder)):
            save_split_config('C1', [{'name': 'A', 'pins': ['1', '2']},
                                     {'name': 'B', 'pins': all_pins[2:]}])
            dialog = SymbolSplitDialog('C1', symbol=component.symbol, split_active=False)
            self.addCleanup(dialog.deleteLater)
            # A previously saved single unit keeps its name; saved multi-groups are ignored.
            self.assertEqual(dialog.groups, [{'name': '所有IO', 'pins': all_pins}])
            self.assertEqual(dialog.units_list.count(), 1)
            self.assertEqual(dialog.units_list.currentRow(), 0)
            self.assertEqual(dialog.units_list.item(0).text(), ui_message('{0}（{1} 引脚）', ui_text('所有IO'), 10))
            self.assertEqual(dialog.pins_table.rowCount(), 10)
            self.assertFalse(dialog.pins_table.item(0, 0).flags() & Qt.ItemIsEditable)
            self.assertFalse(dialog.pins_table.item(0, 2).flags() & Qt.ItemIsEditable)
            name_item = dialog.pins_table.item(0, 1)
            self.assertTrue(name_item.flags() & Qt.ItemIsEditable)
            alias = 'PA0/SCL/USB_DP/TIM3_CH1'
            name_item.setText(alias)
            self.assertEqual(dialog.pin_names['1'], alias)
            name_item.setText('SCL')
            self.assertEqual(name_item.text(), alias)
            self.assertEqual(dialog.pin_names['1'], alias)
            self.assertIn('保留原名称', dialog.status.text())
            self.assertFalse(any('重命名' in button.text() for button in dialog.unit_buttons))
            self.assertTrue(dialog.pins_table.horizontalHeader().defaultAlignment() & Qt.AlignHCenter)
            self.assertTrue(dialog.pins_table.item(0, 0).textAlignment() & Qt.AlignHCenter)
            self.assertTrue(dialog.pins_table.item(0, 2).textAlignment() & Qt.AlignHCenter)
            self.assertTrue(dialog.pins_table.item(0, 1).textAlignment() & Qt.AlignLeft)
            with patch('lcsc3d.ui.symbol_split_ui.QInputDialog.getText', return_value=('单组名称', True)):
                dialog.units_list.itemDoubleClicked.emit(dialog.units_list.item(0))
            self.assertEqual(dialog.groups[0]['name'], '单组名称')
            dialog.save()
            self.assertTrue(dialog.saved)
            self.assertEqual(load_split_config('C1'), [{'name': '单组名称', 'pins': all_pins}])
            self.assertEqual(load_pin_names('C1'), {'1': alias})
            self.assertEqual(split_groups_for_component('C1', component), auto_groups(component.symbol))
            applied = apply_pin_name_overrides(component, load_pin_names('C1'))
            self.assertEqual({pin.number: pin.name for pin in symbol_pins(applied.symbol)}['1'], alias)
            preview = single_symbol_preview(applied)
            self.assertIsNotNone(preview)
            self.assertIn(alias.encode('utf-8'), preview[1])
        app.processEvents()

    def test_all_io_is_pinned_and_cannot_be_deleted_or_merged_until_all_units_removed(self):
        app = QApplication.instance() or QApplication([])
        component = make_component()
        all_pins = sorted((str(pin.number) for pin in symbol_pins(component.symbol)), key=natural_key)
        with tempfile.TemporaryDirectory() as folder, \
                patch('lcsc3d.eda.symbol_split.data_directory', return_value=Path(folder)):
            dialog = SymbolSplitDialog('C1', symbol=component.symbol)
            self.addCleanup(dialog.deleteLater)
            self.assertEqual(dialog.units_list.item(0).data(Qt.UserRole), -1)
            self.assertIn('所有IO', dialog.units_list.item(0).text())
            self.assertEqual(dialog.units_list.currentRow(), 1)
            dialog.units_list.setCurrentRow(0)
            self.assertEqual(dialog.pins_table.rowCount(), 10)
            self.assertFalse(dialog.unit_button_map['delete'].isEnabled())
            self.assertFalse(dialog.unit_button_map['merge'].isEnabled())
            original = [dict(group) for group in dialog.groups]
            dialog.delete_selected()
            dialog.merge_selected()
            self.assertEqual(dialog.groups, original)
            dialog.units_list.clearSelection()
            for row in range(1, dialog.units_list.count()):
                dialog.units_list.item(row).setSelected(True)
            self.assertTrue(dialog.unit_button_map['delete'].isEnabled())
            dialog.delete_selected()
            self.assertEqual(dialog.groups, [])
            self.assertEqual(dialog.units_list.count(), 1)
            self.assertEqual(dialog.units_list.item(0).data(Qt.UserRole), -1)
            self.assertIn('所有IO', dialog.units_list.item(0).text())
            self.assertEqual(dialog.units_list.currentRow(), 0)
            self.assertEqual(dialog.pins_table.rowCount(), 10)
            expected_title = ui_message('完整符号单元 · {0}', 'C1')
            self.assertEqual(dialog.windowTitle(), expected_title)
            self.assertEqual(dialog.header_title.text(), expected_title)
            self.assertEqual(dialog.status.text(), f"{ui_text('完整符号单元')} · {ui_message('{0} 个引脚', 10)}")
            self.assertTrue(dialog.save_button.isEnabled())
            self.assertFalse(dialog.unit_button_map['delete'].isEnabled())
            self.assertFalse(dialog.unit_button_map['merge'].isEnabled())
            dialog.save()
            self.assertTrue(dialog.saved)
            self.assertEqual(load_split_config('C1'), [{'name': '所有IO', 'pins': all_pins}])
            app.processEvents()


if __name__ == '__main__':
    unittest.main()
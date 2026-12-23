"""Cadence export orchestration, backend integration and UI selection tests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.core.app_logging import close_logging
from lcsc3d.core.errors import Cancelled
from lcsc3d.eda import cadence_export
from lcsc3d.eda.cadence_allegro import AllegroBuildResult
from lcsc3d.eda.cadence_export import export_batch
from lcsc3d.eda.cadence_orcad import OrcadBuildResult
from lcsc3d.services import backend
from lcsc3d.services.backend import DownloadError, Options
from lcsc3d.services.results import Result
from test_backend import FakeApi
from test_cadence import make_allegro_component, make_symbol_component


class CadenceExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / 'out'
        self.cadence_root = self.output / 'Library' / 'Cadence'
        self.addCleanup(close_logging)
        for context in (patch.dict(os.environ, LOCALAPPDATA=str(self.root / 'profile')),):
            context.start()
            self.addCleanup(context.stop)

    def test_options_validate_cadence_formats_and_reject_mixed_or_append(self):
        options = Options(self.output, ('ORCAD_OLB', 'ALLEGRO_PCB'), bind_3d_models=False)
        self.assertEqual(options.export_target, 'cadence')
        self.assertEqual(options.output_root(), self.output)
        self.assertEqual(options.merged_paths(), {})
        with self.assertRaises(DownloadError):
            Options(self.output, ('ORCAD_OLB', 'SCHLIB'), bind_3d_models=False)
        with self.assertRaises(DownloadError):
            Options(self.output, ('ORCAD_OLB', 'KICAD_SYMBOL'), bind_3d_models=False)
        with self.assertRaises(DownloadError):
            Options(self.output, ('ALLEGRO_PCB',), append_mode=True, bind_3d_models=False)
        with self.assertRaises(DownloadError):
            Options(self.output, ('ORCAD_OLB',), cadence_library_name='bad/name', bind_3d_models=False)
        with self.assertRaises(DownloadError):
            Options(self.output, ('ALLEGRO_PCB',), cadence_library_name='bad/name', bind_3d_models=False)

    def test_orcad_staging_outputs_are_committed_atomically(self):
        component = make_symbol_component()
        row = Result('C1', '等待合并')
        row.pending_formats.append('ORCAD_OLB')
        options = Options(self.output, ('ORCAD_OLB',), cadence_library_name='MySymbols',
                          cadence_version='24.1', bind_3d_models=False)
        seen = {}

        def fake_build(components, name, target, *, install=None, append=False, check=lambda: None,
                       footprint_names=None):
            seen['name'] = name
            seen['footprint_names'] = footprint_names
            seen['target'] = Path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'OLB-DATA')
            extra = target.parent / 'symbols.edf'
            extra.write_text('EDIF', encoding='utf-8')
            return OrcadBuildResult(True, 'olb', target, (target, extra), ('note',))

        with patch.object(cadence_export, 'select_installation', return_value=None), \
                patch.object(cadence_export, 'build_orcad_library', side_effect=fake_build):
            export_batch([row], {'C1': (component, self.output / 'C1', {})}, options)
        self.assertEqual(seen['name'], 'MySymbols')
        self.assertEqual(seen['target'].name, 'MySymbols.olb')
        self.assertFalse(str(seen['target']).startswith(str(self.output)), 'builder must run in staging')
        library_folder = self.cadence_root / 'MySymbols'
        self.assertEqual((library_folder / 'MySymbols.olb').read_bytes(), b'OLB-DATA')
        self.assertEqual((library_folder / 'symbols.edf').read_text(encoding='utf-8'), 'EDIF')
        self.assertEqual([item.name for item in self.cadence_root.iterdir()], ['MySymbols'])
        self.assertEqual(row.completed_formats, ['ORCAD_OLB'])
        self.assertEqual(row.folder, str(library_folder))
        self.assertIn('OrCAD 符号库', row.message)
        self.assertIn('note', row.message)
        self.assertEqual(row.export_errors, [])
        self.assertEqual(list(Path(seen['target']).parent.parent.glob('cadence-orcad-*')), [])

    def test_orcad_and_allegro_share_safe_footprint_package_name(self):
        raw_name = 'LQFP-100_L14.0-W14.0-P0.50-LS16.0-BL'
        component = make_allegro_component(part='C730183', footprint_name=raw_name)
        row = Result('C730183', '等待合并')
        row.pending_formats.extend(['ORCAD_OLB', 'ALLEGRO_PCB'])
        options = Options(self.output, ('ORCAD_OLB', 'ALLEGRO_PCB'),
                          cadence_library_name='STM32H743VGT6', bind_3d_models=False)
        seen = {}

        def fake_orcad(components, name, target, *, install=None, append=False, check=lambda: None,
                       footprint_names=None):
            seen['orcad'] = footprint_names
            target = Path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'OLB')
            return OrcadBuildResult(True, 'olb', target, (target,), ())

        def fake_allegro(components, target_dir, *, install=None, bind_3d=False,
                         step_files=None, check=lambda: None, package_names=None):
            seen['allegro'] = package_names
            target_dir = Path(target_dir)
            target_dir.mkdir(parents=True, exist_ok=True)
            package = package_names['C730183']
            dra, psm = target_dir / (package + '.dra'), target_dir / (package + '.psm')
            dra.write_bytes(b'DRA')
            psm.write_bytes(b'PSM')
            return AllegroBuildResult(
                True, (dra, psm),
                {'C730183': {'status': 'created', 'dra': dra, 'psm': psm,
                             'step_bound': False, 'warning': ''}}, (), '')

        with patch.object(cadence_export, 'select_installation', return_value=None), \
                patch.object(cadence_export, 'build_orcad_library', side_effect=fake_orcad), \
                patch.object(cadence_export, 'build_allegro_library', side_effect=fake_allegro):
            export_batch([row], {'C730183': (component, self.output / 'C730183', {})}, options)
        package = seen['orcad']['C730183']
        self.assertEqual(package, seen['allegro']['C730183'])
        self.assertNotIn('.', package)
        self.assertLessEqual(len(package), 31)
        self.assertEqual(row.completed_formats, ['ORCAD_OLB', 'ALLEGRO_PCB'])
        self.assertEqual(row.status, '等待合并')
        library_folder = self.cadence_root / 'STM32H743VGT6'
        self.assertTrue((library_folder / (package + '.dra')).is_file())
        self.assertTrue((library_folder / (package + '.psm')).is_file())

    def test_edif_fallback_commits_edf_and_config_and_reports_warning(self):
        component = make_symbol_component()
        row = Result('C1', '等待合并')
        row.pending_formats.append('ORCAD_OLB')
        options = Options(self.output, ('ORCAD_OLB',), cadence_library_name='Fallback',
                          bind_3d_models=False)
        with patch.object(cadence_export, 'select_installation', return_value=None), \
                patch('lcsc3d.eda.cadence_orcad.select_installation', return_value=None):
            export_batch([row], {'C1': (component, self.output / 'C1', {})}, options)
        self.assertTrue((self.cadence_root / 'Fallback' / 'Fallback.edf').is_file())
        self.assertTrue((self.cadence_root / 'Fallback' / 'EDI2CAP.CFG').is_file())
        self.assertEqual(row.completed_formats, ['ORCAD_OLB'])
        self.assertIn('EDIF', row.message)
        self.assertEqual(row.export_errors, [])

    def test_allegro_staging_preserves_subfolders_and_passes_bound_step(self):
        component = make_allegro_component()
        row = Result('C1', '等待合并')
        row.pending_formats.append('ALLEGRO_PCB')
        options = Options(self.output, ('ALLEGRO_PCB',), bind_3d_models=True)
        seen = {}

        def fake_build(components, target_dir, *, install=None, bind_3d=False,
                       step_files=None, check=lambda: None, package_names=None):
            target_dir = Path(target_dir)
            dra = target_dir / 'C1.dra'
            psm = target_dir / 'C1.psm'
            pad = target_dir / 'PAD1.pad'
            ssm = target_dir / 'SHAPE1.ssm'
            step_dir = target_dir / 'step'
            step_dir.mkdir(parents=True, exist_ok=True)
            for path, data in ((dra, b'DRA'), (psm, b'PSM'), (pad, b'PAD'),
                               (ssm, b'SSM'), (step_dir / 'C1.step', b'STEP-OUT')):
                path.write_bytes(data)
            seen.update(bind_3d=bind_3d,
                        step_bytes=step_files['C1'].read_bytes() if step_files and 'C1' in step_files else b'')
            return AllegroBuildResult(
                True, (dra, psm, pad, ssm, step_dir / 'C1.step'),
                {'C1': {'status': 'created_with_3d', 'dra': dra, 'psm': psm,
                        'step_bound': True, 'warning': ''}}, (), '')

        with patch.object(cadence_export, 'select_installation', return_value=None), \
                patch.object(cadence_export, 'build_allegro_library', side_effect=fake_build):
            export_batch([row], {'C1': (component, self.output / 'C1', {'m': b'STEP-IN'})}, options)
        self.assertTrue(seen['bind_3d'])
        self.assertEqual(seen['step_bytes'], b'STEP-IN')
        library_folder = self.cadence_root / 'LC-Lib Conversion Tools'
        self.assertTrue((library_folder / 'C1.dra').is_file())
        self.assertTrue((library_folder / 'C1.psm').is_file())
        self.assertTrue((library_folder / 'PAD1.pad').is_file())
        self.assertTrue((library_folder / 'SHAPE1.ssm').is_file())
        self.assertEqual((library_folder / 'step' / 'C1.step').read_bytes(), b'STEP-OUT')
        self.assertFalse((self.output / 'out').exists())
        self.assertEqual([item.name for item in self.cadence_root.iterdir()], ['LC-Lib Conversion Tools'])
        self.assertEqual(row.folder, str(library_folder))
        self.assertEqual(row.completed_formats, ['ALLEGRO_PCB'])
        self.assertIn('含 STEP 绑定', row.message)
        self.assertIn(str(library_folder / 'C1.dra'), row.files)
        self.assertIn(str(library_folder / 'step' / 'C1.step'), row.files)
        self.assertEqual(row.export_errors, [])

    def test_allegro_part_failure_reports_error_without_completed_format(self):
        component = make_allegro_component()
        row = Result('C1', '等待合并')
        row.pending_formats.append('ALLEGRO_PCB')
        options = Options(self.output, ('ALLEGRO_PCB',), bind_3d_models=False)
        built = AllegroBuildResult(
            False, (), {'C1': {'status': 'failed', 'warning': 'No licenses available'}},
            (), 'No licenses available')
        with patch.object(cadence_export, 'select_installation', return_value=None), \
                patch.object(cadence_export, 'build_allegro_library', return_value=built):
            export_batch([row], {'C1': (component, self.output / 'C1', {})}, options)
        self.assertEqual(row.completed_formats, [])
        self.assertEqual(len(row.export_errors), 1)
        self.assertIn('ALLEGRO_PCB：No licenses available', row.message)

    def test_backend_batch_exports_edif_fallback_and_completes_row(self):
        component = make_symbol_component()
        options = Options(self.output, ('ORCAD_OLB',), cadence_library_name='BatchLib',
                          bind_3d_models=False)
        with patch.object(backend, 'parse_component', return_value=component), \
                patch.object(backend, 'model_reference', return_value=None), \
                patch.object(cadence_export, 'select_installation', return_value=None), \
                patch('lcsc3d.eda.cadence_orcad.select_installation', return_value=None):
            rows = backend.download_batch(['C1'], options, api=FakeApi(), workers=1)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.status, '成功', row.message)
        self.assertIn('ORCAD_OLB', row.completed_formats)
        self.assertTrue((self.cadence_root / 'BatchLib' / 'BatchLib.edf').is_file())
        self.assertTrue((self.cadence_root / 'BatchLib' / 'EDI2CAP.CFG').is_file())
        self.assertIn('EDIF', row.message)

    def test_backend_batch_cancellation_removes_committed_cadence_outputs(self):
        component = make_symbol_component()
        options = Options(self.output, ('ORCAD_OLB',), cadence_library_name='CancelLib',
                          bind_3d_models=False)
        cancelled = threading.Event()

        def fake_build(components, name, target, **kwargs):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'OLB')
            cancelled.set()
            raise Cancelled()

        with patch.object(backend, 'parse_component', return_value=component), \
                patch.object(backend, 'model_reference', return_value=None), \
                patch.object(cadence_export, 'select_installation', return_value=None), \
                patch.object(cadence_export, 'build_orcad_library', side_effect=fake_build):
            rows = backend.download_batch(['C1'], options, cancelled, api=FakeApi(), workers=1)
        self.assertEqual(rows[0].status, '已取消')
        self.assertFalse((self.cadence_root / 'CancelLib').exists())
        self.assertEqual(rows[0].files, [])


class CadenceUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        from lcsc3d.ui import main
        self.main = main
        for context in (patch.dict(os.environ, LOCALAPPDATA=str(self.root / 'profile')),
                        patch.object(main, 'SETTINGS_PATH', self.root / 'profile/LCSC3D/settings.json'),
                        patch.object(main, 'LEGACY_SETTINGS_PATH', self.root / 'missing.json'),
                        patch.object(main, 'cadence_installed_versions', return_value=['24.1', '17.4'])):
            context.start()
            self.addCleanup(context.stop)
        self.addCleanup(close_logging)
        self.windows = []
        self.addCleanup(self.close_windows)
        self.window = self.create_window()

    def create_window(self):
        window = self.main.MainWindow(settings_enabled=False)
        window.settings_enabled = True
        window._restore_settings()
        self.windows.append(window)
        return window

    def close_windows(self):
        for window in reversed(self.windows):
            if window.worker and window.worker.isRunning():
                window.worker.cancelled.set()
                self.assertTrue(window.worker.wait(30000))
                self.app.processEvents()
            window.settings_enabled = False
            window.close()
            window.deleteLater()
        self.app.sendPostedEvents(None, self.main.QEvent.DeferredDelete)

    def test_version_selector_labels_highest_installed_not_latest(self):
        w = self.window
        w.export_target_box.setCurrentIndex(w.export_target_box.findData('cadence'))
        self.assertEqual(w.cadence_version_box.itemText(0), '自动（本机最高：24.1）')
        self.assertNotIn('最新', w.cadence_version_box.itemText(0))
        with patch.object(self.main, 'cadence_installed_versions', return_value=['26.1', '24.1']):
            w._refresh_cadence_versions()
        self.assertEqual(w.cadence_version_box.itemText(0), '自动（本机最高：26.1）')
        self.assertEqual([w.cadence_version_box.itemData(i) for i in range(w.cadence_version_box.count())],
                         ['', '26.1', '24.1'])

    def test_cadence_target_controls_preview_options_and_persistence(self):
        w = self.window
        target = w.export_target_box.findData('cadence')
        self.assertGreaterEqual(target, 0)
        w.export_target_box.setCurrentIndex(target)
        self.assertEqual(w.target_options_stack.currentIndex(), 2)
        self.assertTrue(w.cadence_symbol_box.isEnabled())
        self.assertTrue(w.cadence_footprint_box.isEnabled())
        self.assertFalse(w.schlib_box.isEnabled())
        self.assertFalse(w.kicad_symbol_box.isEnabled())
        self.assertTrue(w.ad_3d_layer_options.isHidden())
        self.assertTrue(w.kicad_3d_mode_box.isHidden())
        self.assertTrue(w.model_options.isHidden())
        w.cadence_symbol_box.setChecked(True)
        self.assertEqual(w.selected_formats(), ('STEP', 'ORCAD_OLB'))
        self.assertIn('24.1', [w.cadence_version_box.itemData(i) for i in range(w.cadence_version_box.count())])
        w.cadence_footprint_box.setChecked(True)
        self.assertFalse(w.model_options.isHidden())
        self.assertEqual(w.selected_formats(), ('STEP', 'ORCAD_OLB', 'ALLEGRO_PCB'))
        w.cadence_name_input.setText('MyCadence')
        w.cadence_version_box.setCurrentIndex(w.cadence_version_box.findData('17.4'))
        self.assertTrue(w.save_settings())
        restored = self.create_window()
        self.assertEqual(restored.export_target_box.currentData(), 'cadence')
        options = restored.export_options()
        self.assertEqual(options.export_target, 'cadence')
        self.assertEqual(options.formats, ('STEP', 'ORCAD_OLB', 'ALLEGRO_PCB'))
        self.assertEqual(options.cadence_library_name, 'MyCadence')
        self.assertEqual(options.cadence_version, '17.4')
        self.assertEqual(options.output_root(), Path(restored.path_input.text()).expanduser().resolve())

    def test_cadence_library_name_defaults_to_material_and_manual_name_persists(self):
        w = self.window
        w.export_target_box.setCurrentIndex(w.export_target_box.findData('cadence'))
        w.input.setPlainText('C730183')
        with patch.object(w, 'request_component_info'), patch.object(w, 'show_preview'):
            w.load_queue()
            w.update_component_info(w.info_revision, 'C730183',
                                    {'title': 'STM32H743VGT6', 'model': 'LQFP-100'}, '')
            self.assertEqual(w.cadence_name_input.text(), 'STM32H743VGT6')
            self.assertEqual(w.export_options().cadence_library_name, 'STM32H743VGT6')
            w.cadence_name_input.setText('MyCadence')
            w.update_component_info(w.info_revision, 'C730183',
                                    {'title': 'STM32H743VGT6', 'model': 'LQFP-100'}, '')
            self.assertEqual(w.cadence_name_input.text(), 'MyCadence')
            self.assertTrue(w.save_settings())
            saved = json.loads(self.main.SETTINGS_PATH.read_text(encoding='utf-8'))
            self.assertTrue(saved['cadence_library_name_custom'])
            restored = self.create_window()
            self.assertEqual(restored.cadence_name_input.text(), 'MyCadence')
            restored.cadence_name_input.clear()
            self.assertEqual(restored.cadence_name_input.text(), 'LC-Lib Conversion Tools')
            restored.input.setPlainText('C730183')
            with patch.object(restored, 'request_component_info'), patch.object(restored, 'show_preview'):
                restored.load_queue()
                restored.update_component_info(restored.info_revision, 'C730183',
                                               {'title': 'STM32H743VGT6'}, '')
            self.assertEqual(restored.cadence_name_input.text(), 'STM32H743VGT6')
            self.assertTrue(restored.save_settings())
            saved = json.loads(self.main.SETTINGS_PATH.read_text(encoding='utf-8'))
            self.assertFalse(saved['cadence_library_name_custom'])

    def test_cadence_version_display_handles_missing_installation(self):
        from PySide6.QtWidgets import QLabel
        from lcsc3d.core.i18n import text as ui_text
        w = self.window
        w.export_target_box.setCurrentIndex(w.export_target_box.findData('cadence'))
        with patch.object(self.main, 'cadence_installed_versions', return_value=[]):
            w._refresh_cadence_versions()
            box = w.cadence_version_box
            self.assertEqual(box.itemData(0), '')
            self.assertEqual(box.itemText(0), ui_text('未检测到 Cadence 安装'))
            self.assertNotIn('自动', box.itemText(0))
            self.assertIn('EDIF', box.toolTip())
        w._refresh_cadence_versions()
        box = w.cadence_version_box
        self.assertEqual(box.itemData(0), '')
        self.assertIn('24.1', box.itemText(0))
        self.assertIn('自动', box.itemText(0))
        self.assertNotIn('已安装', box.itemText(0))
        self.assertIn('EDIF', box.toolTip())
        labels = [label.text() for label in w.findChildren(QLabel)]
        self.assertFalse(any('cadence16.6' in text or '自动适配' in text for text in labels))

    def test_cadence_ignores_ad_append_and_retains_its_own_format_checks(self):
        w = self.window
        w.step_box.setChecked(False)
        w.schlib_box.setChecked(True)
        w.lib_append_box.setChecked(True)
        w.cadence_symbol_box.setChecked(True)
        w.export_target_box.setCurrentIndex(w.export_target_box.findData('cadence'))
        self.assertTrue(w.append_options.isHidden())
        self.assertEqual(w.library_mode(), 'individual')
        options = w.export_options()
        self.assertFalse(options.append_mode)
        self.assertEqual(options.formats, ('ORCAD_OLB',))
        w.export_target_box.setCurrentIndex(w.export_target_box.findData('ad'))
        self.assertEqual(w.selected_formats(), ('SCHLIB',))
        self.assertEqual(w.library_mode(), 'append')

    def test_cadence_symbol_only_hides_model_binding_row(self):
        w = self.window
        w.export_target_box.setCurrentIndex(w.export_target_box.findData('cadence'))
        w.step_box.setChecked(False)
        w.cadence_symbol_box.setChecked(True)
        self.assertTrue(w.model_options.isHidden())
        w.cadence_symbol_box.setChecked(False)
        w.cadence_footprint_box.setChecked(True)
        self.assertFalse(w.model_options.isHidden())
        self.assertFalse(w.bind_3d_box.isHidden())
        self.assertTrue(w.cadence_name_input.isEnabled())

    def test_cadence_layout_height_matches_other_targets(self):
        w = self.window
        w.resize(1380, 880)
        w.setAttribute(self.main.Qt.WA_DontShowOnScreen)
        w.show()
        self.app.processEvents()
        w.adjust_export_layout()
        heights = []
        for target in ('ad', 'kicad', 'cadence'):
            w.export_target_box.setCurrentIndex(w.export_target_box.findData(target))
            self.app.processEvents()
            w.adjust_export_layout()
            heights.append(w.export_card.minimumHeight())
        self.assertLessEqual(max(heights) - min(heights), 2, heights)


if __name__ == '__main__':
    unittest.main()
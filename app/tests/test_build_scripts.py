"""Build entry points must keep targeted iteration quick and release checks full."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / 'app'
SELECTOR = ROOT / 'scripts' / 'select_regression_tests.py'


class BuildEntryTests(unittest.TestCase):
    def test_quick_build_selects_targeted_tests_and_release_build_runs_full_suite(self):
        quick = (APP / 'build.ps1').read_text(encoding='utf-8')
        release = (APP / 'build-release.ps1').read_text(encoding='utf-8')
        common = (APP / 'build-common.ps1').read_text(encoding='utf-8')
        self.assertIn('select_regression_tests.py', quick)
        self.assertIn('-m unittest @Tests', quick)
        self.assertNotIn('discover -s tests', quick)
        self.assertIn('-m unittest discover -s tests', release)
        self.assertIn('Build-PortableApplication', quick)
        self.assertIn('Build-PortableApplication', release)
        self.assertIn('Restore-BuildContext', common)
        self.assertIn('verify_bundle.py', common)
        self.assertIn('build_native.py', common)
        self.assertIn('LC-Lib Conversion Tools-directory.spec', common)
        self.assertIn('package_directory.py', common)
        self.assertIn('--directory-zip', common)
        self.assertTrue((APP / 'LC-Lib Conversion Tools-directory.spec').is_file())
        self.assertTrue((APP / 'packaging' / 'directory-edition.marker').is_file())
        workflow = (ROOT / '.github/workflows/windows.yml').read_text(encoding='utf-8')
        self.assertGreaterEqual(workflow.count('python scripts/build_native.py'), 2)
        self.assertLess(workflow.index('python scripts/build_native.py'),
                        workflow.index('--self-test-material'))

    def select(self, *paths):
        result = subprocess.run([sys.executable, '-X', 'utf8', str(SELECTOR), '--files', *paths],
                                capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_selector_prefers_changed_login_and_store_regressions_without_running_everything(self):
        selection = self.select('app/lcsc3d/ui/login_ui.py', 'app/lcsc3d/services/store.py')
        tests = set(selection['tests'])
        for name in ('test_favorites', 'test_store_network', 'test_logging_diagnostics',
                     'test_material_ui', 'test_single_window', 'test_package_layout', 'test_theme'):
            self.assertIn(name, tests)
        available = {path.stem for path in (APP / 'tests').glob('test_*.py')}
        self.assertTrue(tests < available, sorted(available - tests))
        self.assertNotIn('test_kicad', tests)

    def test_selector_maps_docs_build_files_and_reports_no_changes(self):
        docs = set(self.select('README.md', 'docs/代码结构.md')['tests'])
        self.assertIn('test_ci_docs_only', docs)
        self.assertEqual(docs, {'test_ci_docs_only', 'test_package_layout', 'test_theme', 'test_build_scripts'})
        build = set(self.select('app/build.ps1', 'scripts/select_regression_tests.py')['tests'])
        self.assertIn('test_build_scripts', build)
        empty = self.select()
        # No --files argument means Git detection; on this checkout it must not raise.
        self.assertIsInstance(empty['tests'], list)

    def test_selector_reports_only_existing_modules(self):
        selection = self.select('app/lcsc3d/eda/altium.py')
        self.assertIn('test_altium', selection['tests'])
        self.assertIn('test_official_altium', selection['tests'])
        available = {path.stem for path in (APP / 'tests').glob('test_*.py')}
        self.assertTrue(set(selection['tests']) <= available)
        self.assertFalse([warning for warning in selection['warnings'] if 'missing on disk' in warning])


if __name__ == '__main__':
    unittest.main()
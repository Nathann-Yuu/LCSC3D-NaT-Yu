"""Select targeted unittest modules for changed files.

The selector follows imports across ``app/lcsc3d`` and maps build, asset and
documentation files to the tests that validate them. It never replaces the
release entry point; it only chooses a focused regression set for local builds.
"""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
PACKAGE = APP / 'lcsc3d'
TESTS = APP / 'tests'

BASELINE_TESTS = ('test_package_layout', 'test_theme', 'test_build_scripts')

PATH_TESTS = {
    'app/lcsc3d/ui/login_ui.py': {'test_favorites', 'test_material_ui', 'test_single_window'},
    'app/lcsc3d/ui/main.py': {'test_material_ui', 'test_single_window', 'test_theme', 'test_notifications',
                              'test_window_chrome', 'test_settings', 'test_experience_ui'},
    'app/lcsc3d/ui/favorites.py': {'test_favorites', 'test_commerce', 'test_order_details',
                                   'test_store_search_session', 'test_store_thumbnails', 'test_single_window'},
    'app/lcsc3d/ui/settings_ui.py': {'test_settings', 'test_material_ui', 'test_single_window', 'test_backups'},
    'app/lcsc3d/ui/app_theme.py': {'test_theme', 'test_material_ui', 'test_control_rendering', 'test_window_chrome'},
    'app/lcsc3d/ui/store_images.py': {'test_favorites', 'test_store_thumbnails', 'test_preview', 'test_material_ui'},
    'app/lcsc3d/ui/commerce.py': {'test_commerce'},
    'app/lcsc3d/ui/commerce_actions.py': {'test_commerce'},
    'app/lcsc3d/ui/order_details.py': {'test_order_details'},
    'app/lcsc3d/ui/local_search_filters.py': {'test_catalog_filters', 'test_favorites'},
    'app/lcsc3d/ui/update_ui.py': {'test_startup_update', 'test_local_update', 'test_material_ui'},
    'app/lcsc3d/services/store.py': {'test_favorites', 'test_store_network', 'test_store_search_session',
                                     'test_store_thumbnails', 'test_catalog_filters', 'test_commerce',
                                     'test_order_details', 'test_logging_diagnostics'},
    'app/lcsc3d/services/store_common.py': {'test_favorites', 'test_store_network', 'test_store_search_session',
                                            'test_store_thumbnails', 'test_catalog_filters', 'test_commerce',
                                            'test_order_details'},
    'app/lcsc3d/services/store_crypto.py': {'test_favorites', 'test_store_network', 'test_logging_diagnostics'},
    'app/lcsc3d/services/store_session.py': {'test_favorites', 'test_store_network'},
    'app/lcsc3d/services/store_diagnostics.py': {'test_store_network', 'test_logging_diagnostics'},
    'app/lcsc3d/services/commerce.py': {'test_commerce'},
    'app/lcsc3d/services/order_details.py': {'test_order_details'},
    'app/lcsc3d/services/catalog_filters.py': {'test_catalog_filters'},
    'app/lcsc3d/services/updater.py': {'test_updater', 'test_startup_update', 'test_local_update'},
    'app/lcsc3d/services/http.py': {'test_store_network', 'test_pooled_http', 'test_resource_network'},
    'app/lcsc3d/services/pooled_http.py': {'test_pooled_http', 'test_store_network'},
    'app/lcsc3d/services/network_retry.py': {'test_network_retry', 'test_store_network'},
    'app/lcsc3d/services/log_support.py': {'test_log_support', 'test_logging_diagnostics', 'test_settings'},
    'app/lcsc3d/core/app_logging.py': {'test_logging_diagnostics', 'test_log_support', 'test_store_network',
                                       'test_settings', 'test_download_progress'},
    'app/lcsc3d/core/app_settings.py': {'test_settings', 'test_theme', 'test_logging_diagnostics',
                                        'test_material_ui'},
    'app/lcsc3d/core/translations_en.py': {'test_theme'},
    'app/lcsc3d/core/i18n.py': {'test_theme', 'test_material_ui', 'test_experience_ui'},
    'app/assets': {'test_theme', 'test_material_ui', 'test_control_rendering'},
    'app/build.ps1': {'test_build_scripts'},
    'app/build-common.ps1': {'test_build_scripts'},
    'app/build-release.ps1': {'test_build_scripts'},
    'scripts/select_regression_tests.py': {'test_build_scripts'},
    'scripts/package_source.py': {'test_package_source', 'test_package_layout'},
    'scripts/package_directory.py': {'test_build_scripts', 'test_release_assets'},
    'scripts/verify_bundle.py': {'test_build_scripts', 'test_release_assets', 'test_package_source'},
    'scripts/verify_release_assets.py': {'test_release_assets'},
    'scripts/verify_release.py': {'test_release_assets'},
    'scripts/prepare_release_notes.py': {'test_release_assets'},
    'scripts/ci_docs_only.py': {'test_ci_docs_only'},
    'scripts/finalize_delivery.py': {'test_build_scripts'},
    'app/LC-Lib Conversion Tools.spec': {'test_package_source', 'test_package_layout'},
    'app/LC-Lib Conversion Tools-directory.spec': {'test_build_scripts', 'test_package_source', 'test_package_layout'},
    'app/packaging/': {'test_build_scripts', 'test_package_layout'},
    'scripts/build_native.py': {'test_build_scripts', 'test_native_core', 'test_webview_host',
                               'test_package_source', 'test_package_layout'},
    'app/native/': {'test_build_scripts', 'test_native_core', 'test_webview_host'},
    'app/main.py': {'test_package_layout', 'test_build_scripts'},
    'app/launcher.py': {'test_package_layout', 'test_build_scripts'},
    'app/requirements.txt': {'test_package_layout'},
    'app/requirements-test.txt': {'test_package_layout', 'test_build_scripts'},
    'AGENTS.md': {'test_ci_docs_only'},
    'README.md': {'test_ci_docs_only'},
    'README.en.md': {'test_ci_docs_only'},
    'CONTRIBUTING.md': {'test_ci_docs_only'},
}


def _module_name(source: Path, root: Path) -> str:
    relative = source.relative_to(root / 'app').with_suffix('')
    parts = list(relative.parts)
    if parts and parts[-1] == '__init__':
        parts.pop()
    return '.'.join(parts)


def _imports(source: Path, module: str, known: set[str]) -> set[str]:
    try:
        tree = ast.parse(source.read_text('utf-8'))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return set()
    if source.name == '__init__.py':
        package = module
    else:
        package = module.rpartition('.')[0]
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'lcsc3d' or alias.name.startswith('lcsc3d.'):
                    targets.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split('.') if package else []
                drop = node.level - 1
                if drop:
                    parts = parts[:-drop]
                base = '.'.join(parts)
                target = '.'.join(part for part in (base, node.module or '') if part)
            else:
                target = node.module or ''
            if target == 'lcsc3d' or target.startswith('lcsc3d.'):
                targets.add(target)
            for alias in node.names:
                if alias.name == '*':
                    continue
                candidate = f'{target}.{alias.name}' if target else alias.name
                if candidate in known:
                    targets.add(candidate)
    return targets


def _dependency_graph(root: Path):
    modules = {}
    for source in sorted((root / 'app' / 'lcsc3d').rglob('*.py')):
        if '__pycache__' in source.parts:
            continue
        modules[_module_name(source, root)] = source
    known = set(modules)
    dependents = defaultdict(set)
    for module, source in modules.items():
        for imported in _imports(source, module, known):
            if imported in known and imported != module:
                dependents[imported].add(module)
    return modules, dependents, known


def _test_imports(root: Path, known: set[str]):
    result = {}
    for source in sorted((root / 'app' / 'tests').glob('test_*.py')):
        result[source.stem] = _imports(source, source.stem, known)
    return result


def _path_tests(path: str):
    if path in PATH_TESTS:
        return set(PATH_TESTS[path])
    for prefix, names in PATH_TESTS.items():
        if prefix.endswith('/') or prefix == 'app/assets':
            if path.startswith(prefix.rstrip('/') + '/'):
                return set(names)
    if path.startswith('docs/') or path in {'README.md', 'README.en.md', 'CONTRIBUTING.md', 'AGENTS.md'}:
        return {'test_ci_docs_only'}
    return set()


def select_tests(paths, root: Path = ROOT):
    root = Path(root)
    changed = sorted({Path(str(path)).as_posix().removeprefix('./') for path in paths if str(path).strip()})
    modules, dependents, known = _dependency_graph(root)
    test_imports = _test_imports(root, known)
    selected = set(BASELINE_TESTS)
    warnings = []
    affected: set[str] = set()
    changed_modules = []

    if not changed:
        return {'changed': [], 'tests': [], 'warnings': ['No changed files detected.']}

    for path in changed:
        if path.startswith('app/tests/'):
            name = Path(path).name
            if name.startswith('test_') and name.endswith('.py'):
                selected.add(Path(name).stem)
            else:
                selected.update(test_imports)
                warnings.append(f'Shared test file changed; selecting all tests: {path}')
            continue
        selected.update(_path_tests(path))
        if path.startswith('app/lcsc3d/') and path.endswith('.py'):
            module = _module_name(root / path, root)
            if module in known:
                changed_modules.append(module)
                affected.add(module)
            else:
                warnings.append(f'Module not found in dependency graph: {path}')


    if affected:
        covered = set()
        for test, imports in test_imports.items():
            if imports & affected:
                selected.add(test)
                covered |= imports & affected
        for module in sorted(affected):
            if module not in covered:
                warnings.append(f'No direct test imports affected module: {module}')

    for path in changed:
        if path.startswith(('app/', 'scripts/')) and not selected - set(BASELINE_TESTS) and not affected:
            warnings.append(f'No specific regression test mapped for: {path}')

    available = set(test_imports)
    unknown = sorted(selected - available)
    if unknown:
        warnings.append('Selected test modules missing on disk: ' + ', '.join(unknown))
    selected &= available
    if len(selected) == len(available):
        warnings.append('Targeted selection covers every test module; use app/build-release.ps1 for release checks.')
    return {'changed': changed, 'tests': sorted(selected), 'warnings': warnings}


def git_changed_files(base: str = '', root: Path = ROOT):
    def git(*args):
        return subprocess.check_output(
            ['git', '-C', str(root), *args], stderr=subprocess.PIPE,
            env=dict(__import__('os').environ, GIT_CEILING_DIRECTORIES=str(Path(root).parent)))
    diff_args = ['diff', '--name-only', '-z']
    diff_args.append(base if base else 'HEAD')
    names = git(*diff_args).decode('utf-8', 'replace').split('\0')
    untracked = git('ls-files', '--others', '--exclude-standard', '-z').decode('utf-8', 'replace').split('\0')
    return sorted({name for name in names + untracked if name})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default='', help='Git revision to compare against; defaults to HEAD (working tree changes only)')
    parser.add_argument('--files', nargs='*', help='Explicit changed paths; skips Git detection')
    args = parser.parse_args()
    changed = args.files if args.files is not None else git_changed_files(args.base)
    print(json.dumps(select_tests(changed), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
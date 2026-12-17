"""Guard namespace imports and source resources after application reorganization."""
import ast
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(APP))
from lcsc3d.core.assets import SOURCE_APP_DIR, RESOURCE_ROOT
from lcsc3d.core.app_paths import temporary_directory


class PackageLayoutTests(unittest.TestCase):
    def test_root_contains_only_bootstrap_python_files_and_packages_use_explicit_imports(self):
        self.assertEqual({p.name for p in APP.glob('*.py')},{'main.py','launcher.py'})
        package=APP/'lcsc3d'
        modules={p.stem for p in package.rglob('*.py') if p.name!='__init__.py'}
        for source in package.rglob('*.py'):
            for node in ast.walk(ast.parse(source.read_text('utf-8'))):
                if isinstance(node,ast.ImportFrom):
                    self.assertNotIn(node.module,modules,(source,node.module))
                elif isinstance(node,ast.Import):
                    for alias in node.names:self.assertNotIn(alias.name,modules,(source,alias.name))


    def test_package_dependencies_follow_layers_without_new_cycles(self):
        package = APP / 'lcsc3d'
        modules = {}
        for path in package.rglob('*.py'):
            if '__pycache__' in path.parts:
                continue
            relative = path.relative_to(package.parent).with_suffix('')
            parts = list(relative.parts)
            if parts[-1] == '__init__':
                parts = parts[:-1]
            modules['.'.join(parts)] = path
        allowed = {
            'core': {'core'},
            'domain': {'core'},
            'models': {'core', 'domain', 'models'},
            'eda': {'core', 'domain', 'models', 'eda'},
            'services': {'core', 'domain', 'models', 'eda', 'services'},
            'ui': {'core', 'domain', 'models', 'eda', 'services', 'ui'},
            'selftests': {'core', 'domain', 'models', 'eda', 'services', 'ui', 'selftests'},
            'cli': {'core', 'domain', 'models', 'eda', 'services', 'ui', 'selftests', 'cli'},
        }
        graph = {name: set() for name in modules}
        for name, path in modules.items():
            tree = ast.parse(path.read_text('utf-8'))
            targets = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    if node.module == 'lcsc3d':
                        targets.update('lcsc3d.' + alias.name for alias in node.names)
                    elif node.module and node.module.startswith('lcsc3d.'):
                        targets.add(node.module)
                        for alias in node.names:
                            candidate = node.module + '.' + alias.name
                            if candidate in modules:
                                targets.add(candidate)
                elif isinstance(node, ast.Import):
                    targets.update(alias.name for alias in node.names if alias.name.startswith('lcsc3d.'))
            for target in targets:
                parts = target.split('.')
                if len(parts) < 2 or parts[1] not in allowed:
                    continue
                source_group = name.split('.')[1]
                if source_group not in allowed:
                    continue
                self.assertIn(parts[1], allowed[source_group], (name, target))
                if target in graph:
                    graph[name].add(target)
        index, low, stack, active, counter, components = {}, {}, [], set(), [0], []
        sys.setrecursionlimit(max(10000, len(graph) * 4))

        def visit(vertex):
            index[vertex] = low[vertex] = counter[0]
            counter[0] += 1
            stack.append(vertex)
            active.add(vertex)
            for nxt in graph[vertex]:
                if nxt not in index:
                    visit(nxt)
                    low[vertex] = min(low[vertex], low[nxt])
                elif nxt in active:
                    low[vertex] = min(low[vertex], index[nxt])
            if low[vertex] == index[vertex]:
                component = []
                while True:
                    item = stack.pop()
                    active.discard(item)
                    component.append(item)
                    if item == vertex:
                        break
                if len(component) > 1:
                    components.append(set(component))

        for vertex in graph:
            if vertex not in index:
                visit(vertex)
        altium_cluster = {'lcsc3d.eda.altium', 'lcsc3d.eda.altium_ir',
                          'lcsc3d.eda.altium_models', 'lcsc3d.eda.library_merge'}
        unexpected = [sorted(component) for component in components if not component <= altium_cluster]
        self.assertEqual(unexpected, [], 'Unexpected dependency cycles: ' + repr(unexpected))

    def test_source_resources_resolve_from_any_working_directory(self):
        self.assertEqual(SOURCE_APP_DIR,APP)
        self.assertEqual(RESOURCE_ROOT,APP)
        for path in ('viewer.html','vector_viewer.html','assets/material-overrides.qss',
                     'assets/app.ico','licenses/THIRD-PARTY.md',
                     'native/Core/main.cpp','native/WebViewHost/Program.cs'):
            self.assertTrue((RESOURCE_ROOT/path).is_file(),path)

    def test_source_entry_starts_outside_repository_without_flat_module_search_paths(self):
        with tempfile.TemporaryDirectory(dir=temporary_directory()) as folder:
            result=subprocess.run([sys.executable,'-B',str(APP/'main.py'),'--help'],cwd=folder,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr.decode('utf-8','replace'))
        self.assertIn(b'usage:',result.stdout)

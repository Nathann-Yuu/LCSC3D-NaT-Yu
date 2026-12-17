"""Compare frozen application modules/assets and an optional source ZIP to this checkout."""
import argparse
import json
from pathlib import Path
import types
import zipfile

from PyInstaller.archive.readers import CArchiveReader

NATIVE_FILES = ('LC-Lib.WebViewHost.exe', 'Microsoft.Web.WebView2.Core.dll',
                'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll', 'lcsc3d-core.exe')


def normalized(code):
    return code.replace(co_filename='', co_consts=tuple(
        normalized(value) if isinstance(value, types.CodeType) else value for value in code.co_consts))


def _verify_modules(pyz, root):
    modules = []
    for source in sorted((root / 'app' / 'lcsc3d').rglob('*.py')):
        relative = source.relative_to(root / 'app').with_suffix('')
        name = '.'.join(relative.parts[:-1] if relative.name == '__init__' else relative.parts)
        code = compile(source.read_text(encoding='utf-8'), '', 'exec', dont_inherit=True)
        assert normalized(pyz.extract(name)) == normalized(code), name
        modules.append(name)
    assert 'qt_material' in pyz.toc and 'jinja2' in pyz.toc and 'markupsafe' in pyz.toc
    assert 'zstandard' in pyz.toc
    assert not any(name == 'OCP' or name.startswith(('OCP.', 'cadquery')) for name in pyz.toc)
    return modules


def _source_resources(root):
    sources = [root / 'app' / name for name in ('viewer.html', 'vector_viewer.html')]
    sources += [p for folder in ('assets', 'licenses') for p in (root / 'app' / folder).rglob('*') if p.is_file()]
    return sources


def verify(executable, source_zip=None):
    root = Path(__file__).resolve().parents[1]
    archive = CArchiveReader(str(executable))
    pyz = archive.open_embedded_archive('PYZ.pyz')
    modules = _verify_modules(pyz, root)
    entries = {name.replace('\\', '/'): name for name in archive.toc}
    sources = _source_resources(root)
    for source in sources:
        name = source.relative_to(root / 'app').as_posix()
        assert archive.extract(entries[name]) == source.read_bytes(), name
    assert 'qt_material/material.qss.template' in entries
    assert any(name.startswith('qt_material/resources/source/') and name.endswith('.svg') for name in entries)
    assert not any(name.startswith('qt_material/fonts/') for name in entries), 'Unexpected bundled fonts'
    cad_libraries = [name for name in entries if name.lower().startswith(('ocp/', 'cadquery'))]
    assert not cad_libraries, 'Unexpected CAD kernel bundled'
    assert not any('webengine' in name.lower() for name in entries), 'Unexpected Qt WebEngine bundled'
    assert 'directory-edition.marker' not in entries, 'Portable EXE must not carry the directory marker'
    for name in NATIVE_FILES:
        entry = entries['native/bin/' + name]
        assert archive.extract(entry) == (root / 'app' / 'native' / 'bin' / name).read_bytes(), name
    count = 0
    if source_zip:
        with zipfile.ZipFile(source_zip) as source:
            assert source.testzip() is None
            for name in source.namelist():
                assert name.startswith('LC-Lib Conversion Tools/')
                relative = Path(name.removeprefix('LC-Lib Conversion Tools/'))
                assert '..' not in relative.parts and not relative.is_absolute()
                assert not any(part in {'work', 'outputs', '.venv', '__pycache__', 'runtime'} for part in relative.parts)
                assert relative.name not in {'LCSC3D-settings.json', 'store-session.bin'}
                assert source.read(name) == (root / relative).read_bytes(), name
                count += 1
    return dict(executable=str(executable.resolve()), modules=modules, resources=len(sources),
                qt_material_bundled=True, cad_libraries=len(cad_libraries), source_files=count, success=True)


def verify_directory(directory, archive_path=None):
    root = Path(__file__).resolve().parents[1]
    directory = Path(directory).resolve(strict=True)
    executable = directory / 'LC-Lib.Conversion.Tools.exe'
    internal = directory / '_internal'
    assert executable.is_file() and internal.is_dir(), 'Directory edition layout is incomplete'
    archive = CArchiveReader(str(executable))
    pyz = archive.open_embedded_archive('PYZ.pyz')
    modules = _verify_modules(pyz, root)
    files = {path.relative_to(internal).as_posix(): path for path in internal.rglob('*') if path.is_file()}
    assert not any('webengine' in name.lower() for name in files), 'Unexpected Qt WebEngine bundled'
    assert not any('webengine' in name.lower() for name in archive.toc), 'Unexpected Qt WebEngine bundled'
    assert not any(name == 'OCP' or name.startswith(('OCP.', 'cadquery')) for name in pyz.toc)
    assert not any(name.lower().startswith(('ocp/', 'cadquery')) for name in files), 'Unexpected CAD kernel bundled'
    if archive.toc:
        assert not any(name.lower().startswith(('ocp/', 'cadquery')) for name in archive.toc)
    sources = _source_resources(root)
    for source in sources:
        name = source.relative_to(root / 'app').as_posix()
        assert files[name].read_bytes() == source.read_bytes(), name
    assert files['directory-edition.marker'].is_file()
    assert 'qt_material/material.qss.template' in files
    assert any(name.startswith('qt_material/resources/source/') and name.endswith('.svg') for name in files)
    assert not any(name.startswith('qt_material/fonts/') for name in files), 'Unexpected bundled fonts'
    for name in NATIVE_FILES:
        assert files['native/bin/' + name].read_bytes() == (root / 'app' / 'native' / 'bin' / name).read_bytes(), name
    packed_files = 0
    if archive_path:
        with zipfile.ZipFile(archive_path) as package:
            assert package.testzip() is None
            listed = {}
            for name in package.namelist():
                assert name.startswith('LC-Lib.Conversion.Tools/'), name
                relative = name.removeprefix('LC-Lib.Conversion.Tools/')
                assert relative and '..' not in Path(relative).parts and not Path(relative).is_absolute(), name
                assert relative not in listed, name
                listed[relative] = package.read(name)
            expected = {path.relative_to(directory).as_posix() for path in directory.rglob('*') if path.is_file()}
            assert set(listed) == expected, 'Directory ZIP entries differ from the built folder'
            for relative, content in listed.items():
                assert (directory / relative).read_bytes() == content, relative
            packed_files = len(listed)
    return dict(directory=str(directory), modules=modules, resources=len(sources),
                qt_material_bundled=True, directory_files=len(files) + 1, zip_files=packed_files,
                success=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--source-zip', type=Path)
    parser.add_argument('--directory', type=Path)
    parser.add_argument('--directory-zip', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    if args.exe is None and args.directory is None:
        parser.error('--exe or --directory is required')
    result = {}
    if args.exe is not None:
        result.update(verify(args.exe, args.source_zip))
    if args.directory is not None:
        result.update(verify_directory(args.directory, args.directory_zip))
    if args.report:
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))

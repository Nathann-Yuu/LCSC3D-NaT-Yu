# PyInstaller specification for the extraction-free directory edition.
# It shares the same module/resource set as the single-file portable EXE;
# the marker file is bundled only in this edition.
from pathlib import Path
from PySide6.QtCore import QLibraryInfo
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH)

a = Analysis(
    [str(root / 'launcher.py')],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / 'viewer.html'), '.'), (str(root / 'vector_viewer.html'), '.'),
           (str(root / 'native' / 'bin'), 'native/bin'),
           (str(root / 'packaging' / 'directory-edition.marker'), '.'),
           (str(Path(QLibraryInfo.path(QLibraryInfo.TranslationsPath)) / 'qtbase_zh_CN.qm'), 'assets'),
           (str(root / 'assets'), 'assets'), (str(root / 'licenses'), 'licenses')]
          + collect_data_files('qt_material', includes=['*.template', 'themes/*.xml', 'resources/source/*.svg']),
    hiddenimports=['zstandard.backend_c'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['OCP', 'cadquery', 'tkinter', 'matplotlib', 'numpy', 'pandas', 'PyQt5', 'PyQt6',
              'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets',
              'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick',
              'PySide6.QtWebChannel',
              'PySide6.QtOpenGL', 'PySide6.QtTest', 'PySide6.QtSerialPort',
              'PySide6.QtOpenGLWidgets',
              'setuptools', 'pkg_resources', 'packaging', 'pydoc', 'pydoc_data', '_pyrepl',
              'compression.zstd', 'zstandard.backend_cffi', '_cffi', '_zstd'],
    noarchive=False,
)
a.binaries = [entry for entry in a.binaries
    if not (Path(entry[0]).name.lower() in {'icuuc.dll', 'icuin.dll'}
            or (Path(entry[0]).name.lower().startswith('icudt')
                and Path(entry[0]).suffix.lower() == '.dll'))]


def needed_resource(entry):
    name = entry[0].replace('\\', '/').lower()
    if 'webengine' in name or 'qtwebengineprocess' in name:
        return False
    if name == 'pyside6/plugins/imageformats/qpdf.dll':
        return False
    if name.startswith('qt_material/'):
        return (name == 'qt_material/material.qss.template'
                or name.startswith('qt_material/resources/source/') and name.endswith('.svg')
                or name.startswith('qt_material/themes/') and name.endswith('.xml'))
    if '/qml/' in name or '.debug.' in name:
        return False
    if '/translations/' in name:
        return False
    if name.startswith('pyside6/') and Path(name).name in {
            'opengl32sw.dll', 'qtopenglwidgets.pyd', 'qt6test.dll', 'qttest.pyd',
            'qt6virtualkeyboard.dll', 'qtvirtualkeyboardplugin.dll',
            'qt6serialport.dll', 'qtserialport.pyd',
            'qdirect2d.dll', 'qmodernwindowsstyle.dll', 'qcertonlybackend.dll',
            'qtuiotouchplugin.dll', 'qtposition_nmea.dll',
            'qtposition_positionpoll.dll', 'qtposition_winrt.dll',
            'qt6qml.dll', 'qt6qmlmeta.dll', 'qt6qmlmodels.dll',
            'qt6qmlworkerscript.dll', 'qt6quick.dll'}:
        return False
    if Path(name).name in {'libcrypto-3-x64.dll', 'libssl-3-x64.dll', '_zstd.pyd'}:
        return False
    if name.startswith('zstandard/') and Path(name).name.startswith('_cffi.'):
        return False
    return True

a.binaries = [entry for entry in a.binaries if needed_resource(entry)]
a.datas = [entry for entry in a.datas if needed_resource(entry)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='LC-Lib.Conversion.Tools',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(root / 'assets' / 'app.ico'),
    version=str(root / 'version_info.txt'),
)
coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False,
    upx=False,
    name='LC-Lib.Conversion.Tools',
)

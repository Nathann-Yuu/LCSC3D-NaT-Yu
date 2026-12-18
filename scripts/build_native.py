"""Build the WebView2 host and the native core CLI into app/native/bin."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app'
NATIVE = APP / 'native'
OUTPUT = NATIVE / 'bin'
WORK = ROOT / 'work'
WEBVIEW2_VERSION = '1.0.4402.50'
WEBVIEW2_URL = 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{0}/microsoft.web.webview2.{0}.nupkg'


def find_tool(names):
    expanded = []
    for name in names:
        if not name:
            continue
        expanded.append(name)
        if name != 'g++' and name != 'g++.exe':
            continue
        for base in (Path(r'C:\msys64\mingw64\bin'), Path(r'C:\msys64\ucrt64\bin'),
                     Path(r'C:\ProgramData\chocolatey\bin'),
                     Path(r'C:\ProgramData\chocolatey\lib\mingw\tools\install\mingw64\bin')):
            expanded.append(str(base / 'g++.exe'))
        for root, pattern in ((Path(r'C:\ProgramData\chocolatey\lib'), '*/*/mingw64/bin/g++.exe'),
                              (Path(r'C:\Program Files'), '*/mingw64/bin/g++.exe'),
                              (Path(r'C:\Program Files'), 'mingw-w64/*/mingw64/bin/g++.exe'),
                              (Path(r'C:\tools'), '*/mingw64/bin/g++.exe')):
            if root.is_dir():
                expanded.extend(str(path) for path in root.glob(pattern))
    for name in expanded:
        path = shutil.which(name) if not os.path.sep in name else (name if Path(name).is_file() else None)
        if path:
            return str(path)
    return None


def prepare_webview2_sdk():
    cache = WORK / 'webview2-sdk' / WEBVIEW2_VERSION
    core = cache / 'Microsoft.Web.WebView2.Core.dll'
    winforms = cache / 'Microsoft.Web.WebView2.WinForms.dll'
    loader = cache / 'WebView2Loader.dll'
    override = os.environ.get('LCSC3D_WEBVIEW2_SDK')
    if override:
        base = Path(override)
        candidates = [(base / 'Microsoft.Web.WebView2.Core.dll', core),
                      (base / 'Microsoft.Web.WebView2.WinForms.dll', winforms),
                      (base / 'WebView2Loader.dll', loader)]
        for source, target in candidates:
            if not source.is_file():
                raise SystemExit(f'WebView2 SDK file missing: {source}')
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return cache
    if core.is_file() and winforms.is_file() and loader.is_file():
        return cache
    try:
        data = urllib.request.urlopen(WEBVIEW2_URL.format(WEBVIEW2_VERSION), timeout=60).read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SystemExit(f'Unable to download Microsoft.Web.WebView2 {WEBVIEW2_VERSION}: {exc}')
    cache.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for member, name in (
                ('lib/net462/Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.Core.dll'),
                ('lib/net462/Microsoft.Web.WebView2.WinForms.dll', 'Microsoft.Web.WebView2.WinForms.dll'),
                ('runtimes/win-x64/native/WebView2Loader.dll', 'WebView2Loader.dll')):
            (cache / name).write_bytes(archive.read(member))
    return cache


def build_webview_host():
    if sys.platform != 'win32':
        raise SystemExit('The WebView2 host builds on Windows only')
    sdk = prepare_webview2_sdk()
    csc = find_tool([r'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe',
                     r'C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe', 'csc'])
    if not csc:
        raise SystemExit('C# compiler (csc.exe) was not found')
    framework = Path(csc).parent
    if framework.name != 'v4.0.30319':
        framework = framework / 'v4.0.30319'
    OUTPUT.mkdir(parents=True, exist_ok=True)
    target = OUTPUT / 'LC-Lib.WebViewHost.exe'
    command = [
        csc, '-nologo', '-target:winexe', f'-out:{target}',
        f'-r:{framework / "System.dll"}', f'-r:{framework / "System.Core.dll"}',
        f'-r:{framework / "System.Drawing.dll"}', f'-r:{framework / "System.Windows.Forms.dll"}',
        f'-r:{framework / "System.Web.Extensions.dll"}',
        f'-r:{sdk / "Microsoft.Web.WebView2.Core.dll"}',
        f'-r:{sdk / "Microsoft.Web.WebView2.WinForms.dll"}',
        str(NATIVE / 'WebViewHost' / 'Program.cs'),
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if result.returncode != 0:
        raise SystemExit('WebView2 host compilation failed:\n' + result.stdout + result.stderr)
    for name in ('Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll'):
        shutil.copyfile(sdk / name, OUTPUT / name)


def build_core():
    if sys.platform != 'win32':
        raise SystemExit('The native core CLI builds on Windows only')
    compiler = find_tool([os.environ.get('CXX', ''), 'g++', r'C:\mingw64\bin\g++.exe'])
    if not compiler:
        raise SystemExit('C++ compiler (g++) was not found; install MinGW-w64 to build the native core')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    target = OUTPUT / 'lcsc3d-core.exe'
    command = [compiler, '-std=c++17', '-O2', '-static', '-static-libgcc', '-static-libstdc++',
               '-s', '-o', str(target), str(NATIVE / 'Core' / 'main.cpp')]
    result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if result.returncode != 0:
        raise SystemExit('Native core compilation failed:\n' + result.stdout + result.stderr)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    build_webview_host()
    build_core()
    files = {}
    for name in ('LC-Lib.WebViewHost.exe', 'Microsoft.Web.WebView2.Core.dll',
                 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll', 'lcsc3d-core.exe'):
        path = OUTPUT / name
        files[name] = {'size': path.stat().st_size, 'sha256': digest(path)}
    print(json.dumps({'native_dir': str(OUTPUT), 'files': files}, ensure_ascii=False))


if __name__ == '__main__':
    main()
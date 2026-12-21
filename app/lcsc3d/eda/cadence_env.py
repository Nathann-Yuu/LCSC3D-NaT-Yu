"""Cadence installation discovery and single-version process isolation.

Only reads installation locations (environment, PATH, common folders and, on
Windows, the registry). It never writes the registry or modifies a user's
Cadence configuration.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import struct
import subprocess
import sys


VERSION_RE = re.compile(r'(?:SPB|OrCAD)[_-]?(\d+(?:\.\d+)?)', re.IGNORECASE)
_VERSION_NAME_RE = re.compile(r'^(?:SPB|OrCAD)[_-]?(\d+(?:\.\d+)?)', re.IGNORECASE)

_TCLSH_CANDIDATES = (
    ('tools', 'bin', 'tclsh.exe'),
    ('tools', 'bin', 'tclsh86.exe'),
    ('tools', 'bin', 'tclsh84.exe'),
    ('tools', 'tcltk', '8.4', 'bin', 'tclsh84.exe'),
    ('tools', 'tcltk', '8.4', 'bin', 'tclsh.exe'),
    ('tools', 'tcltk', 'bin', 'tclsh84.exe'),
    ('tools', 'tcltk', 'bin', 'tclsh.exe'),
    ('tools', 'tcltk', 'tcl', 'bin', 'tclsh.exe'),
    ('tools', 'tcltk', 'tcl', 'bin', 'tclsh84.exe'),
    ('tcltk', 'bin', 'tclsh.exe'),
    ('tcltk', 'bin', 'tclsh84.exe'),
)
_DB_DLL_CANDIDATES = (
    ('tools', 'bin', 'orDb_Dll_Tcl64.dll'),
    ('tools', 'capture', 'orDb_Dll_Tcl64.dll'),
    ('tools', 'capture', 'orDb_Dll_Tcl.dll'),
    ('tools', 'bin', 'orDb_Dll_Tcl.dll'),
)
_ALLEGRO_CANDIDATES = (
    ('tools', 'bin', 'allegro.exe'),
    ('tools', 'pcb', 'bin', 'allegro.exe'),
    ('allegro.exe',),
)
_XSD_CANDIDATES = (
    ('tools', 'capture', 'tclscripts', 'capDB', 'olb.xsd'),
    ('tools', 'capture', 'olb.xsd'),
)
_CADENCE_BIN_RELATIVES = (
    ('tools', 'bin'),
    ('tools', 'libutil', 'bin'),
    ('tools', 'pcb', 'bin'),
    ('tools', 'fet', 'bin'),
    ('tools', 'specctra', 'bin'),
    ('tools', 'capture'),
    ('tools', 'tcltk', '8.4', 'bin'),
    ('tools', 'tcltk', 'bin'),
    ('tcltk', 'bin'),
    ('tools', 'pspice'),
    ('openaccess', 'bin', 'win32', 'opt'),
    ('openaccess', 'bin', 'win64', 'opt'),
    ('tools', 'bin64'),
)
_COMMON_BASES = (
    r'C:\Cadence',
    r'C:\OrCAD',
    r'D:\Cadence',
    r'D:\OrCAD',
    r'C:\Program Files\Cadence',
    r'C:\Program Files (x86)\OrCAD',
)


@dataclass(frozen=True)
class CadenceInstall:
    root: Path
    version: str
    allegro_exe: Path | None = None
    tclsh_exe: Path | None = None
    db_dll: Path | None = None
    xsd_path: Path | None = None
    legacy_166: bool = False


def version_tuple(version: str) -> tuple[int, int]:
    """Return a comparable (major, minor) pair; unknown versions sort lowest."""
    match = re.search(r'(\d+)(?:\.(\d+))?', str(version or ''))
    if not match:
        return (0, 0)
    return (int(match.group(1)), int(match.group(2) or 0))


def version_from_path(path) -> str:
    match = VERSION_RE.search(str(path))
    return match.group(1) if match else ''


def _is_version_named(name: str) -> bool:
    return bool(_VERSION_NAME_RE.match(str(name)))


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def first_existing(root: Path, relatives) -> Path | None:
    for parts in relatives:
        candidate = root.joinpath(*parts)
        if _is_file(candidate):
            return candidate
    return None


def pe_architecture(path) -> str | None:
    """Read the PE machine field without loading the binary ('x64'/'x86'/None)."""
    try:
        with open(path, 'rb') as stream:
            dos = stream.read(64)
            if len(dos) < 64 or dos[:2] != b'MZ':
                return None
            offset = struct.unpack_from('<I', dos, 60)[0]
            if offset <= 0 or offset > 64 * 1024 * 1024:
                return None
            stream.seek(offset)
            header = stream.read(6)
            if len(header) < 6 or header[:4] != b'PE\0\0':
                return None
            machine = struct.unpack_from('<H', header, 4)[0]
            return {0x8664: 'x64', 0x014c: 'x86'}.get(machine)
    except (OSError, ValueError, struct.error):
        return None


def _pick_tcl_pair(tclsh_candidates, dll_candidates):
    existing_tcl = [c for c in tclsh_candidates if _is_file(c)]
    existing_dll = [c for c in dll_candidates if _is_file(c)]
    if not existing_tcl or not existing_dll:
        return None, None
    tcl_arch = [(path, pe_architecture(path)) for path in existing_tcl]
    dll_arch = [(path, pe_architecture(path)) for path in existing_dll]
    # Pass 1: strict PE bitness match (x64+x64 on 17.2+, x86+x86 on 16.6).
    for dll, arch in dll_arch:
        if arch is None:
            continue
        for tclsh, tcl_bit in tcl_arch:
            if tcl_bit == arch:
                return tclsh, dll
    # Pass 2: stubs/non-PE tools (unit tests) avoid explicit bitness conflicts.
    for dll, dls_arch in dll_arch:
        lower_dll = dll.name.lower()
        dll_is_64 = '64' in lower_dll
        for tclsh, tcl_bit in tcl_arch:
            if dls_arch is not None and tcl_bit is not None and dls_arch != tcl_bit:
                continue
            lower_tcl = tclsh.name.lower()
            if dll_is_64 and '84' in lower_tcl:
                continue
            return tclsh, dll
    return None, None


def _infer_root(candidate) -> Path | None:
    try:
        path = Path(candidate).expanduser()
        path = Path(os.path.abspath(path))
    except (OSError, ValueError):
        return None
    if _is_file(path):
        path = path.parent
    for _ in range(8):
        if not _is_dir(path):
            return None
        if _is_version_named(path.name) or _is_dir(path / 'tools'):
            return path
        if path.parent == path:
            break
        path = path.parent
    return None


def _scan_candidate(candidate, target: dict) -> None:
    if not candidate:
        return
    try:
        raw = Path(str(candidate).strip().strip('"'))
        if not raw.exists():
            return
    except (OSError, ValueError):
        return
    roots = []
    if _is_dir(raw):
        children = []
        try:
            for entry in raw.iterdir():
                if _is_dir(entry) and _is_version_named(entry.name):
                    children.append(entry)
        except OSError:
            children = []
        if children and not _is_version_named(raw.name):
            roots.extend(children)
        else:
            roots.append(raw)
    else:
        inferred = _infer_root(raw)
        if inferred:
            roots.append(inferred)
    for candidate_root in roots:
        inferred = _infer_root(candidate_root)
        if inferred is None:
            continue
        key = os.path.normcase(str(inferred))
        target.setdefault(key, inferred)


def _environment_roots(environ) -> list[str]:
    values = []
    for name in ('CDSROOT', 'CDS_INST_DIR', 'CONCEPT_INST_DIR', 'CHDL_LIB_INST_DIR'):
        value = environ.get(name)
        if value:
            values.append(value)
    for entry in str(environ.get('PATH', '') or '').split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry:
            continue
        lower = entry.replace('/', '\\').lower()
        if any(token in lower for token in ('cadence', 'orcad', 'spb_')):
            values.append(entry)
    return values


def _common_roots() -> list[str]:
    values = []
    for base in _COMMON_BASES:
        base_path = Path(base)
        if not _is_dir(base_path):
            continue
        values.append(base)
        try:
            for entry in base_path.iterdir():
                if _is_dir(entry) and _is_version_named(entry.name):
                    values.append(str(entry))
        except OSError:
            continue
    return values


def _registry_roots() -> list[str]:
    if sys.platform != 'win32':
        return []
    try:
        import winreg
    except ImportError:
        return []
    values: list[str] = []

    def looks_like_path(text: str) -> bool:
        text = text.strip().strip('"')
        return bool(text) and (':\\' in text or text.startswith('\\\\')) and (
            'cadence' in text.lower() or 'orcad' in text.lower() or 'spb' in text.lower())

    def walk_key(hive, subkey: str, depth: int = 0) -> None:
        if depth > 3:
            return
        try:
            with winreg.OpenKey(hive, subkey) as key:
                index = 0
                while True:
                    try:
                        name, value, _kind = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    if isinstance(value, str) and looks_like_path(value):
                        values.append(value)
                    if name and looks_like_path(name):
                        values.append(name)
                subindex = 0
                children = []
                while True:
                    try:
                        children.append(winreg.EnumKey(key, subindex))
                    except OSError:
                        break
                    subindex += 1
                for child in children[:64]:
                    walk_key(hive, subkey + '\\' + child, depth + 1)
        except OSError:
            return

    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for prefix in (
            r'SOFTWARE\Cadence Design Systems',
            r'SOFTWARE\WOW6432Node\Cadence Design Systems',
        ):
            walk_key(hive, prefix)
        for prefix in (
            r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
            r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall',
        ):
            try:
                with winreg.OpenKey(hive, prefix) as uninstall:
                    index = 0
                    while True:
                        try:
                            child = winreg.EnumKey(uninstall, index)
                        except OSError:
                            break
                        index += 1
                        try:
                            with winreg.OpenKey(uninstall, child) as item:
                                def read(name):
                                    try:
                                        result = winreg.QueryValueEx(item, name)[0]
                                        return result if isinstance(result, str) else ''
                                    except OSError:
                                        return ''
                                title = read('DisplayName')
                                location = read('InstallLocation')
                                icon = read('DisplayIcon').split(',')[0]
                            if any(token in title.lower() for token in ('cadence', 'orcad', 'allegro')):
                                for candidate in (location, icon):
                                    if candidate:
                                        values.append(candidate)
                        except OSError:
                            continue
            except OSError:
                continue
    return values


def _build_install(root: Path) -> CadenceInstall | None:
    version = version_from_path(str(root))
    if not version:
        match = _VERSION_NAME_RE.match(root.name)
        if match:
            version = match.group(1)
    allegro = first_existing(root, _ALLEGRO_CANDIDATES)
    tclsh_candidates = [root.joinpath(*parts) for parts in _TCLSH_CANDIDATES]
    dll_candidates = [root.joinpath(*parts) for parts in _DB_DLL_CANDIDATES]
    tclsh, dll = _pick_tcl_pair(tclsh_candidates, dll_candidates)
    xsd = first_existing(root, _XSD_CANDIDATES)
    if allegro is None and tclsh is None and dll is None:
        return None
    parsed = version_tuple(version) if version else (0, 0)
    legacy = bool(version) and parsed < (17, 2)
    return CadenceInstall(
        root=root,
        version=version,
        allegro_exe=allegro,
        tclsh_exe=tclsh,
        db_dll=dll,
        xsd_path=xsd,
        legacy_166=legacy,
    )


def discover_installations(*, environ=None, extra_paths=()) -> list[CadenceInstall]:
    """Discover Cadence SPB/OrCAD installations, newest version first.

    Never raises on missing files, encoding errors or registry failures.
    """
    env = dict(os.environ if environ is None else environ)
    candidates: dict[str, Path] = {}
    try:
        for extra in extra_paths or ():
            _scan_candidate(extra, candidates)
        for candidate in _environment_roots(env):
            _scan_candidate(candidate, candidates)
        for candidate in _common_roots():
            _scan_candidate(candidate, candidates)
        for candidate in _registry_roots():
            _scan_candidate(candidate, candidates)
    except Exception:
        pass
    installs = []
    for root in candidates.values():
        try:
            install = _build_install(root)
        except Exception:
            install = None
        if install is not None:
            installs.append(install)
    installs.sort(key=lambda item: (
        -version_tuple(item.version)[0],
        -version_tuple(item.version)[1],
        str(item.root).lower(),
    ))
    return installs


def select_installation(version: str = '', *, environ=None, extra_paths=()) -> CadenceInstall | None:
    """Return an installation matching *version* (or the newest when empty)."""
    installs = discover_installations(environ=environ, extra_paths=extra_paths)
    if not installs:
        return None
    requested = str(version or '').strip()
    if not requested:
        return installs[0]
    requested_tuple = version_tuple(requested)
    for install in installs:
        if install.version == requested or (requested_tuple != (0, 0) and version_tuple(install.version) == requested_tuple):
            return install
    return None


def cadence_bin_dirs(install: CadenceInstall) -> list[Path]:
    return [install.root.joinpath(*parts) for parts in _CADENCE_BIN_RELATIVES
            if _is_dir(install.root.joinpath(*parts))]


def _is_foreign_path_entry(entry: str, target_root: str, foreign_roots: list[str]) -> bool:
    normalized = os.path.normcase(os.path.abspath(entry)) if not os.path.isabs(entry) else os.path.normcase(os.path.normpath(entry))
    root_key = os.path.normcase(os.path.normpath(target_root))
    if normalized == root_key or normalized.startswith(root_key + os.sep):
        return False
    for foreign in foreign_roots:
        foreign_key = os.path.normcase(os.path.normpath(foreign))
        if foreign_key and foreign_key != root_key and normalized.startswith(foreign_key + os.sep):
            return True
    if _VERSION_NAME_RE.search(os.path.basename(normalized)) or VERSION_RE.search(normalized):
        return True
    lower = normalized.lower()
    if '\\openaccess\\bin\\win32' in lower or '\\openaccess\\bin\\win64' in lower:
        return True
    if ('\\cadence\\' in lower or '\\orcad\\' in lower) and any(
            token in lower for token in (
                '\\tools\\bin', '\\tools\\libutil', '\\tools\\pcb', '\\tools\\fet',
                '\\tools\\specctra', '\\tools\\capture', '\\tools\\tcltk', '\\tcltk\\bin',
                '\\tools\\pspice')):
        return True
    return False


def build_isolated_path(install: CadenceInstall, base_env=None) -> str:
    env = os.environ if base_env is None else base_env
    target_root = str(install.root)
    foreign = []
    for name in ('CDSROOT', 'CONCEPT_INST_DIR', 'CHDL_LIB_INST_DIR', 'SIGRITY_EDA_DIR',
                 'CDS_INST_DIR', 'ALLEGRO_ROOT'):
        value = env.get(name)
        if value and os.path.normcase(os.path.abspath(value)) != os.path.normcase(target_root):
            foreign.append(value)
    parts: list[str] = []
    seen = set()
    for directory in cadence_bin_dirs(install):
        key = os.path.normcase(str(directory))
        if key not in seen:
            seen.add(key)
            parts.append(str(directory))
    for entry in str(env.get('PATH', '') or '').split(os.pathsep):
        cleaned = entry.strip().strip('"')
        if not cleaned:
            continue
        if _is_foreign_path_entry(cleaned, target_root, foreign):
            continue
        key = os.path.normcase(os.path.normpath(cleaned))
        if key not in seen:
            seen.add(key)
            parts.append(cleaned)
    return os.pathsep.join(parts)


def cadence_process_env(install: CadenceInstall, *, base_env=None, home=None,
                        temp_dir=None) -> dict[str, str]:
    """Return a strict single-version child environment for Cadence tools."""
    source = os.environ if base_env is None else base_env
    env = dict(source)
    root = str(install.root)
    env['CDSROOT'] = root
    env['CONCEPT_INST_DIR'] = root
    env['CHDL_LIB_INST_DIR'] = root
    for optional in ('SIGRITY_EDA_DIR', 'CDS_INST_DIR', 'ALLEGRO_ROOT'):
        if source.get(optional):
            env[optional] = root
    for oa_name in ('OpenAccess', 'openaccess'):
        oa_path = install.root / oa_name
        if _is_dir(oa_path):
            env['OA_HOME'] = str(oa_path)
            break
    else:
        env.pop('OA_HOME', None)
    env['PATH'] = build_isolated_path(install, source)
    if temp_dir is not None:
        temporary = str(temp_dir)
        env['TEMP'] = temporary
        env['TMP'] = temporary
    if home is not None:
        isolated = str(home)
        env['HOME'] = isolated
        env['USERPROFILE'] = isolated
        env.pop('HOMEDRIVE', None)
        env.pop('HOMEPATH', None)
    return env


def subprocess_flags() -> int:
    return int(getattr(subprocess, 'CREATE_NO_WINDOW', 0)) if sys.platform == 'win32' else 0
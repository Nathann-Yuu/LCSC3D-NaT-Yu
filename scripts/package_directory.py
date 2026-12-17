"""Package the onedir edition folder as a reproducible release ZIP."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import zipfile

ROOT_FOLDER = 'LC-Lib.Conversion.Tools'
REQUIRED = (
    'LC-Lib.Conversion.Tools.exe',
    '_internal/directory-edition.marker',
    '_internal/native/bin/lcsc3d-core.exe',
    '_internal/native/bin/LC-Lib.WebViewHost.exe',
    '_internal/viewer.html',
    '_internal/vector_viewer.html',
)


def package(directory: Path, output: Path, *, root_folder: str = ROOT_FOLDER) -> dict:
    directory = directory.resolve(strict=True)
    for name in REQUIRED:
        if not (directory / name).is_file():
            raise SystemExit(f'Directory edition is incomplete: {name}')
    files = sorted(path for path in directory.rglob('*') if path.is_file())
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'w') as archive:
        for path in files:
            relative = path.relative_to(directory).as_posix()
            entry = zipfile.ZipInfo(root_folder + '/' + relative)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with output.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'file': output.name, 'files': len(files), 'size': output.stat().st_size, 'sha256': digest}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    import json
    print(json.dumps(package(args.directory, args.output), ensure_ascii=False))

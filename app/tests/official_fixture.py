"""Resolve the local-only official converter reference fixture.

The reference documents were produced by the official chameleon converter and
are not distributed with this repository. Keep the optional gzip file under
``work/`` or point ``LCSC3D_OFFICIAL_AD_CASES`` at a local copy.
"""
import gzip
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class FixtureUnavailable(FileNotFoundError):
    pass


def official_ad_cases():
    override = os.environ.get('LCSC3D_OFFICIAL_AD_CASES')
    candidates = [Path(override)] if override else [
        ROOT / 'work' / 'official_ad_cases.json.gz',
        Path(__file__).parent / 'fixtures' / 'official_ad_cases.json.gz',
    ]
    for path in candidates:
        if path.is_file():
            with gzip.open(path, 'rt', encoding='utf-8') as stream:
                return json.load(stream)['cases']
    raise FixtureUnavailable(
        'Optional local official converter reference fixture is not distributed; '
        'place it at work/official_ad_cases.json.gz or set LCSC3D_OFFICIAL_AD_CASES')
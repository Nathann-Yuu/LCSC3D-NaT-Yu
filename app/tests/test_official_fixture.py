"""The official converter reference fixture stays local-only and optional."""
import gzip
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from official_fixture import FixtureUnavailable, official_ad_cases


class OfficialFixtureTests(unittest.TestCase):
    def test_reference_fixture_is_loaded_from_explicit_local_override(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'cases.json.gz'
            with gzip.open(path, 'wt', encoding='utf-8') as stream:
                json.dump({'cases': [{'part': 'C1', 'data': {}}]}, stream)
            with patch.dict(os.environ, LCSC3D_OFFICIAL_AD_CASES=str(path)):
                self.assertEqual(official_ad_cases(), [{'part': 'C1', 'data': {}}])

    def test_missing_reference_fixture_reports_optional_skip_error(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, LCSC3D_OFFICIAL_AD_CASES=str(Path(folder) / 'missing.json.gz')):
            with self.assertRaises(FixtureUnavailable):
                official_ad_cases()

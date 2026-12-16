"""Offline backup service acceptance tests using only the supplied sandbox."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import uuid

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from lcsc3d.eda.altium import MergedLibrary
from lcsc3d.eda.altium_project import commit_user_file
from lcsc3d.core.app_settings import Preferences, get_preferences, set_preferences
from lcsc3d.core.errors import DownloadError
from lcsc3d.services.backups import (backup_directory, clear_backups, list_backups, prepare_restore,
                     restore_backup)


def start(window, destination):
    from lcsc3d.ui import main
    app = QApplication.instance()
    app.setQuitOnLastWindowClosed(False)
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    report = dict(version=main.VERSION, frozen=bool(getattr(sys, 'frozen', False)),
                  saved_session_accessed=False, network_requests=False)

    def restore(row, target):
        return restore_backup(prepare_restore(row.id, target))

    def verify():
        try:
            assert get_preferences().auto_backup is True
            report['default_auto_backup'] = True
            source = json.loads((destination / 'fixtures/C2040.json').read_text('utf-8'))
            exports = destination / 'exports'
            exports.mkdir(exist_ok=True)
            originals = {}
            for suffix in ('SchLib', 'PcbLib'):
                library = MergedLibrary(suffix.upper(), merge_pcb=True)
                library.add(source, 'C2040', lambda: None)
                payload = library.build(['C2040'], lambda: None)
                path = exports / ('Example.' + suffix)
                path.write_bytes(payload)
                commit_user_file(path, payload, payload + b'updated')
                originals[suffix] = payload
            project = exports / 'Example.PrjPcb'
            old, new = b'[Design]\r\nName=original\r\n', b'[Design]\r\nName=updated\r\n'
            project.write_bytes(old)
            commit_user_file(project, old, new)
            rows = list_backups()
            assert len(rows) == 3 and all(row.original_path for row in rows)
            assert sum(row.stored_size for row in rows) > sum(row.size for row in rows)
            report['new_backups_indexed'] = True
            changed = new + b'User=changed\r\n'
            commit_user_file(project, new, changed)
            assert len(list_backups()) == 4
            report['automatic_backup_before_write'] = True
            row = next(row for row in list_backups() if row.original_path == str(project) and row.sha256)
            project.write_bytes(changed)
            restored = restore(row, project)
            assert restored['changed'] and project.read_bytes() == new
            assert any(item.path.read_bytes() == changed for item in list_backups())
            report['restore_and_safety_backup'] = True
            for suffix in ('SchLib', 'PcbLib'):
                path = exports / ('Example.' + suffix)
                row = next(row for row in list_backups() if row.original_path == str(path) and row.sha256)
                restore(row, path)
                assert path.read_bytes() == originals[suffix]
            report['both_library_formats_restored'] = True
            legacy = backup_directory() / (uuid.uuid4().hex + '-Legacy.SchLib')
            legacy.write_bytes(originals['SchLib'])
            row = next((item for item in list_backups() if item.legacy), None)
            assert row is not None
            recovered = exports / 'Recovered.SchLib'
            restore(row, recovered)
            assert recovered.read_bytes() == originals['SchLib']
            legacy.unlink()
            report['legacy_restore_to_new_file'] = True
            row = next(item for item in list_backups() if not item.legacy)
            corrupt_target = exports / ('Example' + row.path.suffix)
            corrupt_target.write_bytes(b'corrupted')
            row.path.write_bytes(b'corrupted')
            try:
                restore(row, corrupt_target)
                raise AssertionError('Corrupt backup was restored')
            except DownloadError:
                pass
            assert corrupt_target.read_bytes() == b'corrupted'
            report['corrupt_backup_refused'] = True
            before = len(list_backups())
            row = next(item for item in list_backups() if not item.error and not item.legacy)
            plan = prepare_restore(row.id, row.original_path)
            target = Path(row.original_path)
            target.write_bytes(target.read_bytes() + b'concurrent-change')
            try:
                restore_backup(plan)
                raise AssertionError('Stale restore overwrote a changed target')
            except DownloadError:
                pass
            report['stale_target_refused'] = True
            keep = list_backups()[-1]
            cleared = clear_backups([item.id for item in list_backups() if item.id != keep.id])
            assert cleared['failed'] == [] and [item.id for item in list_backups()] == [keep.id]
            assert clear_backups([keep.id]) == {'cleared': [keep.id], 'failed': []}
            assert list_backups() == []
            assert project.read_bytes() and recovered.read_bytes() == originals['SchLib']
            report['clear_and_originals_preserved'] = True
            set_preferences(replace(get_preferences(), auto_backup=False))
            commit_user_file(project, project.read_bytes(), project.read_bytes() + b'disabled')
            assert list_backups() == []
            set_preferences(Preferences())
            commit_user_file(project, project.read_bytes(), project.read_bytes() + b'enabled')
            assert len(list_backups()) == 1
            report['auto_backup_switch_respected'] = True
            report.update(success=True, error='')
        except Exception as exc:
            report.update(success=False, error=str(exc) or type(exc).__name__)
        (destination / 'backups-verification.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        window.settings_enabled = False
        window.close()
        app.exit(0 if report['success'] else 1)

    QTimer.singleShot(0, verify)
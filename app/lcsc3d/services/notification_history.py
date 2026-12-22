"""Bounded records of displayed notices, separate from diagnostic logs."""
from datetime import datetime
import json
import uuid

from PySide6.QtCore import QObject, Signal, QSaveFile, QIODevice

from lcsc3d.core.app_logging import log_event, record_error
from lcsc3d.core.app_paths import data_directory

MAX_MESSAGES = 500
MAX_HISTORY_BYTES = 1024 * 1024
MAX_TEXT = 32768
MAX_ANNOUNCEMENTS = 64
SEVERITIES = ('info', 'success', 'warning', 'error')


def _entry_id(value):
    return (isinstance(value, str) and len(value) == 32
            and all(c in '0123456789abcdef' for c in value))


class NotificationHistory(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = data_directory() / 'messages' / 'history.json'
        self.entries = []
        self.announcements = {}
        self.unread = []
        self.save_failed = False
        self.load()

    def load(self):
        try:
            if not self.path.exists():
                return
            if self.path.stat().st_size > MAX_HISTORY_BYTES:
                raise ValueError('Message history exceeds its size limit')
            with self.path.open('rb') as stream:
                raw = stream.read(MAX_HISTORY_BYTES + 1)
            if len(raw) > MAX_HISTORY_BYTES:
                raise ValueError('Message history exceeds its size limit')
            data = json.loads(raw)
            if data.get('version') != 1 or not isinstance(data.get('entries'), list):
                raise ValueError('Unsupported message history')
            entries = data['entries']
            for item in entries:
                if (not isinstance(item, dict) or set(item) != {'id', 'time', 'severity', 'title', 'message', 'details'}
                        or any(not isinstance(v, str) for v in item.values())
                        or item['severity'] not in SEVERITIES
                        or any(len(item[key]) > MAX_TEXT for key in ('title', 'message', 'details'))
                        or not _entry_id(item['id'])):
                    raise ValueError('Invalid message record')
                datetime.fromisoformat(item['time']).astimezone()
            announcements = data.get('announcements', {})
            if not isinstance(announcements, dict) or len(announcements) > MAX_ANNOUNCEMENTS:
                raise ValueError('Invalid announcement records')
            for key, state in announcements.items():
                if (not isinstance(key, str) or not 0 < len(key) <= 128
                        or not isinstance(state, dict) or set(state) != {'entry_id', 'read'}
                        or not _entry_id(state['entry_id'])
                        or not isinstance(state['read'], bool)):
                    raise ValueError('Invalid announcement record')
            unread = data.get('unread')
            if unread is None:
                unread = [state['entry_id'] for state in announcements.values() if not state['read']]
            elif (not isinstance(unread, list) or len(unread) > MAX_MESSAGES
                  or any(not _entry_id(value) for value in unread)):
                raise ValueError('Invalid unread records')
            self.entries = entries[:MAX_MESSAGES]
            self.announcements = announcements
            self.unread = list(unread)
            self._prune_unread()
            visible = {entry['id'] for entry in self.entries}
            for state in self.announcements.values():
                if not state['read'] and state['entry_id'] in visible and state['entry_id'] not in self.unread:
                    self.unread.append(state['entry_id'])
            log_event('DEBUG', 'notification.history_loaded', count=len(self.entries),
                      unread=self.unread_count)
        except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
            self.save_failed = True
            record_error(exc, 'notification.history_load_failed', level='WARNING')

    def _prune_unread(self):
        visible = {entry['id'] for entry in self.entries}
        seen = set()
        unread = []
        for entry_id in self.unread:
            if entry_id in visible and entry_id not in seen:
                seen.add(entry_id)
                unread.append(entry_id)
        self.unread = unread

    def add(self, title, message, severity, details=''):
        entry = dict(id=uuid.uuid4().hex, time=datetime.now().astimezone().isoformat(timespec='seconds'),
                     severity=severity if severity in SEVERITIES else 'info',
                     title=str(title)[:MAX_TEXT], message=str(message)[:MAX_TEXT], details=str(details)[:MAX_TEXT])
        self.entries.insert(0, entry)
        self.entries = self.entries[:MAX_MESSAGES]
        self.unread.append(entry['id'])
        self._prune_unread()
        self.save()
        self.changed.emit()
        return entry

    def deliver_announcement(self, key, title, message, severity='info', details=''):
        key = str(key)
        if key in self.announcements:
            return None
        entry_id = uuid.uuid5(uuid.NAMESPACE_URL, 'lcsc3d:announcement:' + key).hex
        entry = next((item for item in self.entries if item['id'] == entry_id), None)
        if entry is None:
            entry = dict(id=entry_id, time=datetime.now().astimezone().isoformat(timespec='seconds'),
                         severity=severity if severity in SEVERITIES else 'info',
                         title=str(title)[:MAX_TEXT], message=str(message)[:MAX_TEXT], details=str(details)[:MAX_TEXT])
            self.entries.insert(0, entry)
            self.entries = self.entries[:MAX_MESSAGES]
        self.announcements[key] = dict(entry_id=entry_id, read=False)
        if len(self.announcements) > MAX_ANNOUNCEMENTS:
            oldest = next(iter(self.announcements))
            self.announcements.pop(oldest)
        if entry_id not in self.unread:
            self.unread.append(entry_id)
        self._prune_unread()
        self.save()
        log_event('INFO', 'notification.announcement_delivered', announcement=key,
                  message_id=entry_id, saved=not self.save_failed)
        self.changed.emit()
        return entry

    @property
    def unread_count(self):
        visible = {entry['id'] for entry in self.entries}
        unread = {entry_id for entry_id in self.unread if entry_id in visible}
        unread.update(state['entry_id'] for state in self.announcements.values()
                      if not state['read'] and state['entry_id'] in visible)
        return len(unread)

    def mark_all_read(self):
        visible = {entry['id'] for entry in self.entries}
        marked = {entry_id for entry_id in self.unread if entry_id in visible}
        announcements = 0
        for state in self.announcements.values():
            if not state['read']:
                state['read'] = True
                announcements += 1
                marked.add(state['entry_id'])
        if not marked and not announcements:
            return 0
        self.unread = []
        self.save()
        log_event('INFO', 'notification.messages_read', count=len(marked), announcements=announcements,
                  saved=not self.save_failed)
        self.changed.emit()
        return len(marked) or announcements

    def save(self):
        file = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._prune_unread()
            raw = self.encode()
            while len(raw) > MAX_HISTORY_BYTES and self.entries:
                self.entries.pop()
                self._prune_unread()
                raw = self.encode()
            file = QSaveFile(str(self.path))
            # A failed write must preserve the preceding complete history.
            file.setDirectWriteFallback(False)
            if not file.open(QIODevice.WriteOnly) or file.write(raw) != len(raw) or not file.commit():
                raise OSError('Unable to save message history')
            self.save_failed = False
        except (OSError, ValueError) as exc:
            if file is not None:
                file.cancelWriting()
            self.save_failed = True
            record_error(exc, 'notification.history_save_failed', level='WARNING')

    def encode(self):
        return json.dumps(dict(version=1, entries=self.entries, announcements=self.announcements,
                               unread=self.unread), ensure_ascii=False).encode('utf-8')

    def clear(self):
        count = len(self.entries)
        self.entries = []
        self.unread = []
        for state in self.announcements.values():
            state['read'] = True
        self.save()
        log_event('INFO', 'notification.history_cleared', count=count, saved=not self.save_failed)
        self.changed.emit()

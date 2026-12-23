"""Notice order, permanent history, single-window navigation and safe diagnostics."""
import json
import os
import time
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt, QEvent, QAbstractAnimation
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from lcsc3d.ui import main
from lcsc3d.core import app_logging as logs
from lcsc3d.core.app_settings import Preferences
from lcsc3d.services.notification_history import NotificationHistory
from lcsc3d.services.announcements import (AUTHOR_NOTE_ID, AUTHOR_NOTE_MESSAGE, AUTHOR_NOTE_TITLE,
                                             deliver_author_note)
from lcsc3d.ui.shell_ui import (notify, NOTIFICATION_TIMEOUT_MS, NOTIFICATION_WARNING_TIMEOUT_MS,
                                 NOTIFICATION_ACTION_TIMEOUT_MS)


class NotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder=Path(directory.name)
        env=patch.dict(os.environ,LOCALAPPDATA=directory.name)
        env.start();self.addCleanup(env.stop)
        logs.configure_logging(version=main.VERSION,directory=self.folder/'LCSC3D/logs')
        self.addCleanup(logs.close_logging)
        with patch.object(main.MainWindow,'_setup_preview'), patch.object(main.MainWindow,'request_component_info'), \
                patch.object(main.MainWindow,'show_preview'):
            self.window=main.MainWindow(settings_enabled=False)
        self.window.show();self.app.processEvents()
        self.addCleanup(self.close)

    def close(self):
        self.window.close();self.window.deleteLater()
        self.app.sendPostedEvents(None,QEvent.DeferredDelete)

    def entries(self):
        return [json.loads(line) for line in (self.folder/'LCSC3D/logs/LCSC3D.log').read_text('utf-8').splitlines()]

    def test_deeply_corrupt_history_recovers_and_accepts_new_messages(self):
        path = self.window.notifications.history.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('[' * 20000 + '0' + ']' * 20000, encoding='utf-8')
        history = NotificationHistory()
        self.assertTrue(history.save_failed)
        self.assertEqual(history.entries, [])
        history.add('Recovered', 'new message', 'info')
        self.assertFalse(history.save_failed)
        self.assertEqual(NotificationHistory().entries, history.entries)

    def test_unrenderable_history_timestamps_do_not_break_messages_page(self):
        history = self.window.notifications.history
        history.add('Old', 'saved message', 'info')
        data = json.loads(history.path.read_text('utf-8'))
        for stamp in ('0001-01-01T00:00:00+14:00', '9999-12-31T23:59:59-14:00'):
            with self.subTest(stamp=stamp):
                data['entries'][0]['time'] = stamp
                history.path.write_text(json.dumps(data), encoding='utf-8')
                recovered = NotificationHistory()
                self.assertTrue(recovered.save_failed)
                self.assertEqual(recovered.entries, [])
                recovered.add('Recovered', 'new message', 'success')
                from lcsc3d.ui.messages_ui import MessagesPage
                page = MessagesPage(recovered, self.window)
                self.assertEqual(page.table.rowCount(), 1)
                self.assertEqual(page.table.item(0, 2).text(), 'Recovered')
                page.deleteLater()

    def test_newest_notice_stays_top_right_and_older_notices_slide_down(self):
        first=notify(self.window,'First','one',persistent=True)
        QTest.qWait(280)
        initial=first.y()
        second=notify(self.window,'Second','two',persistent=True)
        QTest.qWait(80)
        self.assertGreater(first.y(),initial)
        third=notify(self.window,'Third','three',persistent=True)
        QTest.qWait(280)
        self.assertEqual(self.window.notifications.toasts,[third,second,first])
        self.assertLess(third.y(),second.y());self.assertLess(second.y(),first.y())
        for toast in (first,second,third):
            self.assertEqual(toast.geometry().right(),toast.parentWidget().width()-17)
            self.assertGreaterEqual(toast.y(),self.window.title_bar.geometry().bottom())
        self.window.resize(1060,740);QTest.qWait(60)
        for toast in self.window.notifications.toasts:
            self.assertEqual(toast.geometry().right(),toast.parentWidget().width()-17)
            self.assertLess(toast.geometry().bottom(),toast.parentWidget().height())

    def test_overflow_and_timeout_dismiss_notices_without_losing_their_records(self):
        for i in range(4):notify(self.window,f'Title {i}',f'Message {i}',persistent=True)
        self.assertEqual(len(self.window.notifications.toasts),3)
        history=self.window.notifications.history
        self.assertEqual([e['title'] for e in history.entries],['Title 3','Title 2','Title 1','Title 0'])
        latest=self.window.notifications.toasts[0]
        latest.timer.start(20);QTest.qWait(50);self.app.processEvents()
        self.assertEqual(len(self.window.notifications.toasts),2)
        self.assertEqual(len(history.entries),4)
        reopened=NotificationHistory()
        self.assertEqual(reopened.entries,history.entries)
        self.assertTrue(history.path.is_relative_to(self.folder/'LCSC3D/messages'))

    def test_notification_border_ribbon_counts_down_and_shortens_timeout(self):
        self.assertEqual(NOTIFICATION_TIMEOUT_MS, 4000)
        self.assertLess(NOTIFICATION_TIMEOUT_MS, 8000)
        toast = notify(self.window, 'Saved', 'Part imported', severity='success')
        self.assertTrue(toast._show_ribbon)
        self.assertEqual(toast.timer.interval(), NOTIFICATION_TIMEOUT_MS)
        self.assertEqual(toast.countdown.duration(), NOTIFICATION_TIMEOUT_MS)
        self.assertAlmostEqual(toast.countdown_progress, 1.0, delta=0.15)
        deadline = time.monotonic() + 2.0
        while toast.countdown_progress >= 0.98 and time.monotonic() < deadline:
            QTest.qWait(20)
        first = toast.countdown_progress
        self.assertLess(first, 1.0)
        self.assertGreater(first, 0.0)
        self.assertFalse(toast.grab().isNull())
        deadline = time.monotonic() + 2.0
        while toast.countdown_progress >= first and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertLess(toast.countdown_progress, first)
        toast.dismiss('closed')
        QTest.qWait(40)
        warning = notify(self.window, 'Warning', 'Check this', severity='warning')
        self.assertEqual(warning.timer.interval(), NOTIFICATION_WARNING_TIMEOUT_MS)
        warning.dismiss('closed')
        QTest.qWait(40)
        action = notify(self.window, 'Action', 'Choose', actions=(('OK', None),))
        self.assertEqual(action.timer.interval(), NOTIFICATION_ACTION_TIMEOUT_MS)
        action.dismiss('closed')
        QTest.qWait(40)
        persistent = notify(self.window, 'Pinned', 'Stays open', persistent=True)
        self.assertFalse(persistent._show_ribbon)
        self.assertFalse(persistent.timer.isActive())
        self.assertNotEqual(persistent.countdown.state(), QAbstractAnimation.State.Running)
        persistent.dismiss('closed')
        QTest.qWait(40)

    def test_messages_page_navigation_filters_copy_and_live_updates(self):
        notify(self.window,'Warning','C2765186 summary',severity='warning',details='Type-C full details')
        notify(self.window,'Success','Other part',severity='success')
        self.window.messages_button.click()
        page=self.window.messages_page
        self.assertIs(self.window._page_host.current_page(),page)
        self.assertTrue(self.window.messages_button.isChecked())
        self.assertFalse(self.window.market_button.isChecked())
        self.assertEqual(page.table.rowCount(),2)
        for column in range(page.table.columnCount()):
            self.assertEqual(page.table.item(0, column).toolTip(), '')
        page.level.setCurrentIndex(page.level.findData('warning'))
        page.search.setText('type-c')
        self.assertEqual(page.table.rowCount(),1)
        page.copy_button.click()
        self.assertIn('Type-C full details',QApplication.clipboard().text())
        notify(self.window,'New warning','type-c latest',severity='warning')
        self.assertEqual(page.table.rowCount(),2)
        page.search.clear();page.level.setCurrentIndex(0)
        self.window.apply_preferences(Preferences(language='en_US'))
        self.assertEqual(self.window.messages_button.text(),'')
        self.assertEqual(self.window.messages_button.accessibleName(),'Messages')
        self.assertEqual(page.windowTitle(),'Messages')
        self.assertEqual(page.table.rowCount(),3)
        self.assertEqual([w for w in self.app.topLevelWidgets() if w.isVisible()],[self.window])
        self.window.workspace_button.click()
        self.assertIs(self.window._page_host.current_page(),self.window.content_scroll)
        self.window.messages_button.click()
        self.assertIs(self.window.messages_page,page)
        page.clear_button.click()
        self.assertFalse(page.history.entries)
        self.assertEqual(page.table.rowCount(),0)
        self.assertFalse(page.copy_button.isEnabled())
        self.assertEqual(NotificationHistory().entries,[])

    def test_author_note_is_pushed_once_with_badge_and_clears_after_reading(self):
        self.window.apply_preferences(Preferences(language='zh_CN'))
        history = self.window.notifications.history
        self.assertIsNone(self.window.deliver_official_announcement())
        self.assertEqual(self.window.messages_button.badge_count, 0)
        self.window.settings_enabled = True
        entry = self.window.deliver_official_announcement()
        self.assertEqual(entry['title'], AUTHOR_NOTE_TITLE)
        self.assertEqual(entry['message'], AUTHOR_NOTE_MESSAGE)
        self.assertEqual(history.unread_count, 1)
        self.assertEqual(self.window.messages_button.badge_count, 1)
        self.assertIsNone(deliver_author_note(history))
        self.assertEqual(len(history.entries), 1)
        reopened = NotificationHistory()
        self.assertEqual(reopened.entries, history.entries)
        self.assertIn(AUTHOR_NOTE_ID, reopened.announcements)
        self.assertEqual(reopened.unread_count, 1)
        self.window.messages_button.repaint()
        image = self.window.messages_button.grab().toImage()
        self.assertTrue(any(image.pixelColor(x, y).red() > 180 and image.pixelColor(x, y).green() < 120
                            and image.pixelColor(x, y).blue() < 140
                            for y in range(image.height()) for x in range(image.width())))

        self.window.messages_button.click()
        page = self.window.messages_page
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 2).text(), AUTHOR_NOTE_TITLE)
        self.assertEqual(page.details.toPlainText(), AUTHOR_NOTE_MESSAGE)
        self.assertEqual(history.unread_count, 0)
        self.assertEqual(self.window.messages_button.badge_count, 0)
        reopened = NotificationHistory()
        self.assertEqual(reopened.unread_count, 0)
        self.assertTrue(reopened.announcements[AUTHOR_NOTE_ID]['read'])

        page.clear_button.click()
        self.assertFalse(history.entries)
        self.assertIsNone(deliver_author_note(history))
        reopened = NotificationHistory()
        self.assertEqual(reopened.entries, [])
        self.assertIn(AUTHOR_NOTE_ID, reopened.announcements)
        self.assertEqual(reopened.unread_count, 0)

    def test_general_notices_count_as_unread_until_messages_are_viewed(self):
        history = self.window.notifications.history
        self.assertEqual(self.window.messages_button.badge_count, 0)
        notify(self.window, '下载完成', '完成 · 成功 1 · 部分完成 0 · 失败或无资料 0 · 取消 0',
               severity='success', details='C34677 · 成功 · 焊盘 1 的铜皮偏移未单独建模')
        notify(self.window, 'PDF 数据手册缺失', '缺失 1 个元件', severity='warning')
        self.assertEqual(history.unread_count, 2)
        self.assertEqual(self.window.messages_button.badge_count, 2)
        self.assertEqual(NotificationHistory().unread_count, 2)
        self.window.messages_button.click()
        self.assertEqual(history.unread_count, 0)
        self.assertEqual(self.window.messages_button.badge_count, 0)
        self.assertEqual(NotificationHistory().unread_count, 0)
        notify(self.window, '实时消息', 'while messages are open', details='C1 · detail')
        self.assertEqual(history.unread_count, 0)
        self.assertEqual(self.window.messages_button.badge_count, 0)
        self.assertEqual(len(history.entries), 3)

    def test_legacy_history_without_unread_state_loads_existing_notices_as_read(self):
        history = self.window.notifications.history
        entry = history.add('旧消息', 'legacy notice', 'info')
        data = json.loads(history.path.read_text('utf-8'))
        data.pop('unread')
        history.path.write_text(json.dumps(data), encoding='utf-8')
        legacy = NotificationHistory()
        self.assertEqual(legacy.entries, [entry])
        self.assertEqual(legacy.unread_count, 0)

    def test_long_result_details_are_compacted_in_workspace_and_kept_in_messages(self):
        from lcsc3d.services.results import Result
        w = self.window
        long_message = ('已导出 OrCAD 符号库 → LC-Lib Conversion Tools.olb；已导出 Allegro 封装库（含 STEP 绑定）：'
                        + '；'.join(f'焊盘 {index} 的铜皮偏移未单独建模，已按钻孔/焊盘中心定位' for index in range(1, 8))
                        + '；已勾选绑定 3D 模型，但未提供该器件的 STEP 文件，已跳过 3D 绑定')
        result = Result('C34677', '成功', title='HY951180A', message=long_message)
        with patch.object(w, 'request_component_info'), patch.object(w, 'show_preview'):
            w.input.setPlainText('C34677')
            w.load_queue()
            w.update_result(0, result)
        detail = w.detail.text()
        self.assertIn('C34677', detail)
        self.assertIn('已导出 OrCAD 符号库', detail)
        self.assertIn('详情见「消息」', detail)
        self.assertLess(len(detail), 120)
        self.assertNotIn('焊盘 1', detail)
        self.assertEqual(w.detail.toolTip(), '完整说明见「消息」')
        cell_tip = w.table.item(0, main.RESULT_COLUMN).toolTip()
        self.assertNotIn('焊盘 1', cell_tip)
        self.assertLess(len(cell_tip), 120)
        self.assertIn('完整说明见「消息」', cell_tip)
        w.complete_batch([result])
        history = w.notifications.history
        self.assertEqual(history.unread_count, 1)
        self.assertEqual(w.messages_button.badge_count, 1)
        entry = next(item for item in history.entries if item['title'] == '下载完成')
        self.assertIn('C34677 · 成功 · 已导出 OrCAD 符号库', entry['details'])
        self.assertIn('焊盘 7 的铜皮偏移未单独建模', entry['details'])
        w.messages_button.click()
        page = w.messages_page
        self.assertEqual(page.details.toPlainText().count('焊盘 7 的铜皮偏移未单独建模'), 1)
        self.assertEqual(history.unread_count, 0)
        self.assertEqual(w.messages_button.badge_count, 0)

    def test_history_count_and_bytes_are_bounded_and_corrupt_storage_is_reported(self):
        history=self.window.notifications.history
        with patch('lcsc3d.services.notification_history.MAX_MESSAGES',3):
            for i in range(5):history.add(str(i),'text','info')
        self.assertEqual([e['title'] for e in history.entries],['4','3','2'])
        with patch('lcsc3d.services.notification_history.MAX_HISTORY_BYTES',2048):
            for i in range(5):history.add(str(i),'中'*500,'info')
            self.assertLessEqual(history.path.stat().st_size,2048)
        history.path.write_text('invalid private data','utf-8')
        broken=NotificationHistory()
        self.assertTrue(broken.save_failed)
        self.assertEqual(broken.entries,[])
        self.assertIn('notification.history_load_failed',[e['event'] for e in self.entries()])

    def test_failed_atomic_history_write_keeps_old_file_and_notices_still_work(self):
        history=self.window.notifications.history
        history.add('Old','saved','info')
        before=history.path.read_bytes()
        with patch('lcsc3d.services.notification_history.QSaveFile.commit',return_value=False):
            toast=notify(self.window,'New','unsaved',persistent=True)
        self.assertTrue(toast.isVisible())
        self.assertTrue(history.save_failed)
        self.assertEqual(history.path.read_bytes(),before)
        self.assertEqual(history.entries[0]['title'],'New')
        self.assertTrue(logs.log_event('ERROR','test.logging_after_history_failure'))
        self.assertIn('notification.history_save_failed',[e['event'] for e in self.entries()])

    def test_action_failure_is_logged_without_message_content_and_notices_remain_available(self):
        secret='PRIVATE-notice-text-token'
        def fail():raise ValueError(secret)
        toast=notify(self.window,'Warning',secret,actions=(('Run',fail),))
        toast.action_buttons[0].click()
        events=self.entries()
        self.assertIn('notification.action_failed',[e['event'] for e in events])
        self.assertIn('notification.created',[e['event'] for e in events])
        self.assertNotIn(secret,json.dumps(events))
        self.assertEqual(self.window.notifications.history.entries[0]['title'],'操作失败')
        self.assertTrue(logs.log_event('INFO','test.logging_after_notification'))

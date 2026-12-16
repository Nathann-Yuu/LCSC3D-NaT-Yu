"""Anonymous frozen-app acceptance for search paging, local filters and exact lookup."""
import json
from pathlib import Path
import sys
import time
import traceback

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from lcsc3d.core.app_logging import record_error
from lcsc3d.ui.favorites import FavoritesDialog


def start(window, folder):
    main = sys.modules[type(window).__module__]
    root = Path(folder).resolve(); root.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance(); app.setQuitOnLastWindowClosed(False)
    window.request_component_info = lambda: None
    window.show_preview = lambda *args, **kwargs: None
    dialog = window.bind_store(FavoritesDialog(window, vault=False))
    dialog.request_detail = lambda *_: None
    report = dict(version=main.VERSION, frozen=bool(getattr(sys, 'frozen', False)),
                  anonymous=True, saved_session_accessed=False)
    state = dict(phase='search', deadline=time.monotonic() + 120, done=False)
    timer = QTimer(window); timer.setInterval(50)

    def finish(error=''):
        if state['done']:
            return
        state['done'] = True; timer.stop(); dialog.shutdown()
        report.update(success=not error, error=error, stage=state['phase'])
        (root / 'catalog-live-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
        def close():
            if dialog.has_jobs():
                QTimer.singleShot(50, close)
            else:
                window.close(); app.exit(1 if error else 0)
        close()

    def tick():
        try:
            if time.monotonic() > state['deadline']:
                raise AssertionError('Anonymous catalog acceptance timed out: ' + state['phase'])
            phase = state['phase']
            if phase == 'search' and not dialog.searching and not dialog.has_jobs() and dialog.search_items:
                assert dialog.search_page == 1 and dialog.local_filters.isVisible()
                state['first_parts'] = [row['part'] for row in dialog.search_items]
                report['search_count'] = len(dialog.search_items)
                report['search_total'] = dialog.search_total
                if dialog.search_pages > 1:
                    dialog.next_page_button.click(); state['phase'] = 'next'
                else:
                    state['phase'] = 'local-filter'
            elif phase == 'next' and not dialog.searching and not dialog.has_jobs():
                assert dialog.search_page == 2 and dialog.search_items
                assert [row['part'] for row in dialog.search_items] != state['first_parts']
                report['search_next_page'] = True
                dialog.previous_page_button.click(); state['phase'] = 'previous'
            elif phase == 'previous' and not dialog.searching and not dialog.has_jobs():
                assert dialog.search_page == 1 and dialog.search_items
                report['search_previous_page'] = True
                state['phase'] = 'local-filter'
            elif phase == 'local-filter' and not dialog.has_jobs():
                bar = dialog.local_filters
                assert bar.isVisible()
                chosen = None
                total = len(dialog.search_items)
                for name, combo in bar.combos.items():
                    key = bar.fields[name]
                    for index in range(1, combo.count()):
                        value = combo.itemData(index)
                        matching = sum(1 for product in dialog.search_items
                                       if str(product.get(key) or '').strip() == value)
                        if 0 < matching < total:
                            combo.setCurrentIndex(index)
                            chosen = (name, matching)
                            break
                    if chosen:
                        break
                assert chosen, 'Expected at least one local classification option'
                QApplication.processEvents()
                visible = [row for row in range(dialog.search_table.rowCount())
                           if not dialog.search_table.isRowHidden(row)]
                assert len(visible) == chosen[1] and len(visible) < total
                assert '筛选后显示' in dialog.search_hint.text()
                report.update(local_filter_applied=True, local_filter_visible=len(visible),
                              local_filter_total=total)
                bar.reset()
                assert all(not dialog.search_table.isRowHidden(row) for row in range(dialog.search_table.rowCount()))
                report['local_filter_reset'] = True
                dialog.search_input.setText('C20197'); dialog.start_search(); state['phase'] = 'exact'
            elif phase == 'exact' and not dialog.searching and not dialog.has_jobs() and dialog.search_items:
                assert dialog.search_items[0]['part'] == 'C20197'
                assert not dialog.local_filters.is_active()
                assert dialog.client.account is None and not dialog.vault.exists()
                report['exact_search'] = 'C20197'
                finish()
        except Exception as error:
            record_error(error, 'catalog.acceptance_failed', stage=state['phase'])
            finish(traceback.format_exc())

    window.open_favorites()
    dialog.search_input.setText('STM32'); dialog.start_search()
    timer.timeout.connect(tick); timer.start()
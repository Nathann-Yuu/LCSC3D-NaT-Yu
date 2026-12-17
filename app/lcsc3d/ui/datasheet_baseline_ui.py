"""Manual confirmation dialog for deterministic datasheet baselines."""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QAbstractSpinBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QSpinBox,
                               QVBoxLayout, QWidget)

from lcsc3d.core.app_logging import contextual, log_event, new_context, record_error, safe_part
from lcsc3d.core.errors import Cancelled
from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.eda.datasheet_check import (DEFAULT_TOLERANCE, MAX_TOLERANCE, MIN_TOLERANCE,
                                        DatasheetBaseline)
from lcsc3d.services.datasheet_baseline import (clear_baseline, extract_datasheet_candidates,
                                                load_baseline, save_baseline)
from lcsc3d.ui.localized_widgets import QDialog, QLabel, QPlainTextEdit, QPushButton
from lcsc3d.ui.ui_components import scroll_page, surface, title_block

DOUBLE_FIELDS = (
    ('body_l', '本体长度 L（mm）'),
    ('body_w', '本体宽度 W（mm）'),
    ('body_h', '本体高度 H（mm）'),
    ('pitch', '引脚间距 e（mm）'),
    ('pad_width', '焊盘宽 b（mm，较短边）'),
    ('pad_length', '焊盘长 l（mm，较长边）'),
    ('pad_span_x', '焊盘外沿跨距 X（mm）'),
    ('pad_span_y', '焊盘外沿跨距 Y（mm）'),
)
INT_FIELDS = (('pad_count', '焊盘/引脚数量'),)
ALL_FIELDS = DOUBLE_FIELDS + INT_FIELDS


class DatasheetExtractWorker(QThread):
    loaded = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, part, refresh=False, parent=None):
        super().__init__(parent)
        self.part, self.refresh = part, refresh
        self.cancelled = threading.Event()
        self.log_context = new_context(feature='datasheet', part=safe_part(part), viewer='baseline_extract')

    @contextual
    def run(self):
        try:
            result = extract_datasheet_candidates(self.part, self.cancelled, refresh=self.refresh)
            if self.cancelled.is_set():
                return
            self.loaded.emit(self.part, result)
        except Cancelled:
            log_event('INFO', 'datasheet.extract_cancelled')
        except Exception as exc:
            if self.cancelled.is_set():
                return
            record_error(exc, 'datasheet.extract_failed', part=safe_part(self.part))
            self.failed.emit(self.part, str(exc))


class DatasheetBaselineDialog(QDialog):
    saved = Signal(str, object)
    cleared = Signal(str)

    def __init__(self, part, parent=None):
        super().__init__(parent)
        self.part = (part or '').upper()
        self.extraction = None
        self.baseline = load_baseline(self.part)
        self.worker = None
        self.spin_fields = {}
        self.setWindowTitle(ui_message('数据手册基准 · {0}', self.part))
        self.setWindowModality(Qt.WindowModal)
        available = (parent.screen() if parent is not None else None)
        height_limit = available.availableGeometry().height() - 80 if available is not None else 780
        self.resize(720, min(780, max(520, height_limit)))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 18)
        outer.setSpacing(14)
        outer.addWidget(title_block(
            ui_message('数据手册基准 · {0}', self.part),
            ui_text('仅使用 PDF 文本规则提取候选，由人工确认；不调用 AI')))

        top = QHBoxLayout()
        top.setSpacing(8)
        self.state_badge = QLabel('')
        self.state_badge.setObjectName('datasheetStatusBadge')
        top.addWidget(self.state_badge, 0, Qt.AlignVCenter)
        self.extract_button = QPushButton(ui_text('提取 PDF 候选'))
        self.extract_button.setToolTip(ui_text('从立创商城数据手册提取页面文本候选值；结果需要人工确认'))
        self.extract_button.clicked.connect(self.start_extract)
        top.addWidget(self.extract_button)
        top.addStretch(1)
        outer.addLayout(top)

        self.status = QLabel('')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        outer.addWidget(self.status)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 10, 0)
        layout.setSpacing(14)

        evidence_card, evidence_layout = surface()
        evidence_layout.addWidget(title_block(
            ui_text('PDF 文本候选'),
            ui_text('候选值仅作参考，请对照数据手册原文核对后再确认。')))
        self.evidence_text = QPlainTextEdit()
        self.evidence_text.setReadOnly(True)
        self.evidence_text.setMinimumHeight(100)
        self.evidence_text.setMaximumHeight(160)
        self.evidence_text.setAccessibleName(ui_text('PDF 文本候选'))
        evidence_layout.addWidget(self.evidence_text)
        layout.addWidget(evidence_card)

        fields_card, fields_layout = surface()
        fields_layout.addWidget(title_block(
            ui_text('确认字段'),
            ui_text('留空表示该项不作为核对基准；焊盘宽/长为单个焊盘的较短边/较长边中位数。')))
        form = QFormLayout()
        form.setSpacing(10)
        for key, title in DOUBLE_FIELDS:
            spin = QDoubleSpinBox()
            spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
            spin.setDecimals(2)
            spin.setRange(0.0, 500.0)
            spin.setSingleStep(0.05)
            spin.setSpecialValueText(ui_text('未设置'))
            spin.setSuffix(ui_text(' mm'))
            spin.setValue(0.0)
            spin.setAccessibleName(ui_text(title))
            self.spin_fields[key] = spin
            form.addRow(ui_text(title), spin)
        for key, title in INT_FIELDS:
            spin = QSpinBox()
            spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
            spin.setRange(0, 2000)
            spin.setSpecialValueText(ui_text('未设置'))
            spin.setValue(0)
            spin.setAccessibleName(ui_text(title))
            self.spin_fields[key] = spin
            form.addRow(ui_text(title), spin)
        self.tolerance_spin = QDoubleSpinBox()
        self.tolerance_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.tolerance_spin.setDecimals(2)
        self.tolerance_spin.setRange(MIN_TOLERANCE, MAX_TOLERANCE)
        self.tolerance_spin.setSingleStep(0.05)
        self.tolerance_spin.setSuffix(ui_text(' mm'))
        self.tolerance_spin.setValue(DEFAULT_TOLERANCE)
        self.tolerance_spin.setAccessibleName(ui_text('判定容差（mm）'))
        self.tolerance_spin.setToolTip(ui_text('超过容差提醒，超过 2 倍容差异常'))
        form.addRow(ui_text('判定容差（mm）'), self.tolerance_spin)
        fields_layout.addLayout(form)
        layout.addWidget(fields_card)

        note = QLabel(ui_text('说明：本页为本地确定性 PDF 文本规则提取与人工确认，不调用 AI，不保证自动识别覆盖所有封装；未确认基准时校对结果显示「手册未核对」。'))
        note.setObjectName('muted')
        note.setWordWrap(True)
        layout.addWidget(note)

        self.content_scroll = scroll_page(content)
        outer.addWidget(self.content_scroll, 1)

        buttons = QHBoxLayout()
        self.clear_button = QPushButton(ui_text('清除基准'))
        self.clear_button.clicked.connect(self.clear_current)
        buttons.addWidget(self.clear_button)
        buttons.addStretch(1)
        self.cancel_button = QPushButton(ui_text('关闭'))
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        self.save_button = QPushButton(ui_text('保存并重新核对'))
        self.save_button.setObjectName('primary')
        self.save_button.clicked.connect(self.save_current)
        buttons.addWidget(self.save_button)
        outer.addLayout(buttons)

        self._load_existing()

    def _load_existing(self):
        baseline = self.baseline
        if baseline is None:
            self.state_badge.setText(ui_text('手册未核对'))
            self.state_badge.setProperty('state', 'warn')
            self.clear_button.setEnabled(False)
            self.status.setText(ui_text('尚未确认数据手册基准；可点击「提取 PDF 候选」或手动填写。'))
            self.evidence_text.setPlainText(ui_text('尚未提取 PDF 文本候选。'))
        else:
            self.state_badge.setText(ui_text('手册已确认'))
            self.state_badge.setProperty('state', 'ok')
            self.clear_button.setEnabled(True)
            for key, spin in self.spin_fields.items():
                value = getattr(baseline, key)
                spin.setValue(0 if value is None else value)
            self.tolerance_spin.setValue(baseline.tolerance)
            pieces = [ui_message('已确认数据手册基准：{0} 个字段（判定容差 ±{1} mm）',
                                 baseline.field_count, baseline.tolerance)]
            if baseline.source_file:
                pieces.append(ui_message('来源文件：{0}', baseline.source_file))
            if baseline.source_pages:
                pieces.append(ui_message('来源页：{0}', '、'.join(str(page) for page in baseline.source_pages)))
            self.status.setText('\n'.join(pieces))
            if baseline.evidence:
                lines = []
                labels = dict(ALL_FIELDS)
                for key, item in baseline.evidence.items():
                    label = ui_text(labels.get(key, key))
                    lines.append(ui_message('{0}：{1}（第 {2} 页）原文：{3}',
                                            label, self._format_value(key, getattr(baseline, key, '')),
                                            item.get('page', ''), item.get('snippet', '')))
                self.evidence_text.setPlainText('\n'.join(lines))
            else:
                self.evidence_text.setPlainText(ui_text('已保存的确认值没有候选证据片段（可能为手动填写）。'))
        self._refresh_badge_style()

    def _refresh_badge_style(self):
        self.state_badge.style().unpolish(self.state_badge)
        self.state_badge.style().polish(self.state_badge)

    @staticmethod
    def _format_value(key, value):
        if value is None or value == '':
            return '—'
        if key == 'pad_count':
            return str(int(value))
        return f'{float(value):.2f}'.rstrip('0').rstrip('.')

    def _set_busy(self, busy):
        self.extract_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy)
        self.clear_button.setEnabled(not busy and self.baseline is not None)
        if busy:
            self.status.setText(ui_text('正在获取并解析 PDF 文本…'))
            self.state_badge.setText(ui_text('解析中'))
            self.state_badge.setProperty('state', 'warn')
            self._refresh_badge_style()

    def start_extract(self):
        if self.worker is not None:
            return
        self._set_busy(True)
        worker = DatasheetExtractWorker(self.part, parent=self)
        self.worker = worker
        worker.loaded.connect(self._extract_loaded)
        worker.failed.connect(self._extract_failed)
        worker.finished.connect(self._extract_finished)
        worker.start()

    def _extract_loaded(self, part, result):
        if part != self.part:
            return
        self.extraction = result if isinstance(result, dict) else {}
        candidates = self.extraction.get('candidates') or {}
        labels = dict(ALL_FIELDS)
        lines = []
        for key, item in candidates.items():
            if not isinstance(item, dict):
                continue
            value = item.get('value')
            spin = self.spin_fields.get(key)
            if spin is not None and value is not None:
                spin.setValue(value)
            label = ui_text(labels.get(key, key))
            lines.append(ui_message('{0}：{1}（第 {2} 页）原文：{3}',
                                    label, self._format_value(key, value),
                                    item.get('page', ''), item.get('snippet', '')))
        ambiguous = bool(self.extraction.get('ambiguous_packages'))
        if ambiguous:
            heading = ui_text('检测到文档包含多个封装版本，已跳过基于封装的自动提取，请按当前封装手动填写为准。')
            self.evidence_text.setPlainText('\n'.join([heading] + lines))
        elif lines:
            self.evidence_text.setPlainText('\n'.join(lines))
        else:
            self.evidence_text.setPlainText(ui_text('未从 PDF 文本中识别到候选值，请对照 PDF 手动填写。'))
        if ambiguous:
            self.status.setText(ui_message('已解析 {0} 页，文档包含多个封装版本，请人工填写当前封装尺寸。',
                                           self.extraction.get('pages', 0)))
        elif lines:
            self.status.setText(ui_message('已解析 {0} 页，找到 {1} 个候选字段；请人工核对后保存。',
                                           self.extraction.get('pages', 0), len(candidates)))
        else:
            self.status.setText(ui_message('已解析 {0} 页，未识别到候选字段；请对照 PDF 手动填写。',
                                           self.extraction.get('pages', 0)))
        self.state_badge.setText(ui_text('待确认'))
        self.state_badge.setProperty('state', 'warn')
        self._refresh_badge_style()
        log_event('INFO', 'datasheet.baseline_candidates_viewed', part=safe_part(self.part),
                  pages=int(self.extraction.get('pages', 0) or 0), candidates=len(candidates))

    def _extract_failed(self, part, message):
        if part != self.part:
            return
        self.extraction = None
        self.status.setText(ui_message('提取失败：{0}', message))
        if self.baseline is None:
            self.state_badge.setText(ui_text('手册未核对'))
            self.state_badge.setProperty('state', 'warn')
        else:
            self.state_badge.setText(ui_text('手册已确认'))
            self.state_badge.setProperty('state', 'ok')
        self._refresh_badge_style()

    def _extract_finished(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.deleteLater()
        self._set_busy(False)
        if self.baseline is not None and self.state_badge.text() in (
                ui_text('手册已确认'), ui_text('手册未核对')):
            self.state_badge.setText(ui_text('手册已确认') if self.baseline is not None else ui_text('手册未核对'))
            self._refresh_badge_style()
        elif self.baseline is None and self.state_badge.text() == ui_text('解析中'):
            self.state_badge.setText(ui_text('手册未核对'))
            self._refresh_badge_style()

    def collect_baseline(self):
        values = {'part': self.part}
        for key, spin in self.spin_fields.items():
            value = spin.value()
            values[key] = None if not value else value
        values['tolerance'] = self.tolerance_spin.value()
        candidates = (self.extraction or {}).get('candidates') or {}
        evidence = {}
        for key, item in candidates.items():
            if not isinstance(item, dict) or key not in self.spin_fields:
                continue
            chosen = values.get(key)
            candidate = item.get('value')
            if chosen is None or candidate is None:
                continue
            if abs(float(chosen) - float(candidate)) <= 1e-9:
                evidence[key] = {'page': item.get('page'), 'snippet': item.get('snippet')}
        if self.extraction:
            values['source_file'] = self.extraction.get('source_file', '')
            values['source_sha256'] = self.extraction.get('source_sha256', '')
            pages = sorted({int(item['page']) for item in evidence.values()
                            if isinstance(item.get('page'), int) and item['page'] > 0})
            values['source_pages'] = pages
            values['evidence'] = evidence
        elif self.baseline is not None:
            values['source_file'] = self.baseline.source_file
            values['source_sha256'] = self.baseline.source_sha256
            values['source_pages'] = self.baseline.source_pages
            values['evidence'] = {}
        return DatasheetBaseline.from_mapping(values)

    def save_current(self):
        baseline = self.collect_baseline()
        if not baseline.has_any_fields:
            self.status.setText(ui_text('请至少填写一个数据手册字段后再保存。'))
            return False
        try:
            stored = save_baseline(baseline)
        except Exception as exc:
            self.status.setText(ui_message('保存失败：{0}', exc))
            return False
        self.baseline = stored
        self.status.setText(ui_text('已保存并重新核对。'))
        self.saved.emit(self.part, stored)
        self.accept()
        return True

    def clear_current(self):
        try:
            clear_baseline(self.part)
        except Exception as exc:
            self.status.setText(ui_message('清除失败：{0}', exc))
            return False
        self.baseline = None
        self.extraction = None
        for spin in self.spin_fields.values():
            spin.setValue(0)
        self.tolerance_spin.setValue(DEFAULT_TOLERANCE)
        self.cleared.emit(self.part)
        self.accept()
        return True

    def closeEvent(self, event):
        worker = self.worker
        if worker is not None:
            worker.cancelled.set()
            worker.wait(5000)
            self.worker = None
        super().closeEvent(event)
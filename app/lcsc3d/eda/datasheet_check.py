"""Deterministic datasheet baseline extraction and geometry comparisons.

The PDF text parser only proposes candidate values with page and snippet
evidence. Nothing is treated as an authoritative baseline until a user confirms
the values; no AI service is involved.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from typing import Mapping

from lcsc3d.core.i18n import message as ui_message, text as ui_text
from lcsc3d.eda.eda_ir import Pad

MAX_PAGES = 1500
MAX_PAGE_CHARS = 200_000
FIELD_KEYS = ('body_l', 'body_w', 'body_h', 'pad_count', 'pitch',
              'pad_width', 'pad_length', 'hole_diameter', 'pad_span_x', 'pad_span_y')
MODEL_FIELDS = ('body_l', 'body_w', 'body_h')
FOOTPRINT_FIELDS = ('pad_count', 'pitch', 'pad_width', 'pad_length', 'hole_diameter',
                    'pad_span_x', 'pad_span_y')
DEFAULT_TOLERANCE = 0.15
MIN_TOLERANCE = 0.01
MAX_TOLERANCE = 2.0


def _dimension(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or not 0.02 <= number <= 500:
        return None
    return round(number, 4)


def _pad_count(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= 2000 else None


def _tolerance(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return DEFAULT_TOLERANCE
    number = float(value)
    if not math.isfinite(number) or not MIN_TOLERANCE <= number <= MAX_TOLERANCE:
        return DEFAULT_TOLERANCE
    return round(number, 3)


def _clean_source(value, limit):
    if not isinstance(value, str):
        return ''
    text = ' '.join(value.split())
    text = ''.join(ch for ch in text if ord(ch) >= 32 and ord(ch) != 127)
    return text[:limit]


def _clean_evidence(raw):
    if not isinstance(raw, Mapping):
        return {}
    cleaned = {}
    for key in FIELD_KEYS:
        item = raw.get(key)
        if not isinstance(item, Mapping):
            continue
        page = item.get('page')
        snippet = _clean_source(item.get('snippet'), 200)
        if type(page) is int and 1 <= page <= 100000 and snippet:
            cleaned[key] = {'page': page, 'snippet': snippet}
    return cleaned


@dataclass(frozen=True)
class DatasheetBaseline:
    part: str = ''
    body_l: float | None = None
    body_w: float | None = None
    body_h: float | None = None
    pad_count: int | None = None
    pitch: float | None = None
    pad_width: float | None = None
    pad_length: float | None = None
    hole_diameter: float | None = None
    pad_span_x: float | None = None
    pad_span_y: float | None = None
    tolerance: float = DEFAULT_TOLERANCE
    source_file: str = ''
    source_sha256: str = ''
    source_pages: tuple[int, ...] = ()
    evidence: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    confirmed_at: int = 0

    @classmethod
    def from_mapping(cls, values):
        values = values if isinstance(values, Mapping) else {}
        part = values.get('part')
        part = part.strip().upper() if isinstance(part, str) else ''
        pages = []
        raw_pages = values.get('source_pages')
        if isinstance(raw_pages, (list, tuple)):
            for page in raw_pages[:200]:
                if type(page) is int and 1 <= page <= 100000 and page not in pages:
                    pages.append(page)
        sha = values.get('source_sha256')
        sha = sha.strip().lower() if isinstance(sha, str) and re.fullmatch(r'[0-9a-fA-F]{64}', sha.strip()) else ''
        confirmed = values.get('confirmed_at')
        confirmed = confirmed if type(confirmed) is int and confirmed >= 0 else 0
        return cls(
            part=part, body_l=_dimension(values.get('body_l')),
            body_w=_dimension(values.get('body_w')), body_h=_dimension(values.get('body_h')),
            pad_count=_pad_count(values.get('pad_count')),
            pitch=_dimension(values.get('pitch')), pad_width=_dimension(values.get('pad_width')),
            pad_length=_dimension(values.get('pad_length')),
            hole_diameter=_dimension(values.get('hole_diameter')),
            pad_span_x=_dimension(values.get('pad_span_x')), pad_span_y=_dimension(values.get('pad_span_y')),
            tolerance=_tolerance(values.get('tolerance')),
            source_file=_clean_source(values.get('source_file'), 180),
            source_sha256=sha, source_pages=tuple(pages),
            evidence=_clean_evidence(values.get('evidence')), confirmed_at=confirmed)

    def to_mapping(self):
        values = {key: getattr(self, key) for key in FIELD_KEYS}
        values.update({
            'part': self.part, 'tolerance': self.tolerance,
            'source_file': self.source_file, 'source_sha256': self.source_sha256,
            'source_pages': list(self.source_pages),
            'evidence': {key: dict(item) for key, item in self.evidence.items()},
            'confirmed_at': self.confirmed_at,
        })
        return values

    @property
    def has_any_fields(self):
        return any(getattr(self, key) is not None for key in FIELD_KEYS)

    @property
    def field_count(self):
        return sum(getattr(self, key) is not None for key in FIELD_KEYS)

    @property
    def has_model_fields(self):
        return any(getattr(self, key) is not None for key in MODEL_FIELDS)

    @property
    def has_footprint_fields(self):
        return any(getattr(self, key) is not None for key in FOOTPRINT_FIELDS)


@dataclass(frozen=True)
class DatasheetCandidate:
    field: str
    value: float | int
    page: int
    snippet: str


@dataclass(frozen=True)
class DatasheetExtraction:
    pages: int
    candidates: dict[str, DatasheetCandidate]
    packages: tuple[str, ...] = ()
    ambiguous_packages: bool = False

    def to_dict(self):
        return {'pages': self.pages, 'packages': list(self.packages),
                'ambiguous_packages': self.ambiguous_packages,
                'candidates': {key: {'value': item.value, 'page': item.page, 'snippet': item.snippet}
                               for key, item in self.candidates.items()}}


@dataclass(frozen=True)
class DatasheetFinding:
    severity: str
    code: str
    message: str


_NUM = r'(?<![\d.])(\d{1,3}(?:\.\d+)?)(?![\d.])'
_PLUS_MINUS = r'(?:\s*±\s*\d+(?:\.\d+)?)?'
_UNIT = r'(?:\s*(?:mm|毫米))?'
_WORD_MM = re.compile(r'(?i)(?:\bmm\b|millimet(?:er|re)s?|毫米|单位\s*[:：]?\s*mm)')
_OUTLINE_PAGE = re.compile(r'(?i)package|outline|mechanical|dimension|land\s*pattern|外形|尺寸|封装|焊盘')
_MECHANICAL_PAGE = re.compile(r'(?i)package\s+mechanical|mechanical\s+data|package\s+outline|package\s+information|封装尺寸|外形尺寸')
_PACKAGE_TOKEN = re.compile(r'(?i)\b(?:LQFP|TQFP|QFP|QFN|DFN|UFBGA|TFBGA|FBGA|BGA|WLCSP|SOIC|SSOP|TSSOP|MSOP|SOP|DIP|SOT|PLCC|LCC)[-_ ]?\d+[A-Z0-9+]*\b')
_TOC_LEADER = re.compile(r'\.{3,}|…')
_PIN_COUNT_TOKEN = re.compile(r'(?i)\b(?:LQFP|TQFP|QFP|QFN|DFN|UFBGA|TFBGA|FBGA|BGA|WLCSP)-?(\d{1,4})(?![+0-9])')
_TABLE_FIELDS = {'D': 'body_l', 'E': 'body_w', 'A': 'body_h', 'e': 'pitch'}
_GROUPED_DIMENSION = re.compile(r'(?i)(?<![A-Z0-9])(\d{1,3})\s*X\s*\(?\s*(\d{1,3}(?:\.\d+)?)\s*\)?(?![0-9])')
_LAND_PATTERN_PAGE = re.compile(r'(?i)example\s+board\s+layout|land\s+pattern|recommended\s+land|推荐焊盘|封装焊盘')
_PACKAGE_BGA = re.compile(r'(?i)(?<![A-Z])(?:[TUWV]?FBGA|BGA|WLCSP|CSP|LGA)(?![A-Z])|球栅')
_PACKAGE_THROUGH_HOLE = re.compile(
    r'(?i)(?<![A-Z])(?:P?DIP|CDIP|SIP|ZIP|THT|PIN.?HEADER|HEADER|HDR|WAFER|'
    r'TO-?(?:92|126|220|247|218|251|202|39|5|99|3P|264))(?![A-Z0-9])|'
    r'(?<![A-Z])CONN[-_]?TH(?![A-Z])|(?<=[-_])TH(?![A-Z0-9])|'
    r'插件|直插|弯插|卧插|插板|通孔|排针|排母|插针|焊针|接插件')
_PACKAGE_THROUGH_HOLE_TEXT = re.compile(r'(?i)through[-\s]?hole|通孔|直插|插件|插入式|\bTHT\b|\bDIP[-\s]?\d')
_PACKAGE_QUAD = re.compile(r'(?i)(?<![A-Z])(?:[LTUVW]?QFP|[LTUVW]?QFN|SQFP|PLCC|LCC)(?![A-Z])|四边')
_PACKAGE_DUAL = re.compile(
    r'(?i)(?<![A-Z])(?:SOIC|SOP|SSOP|TSSOP|MSOP|HSOP|SO-?\d+|SOT(?:-?\d+)?|SC-?70|SC-?88|'
    r'DFN|SON|WSON|USON|XSON|ARRAY)(?![A-Z])|\b(?!2P)\d{1,3}P(?![A-Z0-9])|双边')
_PACKAGE_CHIP = re.compile(
    r'(?i)(?<![A-Z0-9])(?:0201|0402|0603|0805|1206|1210|1812|2010|2512)(?![A-Z0-9])|'
    r'(?<![A-Z])(?:SOD-?\d+|DO-?\d+(?:-?\d+)?[A-Z]{0,3}|SMA|SMB|SMC|MELF|MINIMELF|MICROMELF|SC-?76)(?![A-Z])|'
    r'\b2P(?![A-Z0-9])|片式')
PACKAGE_TYPE_LABELS = {
    'bga': 'BGA / 栅格阵列封装',
    'through_hole': '插件 / 通孔封装',
    'quad': '四边引脚 IC',
    'dual': '双边引脚 IC',
    'chip': '片式 / 两端封装',
    'generic': '通用封装',
}
_PACKAGE_CLASSIFIERS = (
    ('bga', _PACKAGE_BGA),
    ('through_hole', _PACKAGE_THROUGH_HOLE),
    ('quad', _PACKAGE_QUAD),
    ('dual', _PACKAGE_DUAL),
    ('chip', _PACKAGE_CHIP),
)


def _classify_package_text(value):
    if not isinstance(value, str) or not value.strip():
        return None
    for kind, pattern in _PACKAGE_CLASSIFIERS:
        if pattern.search(value):
            return kind
    return None


def classify_package_type(package='', packages=(), pages=()):
    """Classify the package for a suitable schematic without guessing details.

    An explicit package/footprint name wins. Datasheet package tokens are only
    used when they agree on one type; unknown input stays ``generic``.
    """
    explicit = _classify_package_text(package)
    if explicit:
        return explicit
    found = {kind for kind in (_classify_package_text(item) for item in packages or ()) if kind}
    if len(found) == 1:
        return next(iter(found))
    if len(found) > 1:
        return 'generic'
    if isinstance(pages, (list, tuple)):
        for page in pages:
            if isinstance(page, str) and _PACKAGE_THROUGH_HOLE_TEXT.search(page):
                return 'through_hole'
    return 'generic'


def _line_patterns():
    return {
        'body_l': (
            (re.compile(r'(?i)(?:body|package|overall)\s+length(?:\s*\(?\s*l\s*\)?)?\s*[:=]?\s*(?:\(?\s*l\s*\)?\s*[:=]?\s*)?' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\blength\s*(?:\(?\s*l\s*\)?)?\s*[:=]\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?:本体)?长度\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
            (re.compile(r'^\s*[Ll]\s*(?:\(mm\))?\s*[:=]\s*' + _NUM + _PLUS_MINUS + _UNIT + r'\s*$'), 'outline'),
            (re.compile(r'^\s*[Dd]\s*(?:\(mm\))?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米|BSC|REF)?\s*$'), 'outline_strong'),
        ),
        'body_w': (
            (re.compile(r'(?i)(?:body|package|overall)\s+width(?:\s*\(?\s*w\s*\)?)?\s*[:=]?\s*(?:\(?\s*w\s*\)?\s*[:=]?\s*)?' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\bwidth\s*(?:\(?\s*w\s*\)?)?\s*[:=]\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?:本体)?宽度\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
            (re.compile(r'^\s*[WwEe]\s*(?:\(mm\))?\s*[:=]\s*' + _NUM + _PLUS_MINUS + _UNIT + r'\s*$'), 'outline'),
            (re.compile(r'^\s*[Ee]\s*(?:\(mm\))?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米|BSC|REF)?\s*$'), 'outline_strong'),
        ),
        'body_h': (
            (re.compile(r'(?i)(?:body|package|overall)\s+(?:height|thickness)(?:\s*\(?\s*[ha]\s*\)?)?\s*[:=]?\s*(?:\(?\s*[ha]\s*\)?\s*[:=]?\s*)?' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\b(?:height|thickness)\s*(?:\(?\s*[ha]\s*\)?)?\s*[:=]\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?:本体)?(?:高度|厚度)\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
            (re.compile(r'^\s*[HhAa]\s*(?:\(mm\))?\s*[:=]\s*' + _NUM + _PLUS_MINUS + _UNIT + r'\s*$'), 'outline'),
            (re.compile(r'^\s*[Aa]\s*(?:\(mm\))?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米|BSC|REF)?\s*$'), 'outline_strong'),
        ),
        'pitch': (
            (re.compile(r'(?i)\b(?:lead|pin|pad)?\s*pitch(?:\s*\(?\s*e\s*\)?)?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)'), None),
            (re.compile(r'(?i)\be\s*[:=]\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)'), None),
            (re.compile(r'(?:引脚)?间距\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
        ),
        'pad_width': (
            (re.compile(r'(?i)\bpad\s+width\b(?:\s*\(?\s*b\s*\)?)?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\b(?:lead|terminal|contact)\s+width\b\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\bpad\s*\(?\s*b\s*\)?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)'), None),
            (re.compile(r'(?i)\bb\s*[:=]\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)'), None),
            (re.compile(r'焊盘宽(?:度)?\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
        ),
        'pad_length': (
            (re.compile(r'(?i)\bpad\s+length\b(?:\s*\(?\s*l\s*\)?)?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\b(?:lead|terminal|contact)\s+length\b\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\bpad\s*\(?\s*l\s*\)?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)'), None),
            (re.compile(r'焊盘长(?:度)?\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
        ),
        'hole_diameter': (
            (re.compile(r'(?i)\b(?:plated\s+|finished\s+)?(?:hole|drill)\s*(?:diameter|dia\.?|size)?\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?:内孔|钻孔|孔径)(?:直径)?\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
        ),
        'pad_span_x': (
            (re.compile(r'(?i)\b(?:(?:outer|pad|land(?:\s*pattern)?)\s+)?span\s*[xX]\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\bspan\s*[xX]\b\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?:焊盘)?(?:外沿)?跨距\s*[xX]\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
        ),
        'pad_span_y': (
            (re.compile(r'(?i)\b(?:(?:outer|pad|land(?:\s*pattern)?)\s+)?span\s*[yY]\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?i)\bspan\s*[yY]\b\s*[:=]?\s*' + _NUM + _PLUS_MINUS + _UNIT), 'mm_context'),
            (re.compile(r'(?:焊盘)?(?:外沿)?跨距\s*[yY]\s*[:：=]?\s*' + _NUM + _PLUS_MINUS + r'\s*(?:mm|毫米)?'), 'mm_context'),
        ),
    }


_PATTERNS = _line_patterns()
_PAD_COUNT_PATTERNS = (
    re.compile(r'(?i)\b(?:pin|pad|terminal|lead|ball)s?\s*count\s*[:=]?\s*(\d{1,4})\b'),
    re.compile(r'(?i)\bcount\s*[:=]?\s*(\d{1,4})\s*(?:pins?|pads?|terminals?|leads?|balls?)\b'),
    re.compile(r'(?i)\b(\d{1,4})\s*-\s*(?:pin|pad|terminal|lead|ball)s?\b'),
    re.compile(r'(?i)\b(\d{1,4})\s+(?:pins|pads|terminals|leads|balls)\b'),
    re.compile(r'(?:引脚|管脚|焊盘)(?:数|数量)?\s*[:：=]?\s*(\d{1,4})'),
    re.compile(r'(\d{1,4})\s*(?:个)?(?:引脚|管脚|焊盘)'),
)


def _normalize_page(text):
    if not isinstance(text, str):
        return ''
    text = text.replace(' ', ' ').replace('　', ' ').replace('−', '-')
    return text[:MAX_PAGE_CHARS]


def _snippet(line):
    return ' '.join(line.split())[:160]


def _field_value_valid(field, value):
    if field == 'pad_count':
        return float(value).is_integer() and 2 <= int(value) <= 2000
    limits = {
        'body_l': (0.05, 500), 'body_w': (0.05, 500), 'body_h': (0.01, 500),
        'pitch': (0.1, 30), 'pad_width': (0.02, 100), 'pad_length': (0.02, 100),
        'hole_diameter': (0.02, 100), 'pad_span_x': (0.05, 500), 'pad_span_y': (0.05, 500),
    }
    low, high = limits[field]
    return low <= value <= high


def _table_candidates(lines, page_number):
    results = []
    for line_index, raw_line in enumerate(lines):
        line = ' '.join(raw_line.split())
        if not line:
            continue
        match = re.match(r'^([A-Za-z][A-Za-z0-9]{0,2})\s+(.+)$', line)
        if not match or match.group(1) not in _TABLE_FIELDS:
            continue
        field = _TABLE_FIELDS[match.group(1)]
        slots = []
        for token in match.group(2).split():
            if token in ('-', '–', '—'):
                slots.append(None)
            elif re.fullmatch(r'\d{1,3}(?:\.\d+)?', token):
                slots.append(float(token))
            elif slots:
                break
            if len(slots) >= 3:
                break
        if not slots:
            continue
        if field == 'body_h':
            value = slots[2] if len(slots) >= 3 and slots[2] is not None else (
                slots[1] if len(slots) >= 2 and slots[1] is not None else slots[0])
        else:
            value = slots[1] if len(slots) >= 2 and slots[1] is not None else (
                slots[0] if slots[0] is not None else slots[2] if len(slots) >= 3 else None)
        if value is None or not _field_value_valid(field, value):
            continue
        results.append((field, value, line_index, _snippet(line)))
    return results


def _grouped_candidates(pages, best):
    """Extract repeated dimensions such as ``6X (1.1)`` and ``2X 0.95``.

    Package outline and land-pattern drawings often omit dimension letters and
    list repeated values as ``NX value``. Only assign the two repeated pad
    sizes on a land-pattern page and a single ``2X`` value as pitch, so
    unrelated body measurements stay blank for manual confirmation.
    """
    land_groups, pitch_values = {}, []
    for index, page_text in enumerate(pages):
        if not page_text:
            continue
        mechanical = bool(_MECHANICAL_PAGE.search(page_text) and _WORD_MM.search(page_text))
        land = bool(_LAND_PATTERN_PAGE.search(page_text) and _WORD_MM.search(page_text))
        if not (mechanical or land):
            continue
        page_number = index + 1
        for line_index, raw_line in enumerate(page_text.splitlines()):
            line = ' '.join(raw_line.split())
            if not line or len(line) > 500:
                continue
            for match in _GROUPED_DIMENSION.finditer(line):
                try:
                    count, value = int(match.group(1)), float(match.group(2))
                except (TypeError, ValueError):
                    continue
                snippet = _snippet(line)
                if count == 2 and 0.1 <= value <= 5.0:
                    pitch_values.append((page_number, line_index, value, snippet))
                if land and count >= 2:
                    land_groups.setdefault(count, []).append((value, page_number, line_index, snippet))
    if 'pitch' not in best or best['pitch'][0][0] > 14:
        for page_number, line_index, value, snippet in pitch_values:
            if not _field_value_valid('pitch', value):
                continue
            candidate = DatasheetCandidate('pitch', value, page_number, snippet)
            order = (15, page_number, line_index)
            existing = best.get('pitch')
            if existing is None or order < existing[0]:
                best['pitch'] = (order, candidate)
            break
    pad_count = best.get('pad_count')[1].value if 'pad_count' in best else None
    groups = []
    for count, entries in land_groups.items():
        if pad_count is not None and count != pad_count:
            continue
        values = {}
        for value, page_number, line_index, snippet in entries:
            values.setdefault(value, (page_number, line_index, snippet))
        if len(values) < 2:
            continue
        ordered = sorted(values)
        groups.append((-count, ordered, values))
    if not groups:
        return
    groups.sort(key=lambda item: item[0])
    _, ordered, values = groups[0]
    # Prefer the exact two smallest repeated sizes; extra repeated values are
    # ambiguous, so leave them for manual review instead of guessing.
    if len(ordered) == 2:
        low, high = ordered
        assignments = (('pad_width', low), ('pad_length', high))
    else:
        return
    for field, value in assignments:
        if not _field_value_valid(field, value):
            continue
        page_number, line_index, snippet = values[value]
        order = (16, page_number, line_index)
        existing = best.get(field)
        if existing is None or order < existing[0]:
            best[field] = (order, DatasheetCandidate(field, value, page_number, snippet))


def parse_datasheet_pages(pages):
    """Return candidate datasheet fields with page and source-line evidence."""
    if not isinstance(pages, (list, tuple)):
        return DatasheetExtraction(pages=0, candidates={})
    page_count = min(len(pages), MAX_PAGES)
    normalized = [_normalize_page(pages[index]) for index in range(page_count)]
    packages = set()
    for page_text in normalized:
        for match in _PACKAGE_TOKEN.finditer(page_text):
            packages.add(re.sub(r'[-\s]', '', match.group(0)).upper())
    ambiguous = len(packages) > 1
    if ambiguous:
        # Never mix dimensions parsed from different package variants in one
        # baseline; the user must enter values for the exact package manually.
        return DatasheetExtraction(pages=page_count, candidates={},
                                   packages=tuple(sorted(packages)), ambiguous_packages=True)
    best = {}
    for index in range(page_count):
        page_text = normalized[index]
        if not page_text:
            continue
        page_number = index + 1
        lines = page_text.splitlines()
        mm_page = bool(_WORD_MM.search(page_text))
        outline_page = bool(_OUTLINE_PAGE.search(page_text))
        mechanical_page = bool(_MECHANICAL_PAGE.search(page_text))
        for line_index, raw_line in enumerate(lines):
            line = ' '.join(raw_line.split())
            if not line or len(line) > 500:
                continue
            line_has_mm = bool(re.search(r'(?i)(?:\bmm\b|millimet(?:er|re)s?|毫米)', line))
            for field, patterns in _PATTERNS.items():
                if field in best and best[field][0][0] <= 0:
                    continue
                for rank, (pattern, requirement) in enumerate(patterns):
                    if requirement == 'mm_context' and not (line_has_mm or mm_page):
                        continue
                    if requirement == 'outline' and not (outline_page and (line_has_mm or mm_page)):
                        continue
                    if requirement == 'outline_strong' and not (outline_page and mm_page
                            and (line_has_mm or 'bsc' in line.lower() or 'ref' in line.lower())):
                        continue
                    match = pattern.search(line)
                    if not match:
                        continue
                    try:
                        value = float(match.group(1))
                    except (TypeError, ValueError):
                        continue
                    if not _field_value_valid(field, value):
                        continue
                    candidate = DatasheetCandidate(field, value, page_number, _snippet(line))
                    existing = best.get(field)
                    order = (rank, page_number, line_index)
                    if existing is None or order < existing[0]:
                        best[field] = (order, candidate)
                    break
            if ambiguous or _TOC_LEADER.search(line):
                continue
            for rank, pattern in enumerate(_PAD_COUNT_PATTERNS):
                if 'pad_count' in best and best['pad_count'][0][0] <= 1:
                    break
                match = pattern.search(line)
                if not match:
                    continue
                if rank in (2, 3) and not _OUTLINE_PAGE.search(line):
                    continue
                if rank >= 4 and not outline_page:
                    continue
                try:
                    value = int(match.group(1))
                except (TypeError, ValueError):
                    continue
                if not _field_value_valid('pad_count', value):
                    continue
                candidate = DatasheetCandidate('pad_count', value, page_number, _snippet(line))
                order = (rank + 1, page_number, line_index)
                existing = best.get('pad_count')
                if existing is None or order < existing[0]:
                    best['pad_count'] = (order, candidate)
                break
        if mechanical_page and mm_page and not ambiguous:
            for field, value, line_index, snippet in _table_candidates(lines, page_number):
                existing = best.get(field)
                order = (5, page_number, line_index)
                if existing is None or order < existing[0]:
                    best[field] = (order, DatasheetCandidate(field, value, page_number, snippet))
    if not ambiguous and 'pad_count' not in best:
        for index, page_text in enumerate(normalized):
            if not page_text:
                continue
            for line_index, raw_line in enumerate(page_text.splitlines()):
                line = ' '.join(raw_line.split())
                if _TOC_LEADER.search(line):
                    continue
                match = _PIN_COUNT_TOKEN.search(line)
                if not match:
                    continue
                value = int(match.group(1))
                if not _field_value_valid('pad_count', value):
                    continue
                best['pad_count'] = ((10, index + 1, line_index),
                                     DatasheetCandidate('pad_count', value, index + 1, _snippet(line)))
                break
            if 'pad_count' in best:
                break
    if not ambiguous:
        _grouped_candidates(normalized, best)
    return DatasheetExtraction(pages=page_count,
                               candidates={key: item[1] for key, item in best.items()},
                               packages=tuple(sorted(packages)), ambiguous_packages=ambiguous)


def _pad_polygon(pad):
    if pad.vertices and len(pad.vertices) >= 3:
        return [(float(point.x), float(point.y)) for point in pad.vertices]
    cx, cy = float(pad.copper_center.x), float(pad.copper_center.y)
    half_x, half_y = abs(float(pad.size.x)) / 2, abs(float(pad.size.y)) / 2
    if pad.shape == 'circle':
        radius = min(half_x, half_y)
        if radius > 0:
            return [(cx + radius * math.cos(math.radians(angle)),
                     cy + radius * math.sin(math.radians(angle))) for angle in range(0, 360, 30)]
    angle = math.radians(float(pad.rotation))
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    corners = ((-half_x, -half_y), (half_x, -half_y), (half_x, half_y), (-half_x, half_y))
    return [(cx + x * cos_a - y * sin_a, cy + x * sin_a + y * cos_a) for x, y in corners]


def _median(values):
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def footprint_measurements(component):
    """Measure copper pad count, spacing, pad size and outer span in mm."""
    footprint = getattr(component, 'footprint', None)
    if footprint is None:
        return {}
    pads = [item for item in getattr(footprint, 'items', ()) if isinstance(item, Pad)
            and item.number and not item.mechanical_hole]
    if not pads:
        return {}
    numbers = {str(pad.number) for pad in pads}
    widths, lengths, drills = [], [], []
    centers, points = [], []
    for pad in pads:
        polygon = _pad_polygon(pad)
        xs = [point[0] for point in polygon]
        ys = [point[1] for point in polygon]
        extent_x, extent_y = max(xs) - min(xs), max(ys) - min(ys)
        widths.append(min(extent_x, extent_y))
        lengths.append(max(extent_x, extent_y))
        drill = float(pad.drill)
        if drill > 0:
            drills.append(drill)
        points.extend(polygon)
        centers.append((float(pad.copper_center.x), float(pad.copper_center.y), str(pad.number)))
    pitch = None
    if len(centers) <= 400:
        for index, (x1, y1, number1) in enumerate(centers):
            for x2, y2, number2 in centers[index + 1:]:
                if number1 == number2:
                    continue
                distance = math.hypot(x2 - x1, y2 - y1)
                if distance > 1e-6 and (pitch is None or distance < pitch):
                    pitch = distance
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    result = {
        'pad_span_x': round(max(xs) - min(xs), 4), 'pad_span_y': round(max(ys) - min(ys), 4),
    }
    width = _median(widths)
    length = _median(lengths)
    if width is not None:
        result['pad_width'] = round(width, 4)
    if length is not None:
        result['pad_length'] = round(length, 4)
    hole = _median(drills)
    if hole is not None:
        result['hole_diameter'] = round(hole, 4)
    if pitch is not None:
        result['pitch'] = round(pitch, 4)
    result['pad_count'] = len(numbers)
    return result


def _mm(value):
    text = f'{float(value):.2f}'.rstrip('0').rstrip('.')
    return text if text not in ('', '-0') else '0'


def _baseline_meta(baseline, provided, compared, mismatched, **extra):
    meta = {
        'status': 'confirmed',
        'source_file': baseline.source_file,
        'source_sha256': baseline.source_sha256,
        'source_pages': list(baseline.source_pages),
        'tolerance': baseline.tolerance,
        'provided': list(provided), 'compared': list(compared), 'mismatched': list(mismatched),
    }
    meta.update(extra)
    return meta


_FOOTPRINT_LABELS = {
    'pitch': '引脚间距', 'pad_width': '焊盘宽', 'pad_length': '焊盘长',
    'hole_diameter': '焊盘内孔直径',
    'pad_span_x': '焊盘外沿跨距 X', 'pad_span_y': '焊盘外沿跨距 Y',
}
_SWAPPED_SPAN_LABELS = {
    'pad_span_x': '焊盘外沿跨距 Y（对应手册 X）',
    'pad_span_y': '焊盘外沿跨距 X（对应手册 Y）',
}


def compare_footprint_datasheet(component, baseline):
    """Compare measured footprint copper geometry with a confirmed baseline."""
    findings = []
    measurements = footprint_measurements(component)
    provided = [key for key in FOOTPRINT_FIELDS if getattr(baseline, key) is not None]
    if not provided:
        findings.append(DatasheetFinding('info', 'datasheet_footprint_fields_missing',
                                         ui_text('手册核对未填写焊盘字段，未执行封装焊盘比对')))
        return findings, _baseline_meta(baseline, provided, [], [])
    if not measurements:
        findings.append(DatasheetFinding('info', 'datasheet_no_pads',
                                         ui_text('封装没有带编号焊盘，无法比对数据手册焊盘字段')))
        return findings, _baseline_meta(baseline, provided, [], [])
    compared, mismatched = [], []
    tolerance = baseline.tolerance
    if baseline.pad_count is not None:
        actual = measurements.get('pad_count')
        if actual is not None:
            compared.append('pad_count')
            if actual != baseline.pad_count:
                mismatched.append('pad_count')
                findings.append(DatasheetFinding(
                    'error', 'datasheet_pad_count_mismatch',
                    ui_message('封装焊盘编号数 {0} 与手册核对引脚数 {1} 不一致',
                               actual, baseline.pad_count)))
    spans = [(key, getattr(baseline, key)) for key in ('pad_span_x', 'pad_span_y')
             if getattr(baseline, key) is not None]
    swapped_axes = False

    def span_actual(key, swapped):
        mapped = ('pad_span_y' if key == 'pad_span_x' else 'pad_span_x') if swapped else key
        return measurements.get(mapped)

    if spans and measurements.get('pad_span_x') is not None and measurements.get('pad_span_y') is not None:
        direct_cost = sum(abs(span_actual(key, False) - value) for key, value in spans)
        swapped_cost = sum(abs(span_actual(key, True) - value) for key, value in spans)
        swapped_axes = swapped_cost + 1e-9 < direct_cost
    comparisons = [('pitch', measurements.get('pitch')),
                   ('pad_width', measurements.get('pad_width')),
                   ('pad_length', measurements.get('pad_length')),
                   ('hole_diameter', measurements.get('hole_diameter'))]
    comparisons += [(key, span_actual(key, swapped_axes)) for key, _ in spans]
    for key, actual in comparisons:
        expected = getattr(baseline, key)
        if expected is None or actual is None:
            continue
        compared.append(key)
        difference = abs(actual - expected)
        if difference <= tolerance + 1e-9:
            continue
        mismatched.append(key)
        label = _SWAPPED_SPAN_LABELS[key] if swapped_axes and key in _SWAPPED_SPAN_LABELS else _FOOTPRINT_LABELS[key]
        if difference > 2 * tolerance + 1e-9:
            findings.append(DatasheetFinding(
                'error', f'datasheet_{key}_mismatch',
                ui_message('封装{0} {1} mm 与手册核对 {2} mm 相差 {3} mm，严重超出容差 ±{4} mm',
                           label, _mm(actual), _mm(expected), _mm(difference), _mm(tolerance))))
        else:
            findings.append(DatasheetFinding(
                'warning', f'datasheet_{key}_deviation',
                ui_message('封装{0} {1} mm 与手册核对 {2} mm 相差 {3} mm，超出容差 ±{4} mm',
                           label, _mm(actual), _mm(expected), _mm(difference), _mm(tolerance))))
    matched = len(compared) - len(mismatched)
    findings.append(DatasheetFinding(
        'info', 'datasheet_footprint_checked',
        ui_message('手册核对（封装）比对完成：{0} 项字段在容差内，{1} 项存在偏差', matched, len(mismatched))))
    return findings, _baseline_meta(baseline, provided, compared, mismatched, swapped_axes=swapped_axes)


def _datasheet_dimension_check(findings, axis, actual, expected, field_label, tolerance, mismatched):
    difference = abs(actual - expected)
    if difference <= tolerance + 1e-9:
        return True
    mismatched.append(axis)
    if difference > 2 * tolerance + 1e-9:
        findings.append(DatasheetFinding(
            'error', 'datasheet_model_dimension_mismatch',
            ui_message('3D 模型 {0} 方向尺寸 {1} mm 与手册核对 {2} {3} mm 相差 {4} mm，严重超出容差 ±{5} mm',
                       axis, _mm(actual), field_label, _mm(expected), _mm(difference), _mm(tolerance))))
    else:
        findings.append(DatasheetFinding(
            'warning', 'datasheet_model_dimension_deviation',
            ui_message('3D 模型 {0} 方向尺寸 {1} mm 与手册核对 {2} {3} mm 相差 {4} mm，超出容差 ±{5} mm',
                       axis, _mm(actual), field_label, _mm(expected), _mm(difference), _mm(tolerance))))
    return False


def compare_model_datasheet(baseline, dimensions, center_offset=None, *, lead_span=None):
    """Compare transformed 3D bounds (X/Y/Z mm) with a confirmed baseline."""
    findings = []
    provided = [key for key in MODEL_FIELDS if getattr(baseline, key) is not None]
    if not provided:
        findings.append(DatasheetFinding('info', 'datasheet_model_fields_missing',
                                         ui_text('手册核对未填写本体尺寸字段，未执行 3D 本体尺寸比对')))
        return findings, _baseline_meta(baseline, provided, [], [])
    if not dimensions:
        findings.append(DatasheetFinding('info', 'datasheet_model_geometry_missing',
                                         ui_text('3D 模型几何不可用或缺少有效放置，无法比对手册本体尺寸')))
        return findings, _baseline_meta(baseline, provided, [], [])
    compared, mismatched = [], []
    tolerance = baseline.tolerance
    actual_x, actual_y, actual_z = dimensions['L'], dimensions['W'], dimensions['H']
    expected_l, expected_w, expected_h = baseline.body_l, baseline.body_w, baseline.body_h
    swapped = False
    leaded = isinstance(lead_span, (int, float)) and not isinstance(lead_span, bool) and lead_span > 0
    if leaded:
        # The 3D envelope includes protruding leads. Compare body length along
        # the length axis, skip the lead-inclusive body-width axis, and keep the
        # height check. Square bodies with a lead span use leads on both axes.
        square_leaded = (expected_l is not None and expected_w is not None
                         and abs(expected_l - expected_w) < 1e-6
                         and lead_span > expected_l + 1e-6)
        if expected_l is not None and not square_leaded:
            direct = max(abs(actual_x - expected_l), abs(actual_y - lead_span))
            rotated = max(abs(actual_y - expected_l), abs(actual_x - lead_span))
            if rotated < direct:
                swapped = True
                axis, actual = 'Y', actual_y
                compared.append('body_y')
            else:
                axis, actual = 'X', actual_x
                compared.append('body_x')
            _datasheet_dimension_check(findings, axis, actual, expected_l, 'L',
                                       tolerance, mismatched)
        if expected_h is not None:
            compared.append('body_z')
            _datasheet_dimension_check(findings, 'Z', actual_z, expected_h, 'H',
                                       tolerance, mismatched)
    else:
        if expected_l is not None and expected_w is not None:
            direct = max(abs(actual_x - expected_l), abs(actual_y - expected_w))
            rotated = max(abs(actual_x - expected_w), abs(actual_y - expected_l))
            swapped = rotated + 1e-9 < direct
        if swapped:
            expected_x, expected_x_label = expected_w, 'W'
            expected_y, expected_y_label = expected_l, 'L'
        else:
            expected_x, expected_x_label = expected_l, 'L'
            expected_y, expected_y_label = expected_w, 'W'
        if expected_x is not None:
            compared.append('body_x')
            _datasheet_dimension_check(findings, 'X', actual_x, expected_x, expected_x_label,
                                       tolerance, mismatched)
        if expected_y is not None:
            compared.append('body_y')
            _datasheet_dimension_check(findings, 'Y', actual_y, expected_y, expected_y_label,
                                       tolerance, mismatched)
        if expected_h is not None:
            compared.append('body_z')
            _datasheet_dimension_check(findings, 'Z', actual_z, expected_h, 'H', tolerance, mismatched)
    if center_offset and (expected_l is not None or expected_w is not None):
        dx, dy = abs(center_offset[0]), abs(center_offset[1])
        extent = max(expected_l or actual_x, expected_w or actual_y, actual_x, actual_y, 0.1)
        center_tolerance = max(0.5, 0.15 * extent, tolerance)
        compared.append('center')
        if max(dx, dy) > center_tolerance + 1e-9:
            mismatched.append('center')
            if max(dx, dy) > 2 * center_tolerance + 1e-9:
                findings.append(DatasheetFinding(
                    'error', 'datasheet_model_center_mismatch',
                    ui_message('3D 模型中心相对焊盘中心严重偏移：X {0} mm、Y {1} mm，允许 ±{2} mm',
                               _mm(dx), _mm(dy), _mm(center_tolerance))))
            else:
                findings.append(DatasheetFinding(
                    'warning', 'datasheet_model_center_deviation',
                    ui_message('3D 模型中心相对焊盘中心偏移：X {0} mm、Y {1} mm，超出允许 ±{2} mm',
                               _mm(dx), _mm(dy), _mm(center_tolerance))))
    matched = len(compared) - len(mismatched)
    findings.append(DatasheetFinding(
        'info', 'datasheet_model_checked',
        ui_message('手册核对（3D）比对完成：{0} 项在容差内，{1} 项存在偏差', matched, len(mismatched))))
    meta = _baseline_meta(baseline, provided, compared, mismatched)
    meta['swapped_lw'] = swapped
    return findings, meta
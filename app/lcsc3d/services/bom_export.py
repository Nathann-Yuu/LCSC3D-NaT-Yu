"""Generate a minimal Excel-compatible BOM workbook from download results."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import time
from xml.sax.saxutils import escape
import zipfile


HEADERS = ('序号', '物料编号', '型号', '品牌', '封装', '库存', '单价', '简介', '状态', '备注')
COLUMN_WIDTHS = (6, 14, 26, 20, 26, 12, 12, 52, 12, 52)
_ILLEGAL_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')


def _text(value):
    if value is None:
        return ''
    return _ILLEGAL_XML.sub('', str(value)).strip()


def _stock_text(value):
    if value is None or value == '':
        return ''
    try:
        number = int(str(value).replace(',', '').strip())
    except (TypeError, ValueError):
        return _text(value)
    return f'{number:,}' if number >= 0 else _text(value)


def _price_text(value, symbol='¥'):
    if value is None or value == '':
        return ''
    try:
        amount = Decimal(str(value).replace(',', '').strip())
    except (InvalidOperation, TypeError, ValueError):
        return _text(value)
    if not amount.is_finite() or amount < 0:
        return _text(value)
    prefix = symbol if isinstance(symbol, str) and symbol else '¥'
    return prefix + format(amount.normalize(), 'f')


def bom_rows(results, metadata=None):
    rows = []
    metadata = metadata if isinstance(metadata, dict) else {}
    for index, result in enumerate(results, 1):
        info = metadata.get(result.part) or {}
        if not isinstance(info, dict):
            info = {}

        def pick(result_key, info_key=None, default=''):
            key = info_key or result_key
            value = info.get(key)
            if value not in (None, ''):
                return value
            value = getattr(result, result_key, default)
            return default if value is None else value

        title = pick('title')
        if not title:
            title = info.get('model') or getattr(result, 'model', '') or ''
        price = info.get('price')
        symbol = info.get('currency_symbol') or getattr(result, 'currency_symbol', '') or '¥'
        if price in (None, ''):
            price = getattr(result, 'price', '')
            symbol = getattr(result, 'currency_symbol', '') or '¥'
        rows.append({
            '序号': str(index),
            '物料编号': _text(result.part),
            '型号': _text(title),
            '品牌': _text(pick('brand')),
            '封装': _text(pick('package')),
            '库存': _stock_text(pick('stock')),
            '单价': _price_text(price, symbol),
            '简介': _text(pick('description')),
            '状态': _text(result.status),
            '备注': _text(getattr(result, 'message', '')),
        })
    return rows


def bom_filename(now=None):
    stamp = (now or datetime.now()).strftime('%Y%m%d-%H%M%S')
    return f'BOM清单_{stamp}.xlsx'


def bom_output_path(directory, now=None):
    directory = Path(directory)
    name = bom_filename(now)
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem = Path(name).stem
    for suffix in range(2, 1000):
        candidate = directory / f'{stem}_{suffix}.xlsx'
        if not candidate.exists():
            return candidate
    return directory / f'{stem}_{int(time.time())}.xlsx'


def _column_name(index):
    name = ''
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _sheet_xml(rows):
    last_column = _column_name(len(HEADERS))
    last_row = len(rows) + 1
    cols = ''.join(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
                   for index, width in enumerate(COLUMN_WIDTHS, 1))
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        f'<dimension ref="A1:{last_column}{last_row}"/>',
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>',
        '<sheetFormatPr defaultRowHeight="18"/>',
        f'<cols>{cols}</cols>',
        '<sheetData>',
    ]

    def row_xml(row_number, values, style):
        cells = []
        for column, value in enumerate(values, 1):
            text = _text(value)
            ref = f'{_column_name(column)}{row_number}'
            cells.append(f'<c r="{ref}" s="{style}" t="inlineStr"><is>'
                         f'<t xml:space="preserve">{escape(text)}</t></is></c>')
        height = ' ht="24" customHeight="1"' if row_number == 1 else ''
        return f'<row r="{row_number}"{height}>' + ''.join(cells) + '</row>'

    lines.append(row_xml(1, HEADERS, 1))
    for offset, row in enumerate(rows, 2):
        lines.append(row_xml(offset, [row.get(header, '') for header in HEADERS], 2))
    lines.extend([
        '</sheetData>',
        f'<autoFilter ref="A1:{last_column}{last_row}"/>',
        '</worksheet>',
    ])
    return ''.join(lines)


def build_bom_xlsx(rows):
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font>'
        '</fonts>'
        '<fills count="3">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1F4E79"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="2">'
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border><left style="thin"><color rgb="FFD9E2EC"/></left>'
        '<right style="thin"><color rgb="FFD9E2EC"/></right>'
        '<top style="thin"><color rgb="FFD9E2EC"/></top>'
        '<bottom style="thin"><color rgb="FFD9E2EC"/></bottom><diagonal/></border>'
        '</borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyAlignment="1">'
        '<alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyAlignment="1">'
        '<alignment vertical="top" wrapText="1"/></xf>'
        '</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="BOM清单" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    from io import BytesIO
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', content_types)
        archive.writestr('_rels/.rels', root_rels)
        archive.writestr('xl/workbook.xml', workbook)
        archive.writestr('xl/_rels/workbook.xml.rels', workbook_rels)
        archive.writestr('xl/styles.xml', styles)
        archive.writestr('xl/worksheets/sheet1.xml', _sheet_xml(rows))
    return buffer.getvalue()
"""Read visible HTML tables and copy a reviewed slice into a workbook snapshot."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter, column_index_from_string
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from .excel import _read, _set_cell

READ_TABLES = """() => Array.from(document.querySelectorAll('table')).map(table => {
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
  const rows = Array.from(table.rows).filter(visible);
  const cells = rows.map(row => Array.from(row.cells).filter(visible));
  const merged = cells.some(row => row.some(c => c.colSpan !== 1 || c.rowSpan !== 1));
  const values = cells.map(row => row.map(c => {
    const control = c.querySelector('input:not([type=hidden]),textarea,select');
    if (control && visible(control)) {
      if (control.type === 'password' || control.autocomplete === 'one-time-code') return '';
      return control.selectedOptions?.[0]?.text || control.value;
    }
    return c.innerText.trim();
  }));
  return {values, merged, header: !!cells[0]?.some(c => c.tagName === 'TH' || c.closest('thead'))};
}).filter(t => t.values.length && t.values[0].length)"""


def selection(table, mode, index, header):
    rows = table["values"]
    if table["merged"] or any(len(row) != len(rows[0]) for row in rows):
        raise ValueError("表格存在合并单元格或列数不一致，请使用字段映射。")
    if mode not in ("row", "column") or type(index) is not int or index < 0:
        raise ValueError("请重新选择行或列。")
    if mode == "row":
        if index >= len(rows) or (header and index == 0):
            raise ValueError("请选择一条数据行。")
        return ([rows[0]] if header else []) + [rows[index]]
    if index >= len(rows[0]):
        raise ValueError("请选择有效列。")
    return [[row[index]] for row in rows]


def export(path, directory, rows, header, target, column):
    original, book = _read(path)
    if not target:
        sheet = book.create_sheet("网页摘录")
        start = col = 1
        book.active = sheet
    elif target in book.sheetnames:
        sheet = book[target]
        if sheet.protection.sheet:
            raise ValueError("目标表受保护。")
        col = column_index_from_string(column.strip().upper())
        start = sheet.max_row + 1
        if header:
            rows = rows[1:]
            header = False
    else:
        raise ValueError("请选择目标工作表。")
    if not rows or start + len(rows) > 1048577 or col + len(rows[0]) > 16385:
        raise ValueError("选区为空或超过 Excel 范围。")
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            if len(value) > 32767 or ILLEGAL_CHARACTERS_RE.search(value):
                raise ValueError("选区含过长或无效文本。")
            cell = sheet.cell(start+i, col+j)
            _set_cell(cell, value, "text")
            if not target:
                letter = get_column_letter(col+j)
                width = sheet.column_dimensions[letter]
                width.width = max(width.width, min(55, len(value)*2+5), 19)
                if header and i == 0:
                    cell.font = Font(color="FFFFFF", bold=True)
                    cell.fill = PatternFill("solid", fgColor="126756")
    if header:
        sheet.freeze_panes = "A2"
    prefix = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid4().hex[:12]
    backup = directory / (prefix + "_backup.xlsx")
    output = directory / (prefix + "_quick.xlsx")
    with TemporaryDirectory(dir=directory) as tmp:
        staging = Path(tmp) / "temp.xlsx"
        staging.write_bytes(original)
        staging.replace(backup)
        book.save(staging)
        load_workbook(staging, read_only=True).close()
        staging.replace(output)
    area = f"{sheet.title}!{get_column_letter(col)}{start}:{get_column_letter(col+len(rows[0])-1)}{start+len(rows)-1}"
    return output, backup, area, book.sheetnames, sha256(original).hexdigest()

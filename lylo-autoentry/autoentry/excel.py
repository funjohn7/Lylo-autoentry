"""Local .xlsx inspection, validation and append-only exports."""

import re
import unicodedata
from copy import copy
from datetime import date, datetime, time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.workbook.properties import CalcProperties

_TYPES = {"text", "date", "time", "integer", "phone"}
_ID_HEADERS = {"bookingid", "bookingreference", "订单号", "订单编号", "预订编号"}


def _read(path):
    path = Path(path)
    if path.suffix.lower() != ".xlsx":
        raise ValueError("请选择 .xlsx 工作簿。")
    try:
        data = path.read_bytes()
        with ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                raise OverflowError
        book = load_workbook(BytesIO(data), rich_text=True)
    except OverflowError:
        raise ValueError("工作簿过大或数值越界，请拆分后重试。") from None
    except OSError:
        raise ValueError("无法读取文件，请检查权限，关闭占用文件的程序后重试。") from None
    except Exception:
        raise ValueError("工作簿无法解析，请检查文件是否损坏、加密或格式不受支持。") from None
    return data, book


def _text(value):
    return "" if value is None else str(value).strip()


def _identity(value):
    return unicodedata.normalize("NFKC", _text(value)).casefold()


def _headers(ws, header):
    if type(header) is not int or not 0 <= header <= 1048576:
        raise ValueError("表头行号无效，输入 0 自动识别。")
    # Iterate instantiated cells to avoid materialising the entire rectangle
    # between distant formatted cells in otherwise sparse worksheets.
    candidates = {}
    for (row, col), cell in ws._cells.items():
        candidate = row == header if header else row <= 50
        if candidate and _text(cell.value):
            candidates.setdefault(row, {})[col] = cell
    if not candidates:
        raise ValueError("找不到表头，请选择其他工作表或指定表头行。")

    def score(row):
        cells = candidates[row].values()
        labels = {re.sub(r"[\s_-]", "", _identity(c.value)) for c in cells}
        return bool(labels & _ID_HEADERS), sum(c.data_type == "s" for c in cells), -row

    row = max(candidates, key=score)
    columns = {}
    seen = set()
    for col, cell in sorted(candidates[row].items()):
        name = _text(cell.value)
        if _identity(name) in seen:
            raise ValueError("表头含重名列，请改名或指定正确的表头行。")
        if cell.data_type in {"f", "e"}:
            raise ValueError("表头含公式或错误值，请使用固定列名。")
        seen.add(_identity(name))
        columns[name] = col
    return row, columns


def _sheet(book, name):
    sheets = [ws.title for ws in book.worksheets]
    if name not in sheets:
        raise ValueError("所选工作表不存在，请重新选择。")
    return book[name]


def list_sheets(path: Path):
    _, book = _read(path)
    return [ws.title for ws in book.worksheets]


def inspect_book(path: Path, sheet: str = "", header: int = 0):
    _, book = _read(path)
    sheets = [ws.title for ws in book.worksheets]
    if not sheet:
        # Skip empty cover sheets when the user first opens a workbook.
        sheet = next((ws.title for ws in book.worksheets
                      if any(c.value is not None for c in ws._cells.values())), "")
    row, columns = _headers(_sheet(book, sheet), header)
    return dict(sheets=sheets, sheet=sheet, header=row, columns=list(columns))


def _normalize(value, kind):
    if len(value) > 32767 or ILLEGAL_CHARACTERS_RE.search(value) or re.search(r"[\ud800-\udfff\ufffe\uffff]", value):
        raise ValueError("内容过长或含 Excel 无法保存的字符")
    if kind == "phone":
        digits = re.sub(r"[\s().-]", "", value)
        if not re.fullmatch(r"\+?[0-9]{6,15}", digits):
            raise ValueError("电话应含 6–15 位数字，可带国家区号")
        return digits
    if kind == "integer":
        if not re.fullmatch(r"[+-]?[0-9]{1,15}", value):
            raise ValueError("请输入最多 15 位的整数")
        return str(int(value))
    if kind == "date":
        try:
            parsed = datetime.strptime(value.replace("/", "-"), "%Y-%m-%d").date()
            if parsed.year < 1900:
                raise ValueError
            return parsed.isoformat()
        except ValueError:
            raise ValueError("请输入有效日期 YYYY-MM-DD（1900 年起）") from None
    if kind == "time":
        try:
            if not re.fullmatch(r"[0-9]{1,2}:[0-9]{2}(:[0-9]{2})?", value):
                raise ValueError
            fmt = "%H:%M:%S" if value.count(":") == 2 else "%H:%M"
            return datetime.strptime(value, fmt).strftime(fmt)
        except ValueError:
            raise ValueError("请输入有效时间 HH:MM 或 HH:MM:SS") from None
    return value


def _existing_ids(ws, header, col):
    keys = set()
    for (row, column), cell in ws._cells.items():
        if row <= header or column != col or cell.value is None:
            continue
        if cell.data_type in {"f", "e"}:
            raise ValueError("查重列含公式或错误值，请用固定的订单编号。")
        value = cell.value
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, int) and re.fullmatch("0+", cell.number_format):
            # Include both the stored numeric and displayed zero-padded ID.
            keys.add(str(value).zfill(len(cell.number_format)))
        keys.add(_identity(value))
    return keys


def _check(ws, header, columns, key, rules, rows):
    if not isinstance(rules, list) or not isinstance(rows, list):
        raise ValueError("请检查映射和预览数据。")
    mapped = {}
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError("字段映射格式无效。")
        column, kind = rule.get("column"), rule.get("type", "text")
        if not isinstance(column, str) or column not in columns or column in mapped:
            raise ValueError("目标列不存在或被重复映射，请检查表头和映射。")
        if not isinstance(kind, str) or kind not in _TYPES:
            raise ValueError("不支持该数据类型，请检查映射。")
        mapped[column] = (kind, bool(rule.get("required")) or column == key)
    if not isinstance(key, str) or key not in mapped:
        raise ValueError("请映射用于查重的 Booking ID 列。")
    if mapped[key][0] != "text":
        raise ValueError("请将查重列设为文本以保留完整订单编号。")

    existing = _existing_ids(ws, header, columns[key])
    seen = set()
    checked = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("values"), dict):
            raise ValueError("预览记录格式无效，请重新生成预览。")
        issues, values = [], {}
        for name, (kind, required) in mapped.items():
            raw = _text(row["values"].get(name))
            values[name] = raw
            if raw:
                try:
                    values[name] = _normalize(raw, kind)
                except ValueError as exc:
                    issues.append(f"{name} {exc}")
            elif required:
                issues.append(f"{name} 必填")
        identity = _identity(values[key])
        if row.get("skip"):
            status = "skip"
        elif identity and identity in existing:
            status = "duplicate"
            issues.insert(0, "工作表已有该订单编号")
        elif identity and identity in seen:
            status = "duplicate"
            issues.insert(0, "本批前面已有相同订单编号")
        elif issues:
            status = "invalid"
        else:
            status = "ready"
            seen.add(identity)
        checked.append(dict(status=status, issues=issues, values=values))
    return checked


def validate(path, sheet, header, key, rules, rows):
    _, book = _read(path)
    ws = _sheet(book, sheet)
    header, columns = _headers(ws, header)
    return _check(ws, header, columns, key, rules, rows)


def _set_cell(cell, value, kind):
    if not value:
        return
    if kind == "date":
        cell.value = date.fromisoformat(value)
        cell.number_format = "yyyy-mm-dd"
    elif kind == "time":
        cell.value = time.fromisoformat(value)
        cell.number_format = "hh:mm:ss" if len(value) > 5 else "hh:mm"
    elif kind == "integer":
        cell.value = int(value)
    else:
        # Override openpyxl's inference for strings like '=...' and '#REF!'.
        cell.value = value
        cell.data_type = "s"


def _append(ws, header, columns, rules, ready):
    last = max(cell.row for cell in ws._cells.values()
               if cell.value is not None or cell.comment or cell.hyperlink)
    last = max([last] + [area.max_row for area in ws.merged_cells.ranges])
    if last + len(ready) > 1048576:
        raise ValueError("工作表剩余行数不足，请拆分文件。")
    for index, values in enumerate(ready, last + 1):
        for rule in rules:
            name = rule["column"]
            col = columns[name]
            cell = ws.cell(index, col)
            if not cell.has_style and last > header:
                cell._style = copy(ws.cell(last, col)._style)
            _set_cell(cell, values[name], rule.get("type", "text"))


def write_copy(path, output_dir: Path, sheet, header, key, rules, rows):
    # Validation, backup and output all refer to the same immutable input bytes.
    original, book = _read(path)
    ws = _sheet(book, sheet)
    if ws.protection.sheet:
        raise ValueError("工作表已受保护，请选择可编辑的工作表。")
    header, columns = _headers(ws, header)
    checked = _check(ws, header, columns, key, rules, rows)
    ready = [item["values"] for item in checked if item["status"] == "ready"]
    if not ready:
        raise ValueError("没有可写入的订单，请检查重复、必填和跳过状态。")
    _append(ws, header, columns, rules, ready)
    # openpyxl preserves formulas but discards cached results on save.
    if book.calculation is None:
        book.calculation = CalcProperties()
    if book.calculation.calcMode != "manual":
        book.calculation.fullCalcOnLoad = True

    directory = Path(output_dir).resolve()
    prefix = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid4().hex
    backup = directory / (prefix + "_backup.xlsx")
    output = directory / (prefix + "_orders.xlsx")
    try:
        directory.mkdir(parents=True, exist_ok=True)
        # Publish only complete files. Keep the exact backup if saving fails.
        with TemporaryDirectory(dir=directory) as staging:
            temp = Path(staging) / "book.xlsx"
            temp.write_bytes(original)
            temp.replace(backup)
            book.save(temp)
            load_workbook(temp, read_only=True).close()
            temp.replace(output)
    except OSError:
        raise ValueError("写入失败，请检查磁盘空间、文件占用及输出目录权限。") from None
    except Exception:
        raise ValueError("副本保存或复核失败，请检查 Excel 内容与格式。") from None
    return dict(backup=str(backup), output=str(output), written=len(ready))

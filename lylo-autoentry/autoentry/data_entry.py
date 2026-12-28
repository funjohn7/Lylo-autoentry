"""Loopback-only workbook inspection and append service."""
import re
import unicodedata
import warnings
from copy import copy
from datetime import date, datetime, time
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zipfile import ZipFile

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import Response
from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import get_column_letter, range_boundaries
from openpyxl.workbook.properties import CalcProperties
from pydantic import BaseModel, Field, ValidationError

BACKUPS = Path.home() / "Lylo Excel Backups"
MAX_BYTES = 25 * 1024 * 1024
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
router = APIRouter(prefix="/api/data-entry")


class ExcelError(ValueError):
    pass


class Inspect(BaseModel):
    sheet: str = ""
    header: int = Field(0, ge=0, le=1048576)
    labels: list[str] = Field(default_factory=list, max_length=500)


class Mapping(BaseModel):
    column: int = Field(ge=1, le=16384)
    header: str
    value: str
    kind: str = "text"
    identity: bool = False


class Append(BaseModel):
    sheet: str
    header: int = Field(ge=1, le=1048576)
    mapping: list[Mapping] = Field(min_length=1, max_length=256)


def load(source):
    try:
        with ZipFile(BytesIO(source)) as archive:
            if sum(info.file_size for info in archive.infolist()) > 120 * 1024 * 1024:
                raise ExcelError("excelTooLarge")
            unsupported = ("xl/vbaproject", "xl/pivottables/", "xl/slicers/", "xl/activex/", "_xmlsignatures/")
            if any(name.lower().startswith(unsupported) for name in archive.namelist()):
                raise ExcelError("excelUnsupported")
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always")
            book = load_workbook(BytesIO(source), rich_text=True)
        if captured:
            book.close()
            raise ExcelError("excelUnsupported")
        return book
    except ExcelError:
        raise
    except Exception as exc:
        raise ExcelError("excelInvalid") from exc


def read_upload(file):
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise ExcelError("excelInvalid")
    source = file.file.read(MAX_BYTES + 1)
    if len(source) > MAX_BYTES:
        raise ExcelError("excelTooLarge")
    return source


def options(model, raw):
    try:
        return model.model_validate_json(raw)
    except ValidationError as exc:
        raise ExcelError("excelMappingInvalid") from exc


def normalize(value):
    return re.sub(r"[^\w]+|_", "", unicodedata.normalize("NFKC", str(value)).casefold())


def headers_for(sheet, row, labels):
    # Only instantiated cells are visited so stray formatting cannot inflate the scan.
    candidates = {}
    for (r, column), cell in sheet._cells.items():
        if (r == row if row else r <= 50) and isinstance(cell.value, str) and cell.data_type == "s":
            label = cell.value.strip()
            if label:
                candidates.setdefault(r, []).append((column, label))
    if not candidates:
        return row or 1, []
    row = row or max(candidates, key=lambda r: (
        sum(normalize(label) in labels for _, label in candidates[r]), len(candidates[r]), -r,
    ))
    return row, [
        {"column": index, "letter": get_column_letter(index), "label": label}
        for index, label in sorted(candidates[row])
    ]


@router.post("/excel/inspect")
def inspect(file: UploadFile = File(...), settings: str = Form(...)):
    config = options(Inspect, settings)
    book = load(read_upload(file))
    try:
        sheets = [sheet.title for sheet in book.worksheets if sheet.sheet_state == "visible"]
        name = config.sheet or next((sheet for sheet in sheets if book[sheet]["A1"].value is not None), sheets[0])
        if name not in sheets:
            raise ExcelError("excelMappingInvalid")
        row, headers = headers_for(book[name], config.header, set(map(normalize, config.labels)))
        return {"sheets": sheets, "sheet": name, "header": row, "headers": headers}
    finally:
        book.close()


def append_destination(sheet, config):
    left, right = 1, 16384
    target = None
    columns = {entry.column for entry in config.mapping}
    for table in sheet.tables.values():
        first, top, last, bottom = range_boundaries(table.ref)
        if top == config.header and any(first <= column <= last for column in columns):
            if target or columns - set(range(first, last + 1)):
                raise ExcelError("excelMappingInvalid")
            if table.totalsRowCount or table.totalsRowShown or any(col.calculatedColumnFormula for col in table.tableColumns):
                raise ExcelError("excelUnsupported")
            target = table
            left, right = first, last
            row = bottom + 1
    if target is None:
        last = max(
            [config.header, *(area.max_row for area in sheet.merged_cells.ranges),
             *(range_boundaries(table.ref)[3] for table in sheet.tables.values()),
             *(r for (r, _), cell in sheet._cells.items() if cell.value is not None or cell.comment or cell.hyperlink)],
        )
        row = last + 1
    if row > 1048576:
        raise ExcelError("excelNoRows")
    if target and (
        any(sheet.cell(row, index).value is not None or sheet.cell(row, index).comment or sheet.cell(row, index).hyperlink
            for index in range(left, right + 1))
        or any(area.min_row <= row <= area.max_row and area.min_col <= right and left <= area.max_col
               for area in sheet.merged_cells.ranges)
    ):
        raise ExcelError("excelTableBlocked")
    return row, target, left, right


def identifier(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return unicodedata.normalize("NFKC", str(value)).strip().casefold()


def set_value(cell, value, kind):
    if len(value) > 32767 or ILLEGAL_CHARACTERS_RE.search(value):
        raise ExcelError("excelValueInvalid")
    try:
        if kind == "date" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            cell.value = date.fromisoformat(value)
            cell.number_format = "yyyy-mm-dd"
            return
        if kind == "time" and re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", value):
            cell.value = time.fromisoformat(value.zfill(8 if value.count(":") == 2 else 5))
            cell.number_format = "hh:mm:ss" if value.count(":") == 2 else "hh:mm"
            return
        if kind == "integer" and re.fullmatch(r"\d{1,15}", value):
            cell.value = int(value)
            return
    except ValueError as exc:
        raise ExcelError("excelValueInvalid") from exc
    cell.value = value
    cell.data_type = "s"


def append(book, config):
    if config.sheet not in book.sheetnames:
        raise ExcelError("excelChanged")
    sheet = book[config.sheet]
    if sheet.protection.sheet or sheet.sheet_state != "visible":
        raise ExcelError("excelProtected")
    columns = {item.column for item in config.mapping}
    if len(columns) != len(config.mapping):
        raise ExcelError("excelMappingInvalid")
    for item in config.mapping:
        header = sheet.cell(config.header, item.column)
        if header.data_type != "s" or str(header.value).strip() != item.header:
            raise ExcelError("excelChanged")
    populated = [item for item in config.mapping if item.value]
    if not populated:
        raise ExcelError("excelNothingToWrite")
    row, table, left, right = append_destination(sheet, config)
    ids = {item.column: identifier(item.value) for item in populated if item.identity}
    for (r, column), cell in sheet._cells.items():
        if config.header < r < row and column in ids and cell.value is not None:
            identities = {identifier(cell.value)}
            if isinstance(cell.value, int) and re.fullmatch("0+", cell.number_format):
                identities.add(str(cell.value).zfill(len(cell.number_format)))
            if ids[column] in identities:
                raise ExcelError("excelDuplicate")
    for item in populated:
        cell = sheet.cell(row, item.column)
        if not cell.has_style and row > config.header + 1:
            cell._style = copy(sheet.cell(row - 1, item.column)._style)
        set_value(cell, item.value, item.kind)
    if table:
        table.ref = f"{get_column_letter(left)}{config.header}:{get_column_letter(right)}{row}"
        if table.autoFilter:
            table.autoFilter.ref = table.ref
    if book.calculation is None:
        book.calculation = CalcProperties()
    if book.calculation.calcMode != "manual":
        book.calculation.fullCalcOnLoad = True
    return row


@router.post("/excel/append")
def write(file: UploadFile = File(...), settings: str = Form(...)):
    config = options(Append, settings)
    source = read_upload(file)
    book = load(source)
    try:
        row = append(book, config)
        output = BytesIO()
        book.save(output)
        load_workbook(BytesIO(output.getvalue()), read_only=True).close()
        BACKUPS.mkdir(exist_ok=True, mode=0o700)
        name = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:10]}_backup.xlsx"
        with NamedTemporaryFile(dir=BACKUPS, delete=False) as backup:
            staging = Path(backup.name)
            try:
                backup.write(source)
                backup.flush()
                staging.replace(BACKUPS / name)
            finally:
                staging.unlink(missing_ok=True)
    except ExcelError:
        raise
    except Exception as exc:
        raise ExcelError("excelSaveFailed") from exc
    finally:
        book.close()
    return Response(output.getvalue(), media_type=MIME, headers={"x-lylo-row": str(row)})



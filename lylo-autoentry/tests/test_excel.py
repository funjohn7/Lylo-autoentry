"""Regression tests for the exported workbook and validation decisions."""

import tempfile
import unittest
from datetime import datetime, time
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from autoentry.excel import inspect_book, list_sheets, validate, write_copy


SAMPLE = Path(__file__).resolve().parents[1] / "demo" / "orders.xlsx"
RULES = [
    dict(column="Booking ID", type="text"),
    dict(column="Customer Name", type="text", required=True),
    dict(column="Phone Number", type="phone"),
    dict(column="Pickup Date", type="date"),
    dict(column="Pickup Time", type="time"),
    dict(column="Passenger Count", type="integer"),
    dict(column="Remarks", type="text"),
]
TARGET = ("Orders", 3, "Booking ID", RULES)


def order(booking, customer="模拟乘客", skip=False, **extra):
    return {"values": {"Booking ID": booking, "Customer Name": customer, **extra}, "skip": skip}


class ExcelTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.input = self.folder / "订单.xlsx"
        self.input.write_bytes(SAMPLE.read_bytes())

    def test_discovery_and_sparse_custom_headers(self):
        info = inspect_book(self.input)
        self.assertEqual(info["sheets"], ["Orders", "Summary"])
        self.assertEqual((info["sheet"], info["header"]), ("Orders", 3))
        self.assertEqual(len(info["columns"]), 13)
        book = load_workbook(self.input)
        sheet = book.create_sheet("自定义")
        sheet["A55"], sheet["E55"] = "订单号", "姓名"
        sheet["E56"] = "旧数据"
        sheet["G58"] = "=1+2"
        sheet["E59"].number_format = "@"
        book.save(self.input)
        self.assertEqual(inspect_book(self.input, sheet.title, 55)["columns"], ["订单号", "姓名"])
        rules = [{"column": name} for name in ("订单号", "姓名")]
        rows = [{"values": {"订单号": "001", "姓名": "测试"}}]
        saved = write_copy(self.input, self.folder, sheet.title, 55, "订单号", rules, rows)
        result = load_workbook(saved["output"])[sheet.title]
        self.assertEqual(result["G58"].value, "=1+2")
        self.assertEqual(result["A59"].value, "001")
        self.assertEqual(result["E59"].value, "测试")
        self.assertEqual(result["E59"].number_format, "@")

    def test_skip_invalid_and_duplicate_priority(self):
        rows = [order(" ly-1001 "), order(""), order("new", skip=True), order("new", ""),
                order("NEW"), order("ＮＥＷ")]
        checked = validate(self.input, *TARGET, rows)
        self.assertEqual([r["status"] for r in checked],
                         ["duplicate", "invalid", "skip", "invalid", "ready", "duplicate"])
        self.assertIn("工作表", checked[0]["issues"][0])
        self.assertIn("本批", checked[-1]["issues"][0])
        rows[4]["skip"] = True
        self.assertEqual(validate(self.input, *TARGET, rows)[-1]["status"], "ready")

    def test_invalid_values_remain_editable(self):
        fields = {"Pickup Date": "2025-02-29", "Pickup Time": "24:30",
                  "Phone Number": "abc123", "Passenger Count": "1.5"}
        entry = validate(self.input, *TARGET, [order("new", **fields)])[0]
        self.assertEqual(entry["status"], "invalid")
        self.assertEqual(len(entry["issues"]), 4)
        for name, value in fields.items():
            self.assertEqual(entry["values"][name], value)
        with self.assertRaisesRegex(ValueError, "没有可写入"):
            write_copy(self.input, self.folder, *TARGET, [order("new", **fields)])

    def test_safe_export_and_rerun(self):
        fields = {"Pickup Date": "2028/02/29", "Pickup Time": "7:05:30",
                  "Phone Number": "+65 (0000) 0012", "Passenger Count": "03", "Remarks": "#REF!"}
        rows = [order("LY-1001"), order("00123", "=1+2", **fields), order("00123"), order("bad", "")]
        result = write_copy(self.input, self.folder, *TARGET, rows)
        self.assertEqual(result["written"], 1)
        for path in (self.input, Path(result["backup"])):
            self.assertEqual(path.read_bytes(), SAMPLE.read_bytes())
        book = load_workbook(result["output"])
        self.assertTrue(book.calculation.fullCalcOnLoad)
        self.assertEqual(book["Summary"]["B3"].value, "=COUNTA(Orders!A4:A10000)")
        sheet = book["Orders"]
        self.assertEqual(sheet.max_row, 5)
        self.assertEqual(sheet["A4"].value, "LY-1001")
        self.assertEqual(sheet["A5"].value, "00123")
        self.assertEqual(sheet["A4"].style_id, sheet["A5"].style_id)
        self.assertEqual(sheet["C5"].value, "=1+2")
        self.assertEqual(sheet["C5"].data_type, "s")
        self.assertEqual(sheet["D5"].value, "+6500000012")
        self.assertEqual(sheet["E5"].value, datetime(2028, 2, 29))
        self.assertEqual(sheet["F5"].value, time(7, 5, 30))
        self.assertEqual(sheet["J5"].value, 3)
        self.assertEqual(sheet["M5"].data_type, "s")
        self.assertEqual(validate(result["output"], *TARGET, rows)[1]["status"], "duplicate")
        with self.assertRaisesRegex(ValueError, "没有可写入"):
            write_copy(result["output"], self.folder, *TARGET, rows)
        another = write_copy(self.input, self.folder, *TARGET, rows)
        for name in ("backup", "output"):
            self.assertNotEqual(result[name], another[name])
            self.assertTrue(Path(result[name]).exists())

    def test_existing_numeric_and_formula_ids(self):
        book = load_workbook(self.input)
        cell = book["Orders"]["A4"]
        cell.value = 15
        cell.number_format = "0000"
        book.save(self.input)
        checked = validate(self.input, *TARGET, [order("15"), order("0015")])
        self.assertEqual([r["status"] for r in checked], ["duplicate", "duplicate"])
        cell.value = "=15"
        book.save(self.input)
        with self.assertRaisesRegex(ValueError, "查重列含公式"):
            validate(self.input, *TARGET, [order("15")])

    def test_ambiguous_mapping_headers_and_corrupt_file(self):
        with self.assertRaisesRegex(ValueError, "重复映射"):
            validate(self.input, "Orders", 3, "Booking ID", RULES * 2, [])
        book = load_workbook(self.input)
        book["Orders"]["Z3"] = " booking id "
        book.save(self.input)
        with self.assertRaisesRegex(ValueError, "重名"):
            inspect_book(self.input)
        self.assertEqual(list_sheets(self.input), ["Orders", "Summary"])
        self.input.write_bytes(b"invalid zip")
        with self.assertRaisesRegex(ValueError, "无法解析"):
            inspect_book(self.input)

    def test_failed_write_keeps_exact_backup_and_no_partial_export(self):
        with patch.object(Workbook, "save", side_effect=PermissionError("private-path")):
            with self.assertRaisesRegex(ValueError, "写入失败") as error:
                write_copy(self.input, self.folder, *TARGET, [order("LY-2001")])
        self.assertNotIn("private-path", str(error.exception))
        self.assertFalse(list(self.folder.glob("*_orders.xlsx")))
        self.assertEqual(next(self.folder.glob("*_backup.xlsx")).read_bytes(), SAMPLE.read_bytes())
        self.assertEqual(self.input.read_bytes(), SAMPLE.read_bytes())

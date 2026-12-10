"""Zero-dependency pure-Python .xlsx Excel workbook generator."""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any
from xml.sax.saxutils import escape

from db import compute_summary


_INVALID_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean_xml_text(value: Any) -> str:
    text = _INVALID_XML_CHARS.sub("", str(value))
    return escape(text)


def _col_letter(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letter (1 -> A, 27 -> AA)."""
    out = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(65 + rem))
    return "".join(reversed(out))


def _str_cell(ref: str, value: Any, style: int = 0) -> str:
    return f'<c r="{ref}" t="inlineStr" s="{style}"><is><t>{_clean_xml_text(value)}</t></is></c>'


def _num_cell(ref: str, value: float | int, style: int = 2) -> str:
    num = int(round(value)) if float(value).is_integer() else float(value)
    return f'<c r="{ref}" s="{style}"><v>{num}</v></c>'


def build_excel_bytes(rows: list[dict[str, Any]], period_label: str = "Barcha vaqt") -> bytes:
    """Build a valid .xlsx workbook containing all transactions and totals."""
    # Sort chronologically ascending for Excel reporting
    ordered = sorted(rows, key=lambda r: (r["date"], r["created_at"], r["id"]))
    summary = compute_summary(ordered)

    sheet_rows: list[str] = []

    def add_row(row_idx: int, cells: list[str]) -> None:
        sheet_rows.append(f'<row r="{row_idx}">{"".join(cells)}</row>')

    # Title row
    add_row(1, [_str_cell("A1", f"Shaxsiy hisobchi — Hisobot ({period_label})", style=1)])

    # Header row
    headers = ["#", "Sana", "Vaqt", "Turi", "Nima uchun", "Summa (so'm)"]
    add_row(
        3,
        [_str_cell(f"{_col_letter(i)}{3}", h, style=1) for i, h in enumerate(headers, start=1)],
    )

    row_idx = 4
    for idx, item in enumerate(ordered, start=1):
        time_part = ""
        created = str(item.get("created_at", ""))
        if len(created) >= 16:
            time_part = created[11:16]
        turi = "Kirim" if item["type"] == "k" else "Chiqim"
        add_row(
            row_idx,
            [
                _num_cell(f"A{row_idx}", idx, style=0),
                _str_cell(f"B{row_idx}", item["date"], style=0),
                _str_cell(f"C{row_idx}", time_part, style=0),
                _str_cell(f"D{row_idx}", turi, style=0),
                _str_cell(f"E{row_idx}", item["reason"], style=0),
                _num_cell(f"F{row_idx}", item["amount"], style=2),
            ],
        )
        row_idx += 1

    # Blank separator + summary rows
    row_idx += 1
    for label, val in (
        ("Jami kirim", summary["kirim"]),
        ("Jami chiqim", summary["chiqim"]),
        ("Qoldiq", summary["qoldiq"]),
    ):
        add_row(
            row_idx,
            [
                _str_cell(f"E{row_idx}", label, style=1),
                _num_cell(f"F{row_idx}", val, style=3),
            ],
        )
        row_idx += 1

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<cols>"
        '<col min="1" max="1" width="6" customWidth="1"/>'
        '<col min="2" max="2" width="14" customWidth="1"/>'
        '<col min="3" max="3" width="9" customWidth="1"/>'
        '<col min="4" max="4" width="12" customWidth="1"/>'
        '<col min="5" max="5" width="34" customWidth="1"/>'
        '<col min="6" max="6" width="18" customWidth="1"/>'
        "</cols>"
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        "</worksheet>"
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<numFmts count="1"><numFmt numFmtId="164" formatCode="#,##0"/></numFmts>'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        "</fonts>"
        '<fills count="2">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        "</fills>"
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="4">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        '<xf numFmtId="164" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1" applyNumberFormat="1"/>'
        "</cellXfs>"
        "</styleSheet>"
    )

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "</Types>"
    )

    root_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Hisobot" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )

    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", root_rels_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()

"""ODS Exporter — export index.csv as an OpenDocument Spreadsheet (C-9)."""

from __future__ import annotations

import csv
import datetime
import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bsfc.config import BSFCConfig

# Column display widths (in cm) — tuned for readability in LibreOffice / OpenOffice
_COL_WIDTHS = {
    "file_name":              5.0,
    "file_path":              9.0,
    "file_type":              2.5,
    "tags":                   5.0,
    "loader_version":         2.5,
    "timestamp":              4.0,
    "duplicate_status":       3.0,
    "junk_status":            2.5,
    "library_path":           7.0,
    "timeline_bucket":        3.5,
    "last_action":            3.0,
    "last_action_timestamp":  4.0,
    "processing_notes":       5.0,
    "cabinet_location":       7.0,
    "file_size_bytes":        3.0,
}

# Human-readable header labels
_COL_LABELS = {
    "file_name":              "File Name",
    "file_path":              "Full Path",
    "file_type":              "Type",
    "tags":                   "Tags",
    "loader_version":         "Loader Ver.",
    "timestamp":              "Timestamp",
    "duplicate_status":       "Dup. Status",
    "junk_status":            "Junk Status",
    "library_path":           "Library Path",
    "timeline_bucket":        "Timeline Bucket",
    "last_action":            "Last Action",
    "last_action_timestamp":  "Action Time",
    "processing_notes":       "Notes",
    "cabinet_location":       "Cabinet Location",
    "file_size_bytes":        "Size (bytes)",
}

# Row background colour alternation (light grey for even rows)
_HEADER_BG  = "#1E3A5F"   # dark blue header
_HEADER_FG  = "#FFFFFF"
_EVEN_BG    = "#F0F4F8"
_ODD_BG     = "#FFFFFF"
_CABINET_BG = "#FFFBEA"   # yellow tint for rows with cabinet_location


def export_ods(config: "BSFCConfig") -> Path:
    """
    Read 3_metadata/index.csv and write 3_metadata/index.ods.

    Returns the path to the created ODS file.
    Raises ImportError if odfpy is not installed.
    Raises FileNotFoundError if the CSV index does not exist.
    """
    try:
        from odf.opendocument import OpenDocumentSpreadsheet
        from odf.style import (
            Style, TextProperties, TableColumnProperties,
            TableCellProperties, ParagraphProperties,
        )
        from odf.table import Table, TableColumn, TableRow, TableCell
        from odf.text import P
        from odf.namespaces import OFFICENS
        import odf.style
    except ImportError as exc:
        raise ImportError(
            "odfpy is required for ODS export. Install it with: pip install odfpy"
        ) from exc

    csv_path = config.spreadsheet_index
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV index not found: {csv_path}")

    rows = _read_csv(csv_path)
    columns = _get_columns(rows)

    doc = OpenDocumentSpreadsheet()

    # ── Styles ──────────────────────────────────────────────────────────────

    def _cell_style(name, bg, fg="#000000", bold=False, wrap=False, font_size="10pt"):
        s = Style(name=name, family="table-cell")
        tcp = TextProperties(color=fg, fontsize=font_size)
        if bold:
            tcp.setAttribute("fo:font-weight", "bold")
        s.addElement(tcp)
        cellp = TableCellProperties(backgroundcolor=bg, border="0.5pt solid #CCCCCC")
        if wrap:
            cellp.setAttribute("fo:wrap-option", "wrap")
        s.addElement(cellp)
        s.addElement(ParagraphProperties(textalign="left"))
        doc.automaticstyles.addElement(s)
        return name

    header_style  = _cell_style("hdr",    _HEADER_BG, _HEADER_FG, bold=True, font_size="10pt")
    even_style    = _cell_style("even",   _EVEN_BG,   wrap=True)
    odd_style     = _cell_style("odd",    _ODD_BG,    wrap=True)
    cabinet_style = _cell_style("cab",    _CABINET_BG, wrap=True)

    # ── Table ───────────────────────────────────────────────────────────────

    table = Table(name="File Index")

    # Column widths
    for col in columns:
        width = _COL_WIDTHS.get(col, 3.5)
        col_style = Style(name=f"col_{col}", family="table-column")
        col_style.addElement(TableColumnProperties(columnwidth=f"{width}cm"))
        doc.automaticstyles.addElement(col_style)
        table.addElement(TableColumn(stylename=f"col_{col}"))

    # Header row
    hdr_row = TableRow()
    for col in columns:
        cell = TableCell(valuetype="string", stylename=header_style)
        cell.addElement(P(text=_COL_LABELS.get(col, col)))
        hdr_row.addElement(cell)
    table.addElement(hdr_row)

    # Data rows
    for i, row in enumerate(rows):
        has_cabinet = bool(row.get("cabinet_location", "").strip())
        style = cabinet_style if has_cabinet else (even_style if i % 2 == 0 else odd_style)
        tr = TableRow()
        for col in columns:
            val = str(row.get(col) or "")
            cell = TableCell(valuetype="string", stylename=style)
            cell.addElement(P(text=val))
            tr.addElement(cell)
        table.addElement(tr)

    # Stats footer
    _add_stats_rows(table, rows, columns, even_style)

    doc.spreadsheet.addElement(table)

    # ── Cabinet summary sheet ────────────────────────────────────────────────
    _add_cabinet_sheet(doc, rows, columns, header_style, even_style, odd_style)

    out_path = config.ods_export_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def _read_csv(csv_path: Path) -> list[dict]:
    with open(csv_path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return list(reader)


def _get_columns(rows: list[dict]) -> list[str]:
    """Return ordered column list from CSV_COLUMNS, adding any extras found."""
    from bsfc.metadata_normalizer import CSV_COLUMNS
    seen = set(CSV_COLUMNS)
    extras = []
    for row in rows:
        for k in row:
            if k not in seen:
                seen.add(k)
                extras.append(k)
    return list(CSV_COLUMNS) + extras


def _add_stats_rows(table, rows, columns, style) -> None:
    """Append two blank rows then a summary line at the bottom."""
    from odf.table import TableRow, TableCell
    from odf.text import P
    for _ in range(2):
        table.addElement(TableRow())

    total = len(rows)
    types: dict[str, int] = {}
    cabineted = 0
    for r in rows:
        ft = r.get("file_type", "other") or "other"
        types[ft] = types.get(ft, 0) + 1
        if r.get("cabinet_location", "").strip():
            cabineted += 1

    summary = (
        f"Total: {total} files  |  "
        + "  ".join(f"{k}: {v}" for k, v in sorted(types.items()))
        + f"  |  Archived to cabinet: {cabineted}"
    )
    tr = TableRow()
    for j, col in enumerate(columns):
        cell = TableCell(valuetype="string", stylename=style)
        cell.addElement(P(text=summary if j == 0 else ""))
        tr.addElement(cell)
    table.addElement(tr)


def _add_cabinet_sheet(doc, rows, columns, header_style, even_style, odd_style) -> None:
    """Add a second sheet listing only files that have a cabinet_location."""
    from odf.table import Table, TableColumn, TableRow, TableCell
    from odf.text import P
    from odf.style import Style, TableColumnProperties

    cabinet_rows = [r for r in rows if r.get("cabinet_location", "").strip()]
    if not cabinet_rows:
        return

    cab_cols = ["file_name", "file_type", "cabinet_location", "last_action_timestamp", "file_size_bytes", "tags"]

    table = Table(name="Cabinet Archive")
    for col in cab_cols:
        width = _COL_WIDTHS.get(col, 3.5)
        cs_name = f"cs_cab_{col}"
        cs = Style(name=cs_name, family="table-column")
        cs.addElement(TableColumnProperties(columnwidth=f"{width}cm"))
        doc.automaticstyles.addElement(cs)
        table.addElement(TableColumn(stylename=cs_name))

    hdr = TableRow()
    for col in cab_cols:
        cell = TableCell(valuetype="string", stylename=header_style)
        cell.addElement(P(text=_COL_LABELS.get(col, col)))
        hdr.addElement(cell)
    table.addElement(hdr)

    for i, row in enumerate(cabinet_rows):
        style = even_style if i % 2 == 0 else odd_style
        tr = TableRow()
        for col in cab_cols:
            cell = TableCell(valuetype="string", stylename=style)
            cell.addElement(P(text=str(row.get(col) or "")))
            tr.addElement(cell)
        table.addElement(tr)

    doc.spreadsheet.addElement(table)

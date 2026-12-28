"""Fill an Excel workbook template with tables: shared by the skills' kits.

A template is a real .xlsx (styled in Excel). Each table sheet has its
headers in row 1 and one styled sample row in row 2; the summary sheet has
labels in column A, and values go in column B.

    from templatekit import fill_template
    fill_template("/skills/.../template.xlsx", "outputs/report.xlsx",
                  {"Top holders": df, ...}, {"Ticker": "TWLO", ...})
"""

from copy import copy
from pathlib import Path

import pandas as pd


def cell_value(value):
    """A pandas or numpy value as openpyxl wants it (missing -> empty cell)."""
    if value is None or (not isinstance(value, (str, bool)) and pd.api.types.is_scalar(value)
                         and pd.isna(value)):  # fmt: skip
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, pd.Period):
        return str(value)
    if hasattr(value, "item"):  # numpy scalars
        return value.item()
    return value


def fill_template(
    template,
    out_path,
    tables: dict,
    summary: dict,
    summary_sheet: str = "Summary",
    optional=frozenset(),
) -> str:
    """Fill the workbook template and save it as out_path.

    A table's columns must be exactly its sheet's headers (a mismatch is an
    error, never a silent reshuffle); its rows are written from row 2 down in
    the sample row's style. Every table sheet needs a table, except the
    `optional` ones, which are removed when no table is given.
    """
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    wb = load_workbook(template)
    for name in wb.sheetnames:
        if name == summary_sheet:
            continue
        if name not in tables:
            if name in optional:
                del wb[name]
                continue
            raise ValueError(f"No table for sheet {name!r}")
    unknown = set(tables) - set(wb.sheetnames)
    if unknown:
        raise ValueError(f"The template has no sheet {sorted(unknown)}")

    for name, df in tables.items():
        ws = wb[name]
        headers = [c.value for c in ws[1] if c.value is not None]
        if list(df.columns) != headers:
            missing = [h for h in headers if h not in df.columns]
            extra = [c for c in df.columns if c not in headers]
            raise ValueError(
                f"Sheet {name!r}: columns must match the template headers. "
                f"Missing {missing}, unexpected {extra}, or a different order."
            )
        styles = [copy(ws.cell(row=2, column=i + 1)._style) for i in range(len(headers))]
        if ws.max_row >= 2:
            ws.delete_rows(2, ws.max_row - 1)
        for r, row in enumerate(df.itertuples(index=False), start=2):
            for c, value in enumerate(row, start=1):
                cell = ws.cell(row=r, column=c, value=cell_value(value))
                cell._style = copy(styles[c - 1])
        last_row = max(2, len(df) + 1)
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{last_row}"

    ws = wb[summary_sheet]
    rows = {ws.cell(row=r, column=1).value: r for r in range(1, ws.max_row + 1)}
    for label, value in summary.items():
        if label not in rows:
            raise ValueError(f"{summary_sheet} has no row labelled {label!r}")
        ws.cell(row=rows[label], column=2, value=cell_value(value))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return str(out_path)

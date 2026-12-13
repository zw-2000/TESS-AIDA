"""Port of "Convert to Excel" (xlsx, sheet "Report", header row)."""
from __future__ import annotations

import datetime as dt
import io
import json
from typing import Any

from ..jsonutil import to_jsonable

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _xl_value(v: Any) -> Any:
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    if isinstance(v, dt.datetime) and v.tzinfo is not None:
        return v.astimezone(dt.timezone.utc).replace(tzinfo=None)
    if isinstance(v, (dict, list)):
        return json.dumps(to_jsonable(v), ensure_ascii=False)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return to_jsonable(v)
    if isinstance(v, str):
        return ILLEGAL_CHARACTERS_RE.sub("", v)
    return v


def _append(ws, values: list) -> None:
    ws.append(values)
    for c in ws[ws.max_row]:  # text starting with '=' must stay text, never a live formula
        if c.data_type == "f":
            c.data_type = "s"


def rows_to_xlsx(columns: list[str], rows: list[dict], sheet_name: str = "Report") -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    if not columns and rows:
        columns = list(rows[0].keys())
    if columns:
        _append(ws, list(columns))
    for r in rows:
        _append(ws, [_xl_value(r.get(c)) for c in columns])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

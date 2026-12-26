"""Import bounded CSV or XLSX files into isolated, owner-specific SQLite workspaces."""
from __future__ import annotations
from contextlib import closing
import io
import re
import sqlite3
import uuid
import zipfile
from pathlib import Path

import pandas as pd

from .accounts import Store

MAX_BYTES = 10 * 1024**2
MAX_XLSX_UNPACKED = 40 * 1024**2
MAX_DB_BYTES = 40 * 1024**2
MAX_ROWS = 50_000
MAX_COLUMNS = 80
MAX_TABLES = 10

class DatasetError(ValueError):
    pass

def _name(text: str, used: set[str], default: str) -> str:
    base = re.sub(r"[^a-z0-9_]+", "_", str(text).lower()).strip("_")[:48] or default
    if not base[0].isalpha() or base.startswith("sqlite_"):
        base = default + "_" + base
    candidate = base
    i = 2
    while candidate in used:
        candidate = f"{base}_{i}"
        i += 1
    used.add(candidate)
    return candidate

def _frames(name: str, data: bytes):
    suffix = Path(name).suffix.lower()
    if suffix == ".csv":
        yield Path(name).stem, pd.read_csv(io.BytesIO(data), nrows=MAX_ROWS + 1, encoding="utf-8-sig")
    elif suffix == ".xlsx":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if len(z.infolist()) > 1000 or sum(i.file_size for i in z.infolist()) > MAX_XLSX_UNPACKED:
                raise DatasetError("Workbook exceeds the decompressed size limit.")
        with pd.ExcelFile(io.BytesIO(data), engine="openpyxl") as xl:
            if len(xl.sheet_names) > MAX_TABLES:
                raise DatasetError("Too many workbook sheets.")
            for sheet in xl.sheet_names:
                yield sheet, xl.parse(sheet, nrows=MAX_ROWS + 1)
    else:
        raise DatasetError("Only CSV and XLSX files are supported.")

def import_dataset(store: Store, owner: str, label: str, files: list[tuple[str, bytes]]) -> str:
    if not files or len(files) > MAX_TABLES:
        raise DatasetError(f"Select 1–{MAX_TABLES} files.")
    if sum(len(data) for _, data in files) > MAX_BYTES:
        raise DatasetError("Combined upload limit is 10 MB.")
    dataset_id = uuid.uuid4().hex
    dest = store.datasets_root / (dataset_id + ".sqlite")
    tables, summary, total_rows = set(), [], 0
    try:
        with closing(sqlite3.connect(dest)) as cx, cx:
            # Bound write size at the database layer too.
            cx.execute(f"PRAGMA max_page_count={MAX_DB_BYTES // 4096}")
            for filename, content in files:
                for title, frame in _frames(filename, content):
                    if len(tables) >= MAX_TABLES:
                        raise DatasetError("At most 10 tables per dataset.")
                    if frame.empty or not len(frame.columns):
                        raise DatasetError(f"{title}: upload needs a header and at least one data row.")
                    total_rows += len(frame)
                    if total_rows > MAX_ROWS or len(frame.columns) > MAX_COLUMNS:
                        raise DatasetError("Limit: 50,000 total rows and 80 columns per table.")
                    table = _name(title, tables, "table")
                    used: set[str] = set()
                    frame.columns = [_name(c, used, "column") for c in frame.columns]
                    # Import as values, not executable spreadsheet formulas or SQL.
                    frame.to_sql(table, cx, index=False, if_exists="fail")
                    summary.append({"table": table, "rows": len(frame), "columns": list(frame.columns)})
        if dest.stat().st_size > MAX_DB_BYTES:
            raise DatasetError("Imported database exceeds 40 MB.")
        store.add_dataset(owner, dataset_id, label.strip() or "Uploaded dataset", summary)
        return dataset_id
    except Exception:
        dest.unlink(missing_ok=True)
        raise

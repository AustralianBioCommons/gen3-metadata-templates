"""Read a filled-in workbook back into per-node records, remembering where every
value came from.

The critical output is the coordinate map: for each (node, record index,
property) the reader records the exact cell (sheet + A1 reference). That is what
lets validation translate an engine error like "'ten' is not of type 'integer'"
into "Sheet subject, cell D5". Values are coerced toward their schema types only
where unambiguous; anything that can't be coerced is passed through untouched so
the validator reports it rather than the reader masking it.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import openpyxl

from gen3_metadata_templates.constants import (
    FIRST_DATA_ROW,
    HINT_ROW,
    LIST_SPLIT_CHAR,
    META_SHEET,
)
from gen3_metadata_templates.model import ColumnKind, ColumnSpec, NodeTemplate, TemplateSpec


@dataclass(frozen=True)
class CellRef:
    """A single cell location, for pointing a user at exactly where to fix."""

    sheet: str
    row: int  # 1-indexed Excel row
    column_letter: str

    @property
    def a1(self) -> str:
        return f"{self.column_letter}{self.row}"


@dataclass
class ParsedWorkbook:
    """Records extracted from a workbook, plus a coordinate map and warnings."""

    records: Dict[str, List[dict]] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    # node -> list (per record) of {prop_name: CellRef}
    _coords: Dict[str, List[Dict[str, CellRef]]] = field(default_factory=dict)
    # node -> {prop_name: header} for columns that were expected but missing
    missing_columns: Dict[str, List[str]] = field(default_factory=dict)

    def coord(self, node: str, index: int, prop: str) -> Optional[CellRef]:
        """The cell a value came from, or None if it can't be located."""
        node_coords = self._coords.get(node)
        if node_coords is None or index >= len(node_coords):
            return None
        return node_coords[index].get(prop)


def _col_letter(index_zero_based: int) -> str:
    return openpyxl.utils.get_column_letter(index_zero_based + 1)


def coerce_cell(value: Any, col: ColumnSpec, *, notes: Optional[List[tuple]] = None) -> Any:
    """Convert a raw cell value toward the column's schema type.

    Coercion is deliberately conservative: it fixes the mismatches Excel
    introduces (numbers arriving as floats, dates as datetimes) but never forces
    a value that doesn't fit — a non-numeric string in an integer column is
    returned unchanged so the validator flags it. No coercion here can accept a
    value the schema would reject: folds only ever map onto an exact enum
    member or a cleaner text form.

    ``notes``, when given, collects ``(code, display_value)`` tuples describing
    Excel-introduced conversions worth telling the user about (the reader
    aggregates them into per-column warnings).
    """
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None

    if col.kind is ColumnKind.LINK:
        return _fold_link(value, col, notes)

    if col.is_multi:  # array-valued property
        return _split_list(value, col, notes)

    result = _coerce_scalar(value, col.data_type, notes)
    if col.enum:
        result = _fold_enum(result, col.enum, notes)
    return result


def _to_text(value: Any) -> str:
    """Normalise a non-string cell value to the text a user meant to type.

    Excel turns typed dates into ``datetime`` objects and numbers into floats;
    this maps them back to clean text. A datetime at exactly midnight reads as
    a date-only ISO string — Excel stores a plain date that way, and the full
    ``T00:00:00`` suffix fails the anchored ``YYYY-MM-DD`` patterns Gen3
    dictionaries use for date fields.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(int(value)) if float(value).is_integer() else str(value)
    if isinstance(value, _dt.datetime):
        if value.time() == _dt.time.min and value.tzinfo is None:
            return value.date().isoformat()
        return value.isoformat()
    if isinstance(value, (_dt.date, _dt.time)):
        return value.isoformat()
    return str(value)


def _note(notes: Optional[List[tuple]], code: str, value: Any) -> None:
    if notes is not None:
        notes.append((code, value))


def _coerce_scalar(value: Any, data_type: str, notes: Optional[List[tuple]] = None) -> Any:
    if data_type == "integer":
        if isinstance(value, bool):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str):
            try:
                return int(value)
            except ValueError:
                return value
        return value

    if data_type == "number":
        if isinstance(value, str):
            try:
                return float(value)
            except ValueError:
                return value
        return value

    if data_type == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            lowered = value.lower()
            if lowered in ("true", "yes"):
                return True
            if lowered in ("false", "no"):
                return False
        return value

    # string / enum: normalise numbers and dates to clean text.
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        # Excel turned typed text into a number somewhere along the way; the
        # round trip can lose leading zeros and trailing decimal zeros.
        _note(notes, "number_in_text", value)
        return _to_text(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return _to_text(value)
    return value


def _fold_enum(value: Any, allowed, notes: Optional[List[tuple]] = None) -> Any:
    """Match a near-miss enum value onto its allowed spelling, when unambiguous.

    ``male`` folds to ``Male`` only if exactly one allowed value matches after
    casefolding + whitespace collapse; an ambiguous fold (enums can legally
    contain case-variants) passes through unchanged for the validator to flag.
    """
    if not isinstance(value, str) or value in allowed:
        return value
    key = " ".join(value.split()).casefold()
    matches = [a for a in allowed if " ".join(str(a).split()).casefold() == key]
    if len(matches) == 1:
        _note(notes, "enum_fold", f"'{value}' -> '{matches[0]}'")
        return matches[0]
    return value


def _split_list(value: Any, col: ColumnSpec, notes: Optional[List[tuple]] = None) -> Any:
    """Split a ';'-separated cell into a list, coercing each item to its type."""
    item_type = col.item_type or "string"
    if not isinstance(value, str):
        item = _coerce_scalar(value, item_type, notes)
        if col.enum:
            item = _fold_enum(item, col.enum, notes)
        return [item]
    parts = [p.strip() for p in value.split(LIST_SPLIT_CHAR) if p.strip()]
    items = [_coerce_scalar(p, item_type, notes) for p in parts]
    if col.enum:
        items = [_fold_enum(item, col.enum, notes) for item in items]
    return items


def _fold_link(value: Any, col: ColumnSpec, notes: Optional[List[tuple]] = None) -> Any:
    """Turn a foreign-key cell into the reference shape gen3_validator expects.

    A single parent becomes ``{"submitter_id": "id"}``; a to-many link with a
    ';'-separated cell becomes a list of such dicts.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        _note(notes, "number_in_link", value)
    elif isinstance(value, (_dt.datetime, _dt.date)):
        _note(notes, "date_in_link", value)
    text = _to_text(value) if not isinstance(value, str) else value
    if col.is_multi:
        parts = [p.strip() for p in text.split(LIST_SPLIT_CHAR) if p.strip()]
        return [{"submitter_id": p} for p in parts]
    return {"submitter_id": text}


def read_meta(workbook_path: Union[str, Path]) -> Optional[dict]:
    """Read the hidden ``_g3mt`` metadata sheet, if present.

    Returns a dict with ``schema_file``/``target_node``/``path`` and a
    ``node_sheets`` map, or None if the workbook has no metadata sheet.
    """
    wb = openpyxl.load_workbook(workbook_path, data_only=True, read_only=True)
    try:
        if META_SHEET not in wb.sheetnames:
            return None
        ws = wb[META_SHEET]
        meta: Dict[str, Any] = {}
        node_sheets: Dict[str, str] = {}
        in_map = False
        for row in ws.iter_rows(values_only=True):
            key, value = (row + (None, None))[:2]
            if key is None:
                continue
            if key == "node" and value == "sheet":
                in_map = True
                continue
            if in_map:
                node_sheets[str(key)] = str(value)
            else:
                meta[str(key)] = value
        meta["node_sheets"] = node_sheets
        return meta
    finally:
        wb.close()


def read_workbook(workbook_path: Union[str, Path], spec: TemplateSpec) -> ParsedWorkbook:
    """Parse a filled workbook into per-node records using ``spec`` as the map."""
    wb = openpyxl.load_workbook(workbook_path, data_only=True)
    parsed = ParsedWorkbook()
    try:
        for node_template in spec.nodes:
            _read_node_sheet(wb, node_template, parsed)
    finally:
        wb.close()
    return parsed


def _read_node_sheet(wb, node_template: NodeTemplate, parsed: ParsedWorkbook) -> None:
    node = node_template.node
    sheet_name = node_template.sheet_name
    if sheet_name not in wb.sheetnames:
        parsed.warnings.append(
            f"Sheet '{sheet_name}' (node '{node}') is missing — its records were skipped."
        )
        parsed.records[node] = []
        parsed._coords[node] = []
        return

    ws = wb[sheet_name]

    # Map header text -> (column index, ColumnSpec) from row 1.
    header_to_col: Dict[int, ColumnSpec] = {}
    seen_headers = set()
    for col_idx in range(ws.max_column):
        header = ws.cell(HINT_ROW - 1, col_idx + 1).value  # HEADER_ROW == 1
        if header is None:
            continue
        header = str(header).strip()
        spec_col = node_template.column_by_header(header)
        if spec_col is None:
            parsed.warnings.append(
                f"Column '{header}' on sheet '{sheet_name}' is not in the schema — ignored."
            )
            continue
        header_to_col[col_idx] = spec_col
        seen_headers.add(header)

    missing = [c.prop_name for c in node_template.columns if c.header not in seen_headers]
    if missing:
        parsed.missing_columns[node] = missing

    records: List[dict] = []
    coords: List[Dict[str, CellRef]] = []
    # (header, code) -> [count, first CellRef, first display value]
    coercion_log: Dict[tuple, list] = {}
    for row_idx in range(FIRST_DATA_ROW, ws.max_row + 1):
        record, row_coords = _read_row(ws, row_idx, header_to_col, sheet_name, coercion_log)
        if record is None:
            continue
        record["type"] = node
        records.append(record)
        coords.append(row_coords)

    parsed.records[node] = records
    parsed._coords[node] = coords
    parsed.warnings.extend(_coercion_warnings(sheet_name, coercion_log))


# One aggregated, actionable message per (column, conversion kind) — a pasted
# column can trip thousands of cells, and one warning per cell would bury the
# report.
_COERCION_MESSAGES = {
    "number_in_text": (
        "{n} value(s) in column '{header}' on sheet '{sheet}' arrived as numbers "
        "(e.g. {example}) — Excel may have dropped leading or trailing zeros "
        "(94.2010 becomes 94.201). If the exact text matters, format the column "
        "as Text and re-enter it. First at {ref}."
    ),
    "number_in_link": (
        "{n} value(s) in link column '{header}' on sheet '{sheet}' arrived as "
        "numbers (e.g. {example}) — Excel may have altered these IDs (leading or "
        "trailing zeros are lost). Check them against the parent sheet. First at {ref}."
    ),
    "date_in_link": (
        "{n} value(s) in link column '{header}' on sheet '{sheet}' arrived as "
        "dates (e.g. {example}) — Excel probably auto-converted an ID that looks "
        "like a date. Format the column as Text and re-enter the ID. First at {ref}."
    ),
    "enum_fold": (
        "{n} value(s) in column '{header}' on sheet '{sheet}' were matched to an "
        "allowed value ignoring case and spacing (e.g. {example}). The corrected "
        "value was used. First at {ref}."
    ),
}


def _coercion_warnings(sheet_name: str, coercion_log: Dict[tuple, list]) -> List[str]:
    out: List[str] = []
    for (header, code), (count, ref, example) in coercion_log.items():
        template = _COERCION_MESSAGES.get(code)
        if template is None:
            continue
        out.append(
            template.format(
                n=count, header=header, sheet=sheet_name, example=example, ref=f"{sheet_name}!{ref}"
            )
        )
    return out


def _read_row(
    ws,
    row_idx: int,
    header_to_col: Dict[int, ColumnSpec],
    sheet_name: str,
    coercion_log: Optional[Dict[tuple, list]] = None,
):
    """Read one data row; return (record, coord_map) or (None, {}) if blank."""
    record: dict = {}
    row_coords: Dict[str, CellRef] = {}
    any_value = False

    for col_idx, spec_col in header_to_col.items():
        raw = ws.cell(row_idx, col_idx + 1).value
        ref = CellRef(sheet_name, row_idx, _col_letter(col_idx))
        # Record the coordinate even for blanks so "required but empty" errors
        # can still point at the exact cell.
        row_coords[spec_col.prop_name] = ref

        notes: List[tuple] = []
        coerced = coerce_cell(raw, spec_col, notes=notes)
        if coercion_log is not None:
            for code, display in notes:
                entry = coercion_log.setdefault((spec_col.header, code), [0, ref.a1, display])
                entry[0] += 1
        if coerced is None or coerced == []:
            continue
        any_value = True
        record[spec_col.prop_name] = coerced

    if not any_value:
        return None, {}
    return record, row_coords

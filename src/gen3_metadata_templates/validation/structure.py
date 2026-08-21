"""Structural checks on the workbook file itself, beyond the values in it.

Excel silently strips data validation (the dropdowns) from cells that are
pasted over, and a template only provisions dropdowns and text formatting for
a finite number of rows. Neither affects whether the *values* are valid — the
semantic checks in the runner cover that — but both leave the workbook with
fewer guardrails than the user thinks they have, so validation points it out.

This module also escalates one silent failure mode: a spec sheet that is
missing while an unrecognised sheet with data exists (typically a renamed
sheet) means records were never checked at all — that is an error, not a
warning.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import openpyxl

from gen3_metadata_templates.constants import (
    DEFAULT_DATA_ROWS,
    FIRST_DATA_ROW,
    HEADER_ROW,
    RESERVED_SHEET_NAMES,
)
from gen3_metadata_templates.model import TemplateSpec
from gen3_metadata_templates.validation.report import Finding
from gen3_metadata_templates.workbook.reader import ParsedWorkbook
from gen3_metadata_templates.workbook.writer import expected_dropdown_columns

# At most this many column names are listed in a stripped-dropdown warning.
_MAX_LISTED_COLUMNS = 6


def check_structure(
    workbook_path: Union[str, Path],
    spec: TemplateSpec,
    meta: Optional[dict],
    parsed: ParsedWorkbook,
) -> Tuple[List[str], List[Finding]]:
    """Return (warnings, findings) about the workbook's structure."""
    warnings: List[str] = []
    findings: List[Finding] = []

    wb = openpyxl.load_workbook(workbook_path, data_only=True)
    try:
        claimed = {nt.sheet_name for nt in spec.nodes}
        unclaimed_with_data = _unclaimed_sheets_with_data(wb, claimed)

        try:
            data_rows = int(str((meta or {}).get("data_rows") or DEFAULT_DATA_ROWS))
        except ValueError:
            data_rows = DEFAULT_DATA_ROWS
        last_provisioned_row = FIRST_DATA_ROW + data_rows - 1

        for nt in spec.nodes:
            if nt.sheet_name not in wb.sheetnames:
                if unclaimed_with_data:
                    others = ", ".join(f"'{s}'" for s in unclaimed_with_data)
                    findings.append(
                        Finding(
                            node=nt.node,
                            sheet=nt.sheet_name,
                            message=(
                                f"Sheet '{nt.sheet_name}' (node '{nt.node}') is missing, but "
                                f"the workbook contains unrecognised sheet(s) with data "
                                f"({others}) — it may have been renamed. Its records were "
                                f"NOT checked. Restore the original sheet name and validate "
                                f"again."
                            ),
                            raw_message=f"sheet '{nt.sheet_name}' missing; unclaimed data sheets present",
                            validator="missing_sheet",
                        )
                    )
                continue

            ws = wb[nt.sheet_name]
            records = parsed.records.get(nt.node) or []
            if records:
                stripped = _stripped_dropdown_columns(ws, nt, spec)
                if stripped:
                    listed = ", ".join(f"'{h}'" for h in stripped[:_MAX_LISTED_COLUMNS])
                    more = (
                        ""
                        if len(stripped) <= _MAX_LISTED_COLUMNS
                        else (f" (and {len(stripped) - _MAX_LISTED_COLUMNS} more)")
                    )
                    warnings.append(
                        f"Sheet '{nt.sheet_name}': the dropdowns/entry checks on "
                        f"{len(stripped)} column(s) ({listed}{more}) appear to have "
                        f"been removed — usually caused by pasting over them. Your "
                        f"values were still fully checked here; regenerate the "
                        f"template if you want them back."
                    )

            beyond = _rows_beyond(parsed, nt.node, last_provisioned_row)
            if beyond:
                warnings.append(
                    f"Sheet '{nt.sheet_name}' has data below row {last_provisioned_row} "
                    f"(first at row {beyond}), past the area the template provisioned — "
                    f"dropdowns and text formatting don't apply there, though the values "
                    f"were still checked. Regenerate with a larger --rows if you need "
                    f"more space."
                )
    finally:
        wb.close()

    return warnings, findings


def _unclaimed_sheets_with_data(wb, claimed: set) -> List[str]:
    """Visible sheets the spec doesn't know that contain any data-row value."""
    out: List[str] = []
    for name in wb.sheetnames:
        if name in claimed or name in RESERVED_SHEET_NAMES:
            continue
        ws = wb[name]
        if ws.sheet_state != "visible":
            continue
        for row in ws.iter_rows(min_row=FIRST_DATA_ROW, values_only=True):
            if any(v is not None and str(v).strip() for v in row):
                out.append(name)
                break
    return out


def _stripped_dropdown_columns(ws, nt, spec) -> List[str]:
    """Headers that should carry a dropdown but have no validation over the data area.

    Matching is by *presence* of any data-validation range over the column's
    data rows — never by formula text — so workbooks written by older g3mt
    versions (different defined-name spellings) or edited in other spreadsheet
    apps still pass.
    """
    expected = expected_dropdown_columns(nt, spec)
    if not expected:
        return []

    # Actual header -> column index (1-based), read from row 1 like the reader.
    header_cols: Dict[str, int] = {}
    for col_idx in range(1, ws.max_column + 1):
        header = ws.cell(HEADER_ROW, col_idx).value
        if header is not None:
            header_cols[str(header).strip()] = col_idx

    covered: set = set()
    for dv in ws.data_validations.dataValidation:
        for rng in dv.sqref.ranges:
            if rng.max_row >= FIRST_DATA_ROW:
                covered.update(range(rng.min_col, rng.max_col + 1))

    stripped = []
    for header in expected:
        col_idx = header_cols.get(header)
        if col_idx is not None and col_idx not in covered:
            stripped.append(header)
    return stripped


def _rows_beyond(parsed: ParsedWorkbook, node: str, last_provisioned_row: int) -> Optional[int]:
    """The first data row past the provisioned area, or None."""
    for row_coords in parsed._coords.get(node) or []:
        for ref in row_coords.values():
            if ref.row > last_provisioned_row:
                return ref.row
            break  # every ref in one record shares the row
    return None

"""Tests for sheet protection: locked headers that don't block normal data entry.

Background: Excel's plain Ctrl+V pastes cell FORMATS along with values. A
protected sheet whose protection forbids formatting therefore rejects the
whole paste — even into unlocked cells — with a "protected sheet" error. That
was the single biggest papercut for submitters. Protection now allows
formatting, row insert/delete, sorting and the filter arrows, while the header
and hint rows (rows 1-2) stay uneditable because their CELLS are locked.

openpyxl reads the sheetProtection flags with inverted semantics: an attribute
value of True means the operation is BLOCKED, False means it is allowed.
"""

from __future__ import annotations

import openpyxl
import pytest
from typer.testing import CliRunner

from gen3_metadata_templates import build_template_spec, write_template
from gen3_metadata_templates.cli import app

runner = CliRunner()


@pytest.fixture()
def protected_workbook(mini_bundle, tmp_path):
    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    out = tmp_path / "protected.xlsx"
    write_template(spec, out, data_rows=20)
    return out


def test_protection_is_on_but_permissive(protected_workbook):
    """Sheets are protected, but every data-entry operation stays allowed.

    Expected: protection enabled; formatting cells/columns/rows, inserting and
    deleting rows, sorting and autofilter all read False (= allowed), while
    inserting/deleting COLUMNS reads True (= blocked) because the reader and
    downstream ingestion rely on the header layout.
    """
    wb = openpyxl.load_workbook(protected_workbook)
    ws = wb["sample"]
    p = ws.protection
    assert p.sheet is True
    # False = allowed in openpyxl's model.
    assert p.formatCells is False
    assert p.formatColumns is False
    assert p.formatRows is False
    assert p.insertRows is False
    assert p.deleteRows is False
    assert p.sort is False
    assert p.autoFilter is False
    # Still blocked: column structure changes.
    assert p.insertColumns is True
    assert p.deleteColumns is True


def test_header_and_hint_cells_locked_data_cells_unlocked(protected_workbook):
    """Rows 1-2 stay uneditable; the data area is open for typing.

    Cell locking (not the sheet-level flags) is what keeps the headers safe:
    the header and hint cells carry locked formats, while the column default
    format below them is unlocked.
    """
    wb = openpyxl.load_workbook(protected_workbook)
    ws = wb["sample"]
    assert ws.cell(1, 1).protection.locked is True
    assert ws.cell(2, 1).protection.locked is True
    # Blank data cells carry no style of their own; the unlocked-ness lives in
    # the column's default format, which is what Excel applies when typing.
    assert ws.column_dimensions["A"].protection.locked is False


def test_no_protect_flag_disables_sheet_protection(mini_schema_path, tmp_path):
    """`g3mt generate --no-protect` leaves every node sheet fully editable."""
    out = tmp_path / "unprotected.xlsx"
    result = runner.invoke(
        app,
        ["generate", mini_schema_path, "sample", "-o", str(out), "--no-protect", "--path", "1"],
    )
    assert result.exit_code == 0, result.output
    wb = openpyxl.load_workbook(out)
    for name in ("subject", "sample"):
        assert not wb[name].protection.sheet


def test_write_template_protect_headers_false(mini_bundle, tmp_path):
    """The library-level switch matches the CLI flag."""
    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    out = tmp_path / "lib_unprotected.xlsx"
    write_template(spec, out, data_rows=5, protect_headers=False)
    wb = openpyxl.load_workbook(out)
    assert not wb["sample"].protection.sheet

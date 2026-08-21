"""Tests for validate-time structure checks (validation/structure.py).

Background: Excel silently strips data-validation dropdowns from cells that
are pasted over, and a template only provisions dropdowns for a finite number
of rows. Neither affects whether the VALUES are valid — the semantic checks
still run — but the submitter has lost guardrails without knowing. These
tests pin the warnings that make that visible, and the one case that must be
an error: a renamed sheet whose records were never read at all.
"""

from __future__ import annotations

import openpyxl
import pytest

from gen3_metadata_templates import build_template_spec, validate_workbook, write_template
from gen3_metadata_templates.constants import META_SHEET


@pytest.fixture()
def filled_workbook(mini_bundle, mini_schema_path, tmp_path):
    """A small generated template with one valid row on every sheet."""
    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    out = tmp_path / "filled.xlsx"
    write_template(spec, out, data_rows=5)

    wb = openpyxl.load_workbook(out)
    wb["subject"]["A3"] = "subj_1"
    wb["subject"]["B3"] = "S01"  # subject_id (required)
    wb["visit"]["A3"] = "visit_1"
    wb["visit"]["B3"] = "subj_1"
    wb["visit"]["C3"] = "V01"  # visit_id (required)
    wb["sample"]["A3"] = "samp_1"
    wb["sample"]["B3"] = "subj_1"
    wb["sample"]["D3"] = "SA01"  # sample_id
    wb["sample"]["E3"] = "Blood"  # sample_type
    wb.save(out)
    return out


def _structure_warnings(report):
    return [
        w for w in report.warnings if "dropdown" in w or "provisioned" in w or "unrecognised" in w
    ]


def test_clean_filled_workbook_has_no_structure_warnings(filled_workbook, mini_schema_path):
    """A freshly generated, correctly filled workbook stays silent.

    This is the noise-floor guard: every other test in this module adds a
    defect and expects exactly the matching message, which only means anything
    if a healthy workbook produces none of them.
    """
    report = validate_workbook(filled_workbook, mini_schema_path)
    assert report.ok, [f.message for f in report.findings]
    assert _structure_warnings(report) == []


def test_stripped_dropdowns_on_a_filled_sheet_warn_once_per_sheet(
    filled_workbook, mini_schema_path
):
    """Removing a sheet's dropdowns (what pasting does) yields one warning.

    Input: the filled workbook with every data-validation on the 'sample'
    sheet deleted — exactly what Excel does when a block is pasted over those
    columns. Expected: a single warning naming the sheet and the affected
    columns, values still validated (report stays ok).
    """
    wb = openpyxl.load_workbook(filled_workbook)
    ws = wb["sample"]
    for dv in list(ws.data_validations.dataValidation):
        ws.data_validations.dataValidation.remove(dv)
    wb.save(filled_workbook)

    report = validate_workbook(filled_workbook, mini_schema_path)
    assert report.ok
    stripped = [w for w in report.warnings if "dropdowns/entry checks" in w and "'sample'" in w]
    assert len(stripped) == 1
    assert "subject.submitter_id" in stripped[0]
    assert "pasting" in stripped[0]


def test_stripped_dropdowns_on_an_empty_sheet_stay_silent(mini_bundle, mini_schema_path, tmp_path):
    """No records on a sheet means no stripped-dropdown warning for it.

    An unfilled sheet with damaged validations doesn't matter — nothing was
    entered there — and warning about it would train users to ignore warnings.
    """
    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    out = tmp_path / "empty.xlsx"
    write_template(spec, out, data_rows=5)
    wb = openpyxl.load_workbook(out)
    ws = wb["sample"]
    for dv in list(ws.data_validations.dataValidation):
        ws.data_validations.dataValidation.remove(dv)
    wb.save(out)

    report = validate_workbook(out, mini_schema_path)
    assert not [w for w in report.warnings if "dropdowns/entry checks" in w]


def test_data_beyond_provisioned_rows_warns_but_is_still_checked(filled_workbook, mini_schema_path):
    """A record past the provisioned area is validated AND flagged.

    The template provisioned 5 data rows (rows 3-7). Input: a valid subject
    record at row 20. Expected: the record is read (subject count rises to 2)
    and a warning explains that dropdowns/formatting don't reach down there.
    """
    wb = openpyxl.load_workbook(filled_workbook)
    wb["subject"]["A20"] = "subj_2"
    wb["subject"]["B20"] = "S02"
    wb.save(filled_workbook)

    report = validate_workbook(filled_workbook, mini_schema_path)
    assert report.node_counts["subject"][0] == 2
    beyond = [w for w in report.warnings if "provisioned" in w]
    assert len(beyond) == 1
    assert "'subject'" in beyond[0]


def test_renamed_sheet_with_data_is_an_error(filled_workbook, mini_schema_path):
    """A renamed sheet full of data must fail validation, not warn.

    Input: the filled 'sample' sheet renamed to 'my samples'. The reader can
    no longer find the sheet, so its records are never checked — reporting
    "All good" would be a lie. Expected: a missing_sheet finding naming both
    the expected sheet and the unrecognised one, and report.ok is False.
    """
    wb = openpyxl.load_workbook(filled_workbook)
    wb["sample"].title = "my samples"
    wb.save(filled_workbook)

    report = validate_workbook(filled_workbook, mini_schema_path)
    assert not report.ok
    findings = [f for f in report.findings if f.validator == "missing_sheet"]
    assert len(findings) == 1
    assert findings[0].node == "sample"
    assert "my samples" in findings[0].message


def test_deleted_empty_sheet_stays_a_warning(mini_bundle, mini_schema_path, tmp_path):
    """Deleting an unused sheet is fine — warning only, validation passes.

    Users routinely delete sheets they have no data for. With no unrecognised
    data-bearing sheet in the workbook there is nothing lost, so this must not
    become an error.
    """
    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    out = tmp_path / "deleted.xlsx"
    write_template(spec, out, data_rows=5)
    wb = openpyxl.load_workbook(out)
    del wb["sample"]
    wb.save(out)

    report = validate_workbook(out, mini_schema_path)
    assert report.ok
    assert any("missing" in w for w in report.warnings)


def test_recorded_sheet_names_are_preferred_over_recomputation(filled_workbook, mini_schema_path):
    """The validator finds sheets by the names recorded in _g3mt.

    Sheet names for long node names get order-dependent ~NN suffixes, so
    recomputing them can drift from what the writer actually wrote. Input: the
    'sample' sheet renamed AND the _g3mt node->sheet map updated to match — as
    if the writer had chosen that name. Expected: the records are read via the
    recorded name; no missing-sheet complaint.
    """
    wb = openpyxl.load_workbook(filled_workbook)
    wb["sample"].title = "sample~01"
    meta = wb[META_SHEET]
    for row in meta.iter_rows():
        if row[0].value == "sample" and row[1].value == "sample":
            row[1].value = "sample~01"
    wb.save(filled_workbook)

    report = validate_workbook(filled_workbook, mini_schema_path)
    assert report.ok, [f.message for f in report.findings]
    assert report.node_counts["sample"][0] == 1
    assert not [f for f in report.findings if f.validator == "missing_sheet"]

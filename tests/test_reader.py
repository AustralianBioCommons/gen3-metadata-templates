"""Tests for :mod:`gen3_metadata_templates.workbook.reader`.

The reader's two jobs are (1) coerce raw Excel values toward their schema types
without ever masking a genuine mistake, and (2) remember the exact cell each
value came from so validation can point a user at it. Coercion is tested as a
pure function; the coordinate/record building is tested against a real
generated-then-filled workbook.
"""

from __future__ import annotations

import datetime

import openpyxl
import pytest

from gen3_metadata_templates import build_template_spec, write_template
from gen3_metadata_templates.model import ColumnKind, ColumnSpec
from gen3_metadata_templates.workbook.reader import coerce_cell, read_meta, read_workbook


def _col(data_type="string", kind=ColumnKind.PROPERTY, is_multi=False):
    return ColumnSpec(
        header="h",
        prop_name="p",
        kind=kind,
        data_type=data_type,
        required=False,
        is_multi=is_multi,
    )


# --- coerce_cell: the pure coercion rules ---------------------------------


def test_integer_float_becomes_int():
    """Excel stores whole numbers as floats; an integer column should read int.

    Without this, ``42`` would arrive as ``42.0`` and fail integer validation
    even though the user typed a valid whole number.
    """
    assert coerce_cell(42.0, _col("integer")) == 42
    assert isinstance(coerce_cell(42.0, _col("integer")), int)


def test_uncoercible_integer_passes_through_unchanged():
    """A non-numeric value in an integer column is left as-is.

    The reader must not hide the error — passing ``"ten"`` straight through lets
    the validator report a clear type error at that cell.
    """
    assert coerce_cell("ten", _col("integer")) == "ten"


def test_boolean_words_become_bool():
    """Human spellings of true/false map to real booleans."""
    assert coerce_cell("TRUE", _col("boolean")) is True
    assert coerce_cell("no", _col("boolean")) is False


def test_number_in_string_column_is_clean_text():
    """A number typed in a string column becomes tidy text, not '2023.0'."""
    assert coerce_cell(2023.0, _col("string")) == "2023"


def test_datetime_becomes_iso_string():
    """Date cells are serialised to ISO 8601 strings for schema validation."""
    value = datetime.datetime(2024, 1, 31, 9, 0, 0)
    assert coerce_cell(value, _col("string")) == "2024-01-31T09:00:00"


def test_blank_cell_is_none():
    """Whitespace-only and empty cells read as None (i.e. not provided)."""
    assert coerce_cell("   ", _col("string")) is None
    assert coerce_cell(None, _col("string")) is None


def test_array_cell_splits_on_separator():
    """A ';'-separated cell becomes a list of trimmed values."""
    col = _col("array", is_multi=True)
    assert coerce_cell("a; b ;c", col) == ["a", "b", "c"]


def test_link_folds_to_submitter_id_dict():
    """A single foreign key folds to the reference shape the validator expects."""
    col = _col("string", kind=ColumnKind.LINK)
    assert coerce_cell("subj_1", col) == {"submitter_id": "subj_1"}


def test_to_many_link_folds_to_list():
    """A to-many foreign key with a ';'-separated cell folds to a list of refs."""
    col = _col("string", kind=ColumnKind.LINK, is_multi=True)
    assert coerce_cell("a; b", col) == [{"submitter_id": "a"}, {"submitter_id": "b"}]


# --- read_workbook: records + coordinates on a real workbook --------------


@pytest.fixture()
def filled_workbook(mini_bundle, tmp_path):
    """Generate a template, fill one subject and one linked sample, return path+spec."""
    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    out = tmp_path / "filled.xlsx"
    write_template(spec, out, data_rows=20)

    wb = openpyxl.load_workbook(out)
    subj = wb["subject"]
    subj_hdr = {subj.cell(1, c).value: c for c in range(1, subj.max_column + 1)}
    subj.cell(3, subj_hdr["submitter_id"]).value = "subj_1"
    subj.cell(3, subj_hdr["subject_id"]).value = "S1"
    subj.cell(3, subj_hdr["age"]).value = 42

    samp = wb["sample"]
    samp_hdr = {samp.cell(1, c).value: c for c in range(1, samp.max_column + 1)}
    samp.cell(3, samp_hdr["submitter_id"]).value = "samp_1"
    samp.cell(3, samp_hdr["subject.submitter_id"]).value = "subj_1"
    samp.cell(3, samp_hdr["sample_id"]).value = "SAMP1"
    samp.cell(3, samp_hdr["sample_type"]).value = "Blood"
    wb.save(out)
    return out, spec


def test_records_carry_type_and_folded_links(filled_workbook):
    """Each record gets its node ``type`` and folded link references.

    ``validate_list_dict`` requires the ``type`` field, and link validation
    requires the ``{"submitter_id": ...}`` shape, so both must be present after
    reading.
    """
    path, spec = filled_workbook
    parsed = read_workbook(path, spec)
    sample = parsed.records["sample"][0]
    assert sample["type"] == "sample"
    assert sample["subjects"] == {"submitter_id": "subj_1"}


def test_blank_rows_are_skipped(filled_workbook):
    """Only rows with data become records; the empty provisioned rows don't."""
    path, spec = filled_workbook
    parsed = read_workbook(path, spec)
    assert len(parsed.records["subject"]) == 1
    assert len(parsed.records["sample"]) == 1


def test_coordinates_point_at_the_source_cell(filled_workbook):
    """The coordinate map returns the exact A1 cell a value was read from.

    This is the mechanism that turns a validation error into "fix cell C3", so
    it must resolve to the right cell.
    """
    path, spec = filled_workbook
    parsed = read_workbook(path, spec)
    ref = parsed.coord("subject", 0, "age")
    assert ref is not None
    assert ref.sheet == "subject"
    assert ref.row == 3


def test_read_meta_recovers_target_and_path(filled_workbook):
    """The metadata sheet is read back into a usable dict for validate."""
    path, _ = filled_workbook
    meta = read_meta(path)
    assert meta["target_node"] == "sample"
    assert meta["node_order"] == "subject,visit,sample"
    assert meta["node_sheets"]["subject"] == "subject"


def _colspec(**overrides):
    """A ColumnSpec with sensible defaults, for coercion tests."""
    from gen3_metadata_templates.model import ColumnKind, ColumnSpec

    base = dict(
        header="x",
        prop_name="x",
        kind=ColumnKind.PROPERTY,
        data_type="string",
        required=False,
    )
    base.update(overrides)
    return ColumnSpec(**base)


def test_midnight_datetime_reads_as_date_only():
    """A date typed into Excel comes back as YYYY-MM-DD, not with T00:00:00.

    openpyxl returns a date-formatted cell as `datetime(2024, 1, 31, 0, 0)`.
    Gen3 dictionaries validate dates with anchored `^\\d{4}-\\d{2}-\\d{2}$`
    patterns, so the old full-isoformat reading ("2024-01-31T00:00:00") failed
    validation for a value the user entered correctly.
    """
    import datetime as dt

    assert coerce_cell(dt.datetime(2024, 1, 31), _colspec()) == "2024-01-31"


def test_true_datetime_keeps_its_time_component():
    """A cell with a real time-of-day still round-trips in full."""
    import datetime as dt

    assert coerce_cell(dt.datetime(2024, 1, 31, 9, 30), _colspec()) == "2024-01-31T09:30:00"


def test_time_value_reads_as_isoformat():
    """A time-formatted cell (openpyxl yields datetime.time) becomes HH:MM:SS."""
    import datetime as dt

    assert coerce_cell(dt.time(9, 30, 5), _colspec()) == "09:30:05"


def test_datetime_in_link_column_is_normalised_and_noted():
    """An ID that Excel turned into a date folds to a clean date string + note.

    The old behaviour produced `str(datetime)` = "2024-01-31 00:00:00", an ID
    that could never match its parent. Now the value normalises like any other
    cell and the conversion is recorded so the reader can warn about it.
    """
    import datetime as dt

    from gen3_metadata_templates.model import ColumnKind

    notes = []
    result = coerce_cell(
        dt.datetime(2024, 1, 31),
        _colspec(header="subject.submitter_id", kind=ColumnKind.LINK, link_target="subject"),
        notes=notes,
    )
    assert result == {"submitter_id": "2024-01-31"}
    assert notes and notes[0][0] == "date_in_link"


def test_integer_array_items_are_coerced_to_integers():
    """An array-of-integer property splits and types each part.

    Input: the cell text "1; 2; 3" in a column whose schema declares
    `items: {type: integer}`. The old reader hardcoded item type to string,
    producing ["1", "2", "3"] which then failed schema validation.
    """
    col = _colspec(data_type="array", is_multi=True, item_type="integer")
    assert coerce_cell("1; 2; 3", col) == [1, 2, 3]


def test_enum_fold_corrects_unambiguous_case_mismatch():
    """'male ' matches enum value 'Male' when only one value can match.

    Excel and hand-typing produce case/whitespace drift constantly. The fold
    corrects it — and records a note so validation can tell the user what was
    matched — because the corrected value is exactly an allowed value; nothing
    invalid slips through.
    """
    notes = []
    col = _colspec(data_type="enum", enum=("Male", "Female", "Unknown"))
    assert coerce_cell("male ", col, notes=notes) == "Male"
    assert notes and notes[0][0] == "enum_fold"


def test_enum_fold_leaves_ambiguous_matches_alone():
    """When two allowed values differ only by case, no fold happens.

    Gen3 enums can legally contain case-variants; guessing between them would
    put words in the submitter's mouth. The raw value passes through so the
    validator flags it instead.
    """
    col = _colspec(data_type="enum", enum=("Unknown", "unknown"))
    assert coerce_cell("UNKNOWN", col) == "UNKNOWN"


def test_numeric_in_text_column_warns_once_per_column(mini_bundle, tmp_path):
    """Three numeric cells in one text column yield one aggregated warning.

    A pasted column converts wholesale, so per-cell warnings would flood a
    5000-row sheet. Input: three subject_id cells holding real numbers (what
    Excel makes of "94.2010"). Expected: exactly one warning naming the
    column, the count, and the first cell.
    """
    import openpyxl

    from gen3_metadata_templates import build_template_spec, write_template
    from gen3_metadata_templates.workbook.reader import read_workbook

    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    out = tmp_path / "numeric_ids.xlsx"
    write_template(spec, out, data_rows=10)
    wb = openpyxl.load_workbook(out)
    for i, value in enumerate((94.201, 51.2005, 8.2003), start=3):
        wb["subject"][f"A{i}"] = f"subj_{i}"
        wb["subject"][f"B{i}"] = value  # subject_id: numbers, as a paste would leave them
    wb.save(out)

    parsed = read_workbook(out, spec)
    warnings = [w for w in parsed.warnings if "arrived as numbers" in w]
    assert len(warnings) == 1
    assert "3 value(s)" in warnings[0]
    assert "'subject_id'" in warnings[0]
    assert "subject!B3" in warnings[0]
    # The values themselves still read as their cleaned text.
    assert parsed.records["subject"][0]["subject_id"] == "94.201"

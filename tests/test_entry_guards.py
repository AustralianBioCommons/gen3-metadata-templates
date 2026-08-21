"""Tests for entry-time guards: numeric validation and invalid-value highlighting.

Background: Excel's data validation catches TYPED mistakes (a stop dialog),
but never runs on PASTED cells — pasting even removes the validation itself.
The template therefore layers two guards:

1. data validation on every checkable column, including integer/number columns
   (which historically had none, so typing "d" into an integer column was
   silently accepted until `g3mt validate`), and
2. conditional-format rules that paint invalid values red (amber for unknown
   parent IDs) — these live on the sheet over a fixed range, so they keep
   evaluating values that were pasted in.
"""

from __future__ import annotations

import openpyxl
import pytest

from gen3_metadata_templates import build_template_spec, write_template


@pytest.fixture()
def guarded_workbook(mini_bundle, tmp_path):
    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    out = tmp_path / "guarded.xlsx"
    write_template(spec, out, data_rows=20)
    return out, spec


def _headers(ws) -> dict:
    return {c.value: i + 1 for i, c in enumerate(ws[1]) if c.value}


def _cf_rules_by_column(ws) -> dict:
    """Map column letter -> list of conditional-format formulas on it."""
    out: dict = {}
    for cf in ws.conditional_formatting:
        first = str(cf.sqref).split(":")[0]
        col_letter = "".join(ch for ch in first if ch.isalpha())
        for rule in cf.rules:
            out.setdefault(col_letter, []).extend(rule.formula)
    return out


def test_integer_and_number_columns_get_typed_entry_validation(guarded_workbook):
    """Numeric columns carry whole-number/decimal data validation.

    Input: the subject sheet, whose `age` column is integer-typed. Expected: a
    'whole' validation over its data rows, so typing "d" produces a stop
    dialog instead of silently landing bad data.
    """
    path, _ = guarded_workbook
    wb = openpyxl.load_workbook(path)
    ws = wb["subject"]
    age_col = _headers(ws)["age"]

    kinds = {}
    for dv in ws.data_validations.dataValidation:
        for rng in dv.sqref.ranges:
            for col in range(rng.min_col, rng.max_col + 1):
                kinds[col] = dv.type
    assert kinds.get(age_col) == "whole"


def test_every_guarded_column_has_a_conditional_flag_rule(guarded_workbook):
    """Enum, boolean, link and numeric columns each get a highlight rule.

    The rules are the paste-proof guard: a pasted invalid value can't be
    blocked, but it can be painted. Expected formulas: COUNTIF against the
    enum's backing range, COUNTIF against the parent's ids_ range for links,
    and a numeric check for integer columns.
    """
    path, _ = guarded_workbook
    wb = openpyxl.load_workbook(path)
    ws = wb["sample"]
    heads = _headers(ws)

    rules_by_col = _cf_rules_by_column(ws)

    def letter(header):
        return openpyxl.utils.get_column_letter(heads[header])

    enum_rules = rules_by_col[letter("sample_type")]
    assert any("COUNTIF(enum_sample_sample_type" in f for f in enum_rules)

    link_rules = rules_by_col[letter("subject.submitter_id")]
    assert any("COUNTIF(ids_subject" in f for f in link_rules)

    subj = wb["subject"]
    subj_rules = _cf_rules_by_column(subj)
    age_letter = openpyxl.utils.get_column_letter(_headers(subj)["age"])
    assert any("INT(" in f for f in subj_rules[age_letter])


def test_multi_value_columns_get_no_flag_rule(guarded_workbook):
    """`;`-separated columns are left to the validator.

    No Excel formula can split a multi-value cell, so a highlight rule there
    would only produce false positives. The subject sheet's `aliases` array
    column must carry no conditional-format rule.
    """
    path, _ = guarded_workbook
    wb = openpyxl.load_workbook(path)
    ws = wb["subject"]
    aliases_letter = openpyxl.utils.get_column_letter(_headers(ws)["aliases"])
    assert aliases_letter not in _cf_rules_by_column(ws)


def test_hint_row_carries_paste_proof_column_flag(guarded_workbook):
    """Every guarded column also flags on its LOCKED hint cell (row 2).

    A plain Excel paste splices the pasted cells out of any conditional-format
    rule covering them, so per-cell highlights cannot survive it. The hint
    cell can never be pasted over (it is locked), making its rule the
    paste-proof indicator: it turns red/amber when ANY value below it is
    invalid. Expected: a SUMPRODUCT rule on the row-2 cell of a guarded
    column, scanning that column's whole data range.
    """
    path, _ = guarded_workbook
    wb = openpyxl.load_workbook(path)
    ws = wb["subject"]
    age_letter = openpyxl.utils.get_column_letter(_headers(ws)["age"])

    hint_rules = []
    for cf in ws.conditional_formatting:
        if str(cf.sqref) == f"{age_letter}2":
            for rule in cf.rules:
                hint_rules.extend(rule.formula)
    assert hint_rules, "expected a column-health rule on the hint cell"
    assert any("SUMPRODUCT" in f for f in hint_rules)
    assert any(f"${age_letter}$3:${age_letter}$22" in f for f in hint_rules)


def test_no_conditional_format_formula_contains_an_array_constant(guarded_workbook):
    """CF formulas must never contain `{...}` array constants.

    Excel forbids array constants in conditional-formatting formulas: a file
    containing one triggers the "We found a problem with some content" repair
    prompt on open — exactly the kind of scary dialog that makes a submitter
    distrust the template. This guards every rule on every sheet.
    """
    path, _ = guarded_workbook
    wb = openpyxl.load_workbook(path)
    for ws in wb.worksheets:
        for cf in ws.conditional_formatting:
            for rule in cf.rules:
                for formula in rule.formula:
                    assert "{" not in formula, (ws.title, formula)

"""Pin the column-order contract.

The order of columns on every sheet is a frozen contract consumed by three
parties: the submitter (who reads left to right), the reader (which matches
headers), and downstream bronze ingestion (which stores header positions).
The contract is: ``submitter_id`` first, then EVERY parent-link column
(ordered by the parent sheet's position), then required data properties
(alphabetical), then optional data properties (alphabetical). Nothing in this
module changes behaviour — it exists so any future change to the order is a
deliberate, visible decision rather than an accident.
"""

from __future__ import annotations

import openpyxl

from gen3_metadata_templates import build_template_spec, write_template
from gen3_metadata_templates.model import build_spec_for_nodes
from gen3_metadata_templates.selection import resolve_selection


def test_column_order_is_pk_links_required_optional(mini_bundle):
    """A multi-parent sheet orders columns PK -> links -> required -> optional.

    ``sample`` links to both ``subject`` and ``visit``. Input: the standard
    subject -> visit -> sample template spec. Expected: submitter_id first,
    then BOTH link columns contiguously (no data property between them), then
    required data props alphabetically, then optional ones alphabetically.
    """
    spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
    sample = spec.node_template("sample")
    headers = [c.header for c in sample.columns]
    assert headers == [
        "submitter_id",
        "subject.submitter_id",  # subject is sheet 1, so its link comes first
        "visit.submitter_id",
        "sample_id",  # required, alphabetical
        "sample_type",  # required, alphabetical
        "project_id",  # optional (ubiquitous property), after the required block
    ]


def test_multi_parent_links_ordered_by_parent_sheet_position(mini_bundle):
    """Link columns follow the order their parent sheets appear in the workbook.

    The same ``sample`` node in the same selection must put the
    ``subject.submitter_id`` column before ``visit.submitter_id`` because the
    subject sheet precedes the visit sheet — the submitter fills left to right
    in the same order they filled the sheets.
    """
    selection = resolve_selection(mini_bundle, ["sample"])
    spec = build_spec_for_nodes(
        mini_bundle, selection.nodes, target_nodes=selection.targets, paths={}
    )
    sample = spec.node_template("sample")
    link_headers = [c.header for c in sample.columns if c.link_target]
    parents_in_sheet_order = [n for n in spec.node_order if n in ("subject", "visit")]
    assert link_headers == [f"{p}.submitter_id" for p in parents_in_sheet_order]


def test_duplicate_target_links_get_distinct_suffixed_headers(ambiguous_bundle):
    """Two links to the same parent type produce two distinguishable columns.

    The ``dup`` node links to ``a`` twice (link names ``primary_as`` and
    ``secondary_as``). Both columns must exist, sit together after the PK, and
    carry the ``#<link_name>`` suffix so the reader can tell them apart — a
    bare ``a.submitter_id`` header would be ambiguous.
    """
    spec = build_spec_for_nodes(ambiguous_bundle, ["a", "dup"])
    dup = spec.node_template("dup")
    headers = [c.header for c in dup.columns]
    assert headers[0] == "submitter_id"
    assert headers[1:3] == [
        "a.submitter_id#primary_as",
        "a.submitter_id#secondary_as",
    ]
    assert len(set(headers)) == len(headers)


def test_layout_is_stable_across_regeneration(mini_bundle, tmp_path):
    """Generating the same selection twice yields identical sheet layouts.

    Submitters copy data between workbooks and pipelines cache header
    positions, so the same schema + same selection must always produce the
    same workbook layout. Two independent builds are written and their row-1
    header tuples compared sheet by sheet.
    """
    paths = []
    for i in range(2):
        spec = build_template_spec(mini_bundle, "sample", ["subject", "visit", "sample"])
        out = tmp_path / f"copy_{i}.xlsx"
        write_template(spec, out, data_rows=10)
        paths.append(out)

    layouts = []
    for path in paths:
        wb = openpyxl.load_workbook(path)
        layouts.append(
            {name: tuple(c.value for c in wb[name][1]) for name in ("subject", "visit", "sample")}
        )
    assert layouts[0] == layouts[1]

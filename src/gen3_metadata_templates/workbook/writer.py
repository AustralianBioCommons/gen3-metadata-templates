"""Generate a self-explanatory Excel workbook from a :class:`TemplateSpec`.

Each node becomes a sheet with styled headers, a locked hint row, description
comments, enum dropdowns, and cross-sheet dropdowns for parent links. Two guide
sheets (Instructions, Dictionary) and two hidden sheets (metadata, enum backing
lists) round out the workbook. The writer is the only place that knows the
xlsxwriter API; everything it needs comes from the ColumnSpec model.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional, Union

import xlsxwriter

from gen3_metadata_templates import __version__
from gen3_metadata_templates.constants import (
    DEFAULT_DATA_ROWS,
    DICTIONARY_SHEET,
    INSTRUCTIONS_SHEET,
    LIST_SPLIT_CHAR,
    LISTS_SHEET,
    META_FORMAT,
    META_SHEET,
)
from gen3_metadata_templates.model import (
    ColumnKind,
    ColumnSpec,
    NodeTemplate,
    TemplateSpec,
    layout_fingerprint,
)
from gen3_metadata_templates.workbook.naming import enum_range, named_range

# Sheet protection that keeps the header and hint rows uneditable while letting
# everything a submitter legitimately does work: plain Ctrl+V (which pastes
# formats, so formatting must be allowed), inserting/deleting data rows,
# sorting, and the filter arrows. Column insert/delete stays blocked because
# the reader and downstream ingestion match columns by header position
# conventions. Editing a locked cell (rows 1-2) is still refused.
PROTECT_OPTIONS = {
    "format_cells": True,
    "format_columns": True,
    "format_rows": True,
    "insert_rows": True,
    "delete_rows": True,
    "sort": True,
    "autofilter": True,
    "select_locked_cells": True,
    "select_unlocked_cells": True,
}


def write_template(
    spec: TemplateSpec,
    output_path: Union[str, Path],
    *,
    data_rows: int = DEFAULT_DATA_ROWS,
    protect_headers: bool = True,
) -> None:
    """Write ``spec`` to an .xlsx workbook at ``output_path``.

    :param data_rows: number of blank, unlocked rows provisioned per node sheet.
    :param protect_headers: lock the header and hint rows so they can't be edited.
    """
    workbook = xlsxwriter.Workbook(str(output_path), {"strings_to_numbers": False})
    fmts = _build_formats(workbook)

    _write_instructions(workbook, spec, fmts)

    lists_sheet = workbook.add_worksheet(LISTS_SHEET)
    lists_sheet.hide()
    lists_state = {"col": 0}  # next free column on the lists sheet

    for node_template in spec.nodes:
        _write_node_sheet(
            workbook,
            node_template,
            spec,
            fmts,
            data_rows,
            protect_headers,
            lists_sheet,
            lists_state,
        )

    _write_dictionary(workbook, spec, fmts)
    _write_meta(workbook, spec, fmts, data_rows)

    workbook.close()


def _build_formats(workbook) -> dict:
    """Create the reusable cell formats once."""
    # Indent formats are made on demand and cached, so the fill-order tree uses
    # real Excel indentation (which survives copy/paste and column resizing)
    # rather than leading spaces. Excel's own indent scale stops at 15.
    indent_cache: dict = {}

    def indent(level: int):
        level = max(0, min(int(level), 15))
        if level not in indent_cache:
            indent_cache[level] = workbook.add_format(
                {"indent": level + 1, "text_wrap": True, "valign": "top"}
            )
        return indent_cache[level]

    return {
        "indent": indent,
        "header_required": workbook.add_format(
            {
                "bold": True,
                "font_color": "#FFFFFF",
                "bg_color": "#1F4E78",
                "border": 1,
                "text_wrap": True,
                "valign": "vcenter",
                "locked": True,
            }
        ),
        "header_optional": workbook.add_format(
            {
                "bold": True,
                "font_color": "#1F4E78",
                "bg_color": "#D6DCE4",
                "border": 1,
                "text_wrap": True,
                "valign": "vcenter",
                "locked": True,
            }
        ),
        "hint": workbook.add_format(
            {
                "italic": True,
                "font_size": 9,
                "font_color": "#606060",
                "bg_color": "#F2F2F2",
                "border": 1,
                "locked": True,
            }
        ),
        "data_text": workbook.add_format({"num_format": "@", "locked": False}),
        "data_general": workbook.add_format({"locked": False}),
        # Conditional-format fills for live invalid-value highlighting. Excel
        # never runs data validation on pasted cells, but conditional formats
        # DO evaluate them — this is what makes a pasted bad value visible.
        "cf_invalid": workbook.add_format({"bg_color": "#FFC7CE", "font_color": "#9C0006"}),
        "cf_unknown_link": workbook.add_format({"bg_color": "#FFEB9C", "font_color": "#9C6500"}),
        "title": workbook.add_format({"bold": True, "font_size": 16}),
        "subtitle": workbook.add_format({"bold": True, "font_size": 12, "font_color": "#1F4E78"}),
        "wrap": workbook.add_format({"text_wrap": True, "valign": "top"}),
        "meta_key": workbook.add_format({"bold": True}),
        "dict_header": workbook.add_format(
            {"bold": True, "font_color": "#FFFFFF", "bg_color": "#1F4E78", "border": 1}
        ),
        "dict_cell": workbook.add_format({"border": 1, "text_wrap": True, "valign": "top"}),
    }


def _hint_text(col: ColumnSpec) -> str:
    """The short type/requirement hint shown under a header."""
    requirement = "required" if col.required else "optional"
    if col.kind is ColumnKind.LINK:
        base = f"link to '{col.link_target}'"
        if col.is_multi:
            base += f'; separate multiple with "{LIST_SPLIT_CHAR}"'
        return f"{base} — {requirement}"
    if col.data_type == "enum":
        return f"pick from list — {requirement}"
    if col.is_multi:
        return f'list, separate with "{LIST_SPLIT_CHAR}" — {requirement}'
    return f"{col.data_type} — {requirement}"


def _comment_text(col: ColumnSpec, spec: TemplateSpec) -> str:
    """The hover comment attached to a header cell."""
    lines: List[str] = []
    if col.description:
        lines.append(col.description)
    lines.append(f"Type: {col.data_type}")
    lines.append("Required" if col.required else "Optional")
    if col.kind is ColumnKind.LINK:
        sheet = _sheet_for_node(spec, col.link_target)
        lines.append(f"Enter a submitter_id from the '{sheet}' sheet.")
    if col.enum:
        lines.append("Allowed: " + ", ".join(col.enum))
    return "\n".join(lines)


def _sheet_for_node(spec: TemplateSpec, node: Optional[str]) -> str:
    nt = spec.node_template(node) if node else None
    return nt.sheet_name if nt else (node or "")


def _write_node_sheet(
    workbook,
    node_template: NodeTemplate,
    spec: TemplateSpec,
    fmts: dict,
    data_rows: int,
    protect_headers: bool,
    lists_sheet,
    lists_state: dict,
) -> None:
    sheet = workbook.add_worksheet(node_template.sheet_name)
    first_data_row = 2  # 0-indexed row 2 == Excel row 3
    last_data_row = first_data_row + data_rows - 1
    dropdown_kinds = expected_dropdown_columns(node_template, spec)

    for col_idx, col in enumerate(node_template.columns):
        header_fmt = fmts["header_required"] if col.required else fmts["header_optional"]
        sheet.write(0, col_idx, col.header, header_fmt)
        sheet.write(1, col_idx, _hint_text(col), fmts["hint"])
        sheet.write_comment(0, col_idx, _comment_text(col, spec), {"x_scale": 2.2, "y_scale": 1.6})

        # Column width + default (unlocked) data format so submitters can type.
        width = min(max(len(col.header) + 2, 14), 40)
        data_fmt = (
            fmts["data_general"] if col.data_type in ("integer", "number") else fmts["data_text"]
        )
        sheet.set_column(col_idx, col_idx, width, data_fmt)

        _apply_validation(
            workbook,
            sheet,
            col,
            col_idx,
            first_data_row,
            last_data_row,
            spec,
            lists_sheet,
            lists_state,
            node_template.node,
            dropdown_kinds.get(col.header),
        )
        _apply_conditional_flags(
            sheet,
            col,
            col_idx,
            first_data_row,
            last_data_row,
            node_template.node,
            dropdown_kinds.get(col.header),
            fmts,
        )

    # A workbook-scoped name pointing at this sheet's submitter_id column, so
    # child sheets can build cross-sheet dropdowns from it.
    pk_end = first_data_row + data_rows
    workbook.define_name(
        named_range(node_template.node),
        f"='{node_template.sheet_name}'!$A${first_data_row + 1}:$A${pk_end}",
    )

    sheet.freeze_panes(2, 1)
    sheet.autofilter(0, 0, 0, max(len(node_template.columns) - 1, 0))
    if protect_headers:
        sheet.protect(options=PROTECT_OPTIONS)


def expected_dropdown_columns(node_template: NodeTemplate, spec: TemplateSpec) -> dict:
    """Which columns of a sheet get an entry-time Excel validation, and its kind.

    Returns ``{header: "link" | "boolean" | "enum" | "integer" | "number"}``.
    Link/boolean/enum kinds are dropdowns; integer/number kinds are typed-entry
    checks. This is the single decision point shared by the writer (which
    attaches the validations) and the validate-time structure check (which
    warns when they have been stripped, usually by pasting) — so the two can
    never drift.
    """
    expected: dict = {}
    for col in node_template.columns:
        if col.kind is ColumnKind.LINK:
            # Only single-valued links whose parent sheet is in the workbook.
            if not col.is_multi and spec.node_template(col.link_target) is not None:
                expected[col.header] = "link"
        elif col.data_type == "boolean":
            expected[col.header] = "boolean"
        elif col.enum and not col.is_multi:
            expected[col.header] = "enum"
        elif col.data_type in ("integer", "number"):
            expected[col.header] = col.data_type
    return expected


def _apply_validation(
    workbook,
    sheet,
    col: ColumnSpec,
    col_idx: int,
    first_row: int,
    last_row: int,
    spec: TemplateSpec,
    lists_sheet,
    lists_state: dict,
    node: str,
    dropdown_kind: Optional[str],
) -> None:
    """Attach an Excel dropdown to a column where it makes sense."""
    # Foreign-key column -> pick from the parent sheet's submitter_id column.
    if dropdown_kind == "link":
        parent_sheet = _sheet_for_node(spec, col.link_target)
        sheet.data_validation(
            first_row,
            col_idx,
            last_row,
            col_idx,
            {
                "validate": "list",
                "source": f"={named_range(col.link_target)}",
                "error_type": "warning",
                "error_title": "Unknown ID",
                "error_message": (
                    f"Pick a submitter_id from the '{parent_sheet}' sheet, or type "
                    f"it if you will add that row later."
                ),
            },
        )
        return

    # Boolean -> TRUE/FALSE.
    if dropdown_kind == "boolean":
        sheet.data_validation(
            first_row,
            col_idx,
            last_row,
            col_idx,
            {
                "validate": "list",
                "source": ["TRUE", "FALSE"],
            },
        )
        return

    # Enum (single value only) -> dropdown of allowed values. Always backed by
    # a range on the hidden lists sheet: it sidesteps Excel's 255-character
    # inline-list cap, and gives the conditional-format guard a range to
    # COUNTIF against.
    if dropdown_kind == "enum":
        source = _write_enum_list(lists_sheet, lists_state, workbook, col, node)
        sheet.data_validation(
            first_row,
            col_idx,
            last_row,
            col_idx,
            {
                "validate": "list",
                "source": source,
                "error_type": "stop",
                "error_title": "Not an allowed value",
                "error_message": "Choose one of the values from the dropdown.",
            },
        )
        return

    # Numeric columns -> typed-entry checks (wide bounds; the point is the
    # type, not a range — schema ranges are enforced at validate time).
    if dropdown_kind == "integer":
        sheet.data_validation(
            first_row,
            col_idx,
            last_row,
            col_idx,
            {
                "validate": "integer",
                "criteria": "between",
                "minimum": -999999999999999,
                "maximum": 999999999999999,
                "error_type": "stop",
                "error_title": "Not a whole number",
                "error_message": "This column needs a whole number (e.g. 42).",
            },
        )
        return

    if dropdown_kind == "number":
        sheet.data_validation(
            first_row,
            col_idx,
            last_row,
            col_idx,
            {
                "validate": "decimal",
                "criteria": "between",
                "minimum": -1e307,
                "maximum": 1e307,
                "error_type": "stop",
                "error_title": "Not a number",
                "error_message": "This column needs a number (e.g. 3.14).",
            },
        )


def _apply_conditional_flags(
    sheet,
    col: ColumnSpec,
    col_idx: int,
    first_row: int,
    last_row: int,
    node: str,
    dropdown_kind: Optional[str],
    fmts: dict,
) -> None:
    """Paint invalid values red (and unknown parent IDs amber) as they appear.

    Excel never runs data validation on pasted cells — pasting even replaces
    the validation itself — but conditional-format rules live on the SHEET
    over a fixed range, so they keep evaluating pasted values. This is the
    guard that makes a pasted bad value visible immediately instead of only at
    ``g3mt validate`` time. Multi-value (``;``-separated) columns are skipped:
    no Excel formula can split them, so the validator remains their only check.
    """
    letter = _col_letter(col_idx)
    cell = f"${letter}{first_row + 1}"  # anchored column, relative row
    formula = _invalid_formula(cell, col, node, dropdown_kind)
    if formula is None:
        return
    fmt = fmts["cf_unknown_link"] if dropdown_kind == "link" else fmts["cf_invalid"]

    # Per-cell highlighting: works for typed values and Paste Special -> Values.
    # A PLAIN paste splices the pasted cells out of this rule's range (Excel
    # replaces their conditional formatting with the source's), which is why
    # the hint-row flag below exists.
    sheet.conditional_format(
        first_row,
        col_idx,
        last_row,
        col_idx,
        {"type": "formula", "criteria": formula, "format": fmt},
    )

    # Column-health flag on the HINT cell (row 2). That cell is locked, so no
    # paste can ever touch it — its rule cannot be spliced away — making it the
    # paste-proof indicator: it lights up when ANY value below is invalid.
    rng = f"${letter}${first_row + 1}:${letter}${last_row + 1}"
    health = _column_health_formula(rng, col, node, dropdown_kind)
    sheet.conditional_format(
        1,
        col_idx,
        1,
        col_idx,
        {"type": "formula", "criteria": health, "format": fmt},
    )


def _invalid_formula(cell: str, col: ColumnSpec, node: str, kind: Optional[str]) -> Optional[str]:
    """The per-cell "this value is invalid" formula for one guarded column.

    Acceptance mirrors what the reader coerces: booleans accept TRUE/FALSE and
    the text spellings true/false/yes/no in any case; numeric checks coerce
    numeric text with ``--`` but flag logicals (a pasted boolean FALSE is 0 to
    Excel arithmetic, which must not pass as an integer).
    """
    if kind == "link":
        return f'=AND({cell}<>"",COUNTIF({named_range(col.link_target)},{cell})=0)'
    if kind == "enum":
        return f'=AND({cell}<>"",COUNTIF({enum_range(node, col.prop_name)},{cell})=0)'
    if kind == "boolean":
        # No array constants: Excel forbids them in conditional-formatting
        # formulas and "repairs" (mangles) any file that contains one.
        text = f'LOWER({cell}&"")'
        accepted = "+".join(f'({text}="{w}")' for w in ("true", "false", "yes", "no"))
        return f'=AND({cell}<>"",({accepted})=0)'
    if kind == "integer":
        return f'=AND({cell}<>"",OR(ISLOGICAL({cell}),IFERROR(INT(--{cell})<>--{cell},TRUE)))'
    if kind == "number":
        return f'=AND({cell}<>"",OR(ISLOGICAL({cell}),ISERROR(--{cell})))'
    return None


def _column_health_formula(rng: str, col: ColumnSpec, node: str, kind: Optional[str]) -> str:
    """An any-invalid-value-below check, evaluated as one array formula.

    SUMPRODUCT keeps every per-cell error contained to its element, so one bad
    cell can't poison the whole check.
    """
    filled = f'--({rng}<>"")'
    if kind == "link":
        bad = f"--(COUNTIF({named_range(col.link_target)},{rng})=0)"
    elif kind == "enum":
        bad = f"--(COUNTIF({enum_range(node, col.prop_name)},{rng})=0)"
    elif kind == "boolean":
        text = f'LOWER({rng}&"")'
        accepted = "+".join(f'({text}="{w}")' for w in ("true", "false", "yes", "no"))
        bad = f"--(({accepted})=0)"
    elif kind == "integer":
        bad = f"--((ISLOGICAL({rng})+IFERROR(INT(--{rng})<>--{rng},TRUE))>0)"
    else:  # number
        bad = f"--((ISLOGICAL({rng})+ISERROR(--{rng}))>0)"
    return f"=SUMPRODUCT({filled},{bad})>0"


def _write_enum_list(lists_sheet, lists_state: dict, workbook, col: ColumnSpec, node: str) -> str:
    """Write a long enum's values down a hidden column and return its range name.

    Excel rejects an inline dropdown list longer than 255 characters, so long
    enums live on a hidden sheet and are referenced by a defined name scoped to
    ``(node, property)``. Defining the same workbook-level name twice makes
    Excel flag the file for repair, so a name is only ever emitted once — a
    repeat request (same node twice in a spec would be a bug elsewhere) just
    reuses the existing backing list.
    """
    name = enum_range(node, col.prop_name)
    named = lists_state.setdefault("named", {})
    if name in named:
        return named[name]

    col_idx = lists_state["col"]
    for row_idx, value in enumerate(col.enum):
        lists_sheet.write(row_idx, col_idx, value)
    letter = _col_letter(col_idx)
    workbook.define_name(name, f"='{LISTS_SHEET}'!${letter}$1:${letter}${len(col.enum)}")
    lists_state["col"] += 1
    named[name] = f"={name}"
    return named[name]


def _col_letter(index: int) -> str:
    """0-indexed column number -> Excel column letter(s)."""
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _fill_order_lines(spec: TemplateSpec, fmts: dict) -> List[tuple]:
    """The opening block of the Instructions sheet: what's here and in what order.

    A single-target template is a straight chain, so a one-line ``a -> b -> c``
    says it best. A multi-target template is a tree — several sheets can hang off
    the same parent and don't depend on each other — so it is drawn indented,
    with a note that same-level sheets are independent and that a sheet you have
    no data for can simply be left empty.
    """
    if not spec.is_multi_target:
        order = " -> ".join(nt.sheet_name for nt in spec.nodes)
        return [
            (f"This workbook was generated for the '{spec.target_node}' node.", fmts["wrap"]),
            (f"Fill the sheets in this order (parents before children): {order}", fmts["wrap"]),
            ("", fmts["wrap"]),
        ]

    scope = f"{len(spec.nodes)} nodes"
    if spec.category:
        scope += f" from the '{spec.category}' category"
    names = ", ".join(nt.sheet_name for nt in spec.nodes)

    lines: List[tuple] = [
        (f"This workbook covers {scope}:", fmts["wrap"]),
        (names, fmts["wrap"]),
        ("", fmts["wrap"]),
        (
            "Fill the sheets in this order — parents before children. Sheets at the "
            "same indent level do not depend on each other and can be filled in any "
            "order.",
            fmts["wrap"],
        ),
        ("", fmts["wrap"]),
    ]
    for nt in spec.nodes:
        level = spec.depth.get(nt.node, 0)
        lines.append((nt.sheet_name, fmts["indent"](level)))
    lines.extend(
        [
            ("", fmts["wrap"]),
            (
                "You do not have to fill in every sheet. Fill the ones that apply to "
                "your data and leave the rest empty — an empty sheet is simply not "
                "submitted.",
                fmts["wrap"],
            ),
            ("", fmts["wrap"]),
        ]
    )
    return lines


def _write_instructions(workbook, spec: TemplateSpec, fmts: dict) -> None:
    sheet = workbook.add_worksheet(INSTRUCTIONS_SHEET)
    sheet.hide_gridlines(2)
    sheet.set_column(0, 0, 100)
    version_text = spec.schema_version or "not declared in the schema"
    lines = [
        ("How to fill in this template", fmts["title"]),
        ("", fmts["wrap"]),
    ]
    lines.extend(_fill_order_lines(spec, fmts))
    lines.extend(
        [
            ("Schema", fmts["subtitle"]),
            (f"Source: {spec.schema_path}", fmts["wrap"]),
            (
                f"Dictionary version: {version_text}. Validate this file against the "
                f"same schema version it was generated from.",
                fmts["wrap"],
            ),
            ("", fmts["wrap"]),
            ("submitter_id", fmts["subtitle"]),
            (
                "On every sheet, 'submitter_id' is your own unique label for each row "
                "(any text you like, but unique within the sheet).",
                fmts["wrap"],
            ),
            ("", fmts["wrap"]),
            ("Linking rows to their parent", fmts["subtitle"]),
            (
                "A column named like 'subject.submitter_id' links this row to a row on "
                "the 'subject' sheet. Type (or pick from the dropdown) the submitter_id "
                "you used on that sheet. To attach several rows to the same parent, "
                "reuse the same submitter_id — that is how one-to-many relationships "
                "are expressed.",
                fmts["wrap"],
            ),
            (
                f"To reference more than one parent in a single cell, separate the "
                f'submitter_ids with "{LIST_SPLIT_CHAR}".',
                fmts["wrap"],
            ),
            ("", fmts["wrap"]),
            ("Required vs optional", fmts["subtitle"]),
            (
                "Dark blue headers are required; light headers are optional. The grey "
                "hint row under each header tells you the type and whether it is required.",
                fmts["wrap"],
            ),
            ("", fmts["wrap"]),
            ("Do not edit the header row or the hint row.", fmts["wrap"]),
            ("", fmts["wrap"]),
            ("When you are done, validate your file with:", fmts["subtitle"]),
            ("    g3mt validate <this_file>.xlsx --schema <schema.json>", fmts["wrap"]),
        ]
    )
    for row_idx, (text, fmt) in enumerate(lines):
        sheet.write(row_idx, 0, text, fmt)


def _write_dictionary(workbook, spec: TemplateSpec, fmts: dict) -> None:
    sheet = workbook.add_worksheet(DICTIONARY_SHEET)
    headers = [
        "Sheet",
        "Node",
        "Column",
        "Type",
        "Required",
        "Description",
        "Allowed values",
        "Links to",
    ]
    widths = [18, 18, 24, 10, 10, 50, 40, 16]
    for col_idx, (head, width) in enumerate(zip(headers, widths)):
        sheet.write(0, col_idx, head, fmts["dict_header"])
        sheet.set_column(col_idx, col_idx, width)

    row_idx = 1
    for nt in spec.nodes:
        for col in nt.columns:
            values = [
                nt.sheet_name,
                nt.node,
                col.header,
                col.data_type,
                "yes" if col.required else "no",
                col.description,
                ", ".join(col.enum) if col.enum else "",
                col.link_target or "",
            ]
            for col_i, value in enumerate(values):
                sheet.write(row_idx, col_i, value, fmts["dict_cell"])
            row_idx += 1

    sheet.freeze_panes(1, 0)
    sheet.autofilter(0, 0, 0, len(headers) - 1)


def _write_meta(workbook, spec: TemplateSpec, fmts: dict, data_rows: int) -> None:
    """Hidden sheet recording how the workbook was generated, so validate can
    recover the schema and the sheets it contains automatically.

    ``target_node`` and ``path`` describe only the primary target and are kept
    so that an older g3mt install can still read a workbook written by this one.
    ``node_order`` is the authoritative list of sheets for anything newer.
    """
    sheet = workbook.add_worksheet(META_SHEET)
    sheet.hide()
    rows = [
        ("g3mt_version", __version__),
        ("schema_file", Path(spec.schema_path).name),
        ("schema_source", spec.schema_path),
        ("schema_version", spec.schema_version or ""),
        ("meta_format", str(META_FORMAT)),
        ("target_node", spec.target_node),
        ("path", ",".join(spec.path)),
        ("target_nodes", ",".join(spec.target_nodes)),
        ("node_order", ",".join(spec.node_order)),
        ("target_paths", json.dumps({t: list(p) for t, p in spec.paths.items()})),
        ("selection_category", spec.category or ""),
        ("data_rows", str(data_rows)),
        # Additive key (meta_format stays 2): lets validate detect a layout
        # that no longer matches the schema even when _dict_version is unchanged.
        ("layout_fingerprint", layout_fingerprint(spec)),
    ]
    for row_idx, (key, value) in enumerate(rows):
        sheet.write(row_idx, 0, key, fmts["meta_key"])
        sheet.write(row_idx, 1, value)

    # Node -> sheet mapping, so the reader never has to reverse a truncation.
    start = len(rows) + 1
    sheet.write(start, 0, "node", fmts["meta_key"])
    sheet.write(start, 1, "sheet", fmts["meta_key"])
    for offset, nt in enumerate(spec.nodes, start=start + 1):
        sheet.write(offset, 0, nt.node)
        sheet.write(offset, 1, nt.sheet_name)

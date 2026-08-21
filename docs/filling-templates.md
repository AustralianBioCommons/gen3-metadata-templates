# Filling in a template

If you've provided study data before, you've probably sent a single
spreadsheet — one row per participant, every piece of information in one place.
A g3mt workbook looks different: it has **several small sheets that refer to
each other**. This page explains why, then walks through filling one in from
the first cell to a validated file. You don't need to know anything about data
models — every step is shown.

The example workbook used throughout this page has four data sheets, arranged
like this:

```
Fill order (parents before children; sheets at the same indent are independent)
  subject
    demographic
    medical_history
    sample
```

Your own workbook will differ — the sheet names and their order come from your
data model. The exact fill order for **your** template is printed on its first
sheet, the **Instructions** tab, so keep that open alongside this page.

## Why several sheets instead of one

Start with the kind of spreadsheet you'd normally send. Two participants; the
first gave two samples, the second gave one:

**The flat spreadsheet you're used to**

| patient | sex    | smoking_status | sample | sample_type |
|---------|--------|----------------|--------|-------------|
| P01     | Male   | never          | S1     | Blood       |
| P01     | Male   | never          | S2     | Tissue      |
| P02     | Female | former         | S3     | Blood       |

It works, but look closely:

- **P01's details are typed twice.** If one row said `never` and the other said
  `current`, which would be right? Every repeated cell is a chance for the
  copies to disagree.
- **Each row mixes different kinds of things** — a person, their history, and a
  sample all share one row. Recording a person with no sample yet, or a second
  measurement, means awkward blanks or yet more repetition.
- **The relationships live only in your head.** Nothing in the file *says* the
  first two rows describe the same person — the cells just happen to match.

A g3mt workbook removes all three problems with one rule:

**One sheet per kind of thing, one row per thing.**

- People go on the `subject` sheet — one row per person.
- `sex` goes on the `demographic` sheet.
- `smoking_status` goes on the `medical_history` sheet.
- Samples go on the `sample` sheet — one row per sample.

Every fact is written exactly once. Rows then point at each other using short
labels (the walkthrough below shows how), which is how the workbook knows that
`S1` and `S2` came from the same person.

Two words are worth learning, because the tool's messages use them. When one
row points at another, the row being pointed at is the **parent** and the
pointing row is the **child**: a sample *belongs to* a subject, so `subject` is
the parent and `sample` is the child. In the fill-order tree above, that's
what the indentation means — every sheet sits under its parent.

You never have to design any of this. The workbook's tabs are already the
right sheets in the right order — your job is just to fill them in, left to
right.

## A quick tour of the workbook

Open your workbook and look at the tab strip along the bottom. For the example
it reads:

`Instructions | subject | demographic | medical_history | sample | Dictionary`

- **Instructions** — read this first. It shows the fill order for your
  specific template and repeats the essential rules.
- **One tab per kind of thing**, arranged parents before children.
- **Dictionary** — a reference listing every column in the workbook: its type,
  whether it's required, its description, and its allowed values. When you're
  unsure what a column wants, look it up here.

There are also two hidden sheets the tool needs when it checks your file
later. **Don't delete any sheet** — leave the ones you don't use empty.

Each data sheet starts out looking like this:

**`subject` sheet, as generated**

| submitter_id | patient_id |
|---|---|
| *string — required* | *string — optional* |
|  |  |

What you're seeing:

| What you'll see | What it means |
|---|---|
| **Dark blue header** (white text) | Required — fill this column for every row you add. |
| **Light blue header** (dark text) | Optional — fill it if you have the data. |
| **Grey italic row 2** | A hint: the column's type and whether it's required. |
| **A dropdown arrow on a cell** | Pick from a list instead of typing. |
| **Hover over a header** | A note pops up with the column's full description. |

Three things to know before you type:

1. **Enter data from row 3 down.** Rows 1 and 2 belong to the template — their
   contents can't be edited, but everything you normally do with data still
   works: paste, format, sort with the filter arrows, insert and delete rows.
2. On every sheet, **column A is `submitter_id`** — your own label for each
   row. The walkthrough explains it in a moment.
3. When a sheet has a parent, **the column right after `submitter_id` is the
   link to it**, and its header names the parent (`subject.submitter_id`
   means "belongs to a row on the `subject` sheet"). A glance at the second
   column tells you where any sheet links to.

!!! note
    You do not have to fill in every sheet. Fill the ones that apply to your
    data and leave the rest empty — an empty sheet is simply not submitted.

### Pasting data in

Pasting a block of values straight into the data area works. Two things are
worth knowing:

- **Paste Special → Values is the tidiest.** A plain paste brings the source's
  formatting with it, which can replace a column's Text formatting and remove
  its dropdown. Nothing is lost silently — validation warns you when a sheet's
  dropdowns have been pasted over, and your values are still fully checked —
  but Paste Special keeps the template pristine.
- **Watch the hint row for red or amber.** Excel can't *block* a paste with
  bad values, and a plain paste even strips the per-cell highlighting from the
  pasted cells — so the tell-tale that always works is the **hint cell at the
  top of the column** (row 2): it turns red when any value below it is
  invalid, amber when a parent ID doesn't match the parent sheet yet. Typed
  values (and Paste Special → Values) additionally highlight the exact cell.
  To pinpoint flagged rows, run `g3mt validate --annotate checked.xlsx`.
- **Watch what Excel did to your source data.** If the values were ever in a
  General-formatted cell, Excel may already have turned IDs like `94.2010`
  into numbers (dropping the trailing zero) or date-like text into real dates.
  Validation flags the columns where that happened.

## Walkthrough: two participants, start to finish

Let's move the flat spreadsheet from earlier into the workbook, sheet by
sheet, top of the tree to the bottom. By the end, the same information sits in
four small sheets — each fact written once — and the file validates cleanly.

### Step 1 — `subject`: one row per person

There are two people, so this sheet gets two rows.

The first column, `submitter_id`, is **your own label for each row** — you
make it up. Any text works (`subj_1`, `patient_A`, `P01-x`, …) as long as **no
two rows on the same sheet share one**. You'll type these labels again on
other sheets to say "this row belongs to that person", so keep them short and
memorable.

Don't confuse `submitter_id` with a data column like `patient_id`:
`patient_id` is your study data; `submitter_id` is the label the workbook uses
to connect rows together.

**`subject` sheet**

| submitter_id | patient_id |
|---|---|
| subj_1 | P01 |
| subj_2 | P02 |

### Step 2 — `demographic`: pointing at a parent

The `demographic` sheet holds the `sex` column from the flat spreadsheet. Its
second column is new, though: `subject.submitter_id`. That column asks one
question — **which subject does this row belong to?**

Click a cell in it and the dropdown offers `subj_1` and `subj_2` — the labels
you just made up in Step 1. Pick the right one. That's linking, in its
entirety: writing a parent's label in a child's row.

**`demographic` sheet**

| submitter_id | subject.submitter_id | sex |
|---|---|---|
| demo_1 | subj_1 | Male |
| demo_2 | subj_2 | Female |

Notice `demo_1` and `demo_2`: every sheet needs its own unique `submitter_id`
for every row, even when the row's main job is pointing at a parent.

### Step 3 — `medical_history`: sheets at the same level

`medical_history` works exactly like `demographic`: label each row, point it
at its subject, fill in the data — here, `smoking_status`.

**`medical_history` sheet**

| submitter_id | subject.submitter_id | smoking_status |
|---|---|---|
| mh_1 | subj_1 | never |
| mh_2 | subj_2 | former |

In the fill-order tree, `demographic`, `medical_history`, and `sample` all sit
at the same indent under `subject`. Sheets at the same indent don't depend on
each other — fill them in any order, and if your study collected nothing for
one of them, leave it empty.

This is how a wide flat spreadsheet spreads out into the workbook: each group
of related columns becomes its own small sheet, and every one of those sheets
points back at the same parent.

### Step 4 — `sample`: several rows, one parent

P01 gave two samples. In the flat spreadsheet, that meant repeating the whole
row. Here it just means two rows on the `sample` sheet that **reuse the same
`subject.submitter_id`**:

**`sample` sheet**

| submitter_id | subject.submitter_id | sample_type |
|---|---|---|
| samp_1 | subj_1 | Blood |
| samp_2 | subj_1 | Tissue |
| samp_3 | subj_2 | Blood |

`subj_1` appearing twice is not a mistake — repeating the parent's label is
exactly how you say "this person gave two samples". There's nothing else to
it. Any number of rows can point at the same parent.

### If your workbook has a `visit` or `timepoint` sheet

Many data models put a sheet between the participant and the measurements —
usually called `visit`, `timepoint`, or similar — so measurements can be tied
to *when* they happened. The tree gains one level:

```
  subject
    visit
      demographic
      medical_history
      sample
```

Nothing about the method changes. Visits point at their subject, and the
measurement sheets point at their **visit** (their link column says
`visit.submitter_id` instead of `subject.submitter_id`):

**`visit` sheet**

| submitter_id | subject.submitter_id | visit_label |
|---|---|---|
| visit_1 | subj_1 | baseline |
| visit_2 | subj_1 | year_2 |

**`demographic` sheet**

| submitter_id | visit.submitter_id | sex |
|---|---|---|
| demo_1 | visit_1 | Male |

You never repeat the patient on a measurement sheet — the chain
`demo_1 → visit_1 → subj_1` already says whose data it is. Check the
Instructions tab to see which arrangement your workbook uses.

### Step 5 — save and check your work

Save the file, keeping it as `.xlsx`, and let the tool check it:

```bash
g3mt validate my_template.xlsx --schema schema.json
```

```
╭───────────────────────────────────────────────────────╮
│ All good — validated 9 record(s), no problems found.  │
╰───────────────────────────────────────────────────────╯
```

Mistakes are fine — this step exists to catch them. Suppose you'd typed
`subj_9` instead of `subj_2` on the `sample` sheet. Validation names the exact
cell and explains the problem in plain language:

```
Sheet: sample
 Cell   Column                 Problem
 B5     subject.submitter_id   'subj_9' doesn't match any submitter_id on the
                               'subject' sheet. Check for typos, or add that
                               row first.
```

Fix the cell, run the command again, and repeat until you see "All good". For
a big workbook, add `--annotate checked.xlsx` to get a copy of your file with
every problem cell highlighted and commented — see
[Getting a highlighted copy](validating.md#getting-a-highlighted-copy).

## Deeper chains: assays and files

Templates for laboratory or file metadata add levels *below* `sample` — an
assay points at a sample, and a data file points at the assay:

```
  subject
    sample
      sequencing_assay
        sequencing_file
```

The method never changes, however deep the tree goes: **every sheet points at
its parent** through its `<parent>.submitter_id` column, and the Instructions
tab shows the whole chain for your workbook. See
[Generating templates](generating-templates.md) for how these templates are
made.

## What if…

### …one cell needs to point at several parents?

Some links allow a single record to reference **more than one** parent — a
pooled sample made from three subjects, say. Where the schema permits it, put
several labels in the one cell, separated by a semicolon (`;`):

**`sample` sheet**

| submitter_id | subject.submitter_id |
|---|---|
| pool_1 | subj_1; subj_2; subj_3 |

The hint row tells you when a column accepts multiple values. (These columns
have no dropdown, since a dropdown can only pick one value.)

### …a cell needs several values (not a link)?

Same rule. When the hint row says a column is a list, separate the values
with `;`:

| submitter_id | aliases |
|---|---|
| subj_1 | S1; S-01; SUBJ0001 |

### …I don't have a value for a cell?

If the column is optional (light header), leave the cell blank. If it's
required (dark header), validation will name the exact cell — nothing goes
missing silently.

### …I want to link to a parent row I haven't typed yet?

Allowed. The dropdown only lists parents you've already entered, but it's a
convenience, not a lock — type the label now and add the parent row before you
validate. See [Troubleshooting](troubleshooting.md#filling-in).

### …I run out of blank rows?

Templates come with 5000 ready-to-fill rows per sheet. If you need more,
regenerate with a larger `--rows` value — see
[Generating templates](generating-templates.md#other-options).

### …my workbook has sheets I have no data for?

Leave them empty. A category template includes every node of that kind, and
few studies use them all — an empty sheet is simply not submitted.

## Quick reference

The golden rules:

1. **Fill the sheets in order**, left tab to right — parents before children.
2. **Give every row a unique `submitter_id`** on its own sheet.
3. **Link a child to its parent** by putting the parent's `submitter_id` in
   the `parent.submitter_id` column. Reuse the same parent label to attach
   several rows to one parent.
4. **Separate multiple values with `;`** where the hint row allows it.
5. **Don't edit the header row (row 1) or the hint row (row 2).** Type your
   data from row 3 down.

What each hint-row type means:

| Hint row says | What to enter |
|---|---|
| `string — …` | Any text. |
| `integer — …` | A whole number, e.g. `42`. |
| `number — …` | A number, decimals allowed, e.g. `3.14`. |
| `boolean — …` | `TRUE` or `FALSE` (use the dropdown). |
| `pick from list — …` | One of the dropdown values. |
| `list, separate with ";" — …` | One or more values separated by `;`. |
| `link to 'subject' — …` | A `submitter_id` from the `subject` sheet. |
| a date | An ISO date, e.g. `2024-01-31`. |

## Next

- [Validating](validating.md) — every check that runs, and the highlighted
  `--annotate` copy.
- [Generating templates](generating-templates.md) — the anatomy of a workbook
  and every generation option.
- [Troubleshooting](troubleshooting.md) — when Excel or the workbook does
  something odd.

# Audit log and Excel reports (plan, not built yet)

Two changes for a later step. Neither is built in v5.

## 1. Audit log page, made easy for non-technical users

Today the audit log is a flat list of technical events. The page should read like a clear history that a finance manager can search and hand to an auditor.

### What the page shows

- **One plain search box.** It matches an invoice number, a supplier name or a person's name. No field pickers, no query syntax. Arabic and English text both work.
- **Date chips:** Today, 7 days, 30 days, Custom. Custom opens a date range picker (from and to). The chosen period is shown in words ("5 to 12 Dec 2026") next to the chips.
- **Event chips** (several can be on at once; none on means all events):
  - Approvals
  - Rejections
  - Edits
  - Rule changes
  - Vendor changes
  - Copilot
  - System
- **Group by** control: None, Day, Person, Event type, Invoice. When a grouping is chosen, rows sit under a group heading with a count, and each group can be folded.
- **Metrics strip for the period** (follows the search, date and event filters):
  - Events
  - Approvals and rejections made by people (people only, not the automatic ones)
  - Rule changes
  - High-risk flags
- **Rows as plain sentences** that link to the invoice, for example "Sara Khan approved invoice INV-1042 from Al Noor Trading, SAR 4,830.00" or "Rule 'VAT total' was changed by Omar (version 14)". The technical event name and raw details are kept in a folded "Details" part of the row, not in the sentence.
- **Export to Excel** exports exactly the filtered view: the same rows in the same order, with the grouping shown as a column. The file name carries the period.

### How it is built

- A new endpoint `GET /api/audit/search` with `q`, `from`, `to`, `kinds` (a list of the chip names) and `group` parameters, returning rows already phrased, plus the metrics. Filtering and the sentence wording live in `desk.py`, not in `api.py`.
- Sentences are produced for English and Arabic on the server from the event type and its fields, so the export and the page say the same thing.
- Event chips map to sets of existing event types in one table (one place to change), tested so that every event type belongs to exactly one chip.
- Reviewers and admins can open the page; viewers see nothing new.
- The export reuses the Excel writer from section 2.

### Tests

- Search by invoice number, supplier (English and Arabic) and person.
- Each date chip and a custom range, including the day boundaries.
- Each event chip, and several together.
- Each grouping.
- The metrics equal the counts of the rows returned.
- The export holds exactly the rows the page shows for the same filters.
- Browser check: the chips, the picker, grouping, the sentence links and the export, in English and Arabic, light and dark, with the accessibility check.

## 2. Runs page: "Download report"

A ready-made Excel workbook for a chosen period, for people who would otherwise copy figures by hand.

### The button

"Download report" on the Runs page, next to the date controls. It uses the period chosen on the page (or asks for one). Reviewers and admins only; viewers do not see the button and the endpoint answers 403.

### The workbook

File name: `invoice-desk-report-<from>-<to>.xlsx` (dates as `YYYY-MM-DD`).

| Sheet | Contents |
|---|---|
| Summary | Counts by outcome; SAR values (total, approved, rejected, waiting); straight-through rate (share decided with no person); average time to decide; top rejection reasons; top failed checks; high-risk flags |
| Invoices | One row per invoice in the period: number, supplier, dates, totals, VAT, outcome, decided by, time to decide, reader used, rules version |
| Exceptions | One row per failed check per invoice: invoice, check, what was found, what was expected, severity, whether it was high risk |
| Audit | The audit events for the same period, as sentences, with time, person and invoice |

### Formatting rules

- Numbers are stored as numbers, never as text. Money cells use a SAR number format (two decimals, thousands separator). Percentages are percent cells. Dates are real dates.
- Header rows are frozen, filters are on, and column widths are set so nothing is cut off or shown as `####`.
- In Arabic the headers and labels are Arabic and the sheets are right-to-left. The Arabic report is produced when the portal language is Arabic.
- No formulas that need recalculation to show a value: the figures are written as values so any viewer shows them.
- The Summary says in one plain line what period and what filter it covers, and that the figures come from this system's own records.

### How it is built

- Server side, in a new module `report.py` (workbook writing, using `openpyxl`, added as a project dependency) called from `desk.py` for the data and from `api.py` for `GET /api/reports/runs.xlsx?from=&to=&lang=`.
- Streaming response with the right content type and a `Content-Disposition` file name.
- The same writer powers the audit log export in section 1.

### Tests

- The endpoint returns a file that `openpyxl` can open; sheet names, frozen panes, filters and column widths are as specified.
- Number cells are numeric and carry the SAR format; dates are dates.
- Summary figures equal the figures computed from the same data by `desk.py`.
- One Exceptions row for each failed check.
- Arabic: headers are Arabic and the sheets are right-to-left.
- File name pattern; an empty period still gives a valid workbook; a bad range is refused.
- Roles: viewer gets 403, reviewer and admin get the file.
- Browser check: the button is shown to reviewers and admins only and the download starts.

## Out of scope

- Scheduled or emailed reports.
- PDF reports.
- Any claim of audit or tax compliance. The workbook is a copy of this system's own records and says so.

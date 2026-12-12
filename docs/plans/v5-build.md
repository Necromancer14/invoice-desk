# v5 Nakheel build, areas 2 to 8

Branch `ui-v5`, one commit per area. The approved spec is the revision 3 mock (`docs/ui/v5-options/mock/`, Nakheel),
with the light on every page (fainter and slower on the review screen, never behind the document or text) and button
motion. Area 1 (design system) is in fb3527b; its motion fix (the light was running but could not be seen) is the commit
after it.

## Area 2: app layout and the Ctrl+K command bar

- Shell: sidebar on the page background (no border), the review screen gets the icon rail (64 px) with search at the top
  and language and theme at the bottom; the page itself never scrolls on review.
- Top bar on every other page: breadcrumb, the command bar button ("Search or jump to…  Ctrl K"), "Sample data" in
  demo mode, language. The demo note moves into that bar as a quiet label.
- Command bar (`web/src/CommandBar.tsx`): Ctrl+K or Cmd+K anywhere, the rail search button, or the top bar button.
  Groups: Jump to (pages, with G then a letter shortcuts), Invoices (waiting runs from `/review/queue`, matched on
  seller, number or file), Actions (Upload, Switch language, Dark or light mode, Reduce motion). Arrow keys move, Enter
  opens, Escape closes and returns focus. It is a dialog with a combobox and listbox (aria-activedescendant).
- Mobile (below 800 px): top bar with logo and search, bottom nav (Home, Review with count, Upload, Runs, More), More
  opens the full menu as a sheet.

## Area 3: the review screen

Three opaque surfaces on the ground with a 12 px gutter: queue card (280 px), document tray, decision panel (420 px).
- Queue: "Waiting" with count, search, filter chips (All, High risk, Over 50,000), two-line rows (seller and amount;
  high-risk dot, number, failed count, age), selected row emerald tint and hairline.
- Document tray: Original / Read as text switch, file name and page count, zoom (fit, 100%), the document fitted to the
  tray width. PDFs are shown as rendered pages (area 4); "Open the original" keeps the file one click away.
- Decision area at the top of the panel, framed: status, seller, position with previous and next; the verdict (one
  sentence from the most important failed check, with Show on invoice); total in Barlow 42 px with subtotal, VAT and
  due on one line; Approve, Reject, Add note (44 px); the note stays hidden until Reject or Add note; shortcuts line.
- Tabs: Checks (failed first, as rows with a severity dot, reason, effect, Show on invoice; passed folded), Copilot
  (the card: suggestion, reasons and context, steps folded, Investigate), Fields (the editable fields and line items),
  Timeline (with vendor and PO and the technical trace).
- Reject needs a note, as today. Keyboard: J, K, A, R (opens the note), Ctrl+K.

Verdict sentences are built in the portal from the failed check's rule type, high risk first, then reject, then review,
with the check's own reason as the fallback. They state what the check found; they never claim more.

## Area 4: click-to-highlight on real files

Built. In the review tray a PDF of up to 12 pages is drawn as page pictures (`GET /runs/{id}/pages/{n}`) so the ring
can sit on the page; longer PDFs and the Runs dialog keep the browser's PDF viewer, with no ring. "Show on invoice"
appears on the verdict and on each failed check that is about one field.

`src/invoice_desk/locate.py` finds where a field's value is printed:
- text invoices: character offsets (UTF-16, as the browser counts) of the value, taken only after its label on a line
  (English or Arabic, e.g. "Total (including VAT):", "الإجمالي شامل الضريبة:") or, without a label, only when the value
  occurs exactly once; amounts, dates (ISO, d/m/y), VAT numbers and IBANs (with or without spaces, Western or Arabic
  digits) are matched as whole tokens;
- UBL XML: the field's anchor in the invoice view, when the XML holds that element;
- PDFs with a text layer (pypdfium2): the same matching on each page's text, then the union of the characters' boxes,
  as fractions of the page (top-left origin), so it survives any zoom;
- photos and PDFs without text: nothing, with the reason ("not located on this image").
Never a guessed box: no label and more than one occurrence means not located.

`GET /runs/{id}/locate` (viewer and up): `{kind, pages, fields: {field: spot | {reason}}, checks: {key: field}}`, the
check to field link from the rule's type and parameters (IBAN check to iban, VAT rate to vat_amount, and so on).
`GET /runs/{id}/pages/{n}` renders a PDF page to PNG (bounded size). The portal draws the gold ring and a label from
the spot, scrolls it into view, and says "Not located on this image" or "Not found on the invoice" otherwise.
Tests: the position mapping for each kind (label preference, ambiguity, Arabic digits and labels, IBAN spacing, UTF-16
offsets, PDF boxes against a generated PDF, textless PDF and image), and the endpoint.

## Area 5: motion

Built. The decided row's slide waits 320 ms after the server has answered; under reduced motion the row goes at
once. The command bar now clears its search in a layout effect (a quick Ctrl+K could reopen it before a deferred
clear ran).

Panel settles in once; the high-risk check pulses once (opacity); Show on invoice draws the gold ring; approved row
shows a short check mark, slides out, the rows below glide up (transform, measured first). Approve and Reject save
immediately as today: no Undo, nothing held in the browser. All of it off under reduced motion, highlight still shown.

## Area 6: mobile

Built. Reject and Approve sit in a bar above the bottom navigation, which keeps the app's pages one tap away; the
navigation now has a fixed 61 px height in both languages so the bar, drawer and sheet line up with it. The Fields and
Timeline tabs stay on wider screens (a phone reviewer can open the invoice in Runs for those).

Review at 390 px: top bar (Queue drawer button with count, position, previous, next), summary (status, seller, total,
verdict), sticky tabs Document, Checks, Copilot, a bottom bar with Reject and Approve; the queue as a drawer from the
start edge. Show on invoice from the Checks tab switches to Document and draws the ring. Dashboard: intro full width,
period and source on their own rows, 2 by 2 tiles, bottom nav. No page overflows sideways.

## Area 7: the other pages and the dashboard

Built. Upload, Runs, Rules, Vendors, Evaluation, Audit and Settings already carried the Nakheel style from area 1
(page title on the ground, opaque panels, quiet tables); a look at each in light and dark found nothing more to change.
The chart palette was run through the dataviz validator in both modes: separation, lightness and contrast pass; the
rejected slot reads gray on purpose (the approved spec asks for a quiet neutral), with the legend, the tooltip and the
day list for screen readers alongside. The series order (emerald, light emerald, amber, neutral) keeps the two that
would be hard to tell apart from touching.

Upload, Runs, Rules, Vendors, Evaluation, Audit, Settings in the Nakheel style (page title on the ground, opaque panels,
quiet tables). Dashboard: greeting, merged tile strip with sparklines that draw in, the headline share, the outcome
chart as clean stacked bars per day (approved automatically emerald, approved by a person a lighter emerald, rejected a
quiet neutral tint, amber only for waiting), welcome card and loading skeleton with their own light.

## Area 8: polish

(a) When the QR check failed because the QR is built wrongly (lengths, tags, base64), the verdict and the copilot
reason say so in the check's own words, in every stack: the rule-based finding carries the detail and the portal shows
it; for the AI copilots the guard attaches the check's detail to any reason resting on the QR check, and the portal
shows that instead of "does not agree with the printed values".
(b) Recovered QR values (lengths that count letters) are shown for text invoices too, in the Fields tab and the run
detail, with the same note as for XML.

Built. (a) `agent.qr_built_wrongly(detail)` tells a QR built wrongly from one that disagrees with the print; the
rule-based `qr_disagrees` finding carries `built_wrongly`, and `guard_proposal` attaches `qr_detail` to an AI reason
resting on such a QR check (both stacks share the guard). The copilot shows "The QR code is not built correctly: ...";
the verdict already used the check's own detail. (b) The portal decodes every QR payload the same way whatever the
file type, so text invoices already showed recovered values; `ui_check.wrongly_built_qr` now proves it for the
Fields tab and the run detail.

## Last steps

`tools/ui_check.py` and `tools/a11y_check.py` updated for the new layout; all checks run (pytest, type check, i18n,
build, ui_check, a11y_check); after screenshots desktop and mobile, English and Arabic, light and dark in
`docs/ui/v5-after/`, plus a short motion clip; report.

Done. Two things found while comparing the shots with the mock were fixed first: the phone review now opens on
the Document tab, and the summary line under the total wraps instead of widening the Arabic phone page. Screenshots
come from `tools/v5_after_shots.py` (40 PNGs); `tools/v5_motion_clip.py` also records `motion-review.webm`.

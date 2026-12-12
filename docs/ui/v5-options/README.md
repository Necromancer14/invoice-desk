# invoice-desk v5: design options (Part A)

Static mocks with sample data, for choosing a direction. Nothing in the app has changed yet.

Start with the three boards. Each shows the review screen, dashboard, mobile screens, command bar, tokens, type and motion notes on one page:

- [board-ledger.png](board-ledger.png)
- [board-harbor.png](board-harbor.png)
- [board-nakheel.png](board-nakheel.png)

The current app, for comparison, is in [current/](current/): dashboard and review, desktop 1440 and mobile 390, English and Arabic.

## The options

| | Ledger | Harbor | Nakheel (showcase, revision 3) |
|---|---|---|---|
| Feel | Warm paper and deep teal ink: a well-kept book of accounts. | Cool slate and deep navy, light numerals on clean white: a private bank statement. | Quiet neutrals, one emerald for action and selection, one deep coral for risk, gold only where the invoice is pointed at: a statement, not a dashboard. |
| Type | IBM Plex Sans + Plex Sans Arabic (already bundled), 600-weight figures, 40 px totals | Neutral grotesk (Segoe UI Variable as a stand-in) + Plex Sans Arabic, light 350-weight figures, 46 px totals | DIN-style condensed figures (Bahnschrift as a stand-in), 42 px totals, 84 px hero; Plex Sans Arabic |
| Depth | Hairlines, almost no shadow | Soft, deep shadows, 14 px corners | Review in three surfaces on a soft emerald-to-sand ground: queue card, document tray, floating panel with a hairline |
| Motion | 150 ms fades | 220 ms ease-out slides | 260 ms with slight overshoot |
| Wow factor | 2 / 5 | 3.5 / 5 | 4.5 / 5 |
| Finance trust | 5 / 5 | 4.5 / 5 | 5 / 5 in light, 4.5 / 5 in dark |

### Nakheel revision 3: what changed

Revision 2 is the base; everything not listed here is unchanged, including the dashboard layout.

- **Calmer light review.** The three panes are now three surfaces on the app background with a 12 px gutter: the queue on a near-white card, the original on a slightly deeper tray, the decision panel white with a 1 px hairline and a soft shadow. More padding in each pane, secondary text half a pixel smaller (12.5 px reasons, 11.5 px meta lines), 8 px between check rows, 4 px between queue rows.
- **Emerald-to-sand ground.** A very soft gradient (`bgFrom` `#E6F0EA` to `bgTo` `#F4EEE2`) on the app background only. It shows in the gutters and behind the icon rail. Text and the document always sit on an opaque surface on the review screen. A faint emerald tint and hairline on the selected queue row, and a faint emerald frame and wash (`decideTint`, `brandLine`) around the decision area.
- **Dark, tinted.** Surfaces move from neutral black to deep emerald-black (`bg` `#06100C`, `surface` `#0C1813`). Control borders are a little lighter so they still pass 3:1.
- **Motion by purpose.**
  - Dashboard, welcome card, empty states and loading: emerald and gold light drifting slowly (38 to 54 s cycles) at 8% opacity, a glow that follows the pointer over tiles, cards and buttons, sparklines that draw in, figures that count up once, skeleton shimmer.
  - Review: no ambient light. The panel settles in once, the high-risk check pulses once, Show on invoice draws the gold ring, rows and buttons get a soft hover glow. Approve draws a short check mark on the row, slides the row out, and the rows below glide up into the gap.
  - Only transform and opacity animate (the high-risk pulse and the row collapse were reworked for this). Ambient light rests while the tab is hidden. Reduced motion, from the device setting or the new Settings switch (remembered per browser), stops drift, shimmer, count-up and slides; the highlight still appears. `tools/v5_mock_shots.py` checks both ways of turning it on and that the review screen carries no ambient light.
- **Added at approval: light on every page, button motion.** The ambient light now drifts behind every page. On the review screen it sits only behind the three opaque panes and shows in the gaps, at 60% of the dashboard's opacity and slower (64 to 88 s cycles); the render script fails if a review pane lets it through. Buttons lift 1.5 px with the pointer glow on hover and press to 0.98; primary buttons (Approve, Upload, Load samples) get one faint sheen per hover, never on a loop. Focus rings sit outside the button and stay visible. All of it is off under reduced motion.
- **Changed in the build (the light was running but could not be seen).** Measured in Chromium and Edge 158: at 8% with a plain centre-to-edge fade and 38 to 54 s cycles, the light changed pixels by at most 2 of 255 levels in 3 seconds, and it began each page at a standstill (ease-in-out starts at zero speed). The peak is now 10% (`ambAlpha`; every text pair still passes, see contrast.md), each light has a firm core, the cycles are 20 to 28 s (32 to 45 s on the review screen) over about a quarter of the screen, and the drift starts mid-cycle. Sidebar items get a soft pointer glow, and chips and the sign-in roles lift like buttons; before this they did nothing on hover. `tools/ui_check.py` now fails if the light is not visible or not moving, and `tools/v5_motion_clip.py` records the proof clip.
- **Changed in the build (the review screen's light sat behind the panes).** With three opaque panes the review screen shows only the rail and 12 px gutters, and the calm light's bright cores fell behind the panes, so none of the visible ground was lit. On that screen the lights are now smaller, placed on the rail and the outer gutter, and drift along the rail (still 0.6 of the strength, 32 to 45 s cycles, never behind the document or text). `ui_check.py` measures the review screen's light on the ground the panes leave.
- **New states for the build:** welcome card (`dashboard-*-welcome-*`), loading (`dashboard-*-loading-*`), empty queue (`review-*-empty-*`) and Settings (`settings-*`), in light and dark, English and Arabic, desktop and mobile.
- **Contrast over light.** Some text on the dashboard (greeting, sidebar) sits on the page, so it can be under the ambient light or the pointer glow. `tools/v5_contrast.py` now checks text, muted text, high-risk text and control borders against the page at the brightest point of each light, in both modes. All pass.

Measured at 1440x900:

| | Revision 2 | Revision 3 |
|---|---|---|
| Decision area | 312 px | 319 px |
| Room for checks, copilot, timeline | 524 px | 503 px |
| Queue rows fully visible | 9 of 9 | 9 of 9 |
| Invoice scale | 112% | 105% (the gutters take about 40 px) |

### Nakheel revision 2: what changed

- **Colour discipline.** Emerald only for Approve, the primary button and selection. The pink is gone; deep coral (`#B2361F` light, `#FF8F72` dark) is the one high-risk colour everywhere. Needs review, sends to review and severity are now a small dot and muted text, not pills. Gold appears only as the highlight on the invoice.
- **Verdict first.** The right panel opens with one plain sentence built from the most important failed check: "The bank account on this invoice is not the one in the vendor master. Verify it with the vendor before paying." Its Show on invoice link draws the highlight.
- **Compact decision.** 42 px total with subtotal, VAT and due date on one line; 44 px Approve, Reject and Add note; the note stays hidden until Reject or Add note; shortcuts on one line. The top bar on this screen moved into the rail (search with Ctrl+K at the top, language at the bottom).
- **Calmer hierarchy.** Page-coloured chrome with no borders, one floating panel, checks as rows instead of cards, copilot and fields without boxes. One focal point per pane: the selected row, the paper, the verdict.
- **Larger document, tighter queue.** The original scales to fit its pane (112% at 1440 wide) instead of sitting in a grey margin. Queue rows are two lines, so all 9 sample invoices show.
- **Light mode is the default** on the board, the video and the extra states; both modes are rendered.
- **Dashboard.** Neutral sparklines, bars and chart, with amber kept for what waits; the four tiles merged into one strip.

Measured at 1440x900 by `tools/v5_mock_shots.py`:

| | Revision 1 (same layout as Ledger) | Revision 2 |
|---|---|---|
| Decision area | about 383 px | 312 px |
| Room for checks, copilot, timeline | about 425 px | 524 px (+23%) |
| Queue rows fully visible | 6 of 6 | 9 of 9 |
| Invoice scale | 100% with grey margin | 112%, edge to edge |

The tab area grew by about a quarter, not double. Doubling it would need about 850 px, more than the whole panel. What remains above the tabs is the verdict (about 80 px), the total line, the buttons and the shortcut line. Collapsing the verdict to one line until opened would gain about 40 px more, but I think it would hide the most useful sentence on the screen. Nakheel's extra states (`review-mobile-checks-*`, `review-mobile-drawer-*`, `review-desktop-total-*`, `dashboard-desktop-cmdk-*`) are rendered in light and dark.

Key tokens (light / dark) are in [tokens.json](tokens.json). Every text and control pair the screens use passes WCAG 2.2 AA in both modes (4.5:1 for text, 3:1 for borders, focus rings and fills); the computed figures are in [contrast.md](contrast.md).

## What all three share

- **Review, desktop:** a full-height shell; the page never scrolls. The queue, the original and the right panel each scroll on their own. The decision area (status, total, note, Approve, Reject, shortcuts) is fixed at the top of the right panel; checks, copilot, fields and timeline scroll beneath it. The sidebar shrinks to an icon rail on this screen to give the original room.
- **Signature moment:** click a failed check and the original scrolls to the exact place (IBAN line, total, QR code, PO number), draws a ring around it and labels it with the check's name. See `review-desktop-*` (IBAN) and `review-desktop-total-*` (total).
- **Review, mobile:** tabs (Document, Checks, Copilot), a sticky bottom bar with Reject and Approve, and the queue as a drawer from the start edge.
- **Dashboard, mobile:** intro text at full width, period and source buttons on their own full-width rows, a 2 by 2 tile grid, and a bottom nav with the review count.
- **Command bar (Ctrl+K):** jump to a page, an invoice or an action. See `dashboard-desktop-cmdk-*`.
- **Glass:** only on the command bar backdrop and the mobile bottom bars. Text always sits on an opaque surface.
- **Motion:** shown in each option's `motion.webm`. Panels slide in, figures count up once, each failed check pulses once, an approved row slides out of the queue with Undo. With reduced motion everything is instant and the highlight still appears.

## Files

`<option>/<screen>-<device>-<mode>-<lang>.png` for `review` and `dashboard`, `desktop` and `mobile`, `light` and `dark`, `en` and `ar`; plus `review-mobile-checks-*`, `review-mobile-drawer-*`, `review-desktop-total-*`, `dashboard-desktop-cmdk-*` and `motion.webm`. Nakheel also has `dashboard-*-welcome-*`, `dashboard-*-loading-*`, `review-*-empty-*` and `settings-*`. Its `motion.webm` shows the dashboard (count-up, sparklines, pointer glow), the welcome card, then the review screen.

## Fonts

The mocks used Bahnschrift, which is on Windows only, as a stand-in for figures. The built app bundles open-licence fonts instead, all self-hosted in `web/public/fonts` with their licence files. No CDN is used.

| Font | Used for | Licence | Files | Source |
|---|---|---|---|---|
| Barlow Condensed 500, 600, 700 (Latin) | figures: amounts, counts, totals | SIL Open Font License 1.1 (`Barlow-OFL.txt`) | `barlow-condensed-latin-*-normal.woff2` | Google Fonts |
| IBM Plex Sans Arabic 400 to 700 | Arabic text | SIL Open Font License 1.1 (`IBM-Plex-OFL.txt`) | `ibm-plex-sans-arabic-arabic-*-normal.woff2` (already in the app) | IBM Plex |
| IBM Plex Sans, variable weight | Latin text | SIL Open Font License 1.1 (`IBM-Plex-OFL.txt`) | `ibm-plex-sans-latin-wght-normal.woff2` (already in the app) | IBM Plex |

Nakheel never used the Segoe UI stand-in, so no separate UI face (such as Inter) was added.

## Rebuilding

```bash
py tools/v5_contrast.py                 # checks contrast, writes contrast.md and mock/tokens.css
py tools/v5_mock_shots.py               # renders every PNG, motion.webm and the boards (no server needed); --only=nakheel for one option
py tools/v5_current_shots.py            # needs the app on port 8000; screenshots of the current app
```

`v5_mock_shots.py` fails if a desktop page scrolls, a mobile page overflows, a page logs an error, reduced motion leaves anything moving, or the review screen carries ambient light.

To explore a mock by hand, run `py -m http.server 8123` from the repo root and open http://127.0.0.1:8123/docs/ui/v5-options/mock/?opt=nakheel&mode=dark&screen=review&state=hl:iban . Click a check, press Ctrl+K, or press A to approve. Revision 3 adds `screen=settings`, `state=welcome`, `state=loading` (dashboard), `state=empty` (review) and `motion=reduce`.

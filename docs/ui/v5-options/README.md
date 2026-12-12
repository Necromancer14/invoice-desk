# invoice-desk v5: design options (Part A)

Static mocks with sample data, for choosing a direction. Nothing in the app has changed yet.

Start with the three boards. Each shows the review screen, dashboard, mobile screens, command bar, tokens, type and motion notes on one page:

- [board-ledger.png](board-ledger.png)
- [board-harbor.png](board-harbor.png)
- [board-nakheel.png](board-nakheel.png)

The current app, for comparison, is in [current/](current/): dashboard and review, desktop 1440 and mobile 390, English and Arabic.

## The options

| | Ledger | Harbor | Nakheel (showcase) |
|---|---|---|---|
| Feel | Warm paper and deep teal ink: a well-kept book of accounts. | Cool slate and deep navy, light numerals on clean white: a private bank statement. | Night ink, emerald light and a thin line of date-palm gold: premium and fast, figures still read like a statement. |
| Type | IBM Plex Sans + Plex Sans Arabic (already bundled), 600-weight figures, 40 px totals | Neutral grotesk (Segoe UI Variable as a stand-in) + Plex Sans Arabic, light 350-weight figures, 46 px totals | DIN-style condensed figures (Bahnschrift as a stand-in), 54 px totals, 84 px hero; Plex Sans Arabic 700 headings |
| Depth | Hairlines, almost no shadow | Soft, deep shadows, 14 px corners | Four layered dark surfaces, inner highlights, gold hairline, glow under Approve |
| Motion | 150 ms fades | 220 ms ease-out slides | 260 ms with slight overshoot |
| Wow factor | 2 / 5 | 3.5 / 5 | 4.5 / 5 |
| Finance trust | 5 / 5 | 4.5 / 5 | 4 / 5 in dark, 4.5 / 5 in light |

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

`<option>/<screen>-<device>-<mode>-<lang>.png` for `review` and `dashboard`, `desktop` and `mobile`, `light` and `dark`, `en` and `ar`; plus `review-mobile-checks-*`, `review-mobile-drawer-*`, `review-desktop-total-*`, `dashboard-desktop-cmdk-*` and `motion.webm`.

## Fonts: a decision before building

Harbor and Nakheel use fonts that are on Windows only (Segoe UI Variable, Bahnschrift), as stand-ins. To ship either, the app would bundle an open-licence equivalent (for example Inter, or a DIN-style face for figures). Getting the font files needs internet access, which I will ask for first. Ledger needs no new fonts.

## Rebuilding

```bash
py tools/v5_contrast.py                 # checks contrast, writes contrast.md and mock/tokens.css
py -m http.server 8123                  # from the repo root, in another terminal
py tools/v5_mock_shots.py               # renders every PNG, motion.webm and the boards; fails if a desktop page scrolls or a mobile page overflows
py tools/v5_current_shots.py            # needs the app on port 8000; screenshots of the current app
```

To explore a mock by hand, open http://127.0.0.1:8123/docs/ui/v5-options/mock/?opt=nakheel&mode=dark&screen=review&state=hl:iban . Click a check, press Ctrl+K, or press A to approve.

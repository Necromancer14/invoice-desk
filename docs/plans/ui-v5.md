# UI v5 plan

Goal: a portal that works for accounts payable staff in Saudi Arabia on a desktop and on a phone, in English and Arabic.

## Problems to fix

1. Review screen: the whole page scrolls, so the decision box (note, Approve, Reject) ends up at the bottom, under the copilot, while the space next to the invoice total at the top right stays empty.
2. Mobile: layouts break, for example the dashboard intro text squeezed into a narrow column beside the period buttons.
3. Colours: better than v1, but not settled.

## Part A: options only (this step)

No change to the real app.

1. Screenshots of the current dashboard and review screen, desktop (1440 wide) and mobile (390 wide), English and Arabic:
   `tools/v5_current_shots.py` saves them to `docs/ui/v5-options/current/`.
2. Three colour and type directions, each with light and dark tokens that pass WCAG AA (4.5:1 for text, 3:1 for
   large text, borders of controls and status fills). `tools/v5_contrast.py` computes every pair and fails if one is short.
3. Static mock pages (`docs/ui/v5-options/mock/index.html`, driven by URL parameters) that show each direction on the
   dashboard and on the new review layout:
   - Desktop: the page never scrolls. A full-height shell where the queue, the document and the right-hand panel each
     scroll on their own. The decision area (Approve, Reject, note, shortcuts) sits at the top of the right-hand panel,
     next to the invoice total; checks, copilot and timeline scroll beneath it.
   - Mobile: tabs (Document, Checks, Copilot), a sticky bottom bar with Approve and Reject, and the queue as a drawer.
   - Dashboard on mobile: header text full width, period buttons on their own row below it.
   `tools/v5_mock_shots.py` renders them to `docs/ui/v5-options/<option>/`.
4. Report and stop for the owner's choice.

## Part B: build the chosen option (after the owner chooses)

To be written once the direction is chosen.

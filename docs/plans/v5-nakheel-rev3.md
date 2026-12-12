# v5 Nakheel revision 3 (mock only), then the build

Stage 1 changes the static mock under `docs/ui/v5-options/mock/` and stops for approval. Stage 2 (the real app) is
planned after approval.

## Stage 1: mock

1. **Light review, calmer.** The three panes become three separate surfaces on the app background with a 12 px gutter:
   the queue on a near-white card (`paneQ`), the original on a slightly deeper tray (`paneDoc`), the decision panel
   white with a 1 px hairline and a soft shadow. More padding in each pane, secondary text 0.5 px smaller, more space
   between check rows and queue rows. Verdict-first layout unchanged.
2. **Light background.** A very soft emerald-to-sand gradient (`bgFrom` to `bgTo`) on the app background only. It shows in
   the gutters and behind the icon rail; every piece of text and the document sit on opaque surfaces. A faint emerald
   tint on the selected queue row and a faint emerald frame and wash (`decideTint`, `brandLine`) on the decision area.
3. **Dark, tinted.** Dark surfaces move from neutral black to deep emerald-black. Contrast re-checked.
4. **Motion by purpose.**
   - Dashboard, welcome card, empty states, loading: ambient emerald and gold light drifting slowly at low opacity
     (transform only), a glow that follows the pointer over tiles, cards and buttons (a fixed-size layer moved with
     transform), sparklines that draw in (a wipe made with transform), figures that count up once, skeleton shimmer.
   - Review: no ambient motion. Gold ring, one high-risk pulse (opacity), panel settles in, an approved row shows a short
     check mark and slides out while the rows below close the gap (transform, measured first), subtle hover glow.
   - `prefers-reduced-motion` and a Settings "Reduce motion" switch (`?motion=reduce` in the mock, remembered in
     localStorage); ambient motion pauses while the tab is hidden. Only transform and opacity animate.
   - Text over the ambient light: contrast is checked against the brightest point the light can reach.
5. **Renders.** `tools/v5_contrast.py` checks the new tokens and blends; `tools/v5_mock_shots.py` renders review and
   dashboard (desktop and mobile, English and Arabic, light and dark), the new states (welcome, loading, review empty,
   settings), `board-nakheel.png` and `motion.webm` (dashboard, then review).

## Stage 2: build (after "approved")

Per the brief: design system, app shell with Ctrl+K, review screen, click-to-highlight on real files, motion, mobile,
other pages, polish; one commit per area; screenshots in `docs/ui/v5-after/`; push `ui-v5` only.

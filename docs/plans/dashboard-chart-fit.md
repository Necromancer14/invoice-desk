# Dashboard chart fully visible; cleaner y-axis

Finding: the day labels were not clipped by the SVG or the card (the chart is plain HTML and nothing hides its overflow);
they were below the fold. At 1536x730 the last label sat at y=843, 113 px under the window.

- Tighten the card above the chart: the headline share and its caption on one line (52 px figure), less padding in the hero,
  greeting and demo note, the legend on the same line as the split bar (wraps under it on a narrow card).
- Plot height `clamp(200px, 100vh - 560px, 320px)`: never under 200 px, taller on big screens.
- Scale: gridlines and labels at 0, the middle and the top, labels at the inline end (mirror in RTL), faint dashed lines.
- Day labels: every day for 7 days or fewer, otherwise five evenly spaced; first and last kept inside the plot, middle ones
  hidden under 1100 px wide.
- Check: `ui_check.py` chart_fits (1920x940, 1536x730, and 48 language/theme/period/scope combinations).
- Screenshots: `tools/chart_shots.py`, saved to `docs/ui/v5-after/chart-fix/`.

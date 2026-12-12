# v5 after: the built portal

Screenshots and motion clips of the portal as built on branch `ui-v5`, to set beside the approved Nakheel mock
(revision 3) in `docs/ui/v5-options/nakheel/`. The data is the synthetic demo set.

Screenshots are named `<screen>-<size>-<theme>-<lang>.png`:

- screens: `dashboard`, `review`, `runs`, `settings`; on a phone also `review-checks` (the Checks tab) and
  `review-drawer` (the queue drawer)
- sizes: `desktop` (1440 x 900) and `mobile` (390 x 844)
- themes: `light`, `dark`; languages: `en`, `ar`

Motion is stopped in the screenshots so they are steady. The clips show it:

- `motion-dashboard-hover.webm`: the ambient light moving on the dashboard, then the hover on the Upload invoices
  button and sidebar item.
- `motion-review.webm`: the review panes settling in, Show on invoice drawing its ring on the PDF page, and an
  approved invoice leaving the queue with a check mark.

To make them again, start a server (`py -m uvicorn invoice_desk.api:app --port 8000`), then run
`py tools/v5_after_shots.py` and `py tools/v5_motion_clip.py`. Both reset the demo data.

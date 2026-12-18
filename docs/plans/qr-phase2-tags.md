# QR: accept ZATCA Phase 2 tags 6 to 9

Reported by Ahsan Ishaq. ZATCA SDK samples carry tags 1 to 8 on standard invoices and 1 to 9 on simplified ones.
Today tags 6 and up count as "unknown tag" and send the invoice to review.

## Behaviour

- Tags 1 to 5: unchanged (present, once, in order, UTF-8, lengths in bytes, letter-count recovery).
- Tags 6 to 9: known. They may follow tag 5, ascending, each at most once. Out of order or repeated fails.
- Tags above 9: still "unknown tag".
- Tags 6 to 9 are opaque bytes: never decoded as UTF-8, never counted in letters, never put in `values`.
- No signature is verified. When any of tags 6 to 9 is present the check detail ends with
  "Phase 2 fields present (not verified)" (Arabic in `ar.json`, template in `reasons.ts`).

## Files

- `src/invoice_desk/qr.py`: `_clean`, `_structure`, `_entries_by_letters` (letters only for tags 1 to 5), `inspect` returns `phase2`.
- `src/invoice_desk/rules.py`: `r_qr_match` appends the note.
- `web/src/views/RunDetail.tsx`: the portal's own reader mirrors the server.
- `web/src/reasons.ts`, `web/src/locales/ar.json`: new sentences.
- `tests/test_qr_structure.py`, `tests/test_reasons.py`.
- `tools/qr_crosscheck.py`: dev-only comparison with rtlprint's decoder (installed only with the owner's approval).
- `README.md`: Acknowledgements.
- Rebuild `data/demo_snapshot.json.gz` if the fingerprint test fails; run the rules evaluation and report changes.

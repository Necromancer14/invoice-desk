/** How a figure compares with the same figure one period earlier. Pure, so it can be tested without a browser
 *  (tools/delta.test.mjs, run by tests/test_delta.py). */
export type Change =
  | { kind: "none" }                                // one of the two figures is missing
  | { kind: "flat" }                                // no real change
  | { kind: "pct"; up: boolean; ratio: number }     // a share of the earlier figure: 0.12 is 12%
  | { kind: "abs"; up: boolean; amount: number }    // the difference in the figure's own unit, always positive
  | { kind: "pts"; up: boolean; points: number };   // a change in a rate, in percentage points

/** A percentage above this is not shown (9.99 is 999%): the base was too small for it to mean anything. */
export const MAX_RATIO = 9.99;

/** What counts as "a small earlier value" for each kind of figure: below it the change is shown as an amount. */
export const SMALL = { count: 5, sar: 1000, seconds: 60 } as const;

/**
 * points: both figures are rates (0 to 1); the change is in percentage points, never a percentage of a percentage.
 * small: an earlier value below this (zero always counts) is too small to be a base for a percentage.
 * Otherwise a percentage, unless it is above MAX_RATIO, which also falls back to the amount.
 */
export function change(now: number | null, before: number | null, o: { points?: boolean; small?: number } = {}): Change {
  if (now == null || before == null) return { kind: "none" };
  if (o.points) {
    const pts = (now - before) * 100;
    return Math.abs(pts) < 0.5 ? { kind: "flat" } : { kind: "pts", up: pts > 0, points: Math.abs(pts) };
  }
  const diff = now - before;
  if (Math.abs(diff) < 0.005) return { kind: "flat" };
  if (before <= 0 || before < (o.small ?? 0)) return { kind: "abs", up: diff > 0, amount: Math.abs(diff) };
  const ratio = diff / before;
  if (Math.abs(ratio) < 0.005) return { kind: "flat" };
  if (Math.abs(ratio) > MAX_RATIO) return { kind: "abs", up: diff > 0, amount: Math.abs(diff) };
  return { kind: "pct", up: diff > 0, ratio: Math.abs(ratio) };
}

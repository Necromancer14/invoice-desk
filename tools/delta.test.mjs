// Unit tests for web/src/delta.ts: when a comparison is a percentage and when it falls back to the amount.
//   node --test tools/delta.test.mjs     (Node 22.18 or newer, which runs TypeScript files as they are; pytest runs it too)
import assert from "node:assert/strict";
import test from "node:test";
import { MAX_RATIO, SMALL, change } from "../web/src/delta.ts";

test("a normal change is a percentage, up or down", () => {
  assert.deepEqual(change(120, 100, { small: SMALL.count }), { kind: "pct", up: true, ratio: 0.2 });
  const down = change(80, 100, { small: SMALL.count });
  assert.equal(down.kind, "pct");
  assert.equal(down.up, false);
  assert.ok(Math.abs(down.ratio - 0.2) < 1e-9);
});

test("an earlier value of zero shows the amount, not a percentage", () => {
  assert.deepEqual(change(31, 0, { small: SMALL.count }), { kind: "abs", up: true, amount: 31 });
  assert.deepEqual(change(347500, 0, { small: SMALL.sar }), { kind: "abs", up: true, amount: 347500 });
});

test("an earlier value below the small threshold shows the amount", () => {
  assert.deepEqual(change(8, 3, { small: SMALL.count }), { kind: "abs", up: true, amount: 5 });
  assert.deepEqual(change(2500, 900, { small: SMALL.sar }), { kind: "abs", up: true, amount: 1600 });
  assert.deepEqual(change(10, 40, { small: SMALL.seconds }), { kind: "abs", up: false, amount: 30 });
  // at the threshold it is a percentage again
  assert.equal(change(10, 5, { small: SMALL.count }).kind, "pct");
});

test("a change of more than 999% shows the amount, in either direction", () => {
  // the case behind this: the waiting value went from about 2.7k to 350k SAR (12,762%)
  const c = change(350_000, 2_700, { small: 0 });
  assert.deepEqual(c, { kind: "abs", up: true, amount: 347_300 });
  assert.deepEqual(change(1000, 100), { kind: "pct", up: true, ratio: 9 });
  assert.equal(change(1100, 100).kind, "abs");   // 1000%
  assert.ok(MAX_RATIO === 9.99);
  // a fall cannot pass 100%, so it never switches on size alone
  assert.equal(change(0.01, 10_000, { small: 0 }).kind, "pct");
});

test("no change, and a missing figure", () => {
  assert.deepEqual(change(100, 100), { kind: "flat" });
  assert.deepEqual(change(0, 0, { small: SMALL.count }), { kind: "flat" });
  assert.deepEqual(change(100.2, 100), { kind: "flat" });
  assert.deepEqual(change(null, 5), { kind: "none" });
  assert.deepEqual(change(5, null), { kind: "none" });
});

test("a rate changes in percentage points and never switches to an amount", () => {
  const ten = change(0.6, 0.5, { points: true });
  assert.equal(ten.kind, "pts");
  assert.equal(ten.up, true);
  assert.ok(Math.abs(ten.points - 10) < 1e-9);
  assert.equal(change(0.5, 0.0, { points: true }).kind, "pts");
  assert.deepEqual(change(0.501, 0.5, { points: true }), { kind: "flat" });
});

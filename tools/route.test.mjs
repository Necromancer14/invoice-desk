// Unit tests for web/src/route.ts: the address bar and the high-risk filter of the review queue.
//   node --test tools/route.test.mjs     (Node 22.18 or newer; pytest runs it too)
import assert from "node:assert/strict";
import test from "node:test";
import { RISK_QUERY, buildHash, parseHash, queueView } from "../web/src/route.ts";

const PAGES = ["dashboard", "runs", "review", "audit"];

test("the high-risk filter lives in the address", () => {
  assert.equal(buildHash("review", undefined, RISK_QUERY), "#/review?risk=high");
  assert.equal(buildHash("review", "12", RISK_QUERY), "#/review/12?risk=high");
  assert.equal(buildHash("review", "12"), "#/review/12");
  assert.equal(buildHash("dashboard"), "#/dashboard");
});

test("a refresh gets the same page, invoice and filter back", () => {
  assert.deepEqual(parseHash("#/review?risk=high", PAGES), { tab: "review", arg: undefined, risk: true });
  assert.deepEqual(parseHash("#/review/12?risk=high", PAGES), { tab: "review", arg: "12", risk: true });
  assert.deepEqual(parseHash("#/review/12", PAGES), { tab: "review", arg: "12", risk: false });
  assert.deepEqual(parseHash("#/review", PAGES), { tab: "review", arg: undefined, risk: false });
  assert.deepEqual(parseHash("#/review?risk=low", PAGES), { tab: "review", arg: undefined, risk: false });
  assert.equal(parseHash("#/nowhere?risk=high", PAGES).tab, "dashboard");
  assert.equal(parseHash("", PAGES).tab, "dashboard");
  // building and parsing agree
  assert.deepEqual(parseHash(buildHash("review", "7", RISK_QUERY), PAGES), { tab: "review", arg: "7", risk: true });
});

const item = (id, high_risk, failed_checks, total, created_at = "2026-11-01T09:00:00+00:00") => ({ id, high_risk, failed_checks, total, created_at });

test("the filtered queue holds only high-risk invoices, riskiest first", () => {
  const all = [item(1, false, 5, 900), item(2, true, 1, 100), item(3, true, 3, 50), item(4, true, 3, 500), item(5, false, 0, 1)];
  assert.deepEqual(queueView(all, true).map((i) => i.id), [4, 3, 2]);
  assert.deepEqual(queueView(all, false).map((i) => i.id), [1, 2, 3, 4, 5]);   // unfiltered: the queue as it is
  assert.equal(all.length, 5);                                                   // the input is not changed
});

test("with one high-risk invoice the filtered queue is that invoice; with none it is empty", () => {
  assert.deepEqual(queueView([item(1, false, 2, 1), item(9, true, 1, 1)], true).map((i) => i.id), [9]);
  assert.deepEqual(queueView([item(1, false, 2, 1)], true), []);
});

test("equal risk and amount: the one that has waited longest comes first", () => {
  const a = item(1, true, 2, 10, "2026-11-02T09:00:00+00:00"), b = item(2, true, 2, 10, "2026-11-01T09:00:00+00:00");
  assert.deepEqual(queueView([a, b], true).map((i) => i.id), [2, 1]);
});

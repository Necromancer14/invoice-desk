import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api";
import { SMALL, change } from "../delta";
import { RISK_QUERY } from "../route";
import type { Activity, Period, PeriodDay, SparkPoint, Stats } from "../types";
import {
  Empty, Err, Head, SourceFilter, type Source, ago, can, clock, compactMoney, day, dur, isRtl, longDay, money, num, pct, tk, useApp, useLoad,
} from "../common";

/** First visit on an empty database: what this is, and two ways to see it work. */
function Welcome({ onLoaded }: { onLoaded: () => void }) {
  const { t, role, go, toast, refreshCounts } = useApp();
  const [busy, setBusy] = useState(false);
  const canLoad = can(role, "reviewer");
  async function load() {
    setBusy(true);
    try {
      const r = await api<{ ids: number[] }>("/samples/demo", { method: "POST" });
      toast(t("Loaded {n} sample invoices", { n: r.ids.length })); refreshCounts(); onLoaded();
    } catch (e) { toast((e as Error).message, "err"); } finally { setBusy(false); }
  }
  return (
    <div className="panel welcome">
      <i className="wglow" aria-hidden="true" />
      <h2>{t("Welcome to invoice-desk")}</h2>
      <p>{t("invoice-desk reads Saudi e-invoices, checks them against rules you control, and approves, rejects or sends each one to a person. Load a set of sample invoices to see it work, or try an AI model with your own key.")}</p>
      <div className="row wrap">
        <button className="btn primary" disabled={!canLoad || busy} onClick={load}>{busy ? t("Loading…") : t("Load sample invoices")}</button>
        <button className="btn" onClick={() => go("evaluation")}>{t("Try with your own AI key")}</button>
      </div>
      <p className="muted small">
        {canLoad ? t("Sample invoices in English and Arabic, dated over the last 90 days and read by the built-in reader. No key needed.") : t("Sign in as reviewer or admin to load the samples.")}
      </p>
    </div>
  );
}

/** Round up to 2, 4 or 10 times a power of ten (never below 4), so the halfway mark is a whole number and one busy
 *  day reads as one busy day rather than a broken chart. */
export const niceMax = (n: number) => { const m = Math.max(4, n); const p = 10 ** Math.floor(Math.log10(m)); return [1, 2, 4, 10].map((k) => k * p).find((v) => v >= m && v % 2 === 0)!; };

const PERIODS = [1, 7, 30, 90] as const;
type Days = (typeof PERIODS)[number];
const PERIOD_LABEL: Record<Days, string> = { 1: tk("Today"), 7: tk("7 days"), 30: tk("30 days"), 90: tk("90 days") };

/** A chart point: a calendar day, or for Today an hour of the Riyadh day (the server draws Today in Asia/Riyadh). */
const pointLabel = (iso: string) => (iso.length > 10 ? clock(iso, "Asia/Riyadh") : day(iso));

const reducedMotion = () => { try { return window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch { return true; } };

/** Count a figure up to its value over a moment, from wherever it stood. With reduced motion it just shows the value. */
function useCountUp(target: number | null, ms = 650): number | null {
  const [v, setV] = useState<number | null>(() => (target == null || reducedMotion() ? target : 0));
  const from = useRef(0);
  useEffect(() => {
    if (target == null || reducedMotion()) { setV(target); return; }
    const start = performance.now(), a = from.current;
    let id = 0;
    const step = (now: number) => {
      const k = Math.min(1, (now - start) / ms);
      setV(a + (target - a) * (1 - (1 - k) ** 3));
      if (k < 1) id = requestAnimationFrame(step);
    };
    id = requestAnimationFrame(step);
    return () => { cancelAnimationFrame(id); from.current = target; };
  }, [target, ms]);
  return v;
}
function CountUp({ value, fmt }: { value: number | null; fmt: (n: number | null) => ReactNode }) {
  return <>{fmt(useCountUp(value))}</>;
}

/** The outcome series, bottom to top: approved in emerald (a person's approvals lighter), waiting in amber, rejected
 *  in a quiet neutral. The order keeps the light emerald away from the neutral (checked with the palette validator). */
const SERIES = [
  { k: "auto", cls: "a", label: tk("Approved automatically") }, { k: "person", cls: "h", label: tk("Approved by a person") },
  { k: "review", cls: "r", label: tk("Waiting for review") }, { k: "rejected", cls: "x", label: tk("Rejected or failed") },
] as const;
type SeriesKey = (typeof SERIES)[number]["k"];

function savedPeriod(): Days {
  try { const v = Number(localStorage.getItem("id-period")); return (PERIODS as readonly number[]).includes(v) ? (v as Days) : 7; } catch { return 7; }
}

/** Wrap the first appearance of `part` in `text` with `wrap`, so a translated sentence can stress its number. */
function stress(text: string, part: string, wrap: (s: string) => ReactNode): ReactNode {
  const at = part ? text.indexOf(part) : -1;
  if (at < 0) return text;
  return <>{text.slice(0, at)}{wrap(part)}{text.slice(at + part.length)}</>;
}

function greetingKey(h: number) {
  return h < 5 ? tk("Good evening, {name}") : h < 12 ? tk("Good morning, {name}") : h < 17 ? tk("Good afternoon, {name}") : tk("Good evening, {name}");
}

/** Greeting and one sentence about today: what waits for a person, what is high risk, what falls due this week. */
function Greeting({ p, children }: { p: Period; children: ReactNode }) {
  const { t, name, go, role } = useApp();
  const parts: ReactNode[] = [];
  const n = p.waiting_count;
  if (n) {
    const text = t("{n} invoices need a person", { n });
    parts.push(<button key="w" className="linkish" onClick={() => go("review")}>{stress(text, num(n), (s) => <b className="num">{s}</b>)}</button>);
    // only when something is high risk; it opens the queue filtered to those invoices, the first one open
    if (p.high_risk > 0) {
      const r = t("{n} marked high risk", { n: p.high_risk });
      parts.push(<button key="r" className="linkish risk" onClick={() => go("review", undefined, RISK_QUERY)}>{stress(r, num(p.high_risk), (s) => <b className="num">{s}</b>)}</button>);
    }
  } else {
    parts.push(<span key="w">{t("Nothing is waiting for a person.")}</span>);
  }
  if (p.due_soon.value > 0) {
    const amount = compactMoney(p.due_soon.value, "SAR"); // short, so the line stays on one row at laptop sizes
    parts.push(<button key="d" className="linkish" onClick={() => go("runs")}>{stress(t("{amount} approved and due in the next 7 days", { amount }), amount, (s) => <b><bdi dir="ltr" className="num">{s}</bdi></b>)}</button>);
  }
  return (
    <div className="page-head greet">
      <div className="grow">
        <h1>{t(greetingKey(new Date().getHours()), { name })}</h1>
        <p className="greet-line"><span>{longDay()}</span>{parts.map((x, i) => <span key={i} className="greet-part">{x}</span>)}</p>
      </div>
      <div className="row wrap greet-actions">
        {children}
        {can(role, "reviewer") && <button className="btn primary" onClick={() => go("intake")}>{t("Upload invoices")}</button>}
      </div>
    </div>
  );
}

/** A difference written the way the figure itself is: the tile's compact SAR, and a time as the time rows show it. */
const sarAmount = (n: number) => compactMoney(n, "SAR");
const durAmount = (n: number) => dur(n);

const SPARK_H = 34, SPARK_BASE = 32, SPARK_TOP = 4;  // every sparkline: the same height, a zero baseline at the same y, the same headroom

/** A smooth curve through the points that never rises above or below its neighbours (monotone cubic, Fritsch-Carlson). */
function monotonePath(x: number[], y: number[]): string {
  const n = x.length, dx: number[] = [], m: number[] = [], t: number[] = new Array(n).fill(0);
  for (let i = 0; i < n - 1; i++) { dx.push(x[i + 1] - x[i]); m.push((y[i + 1] - y[i]) / dx[i]); }
  t[0] = m[0]; t[n - 1] = m[n - 2];
  for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (m[i] === 0) { t[i] = 0; t[i + 1] = 0; continue; }
    const a = t[i] / m[i], b = t[i + 1] / m[i], s = a * a + b * b;
    if (s > 9) { const k = 3 / Math.sqrt(s); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
  }
  const f = (v: number) => v.toFixed(2);
  let d = `M${f(x[0])},${f(y[0])}`;
  for (let i = 0; i < n - 1; i++) d += `C${f(x[i] + dx[i] / 3)},${f(y[i] + (t[i] * dx[i]) / 3)} ${f(x[i + 1] - dx[i] / 3)},${f(y[i + 1] - (t[i + 1] * dx[i]) / 3)} ${f(x[i + 1])},${f(y[i + 1])}`;
  return d;
}

/** A small trend line under a figure, inside the tile's padding, from a zero baseline up to the series' own maximum, with a
 *  dot on the latest point. Time runs the reading way: right to left in Arabic. `smooth` draws a monotone curve instead of
 *  straight segments. Decorative: the figure and its change say the same in words. */
function Spark({ values, smooth }: { values: number[]; smooth?: boolean }) {
  const top = Math.max(1, ...values), rtl = isRtl(), n = values.length;
  const xs = values.map((_, i) => { const x = n > 1 ? (i / (n - 1)) * 100 : 100; return rtl ? 100 - x : x; });
  const ys = values.map((v) => SPARK_BASE - (v / top) * (SPARK_BASE - SPARK_TOP));
  const flat = values.every((v) => v === values[0]);  // no change across the period: a plain line, no area
  const line = n < 2 ? "" : smooth && n > 2 ? monotonePath(xs, ys) : `M${xs.map((x, i) => `${x.toFixed(2)},${ys[i].toFixed(2)}`).join(" L")}`;
  return (
    <div className="spark-wrap">
      <svg className="spark" viewBox={`0 0 100 ${SPARK_H}`} preserveAspectRatio="none" aria-hidden="true">
        <line className="spark-base" x1="0" x2="100" y1={SPARK_BASE} y2={SPARK_BASE} vectorEffect="non-scaling-stroke" />
        {n > 1 && !flat && <path d={`${line}L${xs[n - 1].toFixed(2)},${SPARK_BASE} L${xs[0].toFixed(2)},${SPARK_BASE}Z`} className="spark-area" />}
        {n > 1 && <path d={line} className="spark-line" vectorEffect="non-scaling-stroke" />}
      </svg>
      {n > 0 && <span className="spark-dot" aria-hidden="true" style={{ left: `${xs[n - 1]}%`, top: `${(ys[n - 1] / SPARK_H) * 100}%` }} />}
      {/* the line draws in from the start of the period: a cover over it shrinks away (transform only) */}
      {n > 1 && <span className="spark-cover" aria-hidden="true" />}
    </div>
  );
}

/** Change against the window before. `good`: which direction is good news, or "none" when neither is.
 *  `small` and `fmt`: when the earlier value is zero or below `small`, or the change would be over 999%, the change is shown
 *  as an amount written with `fmt`, the way the figure itself is ("+347.5K SAR", "+31"), instead of a percentage. */
function Delta({ now, before, good, points, small, fmt }: {
  now: number | null; before: number | null; good: "up" | "down" | "none"; points?: boolean; small?: number; fmt?: (n: number) => string;
}) {
  const { t } = useApp();
  const c = change(now, before, { points, small });
  if (c.kind === "none") return <span className="delta none">{t("no earlier figures")}</span>;
  if (c.kind === "flat") return <span className="delta flat">{t("no change")}</span>;
  const up = c.up;
  const tone = good === "none" ? "neutral" : (up === (good === "up")) ? "good" : "bad";
  const size = c.kind === "pts" ? t("{n} pts", { n: Math.round(c.points) })
    : c.kind === "pct" ? pct(c.ratio) : `${up ? "+" : "−"}${(fmt ?? ((n: number) => num(Math.round(n))))(c.amount)}`;
  return (
    <span className="delta-wrap">
      <span className={`delta ${tone}`}>
        <span aria-hidden="true">{up ? "↑" : "↓"}</span>
        <span className="sr-only">{up ? t("up") : t("down")}</span> <bdi dir={c.kind === "abs" ? "ltr" : undefined} className="num">{size}</bdi>
      </span>
      <span className="muted small">{t("vs the period before")}</span>
    </span>
  );
}

function Tile({ label, value, title, delta, spark, smooth, foot }: { label: string; value: ReactNode; title?: string; delta: ReactNode; spark: number[]; smooth?: boolean; foot?: ReactNode }) {
  return (
    <div className="panel tile">
      <span className="tile-label">{label}</span>
      <b className="tile-value num" title={title}>{value}</b>
      <div className="tile-foot">{delta}</div>
      {foot && <span className="muted small tile-note">{foot}</span>}
      <Spark values={spark} smooth={smooth} />
    </div>
  );
}

/** Invoices per day (or hour, for Today), one bar each, stacked by outcome with a thin gap between the parts. The
 *  legend switches a series off and on; the bar under the pointer shows that day's counts. A list of the days is
 *  there for screen readers. Bars are laid out in the reading direction, so time runs right to left in Arabic. */
function HeroBars({ parts, sum, series }: { parts: { k: string; n: number; label: string }[]; sum: number; series: PeriodDay[] }) {
  const { t } = useApp();
  const [off, setOff] = useState<Set<SeriesKey>>(new Set());
  const shown = SERIES.filter((s) => !off.has(s.k));
  return (
    <>
      <div className="hero-bar">
        {sum > 0 && <div className="strip" role="img" aria-label={parts.map((x) => `${t(x.label)}: ${num(x.n)}`).join("، ")}>
          {parts.filter((x) => x.n).map((x) => <div key={x.k} className={x.k} style={{ flexGrow: x.n }}>{x.n / sum > 0.07 ? num(x.n) : ""}</div>)}
        </div>}
        <div className="oc-legend" role="group" aria-label={t("Show or hide a series")}>
          {SERIES.map((s) => (
            <button key={s.k} className="oc-key" aria-pressed={!off.has(s.k)}
              onClick={() => setOff((o) => { const c = new Set(o); if (c.has(s.k)) c.delete(s.k); else if (shown.length > 1) c.add(s.k); return c; })}>
              <i className={s.cls} />{t(s.label)}
            </button>
          ))}
        </div>
      </div>
      <OutcomeChart series={series} shown={shown} />
    </>
  );
}

/** Which day labels sit under the bars: the first, the last and up to three between, evenly spaced. The first and the
 *  last are kept inside the plot (start- and end-aligned); the middle ones are centred under their bar and are hidden on
 *  narrow screens, where they would touch. */
function axisLabels(n: number): { i: number; at: "start" | "mid" | "end" }[] {
  if (n <= 1) return [{ i: 0, at: "start" }];
  const k = n <= 7 ? n : 5, idx: number[] = [];
  for (let j = 0; j < k; j++) idx.push(Math.round((j * (n - 1)) / (k - 1)));
  return [...new Set(idx)].map((i) => ({ i, at: i === 0 ? "start" : i === n - 1 ? "end" : "mid" }));
}

function OutcomeChart({ series, shown }: { series: PeriodDay[]; shown: (typeof SERIES)[number][] }) {
  const [hover, setHover] = useState<number | null>(null);
  const { t } = useApp();
  const totals = series.map((d) => shown.reduce((a, s) => a + d[s.k], 0));
  const top = niceMax(Math.max(0, ...totals));
  const n = series.length;
  const h = hover == null ? null : series[hover];
  return (
    <figure className="oc">
      <div className="oc-plot" aria-hidden="true">
        <span className="dc-tick top num">{num(top)}</span>
        <span className="dc-tick mid num">{num(top / 2)}</span>
        <span className="dc-tick zero num">{num(0)}</span>
        <span className="oc-grid top" /><span className="oc-grid" />
        <div className={`oc-cols${n > 45 ? " dense" : ""}`} onMouseLeave={() => setHover(null)}>
          {series.map((d, i) => (
            <div key={d.day} className={hover === i ? "on" : undefined} onMouseEnter={() => setHover(i)}>
              {totals[i] > 0 && (
                <span className="oc-bar" style={{ height: `${(totals[i] / top) * 100}%` }}>
                  {shown.map((s) => d[s.k] > 0 && <i key={s.k} className={`oc-seg ${s.cls}`} style={{ flexGrow: d[s.k] }} />)}
                </span>
              )}
            </div>
          ))}
        </div>
        {h && (
          <div className={`oc-tip${hover! > n / 2 ? " flip" : ""}`} style={{ insetInlineStart: `${((hover! + 0.5) / n) * 100}%` }}>
            <b>{pointLabel(h.day)}</b>
            {SERIES.map((s) => <span key={s.k}><i className={s.cls} />{t(s.label)} <b className="num">{num(h[s.k])}</b></span>)}
            {h.value > 0 && <span className="muted"><bdi dir="ltr" className="num">{money(h.value, "SAR")}</bdi></span>}
          </div>
        )}
      </div>
      <div className="dc-axis small muted" aria-hidden="true">
        {axisLabels(n).map((l) => <span key={l.i} className={l.at} style={l.at === "mid" ? { insetInlineStart: `${((l.i + 0.5) / n) * 100}%` } : undefined}>{pointLabel(series[l.i].day)}</span>)}
      </div>
      <figcaption className="sr-only">{series[0].day.length > 10 ? t("Invoices received per hour today, by outcome") : t("Invoices received per day, by outcome")}
        <ul>{series.map((d) => <li key={d.day}>{pointLabel(d.day)}: {SERIES.map((s) => `${t(s.label)} ${num(d[s.k])}`).join(", ")}</li>)}</ul>
      </figcaption>
    </figure>
  );
}

/** The invoices that have waited longest for a person, with a way straight in. */
function Waiting({ p }: { p: Period }) {
  const { t, go } = useApp();
  return (
    <div className="panel">
      <div className="row panel-head"><h2 className="grow">{t("Oldest waiting")}</h2>
        {p.waiting_count > 0 && <button className="btn ghost small" onClick={() => go("review")}>{t("Open the review queue")}</button>}</div>
      {p.waiting.length === 0 ? <p className="muted">{t("Nothing is waiting. The review queue is clear.")}</p> : (
        <ul className="wl">
          {p.waiting.map((w) => (
            <li key={w.id}>
              <div className="grow wl-main">
                <span className="wl-name" dir="auto">{w.seller || w.filename}</span>
                <span className="muted small"><bdi dir="ltr">{w.invoice_number || `#${w.id}`}</bdi> · {ago(w.created_at)}
                  {w.high_risk && <span className="pill risk-pill">{t("High risk")}</span>}</span>
              </div>
              <b className="num wl-amt"><bdi dir="ltr">{money(w.total, w.currency)}</bdi></b>
              <button className="btn small" onClick={() => go("review", String(w.id))} aria-label={t("Open {name}", { name: w.seller || w.filename })}>{t("Open")}</button>
            </li>
          ))}
        </ul>
      )}
      {p.waiting_count > 0 && (
        <p className="muted small wl-foot">{t("{n} waiting in all", { n: p.waiting_count })}
          {p.waiting_value > 0 && <> · <bdi dir="ltr" className="num">{money(p.waiting_value, "SAR")}</bdi></>}</p>
      )}
    </div>
  );
}

const ACTION_TEXT: Record<string, string> = {
  "review.approve": tk("{actor} approved {what}"), "review.reject": tk("{actor} rejected {what}"),
  "run.reprocess": tk("{actor} had invoice {what} read again"), "vendor.link": tk("{actor} linked an invoice to a vendor"),
  "vendor.create": tk("{actor} added a vendor"), "vendor.update": tk("{actor} updated a vendor"), "vendor.delete": tk("{actor} removed a vendor"),
  "vendor.import": tk("{actor} imported vendors"), "po.import": tk("{actor} imported purchase orders"), "po.delete": tk("{actor} removed a purchase order"),
  "rule.update": tk("{actor} changed a rule"), "rule.delete": tk("{actor} deleted a rule"), "rule.reorder": tk("{actor} reordered the rules"),
  "rule.rollback": tk("{actor} restored an earlier rule version"), "settings.update": tk("{actor} changed the settings"),
  "demo.samples": tk("{actor} loaded the sample invoices"), "demo.reset": tk("{actor} reset the demo"),
};

/** What people did lately, in sentences. */
function Feed({ rows }: { rows: Activity[] }) {
  const { t, go } = useApp();
  return (
    <div className="panel">
      <div className="row panel-head"><h2 className="grow">{t("Recent activity")}</h2>
        <button className="btn ghost small" onClick={() => go("audit")}>{t("Audit log")}</button></div>
      {rows.length === 0 ? <p className="muted">{t("Nobody has done anything yet.")}</p> : (
        <ul className="feed">
          {rows.map((a) => {
            const actor = a.actor === "system" ? t("The desk") : a.actor;
            const what = a.run ? (a.run.seller_name || a.run.invoice_number || a.run.filename) : `#${a.target}`;
            const text = t(ACTION_TEXT[a.action] ?? a.action, { actor: "⁨" + actor + "⁩", what: "⁨" + what + "⁩" });
            const open = a.target && /^\d+$/.test(a.target) && (a.action.startsWith("review.") || a.action === "run.reprocess");
            return (
              <li key={a.id}>
                <span className="avatar" aria-hidden="true">{actor.slice(0, 2).toUpperCase()}</span>
                <div className="grow">
                  {open ? <button className="linkish" onClick={() => go("runs", a.target)}>{text}</button> : <span>{text}</span>}
                  <span className="muted small feed-meta">{ago(a.ts)}
                    {a.run?.total != null && <> · <bdi dir="ltr" className="num">{money(a.run.total, a.run.currency)}</bdi></>}</span>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export default function Dashboard() {
  const { t } = useApp();
  const [source, setSource] = useState<Source>("upload");
  const [days, setDaysState] = useState<Days>(savedPeriod);
  const setDays = (d: Days) => { setDaysState(d); try { localStorage.setItem("id-period", String(d)); } catch { /* private window */ } };
  const { data, error, reload } = useLoad(
    () => Promise.all([api<Stats>(`/stats?source=${source}&days=${days}`), api<Activity[]>("/activity?limit=8")]),
    [source, days], ([d]) => d.by_status.queued + d.by_status.processing > 0);
  const controls = (
    <>
      <div className="seg" role="group" aria-label={t("Period")}>
        {PERIODS.map((d) => <button key={d} aria-pressed={days === d} onClick={() => setDays(d)}>{t(PERIOD_LABEL[d])}</button>)}
      </div>
      <SourceFilter value={source} onChange={setSource} />
    </>
  );
  const plain = <Head title={t("Dashboard")} sub={t("Every invoice ends up in one of these states. Most should clear without a person touching them.")}>{controls}</Head>;
  // The first figures drawn must be the settled ones: while invoices are still being read on the first load, the page stays
  // in its quiet skeleton (and says how many are being read) instead of showing numbers that then move. Once settled, later
  // uploads update the figures as before. A run that never finishes cannot keep the skeleton for more than a few seconds.
  const [settled, setSettled] = useState(false);
  const reading = data ? data[0].by_status.queued + data[0].by_status.processing : 0;
  useEffect(() => { if (data && reading === 0) setSettled(true); }, [data, reading]);
  useEffect(() => { const id = window.setTimeout(() => setSettled(true), 20000); return () => window.clearTimeout(id); }, []);
  if (!data || (!settled && reading > 0)) {
    // while the figures load: the page's shape in quiet panels, so nothing jumps when they arrive
    return (
      <>{plain}<Err msg={error} />
        {!error && (
          <div className="col dash dash-skel" role="status" aria-busy="true">
            {reading > 0 && <div className="notice row"><span className="spinner" aria-hidden="true" />{t("Reading {n} invoices…", { n: reading })}</div>}
            <span className="sr-only">{t("Loading the dashboard")}</span>
            <div className="grid g4 tiles" aria-hidden="true">{[0, 1, 2, 3].map((i) => <div key={i} className="panel tile skel" />)}</div>
            <div className="panel skel skel-hero" aria-hidden="true" />
          </div>
        )}
      </>
    );
  }
  const [s, activity] = data;
  const p = s.period!;
  if (s.uploads === 0 && source === "upload") return <>{plain}<Err msg={error} /><Welcome onLoaded={reload} /></>;
  if (s.total === 0) {
    return (
      <>{plain}<Err msg={error} />
        <div className="panel"><Empty title={source === "evaluation" ? t("No evaluation runs yet") : t("No invoices yet")}
          hint={source === "evaluation" ? t("Run an evaluation and its invoices appear here, apart from your uploads.") : t("Upload your own, or load a few of the built-in samples to see the pipeline work.")} /></div>
      </>
    );
  }
  const c = p.current, b = p.previous;
  const busy = s.by_status.queued + s.by_status.processing;
  const parts = [
    { k: "a", n: c.approved, label: SERIES[0].label }, { k: "h", n: c.approved_human, label: SERIES[1].label },
    { k: "r", n: c.waiting, label: SERIES[2].label }, { k: "x", n: c.rejected, label: SERIES[3].label },
  ];
  const sum = parts.reduce((a, x) => a + x.n, 0);
  const maxFail = Math.max(1, ...p.top_failing.map((f) => f.count));
  const maxReason = Math.max(1, ...p.top_rejections.map((f) => f.count));
  const trend = (f: (d: SparkPoint) => number) => p.spark.map(f);
  // no invoice at all in the window before (the demo's history ends 90 days back): nothing to compare with, which is not
  // the same as an earlier value of zero
  const earlier = (v: number) => (b.received > 0 ? v : null);
  const smooth = p.days === 30;  // 30 daily points are drawn as a smooth curve; hourly, 7-day and weekly ones as straight segments
  const sar = (v: number) => <CountUp value={v} fmt={(x) => <bdi dir="ltr">{compactMoney(x ?? 0, "SAR")}</bdi>} />;
  const otherFoot = c.other_currency ? t("plus {n} invoices in other currencies", { n: c.other_currency }) : undefined;
  const count = (v: number | null) => <CountUp value={v} fmt={(x) => num(x == null ? null : Math.round(x))} />;
  return (
    <>
      <Greeting p={p}>{controls}</Greeting>
      <Err msg={error} />
      {busy > 0 && <div className="notice row" role="status"><span className="spinner" aria-hidden="true" />{t("Reading {n} invoices…", { n: busy })}</div>}
      <div className="col dash">
        <div className="grid g4 tiles">
          <Tile label={t("Invoices received")} value={count(c.received)} delta={<Delta now={c.received} before={earlier(b.received)} good="none" small={SMALL.count} />}
            spark={trend((d) => d.received)} smooth={smooth} foot={otherFoot} />
          <Tile label={t("Approved value")} value={sar(c.value.approved)} title={money(c.value.approved, "SAR")} delta={<Delta now={c.value.approved} before={earlier(b.value.approved)} good="none" small={SMALL.sar} fmt={sarAmount} />}
            spark={trend((d) => d.approved)} smooth={smooth} />
          <Tile label={t("Waiting for review value")} value={sar(p.queue_value.now)} title={money(p.queue_value.now, "SAR")} delta={<Delta now={p.queue_value.now} before={earlier(p.queue_value.before)} good="none" small={SMALL.sar} fmt={sarAmount} />}
            spark={trend((d) => d.waiting)} smooth={smooth} />
          <Tile label={t("Rejected value")} value={sar(c.value.rejected)} title={money(c.value.rejected, "SAR")} delta={<Delta now={c.value.rejected} before={earlier(b.value.rejected)} good="none" small={SMALL.sar} fmt={sarAmount} />}
            spark={trend((d) => d.rejected)} smooth={smooth} />
        </div>

        <section className="panel hero">
          <div className="hero-top">
            <div className="headline"><b className="num"><CountUp value={c.auto_approve_rate} fmt={pct} /></b><span>{t("cleared without a person")}</span>
              <Delta now={c.auto_approve_rate} before={b.auto_approve_rate} good="up" points /></div>
            <div className="kpis">
              <div className="kpi"><b className="num">{count(s.review_queue)}</b><span>{t("waiting in the review queue")}</span></div>
              <div className="kpi"><b className={`num${c.avg_time_to_review_s == null ? " none" : ""}`}>{c.avg_time_to_review_s == null ? t("no decisions yet") : dur(c.avg_time_to_review_s)}</b><span>{t("average time to decide")}</span>
                <Delta now={c.avg_time_to_review_s} before={b.avg_time_to_review_s} good="down" small={SMALL.seconds} fmt={durAmount} /></div>
              <div className="kpi"><b className="num">{count(s.human_corrected)}</b><span>{t("fixed by a reviewer")}</span></div>
            </div>
          </div>
          <HeroBars parts={parts} sum={sum} series={p.series} />
        </section>

        <div className="grid g2">
          <Waiting p={p} />
          <Feed rows={activity} />
        </div>

        <div className="grid g2">
          <div className="panel">
            <h2>{t("Rules that fail most")}</h2>
            {p.top_failing.length === 0 ? <p className="muted">{t("Nothing has failed a rule in this period.")}</p> :
              p.top_failing.map((f) => <div className="hbar" key={f.rule}><span title={t(f.rule)}>{t(f.rule)}</span><span className="t"><i style={{ width: `${(f.count / maxFail) * 100}%` }} /></span><b className="num">{num(f.count)}</b></div>)}
          </div>
          <div className="panel">
            <h2>{t("Top rejection reasons")}</h2>
            {p.top_rejections.length === 0 ? <p className="muted">{t("Nothing has been rejected in this period.")}</p> :
              p.top_rejections.map((f) => <div className="hbar bad" key={f.reason}><span title={t(f.reason)}>{t(f.reason)}</span><span className="t"><i style={{ width: `${(f.count / maxReason) * 100}%` }} /></span><b className="num">{num(f.count)}</b></div>)}
          </div>
        </div>

        <div className="panel">
          <h2>{t("AI model usage")}</h2>
          {s.ai_runs === 0 ? <p className="muted">{t("No invoices have used an AI model yet. The rest ran on the built-in rules, which cost nothing.")}</p> : (
            <div className="facts" style={{ marginTop: 0 }}>
              <div className="fact"><b>{num(s.ai_runs)}</b><span>{t("invoices read by an AI model")}</span></div>
              <div className="fact"><b>{num(s.tokens_in + s.tokens_out)}</b><span>{t("tokens used")}</span></div>
              <div className="fact"><b>{s.avg_extract_ms == null ? "–" : t("{ms} ms", { ms: s.avg_extract_ms })}</b><span>{t("average read time")}</span></div>
              <div className="fact"><b>{s.cost == null ? "–" : <bdi dir="ltr">{money(s.cost)}</bdi>}</b><span>{s.cost == null ? t("add token prices in Settings to see cost") : t("estimated cost (USD)")}</span></div>
            </div>
          )}
        </div>
        <p className="muted small dash-note">{t("Amounts are totals in SAR, as read from the invoices. Invoices in other currencies are counted, not converted.")}</p>
      </div>
    </>
  );
}

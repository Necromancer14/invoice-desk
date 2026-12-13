import { useEffect, useRef, useState, type KeyboardEvent as RKeyboardEvent, type ReactNode } from "react";
import { api } from "../api";
import type { Fields, Located, Mark, RunDetail as Run, RuleResult } from "../types";
import { Err, FIELD_LABEL, STATUS_LABEL, can, day, money, num, pct, tk, useApp } from "../common";
import { Icon } from "../icons";
import { typing } from "../CommandBar";
import { failedFirst, verdict } from "../verdict";
import { EDIT_FIELDS, Evidence, QrValues, VAT_CATEGORY, Why, partLabel } from "./RunDetail";
import Copilot from "./Copilot";

type Tab = "document" | "checks" | "copilot" | "fields" | "timeline";
const TABS: Tab[] = ["checks", "copilot", "fields", "timeline"];
/** Phones: the original is a tab too, and the panel keeps the three a reviewer needs to decide. */
const PHONE_TABS: Tab[] = ["document", "checks", "copilot"];

/** Why a part of a check could not be placed on the original (shown as the hover text of the quiet note). */
const NOT_LOCATED: Record<string, string> = {
  image: tk("Not located on this image"), no_text: tk("Not located on this image"),
  not_found: tk("Not found on the invoice"), ambiguous: tk("Printed in more than one place, so not marked"),
};

export interface Pointing { loc: Located | null; mark: Mark | null; onShow: (m: Mark | null) => void }

/** "Show on invoice" for a check that is about something printed. The button is there only when locate found something to
 *  mark (once, when the invoice opened). A check that is about something printed but has nothing to mark says so quietly,
 *  with no button; a check that is not about anything printed (required fields, confidence) shows nothing. Pressing the
 *  button marks every place found; a part that was not found is named beside it. */
function ShowOn({ check, from, p }: { check: string; from: string; p?: Pointing }) {
  const { t } = useApp();
  const c = p?.loc?.checks[check];
  if (!p || !c) return null;
  if (!c.targets.length) {
    const why = c.missing[0] ? t(NOT_LOCATED[c.missing[0].reason] ?? NOT_LOCATED.not_found) : undefined;
    return <span className="rv-show"><span className="muted small rv-quiet" title={why}>{t("Not shown on this document")}</span></span>;
  }
  const on = p.mark?.check === check;
  return (
    <span className="rv-show">
      <button className="btn ghost small" aria-pressed={on} onClick={() => p.onShow(on ? null : { check, from })}>
        <Icon name="locate" size={15} />{t("Show on invoice")}
      </button>
      {/* what was not found appears once, beside the button that was pressed */}
      {on && p.mark?.from === from && c.missing.length > 0 && (
        <span className="muted small" role="status">{t("Not found on the document: {parts}", { parts: c.missing.map((m) => partLabel(t, m.part)).join(", ") })}</span>
      )}
    </span>
  );
}

/** True when the check's places are drawn on the original right now. */
const drawn = (check: string, p?: Pointing) => p?.mark?.check === check && !!p.loc?.checks[check]?.targets.length;

/** The checks as rows: failed first (high risk, then would reject, then review), then those that could not run;
 *  passed checks fold behind one line. */
export function CheckRows({ run, point }: { run: Run; point?: Pointing }) {
  const { t } = useApp();
  const [open, setOpen] = useState(false);
  useEffect(() => setOpen(false), [run.id]);
  const failed = failedFirst(run.results);
  const skipped = run.results.filter((r) => r.status === "skip");
  const passed = run.results.filter((r) => r.status === "pass");
  const row = (r: RuleResult) => (
    <div key={r.key} className={`rv-ck st-${r.status}${r.risk === "high" ? " high" : ""}${r.severity === "reject" ? " reject" : ""}${drawn(r.key, point) ? " on" : ""}`} data-check={r.key}>
      <span className="rv-sev" aria-hidden="true" />
      <div className="grow">
        <div className="rv-ck-name">{t(r.name)}</div>
        {r.status !== "pass" && r.detail && <Why text={r.detail} className="rv-why" />}
        {r.status !== "pass" && (
          <div className="rv-meta">
            {r.risk === "high" && <><span className="rv-risk">{t("High risk")}</span><span aria-hidden="true">·</span></>}
            <span>{r.status === "skip" ? t("Could not run") : r.severity === "reject" ? t("would reject") : t("sends to review")}</span>
          </div>
        )}
        {r.status === "fail" && <ShowOn check={r.key} from="row" p={point} />}
      </div>
    </div>
  );
  if (!run.results.length) return <p className="muted small">{t("No checks ran.")}</p>;
  const head = [failed.length ? t("{n} checks failed", { n: failed.length }) : t("No check failed."),
    skipped.length ? t("{n} could not run", { n: skipped.length }) : ""].filter(Boolean).join(", ");
  return (
    <section className="rv-sec">
      <h3 className="rv-h">{head}</h3>
      {failed.map(row)}
      {skipped.map(row)}
      {passed.length > 0 && (
        <>
          <button className="rv-passed" aria-expanded={open} onClick={() => setOpen(!open)}>
            <Icon name="check" size={15} /><span>{t("{n} checks passed", { n: passed.length })}</span><Icon name="chevR" size={15} flip className="rv-chev" />
          </button>
          {open && <div className="rv-passed-list">{passed.map(row)}</div>}
        </>
      )}
    </section>
  );
}

/** The right-hand panel of the review screen: the decision at the top, then the tabs.
 *  It owns the field edits and the note, so a correction made in Fields goes with Approve or Reject. */
export default function ReviewPanel({ run, pos, total, onStep, onDone, onRun, point: given, settle = false, doc }: {
  run: Run; pos: number; total: number; onStep: (d: number) => void; onDone: (r: Run) => void; onRun: (r: Run) => void; point?: Pointing;
  settle?: boolean;
  /** Phones: the original, shown as the Document tab. */
  doc?: ReactNode;
}) {
  // kept for the life of this panel, so a later render cannot cut the settle animation short
  const [settling] = useState(settle);
  const phone = doc !== undefined;
  const tabs = phone ? PHONE_TABS : TABS;
  // on a phone, Show on invoice opens the Document tab so the ring can be seen
  const point: Pointing | undefined = given && phone ? { ...given, onShow: (m) => { given.onShow(m); if (m) setTab("document"); } } : given;
  const { t, lang, role, toast, refreshCounts } = useApp();
  const base = run.extracted ?? ({} as Fields);
  const f = run.final_fields ?? run.extracted ?? ({} as Fields);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [noteOpen, setNoteOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // a phone opens on the original, as in the mock; a wider screen shows the original beside the panel
  const first: Tab = phone ? "document" : "checks";
  const [tab, setTab] = useState<Tab>(first);
  const noteRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { setVals({}); setNote(""); setNoteOpen(false); setErr(null); setHint(null); setTab(first); }, [run.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // turning a phone into a wider screen (or back) leaves no tab that is not offered
  useEffect(() => { if (!tabs.includes(tab)) setTab(first); }, [phone]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = (k: keyof Fields) => (k in vals ? vals[k] : base[k] == null ? "" : String(base[k]));
  const dirty = (k: keyof Fields) => k in vals && vals[k] !== (base[k] == null ? "" : String(base[k]));
  const canAct = can(role, "reviewer") && run.status === "needs_review";
  const v = verdict(run.results, t, lang);
  const failedN = run.results.filter((r) => r.status === "fail").length;

  const openNote = () => { setNoteOpen(true); requestAnimationFrame(() => noteRef.current?.focus()); };

  async function decide(decision: "approve" | "reject") {
    // a rejection needs a reason: the first press opens the note, the next one sends
    if (decision === "reject" && !note.trim()) { setHint(t("Write why in the note, then press Reject again.")); openNote(); return; }
    setBusy(true); setErr(null);
    const edits: Record<string, unknown> = {};
    for (const x of EDIT_FIELDS) if (dirty(x.key)) edits[x.key] = vals[x.key];
    try {
      const out = await api<Run>(`/runs/${run.id}/review`, { method: "POST", body: { decision, note, edits } });
      toast(decision === "approve" ? t("Approved") : t("Rejected")); refreshCounts(-1); onDone(out);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  useEffect(() => {
    if (!canAct) return;
    const h = (e: KeyboardEvent) => {
      if (typing(e) || e.ctrlKey || e.metaKey || e.altKey || busy) return;
      if (e.key === "a") { e.preventDefault(); decide("approve"); }
      // preventDefault keeps the "r" itself from landing in the note once it has focus
      if (e.key === "r") { e.preventDefault(); openNote(); }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run.id, vals, note, canAct, busy]);

  // tabs: arrow keys move between them (mirrored in Arabic), Home and End jump to the ends
  const tabKeys = (e: RKeyboardEvent) => {
    const n = tabs.length, i = tabs.indexOf(tab), back = lang === "ar" ? "ArrowRight" : "ArrowLeft", fwd = lang === "ar" ? "ArrowLeft" : "ArrowRight";
    const to = e.key === fwd ? (i + 1) % n : e.key === back ? (i + n - 1) % n : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    if (to < 0) return;
    e.preventDefault(); setTab(tabs[to]); document.getElementById(`rv-tab-${tabs[to]}`)?.focus();
  };
  const TAB_LABEL: Record<Tab, string> = { document: t("Document"), checks: t("Checks"), copilot: t("Copilot"), fields: t("Fields"), timeline: t("Timeline") };

  return (
    <aside className={`rv-panel${settling ? " settle" : ""}`} aria-label={t("Decision and details")}>
      <section className="rv-decide" aria-label={t("Decision")}>
        <div className="rv-row1">
          <span className={`rv-status st-${run.status}`}><span className="dot" aria-hidden="true" />{t(STATUS_LABEL[run.status])}</span>
          <span className="rv-seller" dir="auto">{f.seller_name || run.filename}</span>
          <span className="rv-pos">
            {pos >= 0 && <span className="muted small">{t("{n} of {total}", { n: pos + 1, total })}</span>}
            <button className="btn ghost icon small" disabled={pos <= 0} onClick={() => onStep(-1)} aria-label={t("Previous")} title={t("Previous")}><Icon name="chevL" size={16} flip /></button>
            <button className="btn ghost icon small" disabled={pos < 0 || pos >= total - 1} onClick={() => onStep(1)} aria-label={t("Next")} title={t("Next")}><Icon name="chevR" size={16} flip /></button>
          </span>
        </div>
        <div className={`rv-verdict ${v.tone}`} data-check={v.check?.key}>
          <p><span className="rv-vlabel"><span className="dot" aria-hidden="true" />{v.label}</span>{" "}<bdi dir="auto">{v.text}</bdi></p>
          {v.check && <ShowOn check={v.check.key} from="verdict" p={point} />}
        </div>
        <div className="rv-total">
          <bdi dir="ltr" className="rv-amt"><span className="num">{f.total == null ? "–" : num(f.total, 2)}</span>{f.currency && <span className="cur">{f.currency}</span>}</bdi>
          <span className="rv-split">
            {/* each label stays with its value; on a narrow screen the line breaks between them */}
            <span>{t("Subtotal")} <b><bdi dir="ltr">{f.subtotal == null ? "–" : num(f.subtotal, 2)}</bdi></b></span>
            <span aria-hidden="true"> · </span><span>{t("VAT")} <b><bdi dir="ltr">{f.vat_amount == null ? "–" : num(f.vat_amount, 2)}</bdi></b></span>
            {f.due_date && <><span aria-hidden="true"> · </span><span>{t("Due")} <b><bdi>{day(f.due_date)}</bdi></b></span></>}
          </span>
        </div>
        {canAct ? (
          <div className="rv-btns">
            <button className="btn primary approve" disabled={busy} onClick={() => decide("approve")}><Icon name="check" size={17} />{t("Approve")}<kbd>A</kbd></button>
            <button className="btn rv-reject" disabled={busy} onClick={() => decide("reject")}>{t("Reject")}<kbd>R</kbd></button>
            <button className="btn ghost" disabled={busy} onClick={openNote} aria-expanded={noteOpen} aria-controls="reject-note"><Icon name="plus" size={15} />{t("Add note")}</button>
          </div>
        ) : (
          <p className="muted small">{run.status === "needs_review" ? t("Viewers can read but not decide. Sign in as reviewer.") : t("This invoice is no longer waiting for review.")}</p>
        )}
        {canAct && (
          <label className="rv-note" hidden={!noteOpen}>
            <span className="sr-only">{t("Note")}</span>
            <textarea id="reject-note" ref={noteRef} dir="auto" rows={2} value={note} placeholder={t("Note (required when rejecting)")}
              onChange={(e) => { setNote(e.target.value); setHint(null); }} />
          </label>
        )}
        {hint && <p className="rv-hint small" role="status">{hint}</p>}
        <Err msg={err} />
        {canAct && (
          <div className="rv-keys">
            <kbd>J</kbd><kbd>K</kbd> {t("move")} <span>·</span> <kbd>A</kbd> {t("approve")} <span>·</span> <kbd>R</kbd> {t("reject")} <span>·</span> <bdi dir="ltr"><kbd>Ctrl</kbd> <kbd>K</kbd></bdi> {t("commands")}
          </div>
        )}
      </section>

      <div className="rv-tabs" role="tablist" aria-label={t("Details")} onKeyDown={tabKeys}>
        {tabs.map((k) => (
          <button key={k} id={`rv-tab-${k}`} role="tab" aria-selected={tab === k} aria-controls={tab === k ? `rv-pane-${k}` : undefined} tabIndex={tab === k ? 0 : -1} onClick={() => setTab(k)}>
            {TAB_LABEL[k]}{k === "checks" && failedN > 0 && <span className="n">{failedN}</span>}
          </button>
        ))}
      </div>
      <div className="rv-scroll" id={`rv-pane-${tab}`} role="tabpanel" aria-labelledby={`rv-tab-${tab}`} tabIndex={0}>
        {tab !== "copilot" && <h2 className="sr-only">{TAB_LABEL[tab]}</h2>}
        {tab === "document" && doc}
        {tab === "checks" && <CheckRows run={run} point={point} />}
        {tab === "copilot" && <Copilot run={run} onRun={onRun} card />}
        {tab === "fields" && (
          <div className="col">
            <section className="rv-sec">
              <h3 className="rv-h">{t("Fields read from the invoice")}</h3>
              <div className="fieldgrid">
                {EDIT_FIELDS.map((x) => {
                  const fc = run.extraction?.field_confidence?.[x.key as string];
                  const empty = shown(x.key) === "";
                  return (
                    <label key={x.key} className={`f ${x.wide ? "wide" : ""} ${dirty(x.key) ? "edited" : ""}`}>
                      <span>{t(FIELD_LABEL[x.key])}{x.type === "date" && <span className="hint"> (<bdi dir="ltr">YYYY-MM-DD</bdi>)</span>}</span>
                      <input type="text" dir={x.ltr ? "ltr" : "auto"} inputMode={x.type === "number" ? "decimal" : undefined} value={shown(x.key)} disabled={!canAct}
                        aria-invalid={empty} placeholder={empty ? t("Missing") : ""} onChange={(e) => setVals({ ...vals, [x.key]: e.target.value })} />
                      {fc != null && <span className={`conf ${fc < 0.85 ? "low" : ""}`} title={t("confidence {pct}", { pct: pct(fc) })}><i style={{ width: `${fc * 100}%` }} /></span>}
                    </label>
                  );
                })}
              </div>
              {canAct && Object.keys(vals).some((k) => dirty(k as keyof Fields)) && <p className="muted small">{t("Your corrections are saved with Approve or Reject.")}</p>}
            </section>
            {base.line_items && base.line_items.length > 0 && (
              <div className="tw lines" tabIndex={0} role="region" aria-label={t("Line items")}><table><thead><tr><th>{t("Item")}</th><th className="n">{t("Qty")}</th><th className="n">{t("Unit price")}</th><th className="n">{t("Line total")}</th><th>{t("VAT")}</th></tr></thead>
                <tbody>{base.line_items.map((l, i) => <tr key={i}><td dir="auto">{l.description}</td><td className="n">{l.quantity == null ? "–" : num(l.quantity, Number.isInteger(l.quantity) ? 0 : 2)}</td><td className="n">{money(l.unit_price)}</td><td className="n">{money(l.line_total)}</td><td className="small">{t(VAT_CATEGORY[l.vat_category || "S"])}</td></tr>)}</tbody></table></div>
            )}
            <QrValues run={run} />
          </div>
        )}
        {tab === "timeline" && <Evidence run={run} onChange={onRun} checks={false} qr={false} />}
      </div>
    </aside>
  );
}

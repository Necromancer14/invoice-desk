import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, fileBlobUrl } from "../api";
import type { Located, Mark, QueueItem, RunDetail } from "../types";
import { Err, ago, money, tk, useApp, useLoad } from "../common";
import { Icon } from "../icons";
import { typing } from "../CommandBar";
import { reducedMotion } from "../motion";
import { RISK_QUERY, queueView } from "../route";
import { Document } from "./RunDetail";
import ReviewPanel from "./ReviewPanel";

type Filter = "all" | "risk" | "big";

/** What kind of file the original is, for the tray's header. */
const KIND: Record<string, string> = { "text/plain": tk("Text"), "application/pdf": tk("PDF"), "application/xml": tk("XML") };
const IMAGE = tk("Image"), FILE = tk("File");
/** How long a decided row takes to slide out of the queue (the CSS animation .rv-ql li.out lasts as long). */
const LEAVE_MS = 320;

/** The width at which the review screen takes its phone layout (the same as the CSS breakpoint). */
const PHONE = "(max-width: 800px)";
function usePhone() {
  const [phone, setPhone] = useState(() => matchMedia(PHONE).matches);
  useEffect(() => {
    const m = matchMedia(PHONE), h = () => setPhone(m.matches);
    m.addEventListener("change", h);
    return () => m.removeEventListener("change", h);
  }, []);
  return phone;
}

/** Review: three panes on the page background. The queue, the original, and the decision with its tabs.
 *  The page itself does not scroll; each pane does. The URL is #/review/<id>. */
export default function Review({ openId, risk = false }: { openId?: number; risk?: boolean }) {
  const { t, go, setQueueCount } = useApp();
  const queue = useLoad(() => api<QueueItem[]>("/review/queue"), []);
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  useEffect(() => { if (queue.data) setItems(queue.data); }, [queue.data]);
  useEffect(() => { if (items) setQueueCount(items.length); }, [items, setQueueCount]);
  // New uploads land in the queue while someone is reviewing, so refresh it now and then.
  useEffect(() => { const id = setInterval(queue.reload, 10000); return () => clearInterval(id); }, [queue.reload]);

  // #/review?risk=high: only the high-risk invoices, the riskiest first. The filter is in the address, so it survives a
  // refresh and the Back button; the chip at the top of the queue removes it.
  const pool = useMemo(() => queueView(items ?? [], risk), [items, risk]);
  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return pool.filter((i) => (filter === "risk" ? i.high_risk : filter === "big" ? i.high_value : true)
      && (!s || [i.seller, i.invoice_number, i.filename, String(i.id)].some((v) => v?.toLowerCase().includes(s))));
  }, [pool, q, filter]);
  const count = (f: Filter) => pool.filter((i) => (f === "risk" ? i.high_risk : f === "big" ? i.high_value : true)).length;

  // The URL is the source of truth, but the hashchange event arrives a moment after we set it,
  // so the choice is mirrored in state to avoid a render that briefly falls back to the first item.
  const [sel, setSel] = useState<number | undefined>(openId);
  useEffect(() => setSel(openId), [openId]);
  const inQueue = sel != null && pool.some((i) => i.id === sel);
  const gone = sel != null && !!items && !items.some((i) => i.id === sel);   // decided, or never waiting
  const selected = inQueue ? sel : shown[0]?.id;
  const query = risk ? RISK_QUERY : undefined;
  /** Take the filter off; the invoice that is open stays open. */
  const clearRisk = () => go("review", selected != null ? String(selected) : undefined);
  const pos = shown.findIndex((i) => i.id === selected);
  // phones: the queue is a drawer; choosing an invoice closes it, Escape closes it and focus goes back to its button
  const phone = usePhone();
  const [qOpen, setQOpen] = useState(false);
  const qButton = useRef<HTMLButtonElement>(null);
  const drawer = useRef<HTMLElement>(null);
  const closeQueue = (refocus: boolean) => { setQOpen(false); if (refocus) qButton.current?.focus(); };
  useEffect(() => { if (!phone) setQOpen(false); }, [phone]);
  useEffect(() => {
    if (!qOpen) return;
    drawer.current?.querySelector<HTMLElement>(".rv-qi[aria-current], .rv-qi, input")?.focus();
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); closeQueue(true); } };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [qOpen]);
  const select = (id: number | undefined) => { setSel(id); setQOpen(false); go("review", id == null ? undefined : String(id), query); };
  const step = (d: number) => { const n = shown[pos + d]; if (n) select(n.id); };

  // Load the selected run. Answers for an earlier selection are dropped so a slow reply cannot overwrite a newer one.
  const [run, setRun] = useState<RunDetail | null>(null);
  const [detailErr, setDetailErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setDetailErr(null);
    if (selected == null) { setRun(null); return; }
    api<RunDetail>(`/runs/${selected}`).then((r) => { if (live) setRun(r); }).catch((e) => { if (live) setDetailErr((e as Error).message); });
    return () => { live = false; };
  }, [selected]);

  // Where each field is printed on the original. If this fails the buttons to point at it simply do not appear.
  const [loc, setLoc] = useState<{ id: number; at: Located } | null>(null);
  const [mark, setMark] = useState<Mark | null>(null);
  useEffect(() => {
    let live = true;
    setMark(null);
    if (selected == null) return;
    api<Located>(`/runs/${selected}/locate`).then((l) => { if (live) setLoc({ id: selected, at: l }); }).catch(() => { /* nothing to point at */ });
    return () => { live = false; };
  }, [selected]);
  const located = loc && loc.id === selected ? loc.at : null;

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (typing(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "j") { e.preventDefault(); step(1); }
      if (e.key === "k") { e.preventDefault(); step(-1); }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  });

  /** After a decision (already saved on the server): move to the invoice that takes its place, or the previous one if
   *  it was last. The decided row shows a check mark if approved and slides out; the rows below then glide up.
   *  The animation is only for the eye: nothing waits on it, and under reduced motion the row goes at once. */
  const [leaving, setLeaving] = useState<{ id: number; ok: boolean } | null>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const tops = useRef<Map<number, number> | null>(null);
  function decided(id: number, ok: boolean) {
    const visible = shown.filter((i) => i.id !== id);
    const at = shown.findIndex((i) => i.id === id);
    const next = visible[Math.min(at, visible.length - 1)];
    select(next?.id);
    const drop = () => {
      // where every row is now, so the rows below can glide from there to their new place
      const m = new Map<number, number>();
      listRef.current?.querySelectorAll<HTMLElement>("[data-id]").forEach((el) => m.set(Number(el.dataset.id), el.getBoundingClientRect().top));
      tops.current = m;
      setItems((list) => (list ?? []).filter((i) => i.id !== id));
      setLeaving((l) => (l && l.id === id ? null : l));
      queue.reload();
    };
    if (reducedMotion()) drop();
    else { setLeaving({ id, ok }); window.setTimeout(drop, LEAVE_MS); }
  }
  useLayoutEffect(() => {
    const before = tops.current;
    tops.current = null;
    if (!before || reducedMotion()) return;
    listRef.current?.querySelectorAll<HTMLElement>("[data-id]").forEach((el) => {
      const was = before.get(Number(el.dataset.id));
      const dy = was == null ? 0 : was - el.getBoundingClientRect().top;
      if (dy) el.animate([{ transform: `translateY(${dy}px)` }, { transform: "none" }], { duration: 260, easing: "cubic-bezier(.2, .8, .25, 1)" });
    });
  }, [items]);

  async function openOriginal() {
    if (!current) return;
    try { window.open(await fileBlobUrl(`/runs/${current.id}/file`), "_blank", "noopener"); } catch { /* the tray already says it could not load */ }
  }

  const loading = queue.loading && !items;
  const empty = !loading && items !== null && items.length === 0;
  const current = run && run.id === selected ? run : null;
  // the decision panel settles in the first time it appears on this visit, not on every invoice after that
  const firstPanel = useRef(true);
  useEffect(() => { if (current) firstPanel.current = false; }, [current]);
  const FILTERS: [Filter, string][] = [["all", t("All")], ["risk", t("High risk")], ["big", t("High value")]];

  if (empty) {
    return (
      <div className="rv-emptywrap">
        <Err msg={queue.error} />
        <section className="panel rv-empty">
          <span className="mark" aria-hidden="true"><Icon name="check" size={22} /></span>
          <h1>{t("The queue is clear")}</h1>
          <p className="muted">{t("Nothing is waiting for a person right now.")}</p>
          <div className="row wrap" style={{ justifyContent: "center" }}>
            <button className="btn" onClick={() => go("dashboard")}><Icon name="dashboard" size={16} />{t("Open the dashboard")}</button>
            <button className="btn ghost" onClick={() => go("intake")}>{t("Upload more invoices")}</button>
          </div>
        </section>
      </div>
    );
  }

  const tray = (
    <>
      <div className="rv-docbar">
        {current && <>
          <bdi dir="ltr" className="rv-file">{current.filename}</bdi>
          <span className="muted small">{t(KIND[current.content_type] ?? (current.content_type.startsWith("image/") ? IMAGE : FILE))}</span>
          <span className="grow" />
          <button className="btn ghost small" onClick={openOriginal}><Icon name="external" size={15} />{t("Open the original")}</button>
        </>}
      </div>
      <div className="rv-docscroll">
        {gone && (
          <div className="notice warn">
            {t("Invoice #{id} is no longer waiting for review.", { id: sel })}{" "}
            <button className="btn small" onClick={() => go("runs", String(sel))}>{t("Open it in Runs")}</button>
          </div>
        )}
        <Err msg={detailErr} />
        {current && <Document run={current} loc={located} mark={mark} />}
      </div>
    </>
  );

  return (
    <>
    <h1 className="sr-only">{t("Review queue")}</h1>
    <div className={phone ? "rv rvm" : "rv"}>
      {/* phones: a bar with the queue drawer, the position and previous and next; the queue slides in from the start edge */}
      {phone && (
        <div className="rvm-top">
          <button ref={qButton} className="btn small" aria-expanded={qOpen} aria-controls="rv-queue" onClick={() => setQOpen(!qOpen)}>
            <Icon name="menu" size={16} />{t("Queue")}<span className="num muted">{items?.length ?? ""}</span>
          </button>
          <span className="grow" />
          {pos >= 0 && <span className="muted small">{t("{n} of {total}", { n: pos + 1, total: shown.length })}</span>}
          <button className="btn ghost icon small" disabled={pos <= 0} onClick={() => step(-1)} aria-label={t("Previous")}><Icon name="chevL" size={16} flip /></button>
          <button className="btn ghost icon small" disabled={pos < 0 || pos >= shown.length - 1} onClick={() => step(1)} aria-label={t("Next")}><Icon name="chevR" size={16} flip /></button>
        </div>
      )}
      {phone && qOpen && <div className="rvm-scrim" onClick={() => closeQueue(false)} aria-hidden="true" />}
      <section id="rv-queue" ref={drawer} className={phone && qOpen ? "rv-q open" : "rv-q"} aria-label={t("Invoices waiting for review")}>
        <div className="rv-qhead">
          {risk && (
            <div className="rv-applied">
              <button className="chip rv-clear" onClick={clearRisk} aria-label={t("Remove the filter: High risk only")}>
                <span className="dot" aria-hidden="true" />{t("High risk only")}<Icon name="x" size={13} />
              </button>
            </div>
          )}
          <div className="rv-qtitle"><b>{t("Waiting")}</b><span className="num muted">{items?.length ?? ""}</span></div>
          <label className="rv-search"><Icon name="search" size={15} />
            <input type="search" placeholder={t("Search the queue")} aria-label={t("Search the queue")} value={q} onChange={(e) => setQ(e.target.value)} />
          </label>
          <div className="chips" role="group" aria-label={t("Show")}>
            {FILTERS.map(([k, label]) => (
              <button key={k} className="chip" aria-pressed={filter === k} onClick={() => setFilter(k)}>{label} <span className="num">{count(k)}</span></button>
            ))}
          </div>
        </div>
        <Err msg={queue.error} />
        {/* A plain list of buttons: Tab moves through it, j and k step through the queue. aria-current marks the open one. */}
        <ul className="rv-ql" ref={listRef} aria-label={t("Invoices waiting for review")}>
          {shown.map((i) => (
            <li key={i.id} data-id={i.id} className={leaving?.id === i.id ? "out" : undefined}><button className="rv-qi" aria-current={i.id === selected ? "true" : undefined}
              disabled={leaving?.id === i.id} onClick={() => select(i.id)}>
              {leaving?.id === i.id && leaving.ok && <span className="rv-done" aria-hidden="true"><Icon name="check" size={16} /></span>}
              <span className="r1">
                <span className="nm" dir="auto">{i.seller || i.filename}</span>
                <bdi dir="ltr" className="amt"><span className="num">{money(i.total)}</span>{i.currency && <small> {i.currency}</small>}</bdi>
              </span>
              <span className="r2">
                {i.high_risk && <><span className="rv-risk"><span className="dot" aria-hidden="true" />{t("High risk")}</span><span aria-hidden="true">·</span></>}
                <bdi dir="ltr" className="no">{i.invoice_number || `#${i.id}`}</bdi><span aria-hidden="true">·</span>
                <span>{t("{n} failed", { n: i.failed_checks })}</span>
                <span className="grow" /><span className="age">{ago(i.created_at)}</span>
              </span>
            </button></li>
          ))}
          {items && shown.length === 0 && <li className="muted small rv-none">{risk && pool.length === 0 ? t("No invoice waiting for review is high risk.") : t("Nothing matches the search.")}</li>}
        </ul>
      </section>

      {!phone && <section className="rv-doc" aria-label={t("Original invoice")}>{tray}</section>}

      {current ? (
        <ReviewPanel key={current.id} settle={firstPanel.current} run={current} pos={pos} total={shown.length} onStep={step} onDone={(r) => decided(current.id, r.status.startsWith("approved"))}
          onRun={(r) => setRun((now) => (now && now.id === r.id ? r : now))} point={{ loc: located, mark, onShow: setMark }}
          doc={phone ? <div className="rv-doc">{tray}</div> : undefined} />
      ) : <aside className="rv-panel" aria-busy="true" />}
    </div>
    </>
  );
}

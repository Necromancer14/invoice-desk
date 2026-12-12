import { useEffect, useMemo, useState } from "react";
import { api, fileBlobUrl } from "../api";
import type { Located, Mark, QueueItem, RunDetail } from "../types";
import { Err, ago, money, tk, useApp, useLoad } from "../common";
import { Icon } from "../icons";
import { typing } from "../CommandBar";
import { Document } from "./RunDetail";
import ReviewPanel from "./ReviewPanel";

type Filter = "all" | "risk" | "big";

/** What kind of file the original is, for the tray's header. */
const KIND: Record<string, string> = { "text/plain": tk("Text"), "application/pdf": tk("PDF"), "application/xml": tk("XML") };
const IMAGE = tk("Image"), FILE = tk("File");

/** Review: three panes on the page background. The queue, the original, and the decision with its tabs.
 *  The page itself does not scroll; each pane does. The URL is #/review/<id>. */
export default function Review({ openId }: { openId?: number }) {
  const { t, go, setQueueCount } = useApp();
  const queue = useLoad(() => api<QueueItem[]>("/review/queue"), []);
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  useEffect(() => { if (queue.data) setItems(queue.data); }, [queue.data]);
  useEffect(() => { if (items) setQueueCount(items.length); }, [items, setQueueCount]);
  // New uploads land in the queue while someone is reviewing, so refresh it now and then.
  useEffect(() => { const id = setInterval(queue.reload, 10000); return () => clearInterval(id); }, [queue.reload]);

  const shown = useMemo(() => {
    const s = q.trim().toLowerCase();
    return (items ?? []).filter((i) => (filter === "risk" ? i.high_risk : filter === "big" ? i.high_value : true)
      && (!s || [i.seller, i.invoice_number, i.filename, String(i.id)].some((v) => v?.toLowerCase().includes(s))));
  }, [items, q, filter]);
  const count = (f: Filter) => (items ?? []).filter((i) => (f === "risk" ? i.high_risk : f === "big" ? i.high_value : true)).length;

  // The URL is the source of truth, but the hashchange event arrives a moment after we set it,
  // so the choice is mirrored in state to avoid a render that briefly falls back to the first item.
  const [sel, setSel] = useState<number | undefined>(openId);
  useEffect(() => setSel(openId), [openId]);
  const inQueue = sel != null && !!items?.some((i) => i.id === sel);
  const selected = inQueue ? sel : shown[0]?.id;
  const pos = shown.findIndex((i) => i.id === selected);
  const select = (id: number | undefined) => { setSel(id); if (id == null) go("review"); else go("review", String(id)); };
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

  /** After a decision: drop the item and move to the one that took its place, or the previous one if it was last. */
  function decided(id: number) {
    const list = items ?? [];
    const visible = shown.filter((i) => i.id !== id);
    const at = shown.findIndex((i) => i.id === id);
    const next = visible[Math.min(at, visible.length - 1)];
    setItems(list.filter((i) => i.id !== id));
    select(next?.id);
    queue.reload();
  }

  async function openOriginal() {
    if (!current) return;
    try { window.open(await fileBlobUrl(`/runs/${current.id}/file`), "_blank", "noopener"); } catch { /* the tray already says it could not load */ }
  }

  const loading = queue.loading && !items;
  const empty = !loading && items !== null && items.length === 0;
  const current = run && run.id === selected ? run : null;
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

  return (
    <>
    <h1 className="sr-only">{t("Review queue")}</h1>
    <div className="rv">
      <section className="rv-q" aria-label={t("Invoices waiting for review")}>
        <div className="rv-qhead">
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
        <ul className="rv-ql" aria-label={t("Invoices waiting for review")}>
          {shown.map((i) => (
            <li key={i.id}><button className="rv-qi" aria-current={i.id === selected ? "true" : undefined} onClick={() => select(i.id)}>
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
          {items && shown.length === 0 && <li className="muted small rv-none">{t("Nothing matches the search.")}</li>}
        </ul>
      </section>

      <section className="rv-doc" aria-label={t("Original invoice")}>
        <div className="rv-docbar">
          {current && <>
            <bdi dir="ltr" className="rv-file">{current.filename}</bdi>
            <span className="muted small">{t(KIND[current.content_type] ?? (current.content_type.startsWith("image/") ? IMAGE : FILE))}</span>
            <span className="grow" />
            <button className="btn ghost small" onClick={openOriginal}><Icon name="external" size={15} />{t("Open the original")}</button>
          </>}
        </div>
        <div className="rv-docscroll">
          {sel != null && items && !inQueue && (
            <div className="notice warn">
              {t("Invoice #{id} is no longer waiting for review.", { id: sel })}{" "}
              <button className="btn small" onClick={() => go("runs", String(sel))}>{t("Open it in Runs")}</button>
            </div>
          )}
          <Err msg={detailErr} />
          {current && <Document run={current} loc={located} mark={mark} />}
        </div>
      </section>

      {current ? (
        <ReviewPanel key={current.id} run={current} pos={pos} total={shown.length} onStep={step} onDone={() => decided(current.id)}
          onRun={(r) => setRun((now) => (now && now.id === r.id ? r : now))} point={{ loc: located, mark, onShow: setMark }} />
      ) : <aside className="rv-panel" aria-busy="true" />}
    </div>
    </>
  );
}

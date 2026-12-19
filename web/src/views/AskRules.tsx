import { Fragment, useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import type { GuidanceGroups, GuidancePassage } from "../types";
import { Err, tk, useApp } from "../common";

/** The group names the server sends, as translation keys. */
const GROUP_LABEL: Record<string, string> = { "Invoice Desk rules": tk("Invoice Desk rules"), "ZATCA guidance": tk("ZATCA guidance") };

/** The direction of a question follows its script: any Arabic letter makes it right to left. */
const scriptDir = (s: string): "rtl" | "ltr" => (/[؀-ۿݐ-ݿ]/.test(s) ? "rtl" : "ltr");

/** The quoted snippet with the words that matched the question marked. The text itself is untouched. */
function Marked({ text, words }: { text: string; words: string[] }) {
  const hit = new Set(words);
  return <>{text.split(/(\s+)/).map((part, i) => (hit.has(part) ? <mark key={i}>{part}</mark> : <Fragment key={i}>{part}</Fragment>))}</>;
}

function Card({ p }: { p: GuidancePassage }) {
  const { t, toast } = useApp();
  const raw = p.title || p.doc;
  const name = GROUP_LABEL[raw] ? t(GROUP_LABEL[raw]) : raw;   // the desk's own document has a translated name
  const where = [p.page != null ? t("Page {n}", { n: p.page }) : "", p.section].filter(Boolean).join(" · ");
  async function copy() {
    const cite = [name, p.page != null ? t("Page {n}", { n: p.page }) : "", p.section, p.url ?? ""].filter(Boolean).join(", ");
    try { await navigator.clipboard.writeText(cite); toast(t("Citation copied")); } catch { toast(t("Could not copy. Select the text and copy it by hand."), "err"); }
  }
  return (
    <li className="ask-card">
      <div className="ask-where">
        <b dir="auto">{name}</b>
        {where && <span className="muted small" dir="auto">{where}</span>}
      </div>
      <blockquote className="ask-quote" dir="auto"><Marked text={p.snippet} words={p.matched ?? []} /></blockquote>
      {p.flagged && <p className="small muted">{t("This passage contains wording addressed to an AI. It is shown as text and changes nothing.")}</p>}
      <div className="row wrap">
        {p.url && <a className="btn small" href={p.url} target="_blank" rel="noopener noreferrer">{t("Official source")}<span className="sr-only"> {t("(opens in a new tab)")}</span></a>}
        <button className="btn small" onClick={copy}>{t("Copy citation")}</button>
      </div>
    </li>
  );
}

/** "Ask the rules": a question box over the desk's own rule descriptions and the ZATCA guidance, answered with quoted passages. */
export default function AskRules({ focus = false }: { focus?: boolean }) {
  const { t } = useApp();
  const [q, setQ] = useState("");
  const [asked, setAsked] = useState("");
  const [res, setRes] = useState<GuidanceGroups | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const seq = useRef(0);
  useEffect(() => {
    if (!focus) return;
    input.current?.scrollIntoView({ block: "center" });
    input.current?.focus();
  }, [focus]);

  async function ask(e: FormEvent) {
    e.preventDefault();
    const text = q.trim();
    if (!text || busy) return;
    const mine = ++seq.current;
    setBusy(true); setErr(null);
    try {
      const out = await api<GuidanceGroups>(`/guidance/groups?q=${encodeURIComponent(text)}&k=3`);
      if (mine === seq.current) { setRes(out); setAsked(text); }
    } catch (x) { if (mine === seq.current) { setErr((x as Error).message); setRes(null); } } finally { if (mine === seq.current) setBusy(false); }
  }

  const total = res ? res.groups.reduce((n, g) => n + g.passages.length, 0) : 0;
  return (
    <section className="panel ask" aria-labelledby="ask-h">
      <h2 id="ask-h">{t("Ask the rules")}</h2>
      <p className="muted small">{t("Search the desk's rule descriptions and the ZATCA guidance. You see the passage it came from, never a made-up answer.")}</p>
      <form className="ask-form" role="search" onSubmit={ask}>
        <label className="f grow">{t("Your question")}
          <input ref={input} type="search" value={q} dir="auto" maxLength={500} autoComplete="off" onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Escape" && q) { e.preventDefault(); setQ(""); } }}
            placeholder={t("e.g. What does the VAT rate check do?")} />
        </label>
        <button className="btn primary" type="submit" disabled={busy || !q.trim()}>{busy ? t("Searching…") : t("Ask")}</button>
      </form>
      <Err msg={err} />
      <div className="ask-results" dir={scriptDir(asked)} aria-live="polite" aria-busy={busy}>
        {res && (
          <>
            <p className="small muted ask-count" role="status">
              {res.found ? t("{n} passages found", { n: total }) : ""}
            </p>
            {!res.found && <div className="notice ask-none">{t("Nothing relevant found in the guidance")}</div>}
            {res.found && res.groups.map((g) => (
              <section key={g.corpus} className="ask-group" aria-label={t(GROUP_LABEL[g.corpus] ?? g.corpus)}>
                <h3 className="sec-title">{t(GROUP_LABEL[g.corpus] ?? g.corpus)}</h3>
                {g.passages.length
                  ? <ul className="ask-list">{g.passages.map((p, i) => <Card key={i} p={p} />)}</ul>
                  : <p className="small muted">{t("Nothing relevant in this group.")}</p>}
              </section>
            ))}
          </>
        )}
      </div>
      <p className="small muted ask-disclaimer">{t("Guidance, not legal advice.")}</p>
    </section>
  );
}

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, demoLogin, passwordLogin, session, setUnauthorizedHandler } from "./api";
import { AppCtx, Err, engineText, makeT, setFormatLang, tk } from "./common";
import { Ambient, reduceMotionChosen, setReduceMotion, useMotionSetup } from "./motion";
import { CommandBar, type Page } from "./CommandBar";
import { Icon } from "./icons";
import { RISK_QUERY, buildHash, parseHash } from "./route";
import type { Role, Stats } from "./types";
import type { Lang } from "./i18n";
import Dashboard from "./views/Dashboard";
import Intake from "./views/Intake";
import Runs from "./views/Runs";
import Review from "./views/Review";
import Rules from "./views/Rules";
import Evaluation from "./views/Evaluation";
import Audit from "./views/Audit";
import Vendors from "./views/Vendors";
import Settings from "./views/Settings";

/** The pages, in sidebar order, with the letter that follows G to jump there. */
const TABS: Page[] = [
  { id: "dashboard", label: tk("Dashboard"), icon: "dashboard", key: "d" },
  { id: "intake", label: tk("Upload invoices"), icon: "upload", key: "u" },
  { id: "runs", label: tk("Runs"), icon: "runs", key: "n" },
  { id: "review", label: tk("Review queue"), icon: "review", key: "r" },
  { id: "rules", label: tk("Rules"), icon: "rules", key: "l" },
  { id: "vendors", label: tk("Vendors"), icon: "vendors", key: "v" },
  { id: "evaluation", label: tk("Evaluation"), icon: "evaluation", key: "e" },
  { id: "audit", label: tk("Audit log"), icon: "audit", key: "a" },
  { id: "settings", label: tk("Settings"), icon: "settings", key: "s" },
];
/** The phone's bottom bar: the four places people go most, and More for the rest. */
const MOBILE_NAV = [
  { id: "dashboard", label: tk("Home"), icon: "dashboard" }, { id: "review", label: tk("Review"), icon: "review" },
  { id: "intake", label: tk("Upload"), icon: "upload" }, { id: "runs", label: tk("Runs"), icon: "runs" },
] as const;

const ROLE_LABEL: Record<Role, string> = { admin: tk("Admin"), reviewer: tk("Reviewer"), viewer: tk("Viewer") };

/** The mark: a page with a tick, in the brand green of the active theme. */
const LogoMark = ({ size = 28 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" style={{ flex: "none" }}><rect width="32" height="32" rx="7" fill="var(--brand)" /><path d="M9 7.5h10l4.5 4.5v12.5H9z" fill="none" stroke="var(--on-brand)" strokeWidth="2" strokeLinejoin="round" /><path d="M13 17.5l3 3 5-6" fill="none" stroke="var(--on-brand)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" /></svg>
);

const PAGE_IDS = TABS.map((x) => x.id);
const currentRoute = () => parseHash(location.hash, PAGE_IDS);

type T = (s: string, vars?: Record<string, string | number>) => string;

/** How long to keep asking a sleeping server before giving up, and when to start saying so. */
const WAKE_GIVE_UP_MS = 90_000;
const WAKE_SAY_SO_MS = 3_000;

/**
 * Ask /api/health until it answers. A free Render instance sleeps when idle and takes about a minute to start; while it
 * starts, requests hang or come back 502/503. Only the API part of that is visible here: on a fully cold start the
 * browser also waits for this page itself, before any of this code runs.
 */
function useHealth(attempt: number) {
  const [health, setHealth] = useState<{ demo: boolean; resetsOnRestart: boolean; engine: string } | null>(null);
  const [state, setState] = useState<"checking" | "waking" | "failed">("checking");
  const [waited, setWaited] = useState(0);
  useEffect(() => {
    let stop = false;
    const started = Date.now();
    setState("checking"); setWaited(0);
    const tick = window.setInterval(() => {
      const ms = Date.now() - started;
      setWaited(Math.round(ms / 1000));
      if (ms >= WAKE_SAY_SO_MS) setState((s) => (s === "checking" ? "waking" : s));
    }, 1000);
    (async () => {
      while (!stop) {
        const ctrl = new AbortController();
        const cut = window.setTimeout(() => ctrl.abort(), 15_000);
        try {
          const r = await fetch("/api/health", { signal: ctrl.signal, cache: "no-store" });
          if (r.ok) { const h = await r.json(); if (!stop) { setHealth({ demo: !!h.demo, resetsOnRestart: !!(h.resets_on_restart ?? h.in_memory), engine: typeof h.engine === "string" ? h.engine : "" }); } return; }
        } catch { /* asleep, starting or offline: ask again */ } finally { window.clearTimeout(cut); }
        if (Date.now() - started >= WAKE_GIVE_UP_MS) { if (!stop) setState("failed"); return; }
        await new Promise((res) => setTimeout(res, 3000));
      }
    })().finally(() => window.clearInterval(tick));
    return () => { stop = true; window.clearInterval(tick); };
  }, [attempt]);
  return { health, state, waited };
}

function Waking({ t, lang, setLang, failed, waited, retry }: { t: T; lang: Lang; setLang: (l: Lang) => void; failed: boolean; waited: number; retry: () => void }) {
  return (
    <main className="login"><div className="panel" role={failed ? "alert" : "status"} aria-live="polite">
      <div className="row" style={{ gap: 12 }}><LogoMark size={36} /><div className="grow"><h1>invoice-desk</h1></div>
        <button className="chip" style={{ alignSelf: "start" }} onClick={() => setLang(lang === "en" ? "ar" : "en")} aria-label={t("Switch language")}>{lang === "en" ? "العربية" : "English"}</button></div>
      {failed ? <>
        <h2>{t("The demo did not wake up")}</h2>
        <p className="muted">{t("The server has not answered for 90 seconds. It may be down, or your connection may be offline.")}</p>
        <div><button className="btn primary" onClick={retry}>{t("Try again")}</button></div>
      </> : <>
        <div className="row" style={{ gap: 14 }}><span className="spinner" aria-hidden="true" /><h2>{t("Waking up the demo")}</h2></div>
        <p className="muted">{t("This free demo server sleeps when nobody is using it, and starting it again can take about a minute. The page will carry on by itself.")}</p>
        <p className="muted small num">{t("Waiting for {n} seconds", { n: waited })}</p>
      </>}
    </div></main>
  );
}

function Login({ onIn, t, lang, setLang, demo }: { onIn: (r: Role, name: string) => void; t: T; lang: Lang; setLang: (l: Lang) => void; demo: boolean }) {
  const [err, setErr] = useState<string | null>(null);
  const [name, setName] = useState(""); const [pw, setPw] = useState("");
  async function pick(role: Role) {
    try { const r = await demoLogin(role); session.token = r.token; onIn(r.role, r.name); } catch (e) { setErr(t((e as Error).message)); }
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    try { const r = await passwordLogin(name, pw); session.token = r.token; onIn(r.role, r.name); } catch (x) { setErr(t((x as Error).message)); }
  }
  return (
    <main className="login"><div className="panel">
      <div className="row" style={{ gap: 12 }}><LogoMark size={36} /><div className="grow"><h1>invoice-desk</h1><p className="muted">{t("Saudi e-invoice intake with human review")}</p></div>
        <button className="chip" style={{ alignSelf: "start" }} onClick={() => setLang(lang === "en" ? "ar" : "en")} aria-label={t("Switch language")}>{lang === "en" ? "العربية" : "English"}</button></div>
      <Err msg={err} />
      {demo && <div className="roles" role="group" aria-label={t("Sign in as")}>
        <p className="muted small">{t("This is a demo with made-up data. Pick a role to look around.")}</p>
        <button onClick={() => pick("admin")}><b>{t("Admin")}</b><span className="muted small">{t("Everything, including editing rules and settings")}</span></button>
        <button onClick={() => pick("reviewer")}><b>{t("Reviewer")}</b><span className="muted small">{t("Upload invoices and decide the ones waiting for review")}</span></button>
        <button onClick={() => pick("viewer")}><b>{t("Viewer")}</b><span className="muted small">{t("Read-only")}</span></button>
      </div>}
      {!demo && <form className="col" onSubmit={submit}>
        <label className="f">{t("Name")}<input type="text" value={name} onChange={(e) => setName(e.target.value)} autoComplete="username" /></label>
        <label className="f">{t("Password")}<input type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="current-password" /></label>
        <button className="btn primary" type="submit">{t("Sign in")}</button></form>}
    </div></main>
  );
}

export default function App() {
  const [role, setRole] = useState<Role | null>(null);
  const [name, setName] = useState("");
  const [theme, setThemeState] = useState(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
  const [lang, setLangState] = useState<Lang>((document.documentElement.lang as Lang) || "en");
  const [route, setRoute] = useState(currentRoute);
  const [open, setOpen] = useState(false);
  const [cmdk, setCmdk] = useState(false);
  const [queue, setQueue] = useState(0);
  const [toastMsg, setToastMsg] = useState<{ msg: string; kind: "ok" | "err" } | null>(null);
  const [checked, setChecked] = useState(false);

  const setTheme = (t: string) => { document.documentElement.dataset.theme = t; setThemeState(t); try { localStorage.setItem("id-theme", t); } catch { /* blocked */ } };
  const setLang = (l: Lang) => {
    document.documentElement.lang = l; document.documentElement.dir = l === "ar" ? "rtl" : "ltr"; setLangState(l);
    try { localStorage.setItem("id-lang", l); } catch { /* blocked */ }
  };
  const logout = useCallback(() => { session.token = null; setRole(null); }, []);
  useEffect(() => { setUnauthorizedHandler(logout); }, [logout]);
  useMotionSetup();
  const [wakeAttempt, setWakeAttempt] = useState(0);
  const { health, state: wake, waited } = useHealth(wakeAttempt);
  useEffect(() => {
    if (!health) return;
    if (!session.token) { setChecked(true); return; }
    api<{ name: string; role: Role }>("/auth/me").then((m) => { setRole(m.role); setName(m.name); }).catch(() => {}).finally(() => setChecked(true));
  }, [health]);
  useEffect(() => { const h = () => { setRoute(currentRoute()); setOpen(false); }; window.addEventListener("hashchange", h); return () => window.removeEventListener("hashchange", h); }, []);

  // The review badge. A decision lowers it at once (change = -1) and the server's count follows. Only the newest
  // answer counts, so a slow reply from before the decision cannot put the old number back. While invoices are
  // still being processed the count is fetched again every 1.5 s instead of waiting for the 8 s heartbeat.
  const countSeq = useRef(0);
  const countPoll = useRef<number | undefined>(undefined);
  const refreshCounts = useCallback((change = 0) => {
    const seq = ++countSeq.current;
    if (change) setQueue((q) => Math.max(0, q + change));
    api<Stats>("/stats").then((s) => {
      if (seq !== countSeq.current) return;
      setQueue(s.review_queue);
      window.clearTimeout(countPoll.current);
      if (s.by_status.queued + s.by_status.processing > 0) countPoll.current = window.setTimeout(() => refreshCounts(), 1500);
    }).catch(() => {});
  }, []);
  const setQueueCount = useCallback((n: number) => { countSeq.current++; setQueue(n); }, []);
  useEffect(() => { if (role) { refreshCounts(); const id = setInterval(() => refreshCounts(), 8000); return () => { clearInterval(id); window.clearTimeout(countPoll.current); }; } }, [role, refreshCounts]);
  useEffect(() => { if (!toastMsg) return; const id = setTimeout(() => setToastMsg(null), 4000); return () => clearTimeout(id); }, [toastMsg]);

  const go = useCallback((tab: string, arg?: string, query?: string) => { location.hash = buildHash(tab, arg, query); }, []);
  const t = useMemo(() => { setFormatLang(lang); return makeT(lang); }, [lang]);
  const ctx = useMemo(() => ({ t, lang, role: role ?? "viewer", name, toast: (msg: string, kind: "ok" | "err" = "ok") => setToastMsg({ msg, kind }), refreshCounts, setQueueCount, go, engine: health?.engine ?? "" }), [t, lang, role, name, refreshCounts, setQueueCount, go, health?.engine]);

  if (!health) return wake === "checking" ? null : <><Ambient /><Waking t={t} lang={lang} setLang={setLang} failed={wake === "failed"} waited={waited} retry={() => setWakeAttempt((a) => a + 1)} /></>;
  if (!checked) return null;
  if (!role) return <><Ambient /><Login t={t} lang={lang} setLang={setLang} demo={health.demo} onIn={(r, n) => { setRole(r); setName(n); }} /></>;

  const view = (() => {
    switch (route.tab) {
      case "intake": return <Intake />;
      case "runs": return <Runs openId={route.arg ? Number(route.arg) : undefined} />;
      case "review": return <Review openId={route.arg ? Number(route.arg) : undefined} risk={route.risk} />;
      case "rules": return <Rules focusAsk={route.arg === "ask"} />;
      case "vendors": return <Vendors />;
      case "evaluation": return <Evaluation />;
      case "audit": return <Audit />;
      case "settings": return <Settings theme={theme} setTheme={setTheme} lang={lang} setLang={setLang} />;
      default: return <Dashboard />;
    }
  })();

  // The review screen is a workspace: the sidebar becomes an icon rail with search at the top, there is no top bar,
  // and the page itself does not scroll (its three panes do).
  const rail = route.tab === "review";
  const page = TABS.find((x) => x.id === route.tab) ?? TABS[0];
  const otherLang = lang === "en" ? "العربية" : "English";
  const themeLabel = theme === "dark" ? t("Light mode") : t("Dark mode");
  const initials = (name || "?").replace(/^demo-/, "").slice(0, 2).toUpperCase();
  const navItem = (tab: Page) => (
    <button key={tab.id} aria-current={route.tab === tab.id ? "page" : undefined} onClick={() => go(tab.id)} title={rail ? t(tab.label) : undefined}>
      <Icon name={tab.icon} />
      <span className="nav-label">{t(tab.label)}</span>
      {tab.id === "review" && queue > 0 && <span className="count" aria-label={t("{n} waiting", { n: queue })}>{queue}</span>}
    </button>
  );
  const actions = [
    { id: "upload", label: tk("Upload invoices"), icon: "upload" as const, run: () => go("intake") },
    { id: "risk", label: tk("Review high-risk invoices"), icon: "review" as const, run: () => go("review", undefined, RISK_QUERY) },
    { id: "lang", label: lang === "en" ? tk("Switch to Arabic") : tk("Switch to English"), icon: "globe" as const, run: () => setLang(lang === "en" ? "ar" : "en") },
    { id: "theme", label: theme === "dark" ? tk("Light mode") : tk("Dark mode"), icon: theme === "dark" ? "sun" as const : "moon" as const, run: () => setTheme(theme === "dark" ? "light" : "dark") },
    { id: "motion", label: reduceMotionChosen() ? tk("Allow motion") : tk("Reduce motion"), icon: "motion" as const, run: () => setReduceMotion(!reduceMotionChosen()) },
    { id: "out", label: tk("Sign out"), icon: "logout" as const, run: logout },
  ];
  const demoNote = health.demo && (route.tab === "dashboard" || route.tab === "intake") && (
    // "Resets on restart" is true when the database lives in memory, or on a host whose disk is replaced with the container
    <p className="demo-note" role="note">{health.resetsOnRestart ? t("Demo with sample data, sample history spread over 90 days. Resets on restart. Do not upload real invoices.") : t("Demo with sample data, sample history spread over 90 days. Do not upload real invoices.")}</p>
  );

  return (
    <AppCtx.Provider value={ctx}>
      <Ambient calm={rail} />
      {/* phones: a top bar with the mark, the page and search; the full menu opens as a sheet from More */}
      <header className="m-top">
        <LogoMark size={26} /><b className="m-title">{t(page.label)}</b>
        <button className="btn ghost icon" onClick={() => setCmdk(true)} aria-label={t("Search or jump to…")}><Icon name="search" /></button>
        <button className="btn ghost icon" onClick={() => setLang(lang === "en" ? "ar" : "en")} aria-label={t("Switch language")}><Icon name="globe" /></button>
      </header>
      <div className={`shell${rail ? " rail" : ""}`}>
        {open && <div className="side-scrim" onClick={() => setOpen(false)} />}
        <aside className={`side ${open ? "open" : ""}`} aria-label={t("Main")}>
          <div className="brand"><LogoMark /><span className="brand-name">invoice-desk</span></div>
          {rail && <button className="btn ghost icon rail-only rail-search" onClick={() => setCmdk(true)} aria-label={t("Search or jump to (Ctrl+K)")} title="Ctrl+K"><Icon name="search" /></button>}
          <nav className="nav" aria-label={t("Pages")}>{TABS.map(navItem)}</nav>
          <div className="side-foot">
            {rail && <button className="btn ghost icon rail-only" onClick={() => setLang(lang === "en" ? "ar" : "en")} aria-label={t("Switch language")} title={otherLang}><Icon name="globe" /></button>}
            <span className="avatar" aria-hidden="true">{initials}</span>
            <div className="who grow"><b dir="auto">{name}</b><span className="muted small">{t(ROLE_LABEL[role])}</span>{health.engine && <span className="muted small" dir="auto">{engineText(t, health.engine)}</span>}</div>
            <button className="btn ghost icon" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label={themeLabel} title={themeLabel}><Icon name={theme === "dark" ? "sun" : "moon"} /></button>
            <button className="btn ghost icon" onClick={logout} aria-label={t("Sign out")} title={t("Sign out")}><Icon name="logout" flip /></button>
          </div>
        </aside>
        <div className="main-col">
          {!rail && (
            <header className="top">
              <div className="crumbs"><Icon name={page.icon} /><b>{t(page.label)}</b></div>
              <button className="kbar" onClick={() => setCmdk(true)} aria-keyshortcuts="Control+K">
                <Icon name="search" size={16} /><span>{t("Search or jump to…")}</span><span className="keys2" dir="ltr"><kbd>Ctrl</kbd><kbd>K</kbd></span>
              </button>
              {health.demo && <span className="sample-tag">{t("Sample data")}</span>}
              <button className="btn ghost small" onClick={() => setLang(lang === "en" ? "ar" : "en")} aria-label={t("Switch language")}><Icon name="globe" size={16} /><span lang={lang === "en" ? "ar" : "en"}>{otherLang}</span></button>
            </header>
          )}
          <main className={`main${rail ? " main-rail" : ""}`} id="main">
            {demoNote}
            {view}
          </main>
        </div>
      </div>
      <nav className="m-nav" aria-label={t("Main pages")}>
        {MOBILE_NAV.map((x) => (
          <button key={x.id} aria-current={route.tab === x.id ? "page" : undefined} className={x.id === "intake" ? "up" : undefined} onClick={() => go(x.id)}>
            <Icon name={x.icon} /><span>{t(x.label)}</span>
            {x.id === "review" && queue > 0 && <span className="count" aria-label={t("{n} waiting", { n: queue })}>{queue}</span>}
          </button>
        ))}
        <button onClick={() => setOpen(true)} aria-expanded={open}><Icon name="more" /><span>{t("More")}</span></button>
      </nav>
      <CommandBar open={cmdk} setOpen={setCmdk} pages={TABS} actions={actions} />
      {toastMsg && <div className={`toast notice ${toastMsg.kind === "err" ? "err" : "ok"}`} role="status">{t(toastMsg.msg)}</div>}
    </AppCtx.Provider>
  );
}

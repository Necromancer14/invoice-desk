import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import type { QueueItem } from "./types";
import { money, useApp } from "./common";
import { Icon, type IconName } from "./icons";

export type Page = { id: string; label: string; icon: IconName; key?: string };
type Cmd = { id: string; group: "jump" | "inv" | "act"; label: ReactNode; text: string; icon: IconName; meta?: ReactNode; run: () => void };

/** Typing in a field: single-letter shortcuts stand aside. */
export const typing = (e: KeyboardEvent) => {
  const el = e.target as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
};

/**
 * Ctrl+K (or Cmd+K) anywhere: jump to a page, open a waiting invoice, or run an action. G then a letter jumps
 * straight to a page. A dialog with a combobox and a listbox: arrows move, Enter opens, Escape closes and puts focus
 * back where it was.
 */
export function CommandBar({ open, setOpen, pages, actions }: {
  open: boolean; setOpen: (o: boolean) => void; pages: Page[];
  actions: { id: string; label: string; icon: IconName; run: () => void }[];
}) {
  const { t, go } = useApp();
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const opener = useRef<HTMLElement | null>(null);

  // the global keys: Ctrl+K toggles, G then a letter jumps (not while typing). The handler reads `open` from a ref,
  // so a key pressed straight after closing never sees the old value and toggles the wrong way.
  const isOpen = useRef(open);
  isOpen.current = open;
  useEffect(() => {
    let pending = 0;
    const h = (e: KeyboardEvent) => {
      const open = isOpen.current;
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); isOpen.current = !open; setOpen(!open); return; }
      if (open || typing(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      if (pending && Date.now() - pending < 1200) {
        const p = pages.find((x) => x.key === e.key.toLowerCase());
        pending = 0;
        if (p) { e.preventDefault(); e.stopImmediatePropagation(); go(p.id); }
        return;
      }
      if (e.key === "g") pending = Date.now();
    };
    window.addEventListener("keydown", h, true);
    return () => window.removeEventListener("keydown", h, true);
  }, [setOpen, pages, go]);

  // a layout effect, so focus moves and the old search is cleared in the same step as opening and closing: with a
  // deferred effect a quick Ctrl+K could reopen the bar before the last search was cleared
  useLayoutEffect(() => {
    if (!open) return;
    opener.current = document.activeElement as HTMLElement | null;
    input.current?.focus();
    api<QueueItem[]>("/review/queue").then(setQueue).catch(() => setQueue([]));
    // cleared on close, not on open, so keys typed the moment it opens never land after the last search
    return () => { setQ(""); setAt(0); if (opener.current?.isConnected) opener.current.focus(); };
  }, [open]);

  const all: Cmd[] = useMemo(() => [
    ...pages.map((p): Cmd => ({ id: `p-${p.id}`, group: "jump", label: t(p.label), text: t(p.label), icon: p.icon, run: () => go(p.id),
      meta: p.key ? <span className="keys2" dir="ltr"><kbd>G</kbd><kbd>{p.key.toUpperCase()}</kbd></span> : undefined })),
    ...queue.map((i): Cmd => {
      const name = i.seller || i.filename;
      return { id: `i-${i.id}`, group: "inv", icon: "doc", run: () => go("review", String(i.id)),
        text: [name, i.invoice_number, i.filename, String(i.id)].filter(Boolean).join(" "),
        label: <><span className="cmdk-name" dir="auto">{name}</span>{i.invoice_number && <bdi dir="ltr" className="muted small">{i.invoice_number}</bdi>}</>,
        meta: <bdi dir="ltr" className="num">{money(i.total, i.currency)}</bdi> };
    }),
    ...actions.map((a): Cmd => ({ id: `a-${a.id}`, group: "act", label: t(a.label), text: t(a.label), icon: a.icon, run: a.run })),
  ], [pages, queue, actions, t, go]);

  const s = q.trim().toLowerCase();
  const shown = s ? all.filter((c) => c.text.toLowerCase().includes(s)) : all.filter((c) => c.group !== "inv" || all.indexOf(c) < pages.length + 6);
  const sel = Math.min(at, Math.max(0, shown.length - 1));
  useEffect(() => { document.getElementById(`cmd-${shown[sel]?.id}`)?.scrollIntoView({ block: "nearest" }); }, [sel, shown]);
  if (!open) return null;

  const pick = (c: Cmd | undefined) => { if (!c) return; setOpen(false); c.run(); };
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setAt((sel + 1) % Math.max(1, shown.length)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setAt((sel - 1 + shown.length) % Math.max(1, shown.length)); }
    else if (e.key === "Enter") { e.preventDefault(); pick(shown[sel]); }
    else if (e.key === "Escape") { e.preventDefault(); setOpen(false); }
    else if (e.key === "Tab") e.preventDefault();   // the input is the only stop; the list is reached with the arrows
  };
  const GROUPS = [["jump", t("Jump to")], ["inv", t("Waiting invoices")], ["act", t("Actions")]] as const;
  return (
    <div className="cmdk-scrim" onMouseDown={(e) => { if (e.target === e.currentTarget) setOpen(false); }}>
      <div className="cmdk" role="dialog" aria-modal="true" aria-label={t("Command bar")}>
        <div className="cmdk-in">
          <Icon name="search" />
          <input ref={input} value={q} onChange={(e) => { setQ(e.target.value); setAt(0); }} onKeyDown={keys}
            role="combobox" aria-expanded="true" aria-controls="cmdk-list" aria-autocomplete="list"
            aria-activedescendant={shown[sel] ? `cmd-${shown[sel].id}` : undefined}
            placeholder={t("Search or jump to…")} aria-label={t("Search or jump to…")} />
          <kbd>Esc</kbd>
        </div>
        <div className="cmdk-list" id="cmdk-list" role="listbox" aria-label={t("Results")}>
          {GROUPS.map(([g, name]) => {
            const items = shown.filter((c) => c.group === g);
            if (!items.length) return null;
            return (
              <div key={g} role="group" aria-labelledby={`cmdg-${g}`}>
                <div className="cmdk-group" id={`cmdg-${g}`} role="presentation">{name}</div>
                {items.map((c) => {
                  const on = shown[sel]?.id === c.id;
                  return (
                    <div key={c.id} id={`cmd-${c.id}`} role="option" aria-selected={on} className={`cmdk-item${on ? " on" : ""}`}
                      onMouseMove={() => setAt(shown.indexOf(c))} onMouseDown={(e) => e.preventDefault()} onClick={() => pick(c)}>
                      <Icon name={c.icon} /><span className="cmdk-label">{c.label}</span>{c.meta && <span className="meta">{c.meta}</span>}
                    </div>
                  );
                })}
              </div>
            );
          })}
          {!shown.length && <p className="cmdk-none muted">{t("Nothing matches.")}</p>}
        </div>
        <div className="cmdk-foot" aria-hidden="true"><span><kbd>↑</kbd><kbd>↓</kbd>{t("move")}</span><span><kbd>↵</kbd>{t("open")}</span><span><kbd>Esc</kbd>{t("close")}</span></div>
      </div>
    </div>
  );
}

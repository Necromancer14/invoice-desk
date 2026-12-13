import { useEffect } from "react";

/** The slow emerald and gold light behind every page. `calm` (the review screen): fainter and slower. */
export const Ambient = ({ calm = false }: { calm?: boolean }) => (
  <div className={`amb${calm ? " calm" : ""}`} aria-hidden="true"><i className="e1" /><i className="g1" /><i className="e2" /></div>
);

const KEY = "id-motion";

/** True when motion should be kept to a minimum: the Settings switch, or the device setting. */
export function reducedMotion(): boolean {
  return document.documentElement.dataset.motion === "reduce" || matchMedia("(prefers-reduced-motion: reduce)").matches;
}
/** What the Settings switch says on this browser (the device setting is separate and always respected). */
export const reduceMotionChosen = () => document.documentElement.dataset.motion === "reduce";
export function setReduceMotion(on: boolean) {
  if (on) document.documentElement.dataset.motion = "reduce"; else delete document.documentElement.dataset.motion;
  try { localStorage.setItem(KEY, on ? "reduce" : "full"); } catch { /* blocked */ }
}

/** Every surface the pointer glow follows. The review screen's queue rows, check rows and tabs, and the command bar's
 *  results are in the list like everything else: there is one handler for the whole app, not one per screen. */
export const GLOW_SELECTOR = ".btn, .glow, .panel, .tile, .wl li, .rv-qi, .rv-ck, .rv-tabs button, .cmdk-item, .nav button, .chip, .roles button, .rowglow, .rulecard, .seg button, .provider, .welcome";

/** Once per app: the glow follows the pointer over buttons and opted-in cards (a layer moved with transform, set
 *  through --gx/--gy), and the light rests while the tab is hidden.
 *
 *  The position is worked out from where the pointer last was, not only from pointer events. A pane that scrolls under a
 *  pointer that is not moving (the review screen has three of them) fires no pointer event, so the row that slides under
 *  the pointer would be hovered with its glow still parked off the edge. Scrolling in any pane (scroll does not bubble,
 *  so it is heard in the capture phase), a finished animation, a click or a key press therefore put the glow back under
 *  the pointer for whatever is there now. */
export function useMotionSetup() {
  useEffect(() => {
    let at: { x: number; y: number } | null = null;
    const place = (x: number, y: number, from: Element | null | undefined) => {
      // every glowing element under the pointer, innermost first: a button inside a tile moves both glows
      for (let el = from?.closest?.(GLOW_SELECTOR) as HTMLElement | null | undefined; el; el = el.parentElement?.closest(GLOW_SELECTOR) as HTMLElement | null) {
        const r = el.getBoundingClientRect();
        el.style.setProperty("--gx", `${x - r.left}px`);
        el.style.setProperty("--gy", `${y - r.top}px`);
      }
    };
    const move = (e: PointerEvent) => {
      if (e.pointerType === "touch") { at = null; return; }
      at = { x: e.clientX, y: e.clientY };
      if (!reducedMotion()) place(e.clientX, e.clientY, e.target as Element | null);
    };
    let queued = 0;
    const settle = () => {
      if (queued || !at) return;
      queued = requestAnimationFrame(() => {
        queued = 0;
        if (at && !reducedMotion()) place(at.x, at.y, document.elementFromPoint(at.x, at.y));
      });
    };
    const gone = () => { at = null; };
    const vis = () => document.documentElement.classList.toggle("tab-hidden", document.hidden);
    document.addEventListener("pointermove", move, { passive: true });
    document.addEventListener("scroll", settle, { capture: true, passive: true });
    document.addEventListener("animationend", settle, true);
    document.addEventListener("click", settle, true);
    document.addEventListener("keyup", settle, true);
    document.documentElement.addEventListener("pointerleave", gone);
    window.addEventListener("blur", gone);
    document.addEventListener("visibilitychange", vis);
    return () => {
      cancelAnimationFrame(queued);
      document.removeEventListener("pointermove", move);
      document.removeEventListener("scroll", settle, true);
      document.removeEventListener("animationend", settle, true);
      document.removeEventListener("click", settle, true);
      document.removeEventListener("keyup", settle, true);
      document.documentElement.removeEventListener("pointerleave", gone);
      window.removeEventListener("blur", gone);
      document.removeEventListener("visibilitychange", vis);
    };
  }, []);
}

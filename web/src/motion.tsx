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

/** Once per app: the glow follows the pointer over buttons and opted-in cards (a layer moved with transform, set
 *  through --gx/--gy), and the light rests while the tab is hidden. */
export function useMotionSetup() {
  useEffect(() => {
    const SEL = ".btn, .glow, .panel, .tile, .wl li, .rv-qi, .nav button, .chip, .roles button, .rowglow, .rulecard, .seg button, .provider, .welcome";
    const move = (e: PointerEvent) => {
      if (reducedMotion()) return;
      // every glowing element under the pointer, innermost first: a button inside a tile moves both glows
      for (let el = (e.target as Element | null)?.closest?.(SEL) as HTMLElement | null | undefined; el; el = el.parentElement?.closest(SEL) as HTMLElement | null) {
        const r = el.getBoundingClientRect();
        el.style.setProperty("--gx", `${e.clientX - r.left}px`);
        el.style.setProperty("--gy", `${e.clientY - r.top}px`);
      }
    };
    const vis = () => document.documentElement.classList.toggle("tab-hidden", document.hidden);
    document.addEventListener("pointermove", move, { passive: true });
    document.addEventListener("visibilitychange", vis);
    return () => { document.removeEventListener("pointermove", move); document.removeEventListener("visibilitychange", vis); };
  }, []);
}

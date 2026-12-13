/** Places the label of every highlight ring (`.hl[data-label]`) where it covers nothing on the document.
 *
 *  A label may sit above the ring, below it, or in the margin at either side. The first spot that is clear wins: no
 *  document text under it (found from the page picture's pixels, or from the text's own boxes), no other ring, no other
 *  label, and inside the page. When no spot is clear the label is only shown while the ring is hovered or focused
 *  (`data-pos="hover"`; the ring then takes focus with the keyboard). Works in either reading direction. */
type R = { l: number; t: number; r: number; b: number };
const hit = (a: R, b: R) => a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b;
const inside = (a: R, b: R) => a.l >= b.l && a.r <= b.r && a.t >= b.t && a.b <= b.b;
const box = (e: Element): R => { const x = e.getBoundingClientRect(); return { l: x.left, t: x.top, r: x.right, b: x.bottom }; };

const GAP = 4, SIDE = 6, H = 19;  // gap above or below, gap at the side, label height (11px type, 1.5 line, 1px padding)
let ctx: CanvasRenderingContext2D | null | undefined;
function labelWidth(text: string): number {
  if (ctx === undefined) { try { ctx = document.createElement("canvas").getContext("2d"); } catch { ctx = null; } }
  if (!ctx) return text.length * 7.5 + 16;
  ctx.font = "600 11px 'IBM Plex Sans', 'IBM Plex Sans Arabic', sans-serif";
  return ctx.measureText(text).width + 16;  // 12px padding, a little slack
}

type Pixels = { data: Uint8ClampedArray; w: number; h: number };
const pixelCache = new WeakMap<HTMLImageElement, Pixels | null>();
/** The page picture, shrunk to at most 800 px wide, so a label's area can be checked for ink. */
function pixels(img: HTMLImageElement): Pixels | null {
  if (!img.complete || !img.naturalWidth) return null;
  if (pixelCache.has(img)) return pixelCache.get(img)!;
  let out: Pixels | null = null;
  try {
    const k = Math.min(1, 800 / img.naturalWidth), w = Math.max(1, Math.round(img.naturalWidth * k)), h = Math.max(1, Math.round(img.naturalHeight * k));
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    const g = c.getContext("2d", { willReadFrequently: true });
    if (g) { g.drawImage(img, 0, 0, w, h); out = { data: g.getImageData(0, 0, w, h).data, w, h }; }
  } catch { out = null; }
  pixelCache.set(img, out);
  return out;
}
/** True when the area holds printed marks. A picture that cannot be read counts as busy, so the label then waits for hover. */
function inked(img: HTMLImageElement, area: R): boolean {
  const px = pixels(img);
  if (!px) return true;
  const at = box(img), sx = px.w / (at.r - at.l), sy = px.h / (at.b - at.t);
  const x0 = Math.max(0, Math.floor((area.l - at.l) * sx)), x1 = Math.min(px.w, Math.ceil((area.r - at.l) * sx));
  const y0 = Math.max(0, Math.floor((area.t - at.t) * sy)), y1 = Math.min(px.h, Math.ceil((area.b - at.t) * sy));
  let dark = 0, all = 0;
  for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
    const i = (y * px.w + x) * 4, lum = (px.data[i] * 3 + px.data[i + 1] * 6 + px.data[i + 2]) / 10;
    all++;
    if (px.data[i + 3] > 40 && lum < 205) dark++;
  }
  return all === 0 || dark / all > 0.006;
}

/** The boxes of all text under `root` that is not inside a ring. */
function textBoxes(root: HTMLElement): R[] {
  const out: R[] = [];
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    if (!n.nodeValue || !n.nodeValue.trim() || n.parentElement?.closest(".hl, .sr-only")) continue;
    range.selectNodeContents(n);
    for (const x of Array.from(range.getClientRects())) if (x.width > 0 && x.height > 0) out.push({ l: x.left + 1, t: x.top + 1, r: x.right - 1, b: x.bottom - 1 });
  }
  return out;
}

export function placeLabels(root: HTMLElement): void {
  const rings = Array.from(root.querySelectorAll<HTMLElement>(".hl"));
  const marks = rings.filter((m) => m.dataset.label);
  if (!marks.length) return;
  const area = box(root);
  const ringBoxes = rings.map((m) => { const b = box(m); return { l: b.l - 2, t: b.t - 2, r: b.r + 2, b: b.b + 2 }; });
  let words: R[] | null = null;
  const taken: R[] = [];
  for (const m of marks) {
    const b = box(m), w = labelWidth(m.dataset.label!), rtl = getComputedStyle(m).direction === "rtl";
    const page = m.closest(".pg");
    const img = page ? page.querySelector("img") : null;
    const limit = img ? box(img) : area;
    const midY = (b.t + b.b) / 2;
    const flush = rtl ? { l: b.r + 2 - w, r: b.r + 2 } : { l: b.l - 2, r: b.l - 2 + w };   // aligned to the start edge of the ring
    const spots: [string, R][] = [
      ["above", { ...flush, t: b.t - GAP - H, b: b.t - GAP }],
      ["below", { ...flush, t: b.b + GAP, b: b.b + GAP + H }],
      ["right", { l: b.r + SIDE, r: b.r + SIDE + w, t: midY - H / 2, b: midY + H / 2 }],
      ["left", { l: b.l - SIDE - w, r: b.l - SIDE, t: midY - H / 2, b: midY + H / 2 }],
    ];
    let chosen = "hover";
    for (const [name, r] of spots) {
      const room = { l: limit.l, r: limit.r, t: img ? limit.t : -1e9, b: img ? limit.b : 1e9 };
      if (!inside(r, room)) continue;
      if (ringBoxes.some((x) => hit(r, x)) || taken.some((x) => hit(r, x))) continue;
      if (img ? inked(img, r) : (words ??= textBoxes(root)).some((x) => hit(r, x))) continue;
      chosen = name; taken.push(r); break;
    }
    m.dataset.pos = chosen;
    if (chosen === "hover") { m.tabIndex = 0; } else { m.removeAttribute("tabindex"); }
  }
}

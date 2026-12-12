// v5 design options: renders one static mock screen from URL parameters. Sample data only; not part of the app.
//   ?opt=ledger|harbor|nakheel &mode=light|dark &lang=en|ar &screen=review|dashboard &device=desktop|mobile
//   &state=hl:iban|hl:total|hl:po|hl:qr , cmdk , drawer , tab:document|checks|copilot   &still=1 (end state, for screenshots)
//   Nakheel revision 3 adds: &screen=settings , &state=welcome|loading (dashboard) , &state=empty (review) , &motion=reduce
const P = new URLSearchParams(location.search);
const opt = P.get("opt") || "nakheel", mode = P.get("mode") || "light", lang = P.get("lang") || "en";
const screen = P.get("screen") || "review", device = P.get("device") || "desktop", still = P.get("still") === "1";
const state = new Set((P.get("state") || "").split(",").filter(Boolean));
const stateVal = (k, d) => { for (const s of state) if (s.startsWith(k + ":")) return s.slice(k.length + 1); return d; };
const root = document.documentElement;
Object.assign(root.dataset, { option: opt, mode, device });
root.lang = lang; root.dir = lang === "ar" ? "rtl" : "ltr";
if (still) root.classList.add("still");
const L = (en, ar) => (lang === "ar" ? ar : en);
// Reduce motion: the device setting, or the Settings switch (remembered per browser; ?motion=reduce forces it).
const motionPref = P.get("motion") || localStorage.getItem("v5-motion") || "";
if (motionPref === "reduce") root.dataset.motion = "reduce";
const reduced = still || motionPref === "reduce" || matchMedia("(prefers-reduced-motion: reduce)").matches;
// Ambient light rests while the tab is hidden.
document.addEventListener("visibilitychange", () => root.classList.toggle("tab-hidden", document.hidden));
const AMB = `<div class="amb" aria-hidden="true"><i class="e1"></i><i class="g1"></i><i class="e2"></i></div>`;
/** The review screen's light: behind the opaque panes, fainter and slower. */
const AMB_CALM = AMB.replace('class="amb"', 'class="amb calm"');

// ---------- icons ----------
const PATHS = {
  dash: "M3 13h8V3H3zM13 21h8V11h-8zM3 21h8v-6H3zM13 9h8V3h-8z", upload: "M12 16V4M7 9l5-5 5 5M4 20h16", runs: "M4 6h16M4 12h16M4 18h10",
  review: "M9 11l3 3 8-8M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9", rules: "M4 7h10M18 7h2M4 17h4M12 17h8M14 5v4M8 15v4",
  vendors: "M3 21h18M5 21V8l7-5 7 5v13M9 21v-6h6v6", eval: "M4 20V10M10 20V4M16 20v-8M22 20H2",
  audit: "M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6M8 13h8M8 17h5", gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM4 12h2M18 12h2M12 4v2M12 18v2M6.3 6.3l1.4 1.4M16.3 16.3l1.4 1.4M6.3 17.7l1.4-1.4M16.3 7.7l1.4-1.4",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-4.3-4.3", locate: "M12 2v4M12 18v4M2 12h4M18 12h4M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 17l.7 1.8 1.8.7-1.8.7L19 22l-.7-1.8-1.8-.7 1.8-.7z", x: "M6 6l12 12M18 6L6 18", check: "M5 12l5 5 9-10",
  alert: "M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z", minus: "M8 12h8",
  menu: "M4 6h16M4 12h16M4 18h16", chevL: "M15 18l-6-6 6-6", chevR: "M9 18l6-6-6-6", plus: "M12 5v14M5 12h14", moon: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
  doc: "M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6", clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  more: "M5 12h.01M12 12h.01M19 12h.01", shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM12 8v5M12 16h.01", globe: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18",
  zoom: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-4.3-4.3M8 11h6M11 8v6", filter: "M4 5h16l-6 8v6l-4-2v-4z", enter: "M9 10l-5 5 5 5M20 4v7a4 4 0 0 1-4 4H4",
};
const I = (n, cls = "", flip = false) => `<svg class="ico ${cls} ${flip ? "flip" : ""}" viewBox="0 0 24 24" aria-hidden="true"><path d="${PATHS[n]}"/></svg>`;
const ltr = (s, cls = "") => `<bdi dir="ltr" class="${cls}">${s}</bdi>`;
const n = (v, d = 0, cls = "") => `<span class="num ${cls}" data-count="${v}" data-dec="${d}">${fmt(v, d)}</span>`;
function fmt(v, d) { return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }); }

// ---------- sample data ----------
const QUEUE = [
  { seller: "Sahara Fleet Rentals", no: "SFR-2026-0117", amt: 318781.43, cur: "SAR", fails: 2, age: L("2 days ago", "منذ يومين"), risk: true },
  { seller: "البحر الأحمر للخدمات اللوجستية", no: "RSL-2026-0189", amt: 913.31, cur: "SAR", fails: 1, age: L("2 days ago", "منذ يومين") },
  { seller: "Hejaz Catering Services", no: "HCS-2026-0192", amt: 12420.66, cur: "SAR", fails: 1, age: L("yesterday", "أمس") },
  { seller: "Zaman Software Solutions", no: "ZSS-2026-0116", amt: 56867.59, cur: "USD", fails: 2, age: L("15 hr ago", "منذ 15 ساعة") },
  { seller: "Al Waha Technology", no: "AWT-2026-0178", amt: 17367.47, cur: "SAR", fails: 1, age: L("13 hr ago", "منذ 13 ساعة") },
  { seller: "Gulf Horizon Consulting", no: "GHC-2026-0190", amt: 713.28, cur: "SAR", fails: 1, age: L("11 hr ago", "منذ 11 ساعة"), risk: true },
];
// Nakheel v2 shows a fuller queue (9) to prove the tighter rows; the other options keep their 6.
const NK = opt === "nakheel";
if (NK) QUEUE.push(
  { seller: "Tihama Office Supplies", no: "TOS-2026-0204", amt: 4210.5, cur: "SAR", fails: 1, age: L("9 hr ago", "منذ 9 ساعات") },
  { seller: "نجد للصيانة والتشغيل", no: "NMC-2026-0311", amt: 28940, cur: "SAR", fails: 2, age: L("6 hr ago", "منذ 6 ساعات") },
  { seller: "Qassim Medical Supply", no: "QMS-2026-0122", amt: 9875.25, cur: "SAR", fails: 1, age: L("2 hr ago", "منذ ساعتين") });
const QN = QUEUE.length, RISKN = QUEUE.filter((q) => q.risk).length, BIGN = QUEUE.filter((q) => q.amt > 50000).length;
const failsText = (k) => L(`${k} ${k === 1 ? "check" : "checks"} failed`, k === 1 ? "فحص واحد لم ينجح" : "فحصان لم ينجحا");

const CHECKS = [
  { id: "iban", st: "fail", high: true, name: L("IBAN matches the vendor master", "الآيبان مطابق لسجل الموردين"),
    why: L("The IBAN on the invoice ends in 1234. The vendor master has one ending in 7519.", "الآيبان في الفاتورة ينتهي بـ 1234، والمسجّل في سجل الموردين ينتهي بـ 7519."),
    effect: L("sends to review", "تُحال إلى المراجعة"), tag: L("IBAN differs from the vendor master", "الآيبان يختلف عن سجل الموردين") },
  { id: "total", st: "fail", name: L("Total above 50,000 needs a second look", "الإجمالي أعلى من 50,000 ويحتاج إلى نظرة ثانية"),
    why: L("High value invoice: the total 318,781.43 exceeds 50,000.", "فاتورة عالية القيمة: الإجمالي 318,781.43 يتجاوز 50,000."),
    effect: L("sends to review", "تُحال إلى المراجعة"), tag: L("Total above 50,000", "الإجمالي أعلى من 50,000") },
  { id: "po", st: "skip", name: L("Invoice is within the purchase order", "الفاتورة ضمن أمر الشراء"),
    why: L("No PO number on the invoice, so this check could not run.", "لا يوجد رقم أمر شراء في الفاتورة، لذلك لم يُطبَّق هذا الفحص."), tag: L("No PO number", "لا يوجد رقم أمر شراء") },
];
const PASSED = 16;

// ---------- shared pieces ----------
const NAV = [["dash", L("Dashboard", "لوحة المتابعة")], ["upload", L("Upload invoices", "رفع الفواتير")], ["runs", L("Runs", "العمليات")],
  ["review", L("Review queue", "قائمة المراجعة"), QN], ["rules", L("Rules", "القواعد")], ["vendors", L("Vendors", "الموردون")],
  ["eval", L("Evaluation", "التقييم")], ["audit", L("Audit log", "سجل التدقيق")], ["gear", L("Settings", "الإعدادات")]];

function sidebar(active, rail) {
  return `<nav class="side ${rail ? "rail" : ""}" aria-label="${L("Main", "الرئيسية")}">
    <div class="brandmark"><span class="logo">${I("check", "s")}</span>${rail ? "" : "invoice-desk"}</div>
    ${NK && rail ? `<button class="btn ghost icon nk-railsearch" data-open-cmdk aria-label="${L("Search or jump to (Ctrl+K)", "ابحث أو انتقل (Ctrl+K)")}" title="Ctrl+K">${I("search")}</button>` : ""}
    <div class="nav">${NAV.map(([ic, label, c]) => `<a href="#" class="${ic === active ? "on" : ""}" title="${label}">${I(ic)}${rail ? "" : `<span>${label}</span>`}${c ? `<span class="count">${c}</span>` : ""}</a>`).join("")}</div>
    <div class="side-foot">${NK && rail ? `<button class="btn ghost sm icon" aria-label="${L("العربية", "English")}" title="${L("العربية", "English")}">${I("globe", "s")}</button>` : ""}<span class="avatar">NA</span>${rail ? "" : `<div class="grow"><b>${L("Noura", "نورة")}</b><div class="muted small">${L("Reviewer", "مراجِعة")}</div></div>`}
      <button class="btn ghost sm icon" aria-label="${L("Dark mode", "الوضع الداكن")}">${I("moon", "s")}</button></div>
  </nav>`;
}
function topbar(crumbs, extra = "") {
  return `<header class="top"><div class="crumbs">${crumbs}</div>
    <button class="kbar" data-open-cmdk>${I("search", "s")}<span>${L("Search or jump to…", "ابحث أو انتقل إلى…")}</span><bdi dir="ltr" class="keys2"><kbd>Ctrl</kbd> <kbd>K</kbd></bdi></button>
    ${extra}<span class="sample">${L("Sample data", "بيانات تجريبية")}</span>
    <button class="btn ghost sm">${I("globe", "s")}${L("العربية", "English")}</button></header>`;
}

// QR code: three finder squares and a fixed pseudo-random pattern.
function qr() {
  let seed = 7, cells = "";
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  const finder = (x, y) => `<rect x="${x}" y="${y}" width="7" height="7" fill="#1a1d1b"/><rect x="${x + 1}" y="${y + 1}" width="5" height="5" fill="#fff"/><rect x="${x + 2}" y="${y + 2}" width="3" height="3" fill="#1a1d1b"/>`;
  for (let y = 0; y < 25; y++) for (let x = 0; x < 25; x++) {
    const inF = (x < 8 && y < 8) || (x > 16 && y < 8) || (x < 8 && y > 16);
    if (!inF && rnd() > 0.52) cells += `<rect x="${x}" y="${y}" width="1" height="1"/>`;
  }
  return `<svg viewBox="-1 -1 27 27" shape-rendering="crispEdges" aria-label="QR code"><rect x="-1" y="-1" width="27" height="27" fill="#fff"/><g fill="#1a1d1b">${cells}</g>${finder(0, 0)}${finder(18, 0)}${finder(0, 18)}</svg>`;
}

function paper() {
  return `<article class="paper" dir="ltr" lang="en" aria-label="${L("Original invoice", "الفاتورة الأصلية")}">
    <div class="pp-head">
      <div><div class="pp-logo">SF</div><b>Sahara Fleet Rentals</b><div class="ar" dir="rtl" style="text-align:left">صحارى لتأجير الأساطيل</div>
        <div class="pp-muted">King Fahd Road, Riyadh · CR 1010 456 789</div></div>
      <div class="pp-title"><b>TAX INVOICE</b><div class="ar" dir="rtl">فاتورة ضريبية</div></div>
    </div>
    <div class="pp-grid">
      <div class="pp-kv"><span>Invoice no. <span class="ar">رقم الفاتورة</span></span><b>SFR-2026-0117</b></div>
      <div class="pp-kv"><span>Seller VAT <span class="ar">الرقم الضريبي</span></span><b>382689849788753</b></div>
      <div class="pp-kv"><span>Issue date <span class="ar">تاريخ الإصدار</span></span><b>2026-09-15</b></div>
      <div class="pp-kv"><span>Due date <span class="ar">تاريخ الاستحقاق</span></span><b>2026-10-15</b></div>
    </div>
    <div class="pp-parties">
      <div><h4>Bill to · <span class="ar">فاتورة إلى</span></h4><b>Al Amal Clinics</b> · <span class="ar">عيادات الأمل</span><div class="pp-muted">Prince Sultan St, Jeddah</div></div>
      <div><h4>Reference</h4><div class="pp-kv" data-anchor="po"><span>PO number <span class="ar">أمر الشراء</span></span><b>—</b></div>
        <div class="pp-kv"><span>Buyer VAT</span><b>—</b></div></div>
    </div>
    <table class="pp-lines"><thead><tr><th>Description · <span class="ar">الوصف</span></th><th class="n">Qty</th><th class="n">Unit price</th><th class="n">Amount</th></tr></thead><tbody>
      <tr><td>Fleet lease, 12 vehicles, September 2026</td><td class="n">12</td><td class="n">18,500.00</td><td class="n">222,000.00</td></tr>
      <tr><td>Fuel cards, September 2026</td><td class="n">1</td><td class="n">39,201.24</td><td class="n">39,201.24</td></tr>
      <tr><td>Driver services</td><td class="n">4</td><td class="n">4,000.00</td><td class="n">16,000.00</td></tr>
    </tbody></table>
    <div class="pp-totals">
      <div class="pp-kv"><span>Subtotal · <span class="ar">المجموع</span></span><b>277,201.24</b></div>
      <div class="pp-kv"><span>VAT 15% · <span class="ar">الضريبة</span></span><b>41,580.19</b></div>
      <div class="pp-kv grand" data-anchor="total"><span>Total SAR · <span class="ar">الإجمالي</span></span><b>318,781.43</b></div>
    </div>
    <div class="pp-foot">
      <div class="pp-bank" data-anchor="iban"><div class="pp-muted">Bank transfer · <span class="ar">تحويل بنكي</span></div>
        <div>IBAN <code>SA44 2000 0001 2345 6789 1234</code></div><div class="pp-muted">Account name: Sahara Fleet Rentals</div></div>
      <div class="pp-qr" data-anchor="qr">${qr()}</div>
    </div>
  </article>`;
}

function checkCard(c, on, pulse) {
  const mark = c.st === "fail" ? (c.high ? I("shield", "s") : I("alert", "s")) : c.st === "skip" ? I("minus", "s") : I("check", "s");
  return `<div class="ck ${c.st} ${c.high ? "high" : ""} ${on ? "on" : ""} ${pulse && c.st === "fail" ? "pulse" : ""}" data-check="${c.id}" role="button" tabindex="0">
    <span class="ck-mark">${mark}</span>
    <div><div class="ck-name"><span>${c.name}</span>${c.high ? `<span class="pill risk">${L("High risk", "عالية الخطورة")}</span>` : ""}</div>
      <div class="ck-why small">${c.why}</div>
      <div class="ck-foot">${c.st === "fail" ? `<span class="ck-effect">${c.effect}</span>` : `<span class="muted">${L("Could not run", "لم يُطبَّق")}</span>`}
        <span class="locate">${I("locate", "s")}${on ? L("Shown on the invoice", "معروض في الفاتورة") : L("Show on invoice", "اعرضه في الفاتورة")}</span></div></div>
  </div>`;
}
function checksBlock(hl) {
  return `${CHECKS.map((c) => checkCard(c, c.id === hl, true)).join("")}
    <div class="passed" style="margin-top:8px"><span class="ck-mark">${I("check", "s")}</span>${L(`Passed checks (${PASSED})`, `الفحوص الناجحة (${PASSED})`)}<span class="grow"></span>${I("chevR", "s", true)}</div>`;
}
function fieldsBlock() {
  const F = [[L("Invoice number", "رقم الفاتورة"), "SFR-2026-0117"], [L("Issue date", "تاريخ الإصدار"), "2026-09-15"], [L("Seller", "البائع"), "Sahara Fleet Rentals"],
    [L("Seller VAT number", "الرقم الضريبي للبائع"), "382689849788753"], [L("Buyer", "المشتري"), "Al Amal Clinics"], [L("Buyer VAT number", "الرقم الضريبي للمشتري"), null],
    [L("Subtotal", "المجموع قبل الضريبة"), "277,201.24"], [L("VAT amount", "مبلغ الضريبة"), "41,580.19"], [L("IBAN", "الآيبان"), "SA44 …1234", "flag"], [L("PO number", "رقم أمر الشراء"), null]];
  return `<div class="fields">${F.map(([k, v, f]) => `<div class="fld ${v == null ? "miss" : ""} ${f || ""}"><span>${k}</span><b>${v == null ? L("Missing", "غير موجود") : ltr(v)}</b></div>`).join("")}</div>`;
}
function copilotBlock() {
  return `<div class="copilot">
    <div class="eyebrow" style="display:flex;gap:6px;align-items:center">${I("spark", "s")}${L("Review copilot · suggests, never decides", "مساعد المراجعة · يقترح ولا يقرّر")}</div>
    <div class="rec">${L("Hold and confirm the bank account", "أوقفها وتحقّق من الحساب البنكي")}</div>
    <p>${L("The IBAN differs from the one on file for this vendor, on an invoice of 318,781.43 SAR. Confirm the change with the vendor using the phone number in the vendor master, not the one on the invoice.",
      "الآيبان يختلف عن المسجّل لهذا المورد، في فاتورة بقيمة 318,781.43 ريال. أكّد التغيير مع المورد عبر رقم الهاتف المسجّل في سجل الموردين، لا الرقم المكتوب في الفاتورة.")}</p>
    <div class="oks">${[L("Totals add up", "المجاميع صحيحة"), L("VAT is 15%", "الضريبة 15%"), L("QR code matches", "رمز QR مطابق"), L("Seller matched 100%", "البائع مطابق 100%")]
      .map((s) => `<span class="pill ok">${I("check", "s")}${s}</span>`).join("")}</div>
    <button class="btn sm">${L("Ask a follow-up", "اطرح سؤالاً")}</button>
  </div>`;
}
function timelineBlock() {
  const T = [[L("Received from demo-admin", "استُلمت من demo-admin"), "10 Dec, 02:30"], [L("Read by the built-in reader · confidence 90%", "قرأها القارئ المدمج · الثقة 90%"), "10 Dec, 02:30"],
    [L("Checked with rules version 7 · 2 checks failed", "فُحصت بالإصدار 7 من القواعد · فحصان لم ينجحا"), "10 Dec, 02:30"], [L("Sent to a person for review", "أُرسلت إلى شخص للمراجعة"), "10 Dec, 02:30", "warn"]];
  return `<ol class="tl">${T.map(([a, b, c]) => `<li class="${c || ""}"><div>${a}<div class="muted small">${ltr(b)}</div></div></li>`).join("")}</ol>`;
}

function decisionCard(compact) {
  const s = QUEUE[0];
  return `<section class="decide enter" aria-label="${L("Decision", "القرار")}">
    <div class="dc-top"><span class="pill warn"><span class="dot"></span>${L("Needs review", "بحاجة إلى مراجعة")}</span><span class="pill risk">${I("shield", "s")}${L("High risk", "عالية الخطورة")}</span>
      <div class="nav-btns"><span class="muted small">${L("1 of 6", "1 من 6")}</span><button class="btn sm icon" aria-label="${L("Previous", "السابق")}" disabled>${I("chevL", "s", true)}</button><button class="btn sm icon" aria-label="${L("Next", "التالي")}">${I("chevR", "s", true)}</button></div></div>
    <div><h1 class="dc-name">${s.seller}</h1><div class="muted small">${ltr(s.no)} · ${L("due", "مستحقة في")} ${ltr("2026-10-15")} · ${ltr("#66")}</div></div>
    <div><div class="eyebrow">${L("Total", "الإجمالي")}</div><div class="dc-total"><bdi dir="ltr">${n(318781.43, 2)} <span class="cur">SAR</span></bdi></div>
      <div class="dc-split" style="margin-top:6px"><span>${L("Subtotal", "قبل الضريبة")} <b>277,201.24</b></span><span>${L("VAT 15%", "الضريبة 15%")} <b>41,580.19</b></span></div></div>
    ${compact ? "" : `<textarea class="note" placeholder="${L("Note (required when rejecting)", "ملاحظة (مطلوبة عند الرفض)")}" aria-label="${L("Note", "ملاحظة")}"></textarea>
    <div class="dc-btns"><button class="btn lg approve" data-approve>${I("check")}${L("Approve", "اعتماد")}<kbd>A</kbd></button><button class="btn lg reject">${L("Reject", "رفض")}<kbd>R</kbd></button></div>
    <div class="keys"><span><kbd>J</kbd>${L("next", "التالي")}</span><span><kbd>K</kbd>${L("previous", "السابق")}</span><span><kbd>A</kbd>${L("approve", "اعتماد")}</span><span><kbd>R</kbd>${L("reject with a note", "رفض مع ملاحظة")}</span><span><kbd>Ctrl</kbd><kbd>K</kbd>${L("commands", "الأوامر")}</span></div>`}
  </section>`;
}

function queueList() {
  return `<ul class="q-list">${QUEUE.map((q, i) => `<li class="q-item ${i === 0 ? "on" : ""}" ${i === 0 ? 'aria-current="true"' : ""}>
      <span class="q-top"><span class="q-name" dir="auto">${q.seller}</span>${q.risk ? `<span class="pill risk">${L("High risk", "عالية الخطورة")}</span>` : ""}</span>
      <span class="q-top"><bdi dir="ltr"><span class="num q-amt">${fmt(q.amt, 2)}</span> <span class="muted small">${q.cur}</span></bdi></span>
      <span class="q-sub">${ltr(q.no)}<span class="fails">${failsText(q.fails)}</span><span class="grow"></span>${q.age}</span></li>`).join("")}</ul>`;
}

function cmdk() {
  const G = [[L("Jump to", "انتقل إلى"), [["review", L("Review queue", "قائمة المراجعة"), `<span class="pill warn">${QN}</span><kbd>G</kbd><kbd>R</kbd>`, true], ["dash", L("Dashboard", "لوحة المتابعة"), `<kbd>G</kbd><kbd>D</kbd>`]]],
    [L("Invoices", "الفواتير"), [["doc", `Sahara Fleet Rentals · ${ltr("SFR-2026-0117")}`, `<span class="num">${ltr("318,781.43 SAR")}</span>`], ["doc", `Gulf Horizon Consulting · ${ltr("GHC-2026-0190")}`, `<span class="num">${ltr("713.28 SAR")}</span>`]]],
    [L("Actions", "إجراءات"), [["upload", L("Upload invoices", "رفع الفواتير"), `<kbd>U</kbd>`], ["globe", L("Switch to Arabic", "التبديل إلى الإنجليزية"), ""], ["moon", L("Dark mode", "الوضع الداكن"), ""]]]];
  return `<div class="cmdk-scrim" data-close-cmdk><div class="cmdk" role="dialog" aria-label="${L("Command bar", "شريط الأوامر")}">
    <div class="cmdk-in">${I("search")}<span>${L("sah", "sah")}<i class="caret"></i></span><kbd>Esc</kbd></div>
    <div class="cmdk-list">${G.map(([g, items]) => `<div class="cmdk-group">${g}</div>${items.map(([ic, t, meta, on]) => `<div class="cmdk-item ${on ? "on" : ""}">${I(ic)}<span>${t}</span><span class="meta">${meta}</span></div>`).join("")}`).join("")}</div>
    <div class="cmdk-foot"><span><kbd>↑</kbd><kbd>↓</kbd>${L("move", "تنقّل")}</span><span><kbd>↵</kbd>${L("open", "فتح")}</span><span><kbd>Esc</kbd>${L("close", "إغلاق")}</span></div>
  </div></div>`;
}

// ---------- review ----------
function reviewDesktop() {
  const hl = stateVal("hl", "");
  return `<div class="shell">${sidebar("review", true)}
    <div class="main">${topbar(`${I("review", "s")}<span>${L("Review queue", "قائمة المراجعة")}</span>${I("chevR", "s", true)}<b>Sahara Fleet Rentals</b>`)}
      <div class="rv">
        <section class="q" aria-label="${L("Invoices waiting for review", "فواتير بانتظار المراجعة")}">
          <div class="q-head"><div class="q-title"><b>${L("Waiting", "بالانتظار")}</b><span class="num muted">6</span><span class="grow"></span><span class="muted small">${L("oldest first", "الأقدم أولاً")}</span></div>
            <div class="search">${I("search", "s")}<span>${L("Search the queue", "ابحث في القائمة")}</span></div>
            <div class="chips"><button class="chip" aria-pressed="true">${L("All", "الكل")} 6</button><button class="chip">${L("High risk", "عالية الخطورة")} 2</button><button class="chip">${L("Over 50,000", "أكثر من 50,000")} 2</button></div></div>
          <div class="pane">${queueList()}</div>
        </section>
        <section class="doc" aria-label="${L("Original invoice", "الفاتورة الأصلية")}">
          <div class="doc-bar"><div class="seg"><button aria-pressed="true">${L("Original", "الأصل")}</button><button>${L("Read as text", "النص المقروء")}</button></div><span class="grow"></span>
            <span class="muted small">${ltr("inv-017.pdf")} · ${L("page 1 of 1", "صفحة 1 من 1")}</span><button class="btn sm icon" aria-label="Zoom">${I("zoom", "s")}</button></div>
          <div class="pane doc-scroll" id="docScroll">${paper()}</div>
        </section>
        <aside class="side-panel">
          ${decisionCard(false)}
          <nav class="tabs"><a href="#checks" class="on">${L("Checks", "الفحوص")}<span class="n">2</span></a><a href="#fields">${L("Fields", "الحقول")}</a><a href="#copilot">${I("spark", "s")}${L("Copilot", "المساعد")}</a><a href="#timeline">${L("Timeline", "السجل")}</a></nav>
          <div class="pane sp-scroll">
            <section class="sec enter d1" id="checks"><h3>${L("Why this needs a person", "لماذا تحتاج إلى شخص")}</h3>${checksBlock(hl)}</section>
            <section class="sec enter d2" id="copilot">${copilotBlock()}</section>
            <section class="sec enter d3" id="fields"><h3>${L("Fields read from the invoice", "الحقول المقروءة من الفاتورة")}<span class="grow"></span><button class="btn ghost sm">${L("Edit", "تعديل")}</button></h3>${fieldsBlock()}</section>
            <section class="sec enter d4" id="timeline"><h3>${L("Timeline", "السجل الزمني")}</h3>${timelineBlock()}</section>
          </div>
        </aside>
      </div></div></div>`;
}

function reviewMobile() {
  const tab = stateVal("tab", "document"), hl = stateVal("hl", "");
  const T = [["document", L("Document", "المستند")], ["checks", L("Checks", "الفحوص"), 2], ["copilot", L("Copilot", "المساعد")]];
  const body = tab === "checks" ? `<div class="sec">${checksBlock(hl)}</div><div class="sec" style="margin-top:18px"><h3>${L("Fields", "الحقول")}</h3>${fieldsBlock()}</div>`
    : tab === "copilot" ? `${copilotBlock()}<div class="sec" style="margin-top:18px"><h3>${L("Timeline", "السجل الزمني")}</h3>${timelineBlock()}</div>`
    : paper();
  return `<div class="m">
    <header class="m-top"><button class="btn sm" data-drawer>${I("menu", "s")}${L("Queue", "القائمة")} <span class="pill warn">6</span></button>
      <span class="ttl muted small">${L("1 of 6", "1 من 6")}</span>
      <button class="btn sm icon" aria-label="${L("Previous", "السابق")}" disabled>${I("chevL", "s", true)}</button><button class="btn sm icon" aria-label="${L("Next", "التالي")}">${I("chevR", "s", true)}</button></header>
    <div class="m-sum">
      <div class="dc-top"><span class="pill warn"><span class="dot"></span>${L("Needs review", "بحاجة إلى مراجعة")}</span><span class="pill risk">${I("shield", "s")}${L("High risk", "عالية الخطورة")}</span></div>
      <h1 class="dc-name">Sahara Fleet Rentals</h1>
      <div class="dc-total"><bdi dir="ltr">${n(318781.43, 2)} <span class="cur">SAR</span></bdi><span class="muted small">${ltr("SFR-2026-0117")}</span></div>
    </div>
    <div class="m-body" id="docScroll">
      <div class="m-tabs" style="margin:0 0 12px">${T.map(([k, t, c]) => `<button aria-pressed="${k === tab}">${t}${c ? `<span class="pill warn" style="height:18px">${c}</span>` : ""}</button>`).join("")}</div>
      ${body}
    </div>
    <div class="m-bar"><button class="btn reject">${L("Reject", "رفض")}</button><button class="btn approve" data-approve>${I("check")}${L("Approve", "اعتماد")}</button></div>
    ${state.has("drawer") ? `<div class="drawer-scrim"></div><aside class="drawer" aria-label="${L("Review queue", "قائمة المراجعة")}">
      <div class="q-head"><div class="q-title"><b>${L("Waiting", "بالانتظار")}</b><span class="num muted">6</span><span class="grow"></span><button class="btn ghost sm icon" aria-label="${L("Close", "إغلاق")}">${I("x", "s")}</button></div>
        <div class="search">${I("search", "s")}<span>${L("Search the queue", "ابحث في القائمة")}</span></div>
        <div class="chips"><button class="chip" aria-pressed="true">${L("All", "الكل")} 6</button><button class="chip">${L("High risk", "عالية الخطورة")} 2</button><button class="chip">${L("Over 50,000", "أكثر من 50,000")} 2</button></div></div>
      <div class="pane">${queueList()}</div></aside>` : ""}
  </div>`;
}

// ---------- Nakheel v2: verdict first, a compact decision, quiet status ----------
/** One sentence, built from the most important failed check, with a link that points at the spot on the invoice. */
function verdictNK() {
  return `<div class="nk-verdict">
    <p><span class="nk-vlabel"><span class="dot"></span>${L("High risk", "عالية الخطورة")}</span>
      ${L("The bank account on this invoice is not the one in the vendor master. Verify it with the vendor before paying.",
      "الحساب البنكي في هذه الفاتورة ليس المسجّل في سجل الموردين. تحقّق منه مع المورد قبل الدفع.")}
      <button class="nk-link" data-check="iban">${I("locate", "s")}${L("Show on invoice", "اعرضه في الفاتورة")}</button></p>
  </div>`;
}
function decisionNK() {
  const s = QUEUE[0];
  return `<section class="nk-decide enter" aria-label="${L("Decision", "القرار")}">
    <div class="nk-row1"><span class="nk-status"><span class="dot"></span>${L("Needs review", "بحاجة إلى مراجعة")}</span>
      <span class="nk-seller" dir="auto">${s.seller}</span>
      <span class="nav-btns"><span class="muted small">${L(`1 of ${QN}`, `1 من ${QN}`)}</span><button class="btn ghost sm icon" aria-label="${L("Previous", "السابق")}" disabled>${I("chevL", "s", true)}</button><button class="btn ghost sm icon" aria-label="${L("Next", "التالي")}">${I("chevR", "s", true)}</button></span></div>
    ${verdictNK()}
    <div class="nk-total"><bdi dir="ltr" class="nk-amt">${n(318781.43, 2)}<span class="cur">SAR</span></bdi>
      <span class="nk-split">${L("Subtotal", "قبل الضريبة")} <b>${ltr("277,201.24")}</b> · ${L("VAT 15%", "الضريبة 15%")} <b>${ltr("41,580.19")}</b> · ${L("due", "الاستحقاق")} <b>${ltr("15 Oct")}</b></span></div>
    <div class="nk-btns"><button class="btn approve" data-approve>${I("check")}${L("Approve", "اعتماد")}<kbd>A</kbd></button><button class="btn nk-reject" data-reject>${L("Reject", "رفض")}<kbd>R</kbd></button>
      <button class="btn ghost" data-addnote>${I("plus", "s")}${L("Add note", "إضافة ملاحظة")}</button></div>
    <textarea class="note nk-note" hidden placeholder="${L("Note (required when rejecting)", "ملاحظة (مطلوبة عند الرفض)")}" aria-label="${L("Note", "ملاحظة")}"></textarea>
    <div class="nk-keys"><kbd>J</kbd><kbd>K</kbd> ${L("move", "تنقّل")} <span>·</span> <kbd>A</kbd> ${L("approve", "اعتماد")} <span>·</span> <kbd>R</kbd> ${L("reject", "رفض")} <span>·</span> <bdi dir="ltr"><kbd>Ctrl</kbd> <kbd>K</kbd></bdi> ${L("commands", "الأوامر")}</div>
  </section>`;
}
function checksNK(hl) {
  const rows = CHECKS.map((c) => `<div class="nk-ck ${c.st} ${c.high ? "high" : ""} ${c.id === hl ? "on" : ""} ${c.st === "fail" ? "pulse" : ""}" data-check="${c.id}" role="button" tabindex="0">
      <span class="nk-sev" aria-hidden="true"></span>
      <div class="grow"><div class="nk-ck-name">${c.name}</div><div class="nk-why">${c.why}</div>
        <div class="nk-meta">${c.high ? `<span class="nk-risk">${L("High risk", "عالية الخطورة")}</span><span>·</span>` : ""}<span>${c.st === "fail" ? c.effect : L("Could not run", "لم يُطبَّق")}</span>
          <span class="nk-show">${I("locate", "s")}${c.id === hl ? L("Shown on invoice", "معروض في الفاتورة") : L("Show on invoice", "اعرضه في الفاتورة")}</span></div></div>
    </div>`).join("");
  return `${rows}<button class="nk-passed">${I("check", "s")}${L(`${PASSED} checks passed`, `${PASSED} فحصًا ناجحًا`)}${I("chevR", "s", true)}</button>`;
}
function fieldsNK() {
  const F = [[L("Invoice number", "رقم الفاتورة"), "SFR-2026-0117"], [L("Issue date", "تاريخ الإصدار"), "2026-09-15"], [L("Seller VAT number", "الرقم الضريبي للبائع"), "382689849788753"],
    [L("Buyer", "المشتري"), "Al Amal Clinics"], [L("Buyer VAT number", "الرقم الضريبي للمشتري"), null], [L("IBAN", "الآيبان"), "SA44 2000 0001 2345 6789 1234", "flag"], [L("PO number", "رقم أمر الشراء"), null]];
  return `<dl class="nk-fields">${F.map(([k, v, f]) => `<div class="${f || ""}"><dt>${k}</dt><dd>${v == null ? `<span class="muted">${L("Missing", "غير موجود")}</span>` : ltr(v)}</dd></div>`).join("")}</dl>`;
}
function copilotNK() {
  return `<div class="nk-copilot">
    <div class="nk-eyebrow">${I("spark", "s")}${L("Copilot suggests · you decide", "المساعد يقترح · القرار لك")}</div>
    <p class="nk-rec">${L("Hold and confirm the bank account before paying.", "أوقفها وتأكّد من الحساب البنكي قبل الدفع.")}</p>
    <p class="muted">${L("Everything else checks out: totals add up, VAT is 15%, the QR code matches the invoice, and the seller matches the vendor master.",
      "كل ما عدا ذلك سليم: المجاميع صحيحة، والضريبة 15%، ورمز QR يطابق الفاتورة، والبائع مطابق لسجل الموردين.")}</p>
    <button class="btn ghost sm">${L("Ask a follow-up", "اطرح سؤالاً")}</button>
  </div>`;
}
function queueNK() {
  return `<ul class="nk-ql">${QUEUE.map((q, i) => `<li class="nk-qi ${i === 0 ? "on" : ""}" ${i === 0 ? 'aria-current="true"' : ""}>
      <span class="r1"><span class="nm" dir="auto">${q.seller}</span><bdi dir="ltr" class="amt"><span class="num">${fmt(q.amt, 2)}</span> <small>${q.cur}</small></bdi></span>
      <span class="r2">${q.risk ? `<span class="nk-risk"><span class="dot"></span>${L("High risk", "عالية الخطورة")}</span><span>·</span>` : ""}${ltr(q.no)}<span>·</span><span>${L(`${q.fails} failed`, `${q.fails} لم تنجح`)}</span><span class="grow"></span><span class="age">${q.age}</span></span></li>`).join("")}</ul>`;
}
function queueHeadNK(close) {
  return `<div class="nk-qhead"><div class="q-title"><b>${L("Waiting", "بالانتظار")}</b><span class="num muted">${QN}</span><span class="grow"></span>${close ? `<button class="btn ghost sm icon" aria-label="${L("Close", "إغلاق")}">${I("x", "s")}</button>` : `<span class="sample">${L("Sample data", "بيانات تجريبية")}</span>`}</div>
    <div class="search">${I("search", "s")}<span>${L("Search the queue", "ابحث في القائمة")}</span></div>
    <div class="chips"><button class="chip" aria-pressed="true">${L("All", "الكل")} ${QN}</button><button class="chip">${L("High risk", "عالية الخطورة")} ${RISKN}</button><button class="chip">${L("Over 50,000", "أكثر من 50,000")} ${BIGN}</button></div></div>`;
}
function reviewDesktopNK() {
  const hl = stateVal("hl", "");
  // no top bar here: search moves to the rail (Ctrl+K), so the three panes get the full height
  return `<div class="shell">${AMB_CALM}${sidebar("review", true)}
    <div class="main nk-main">
      <div class="nk-rv">
        <section class="nk-q" aria-label="${L("Invoices waiting for review", "فواتير بانتظار المراجعة")}">${queueHeadNK(false)}<div class="pane">${queueNK()}</div></section>
        <section class="nk-doc" aria-label="${L("Original invoice", "الفاتورة الأصلية")}">
          <div class="nk-docbar"><div class="seg"><button aria-pressed="true">${L("Original", "الأصل")}</button><button>${L("Read as text", "النص المقروء")}</button></div><span class="grow"></span>
            <span class="muted small">${ltr("inv-017.pdf")} · ${L("page 1 of 1", "صفحة 1 من 1")}</span><button class="btn ghost sm icon" aria-label="Zoom">${I("zoom", "s")}</button></div>
          <div class="pane nk-docscroll" id="docScroll">${paper()}</div>
        </section>
        <aside class="nk-panel">
          ${decisionNK()}
          <nav class="tabs"><a href="#checks" class="on">${L("Checks", "الفحوص")}<span class="n">2</span></a><a href="#copilot">${L("Copilot", "المساعد")}</a><a href="#fields">${L("Fields", "الحقول")}</a><a href="#timeline">${L("Timeline", "السجل")}</a></nav>
          <div class="pane nk-scroll">
            <section class="sec enter d1" id="checks"><h3>${L("2 checks failed, 1 could not run", "فحصان لم ينجحا، وفحص لم يُطبَّق")}</h3>${checksNK(hl)}</section>
            <section class="sec enter d2" id="copilot">${copilotNK()}</section>
            <section class="sec enter d3" id="fields"><h3>${L("Fields read from the invoice", "الحقول المقروءة من الفاتورة")}<span class="grow"></span><button class="btn ghost sm">${L("Edit", "تعديل")}</button></h3>${fieldsNK()}</section>
            <section class="sec enter d4" id="timeline"><h3>${L("Timeline", "السجل الزمني")}</h3>${timelineBlock()}</section>
          </div>
        </aside>
      </div></div></div>`;
}
function reviewMobileNK() {
  const tab = stateVal("tab", "document"), hl = stateVal("hl", "");
  const T = [["document", L("Document", "المستند")], ["checks", L("Checks", "الفحوص"), 2], ["copilot", L("Copilot", "المساعد")]];
  const body = tab === "checks" ? `<div class="sec">${checksNK(hl)}</div><div class="sec" style="margin-top:20px"><h3>${L("Fields", "الحقول")}</h3>${fieldsNK()}</div>`
    : tab === "copilot" ? `${copilotNK()}<div class="sec" style="margin-top:20px"><h3>${L("Timeline", "السجل الزمني")}</h3>${timelineBlock()}</div>`
    : paper();
  return `<div class="m nk-m dashm-amb">${AMB_CALM}
    <header class="m-top"><button class="btn ghost sm" data-drawer>${I("menu", "s")}${L("Queue", "القائمة")} <span class="nk-count">${QN}</span></button>
      <span class="ttl muted small">${L(`1 of ${QN}`, `1 من ${QN}`)}</span>
      <button class="btn ghost sm icon" aria-label="${L("Previous", "السابق")}" disabled>${I("chevL", "s", true)}</button><button class="btn ghost sm icon" aria-label="${L("Next", "التالي")}">${I("chevR", "s", true)}</button></header>
    <div class="nk-msum">
      <div class="nk-row1"><span class="nk-status"><span class="dot"></span>${L("Needs review", "بحاجة إلى مراجعة")}</span><span class="nk-seller" dir="auto">Sahara Fleet Rentals</span></div>
      <div class="nk-total"><bdi dir="ltr" class="nk-amt">${n(318781.43, 2)}<span class="cur">SAR</span></bdi><span class="nk-split">${L("VAT", "الضريبة")} <b>${ltr("41,580.19")}</b></span></div>
      ${verdictNK()}
    </div>
    <div class="m-body" id="docScroll">
      <div class="m-tabs" style="margin:0 0 12px">${T.map(([k, t, c]) => `<button aria-pressed="${k === tab}">${t}${c ? `<span class="nk-count">${c}</span>` : ""}</button>`).join("")}</div>
      ${body}
    </div>
    <div class="m-bar"><button class="btn nk-reject" data-reject>${L("Reject", "رفض")}</button><button class="btn approve" data-approve>${I("check")}${L("Approve", "اعتماد")}</button></div>
    ${state.has("drawer") ? `<div class="drawer-scrim"></div><aside class="drawer nk-drawer" aria-label="${L("Review queue", "قائمة المراجعة")}">${queueHeadNK(true)}<div class="pane">${queueNK()}</div></aside>` : ""}
  </div>`;
}

// ---------- dashboard ----------
const SERIES = [ // per day: auto, person, review, rejected
  [2, 0, 0, 1], [1, 0, 1, 1], [3, 1, 0, 2], [2, 0, 1, 1], [1, 0, 2, 2], [2, 0, 1, 1], [2, 0, 1, 1]];
function chart() {
  const W = 1000, H = 200, top = 6, nn = SERIES.length;
  const x = (i) => (i / (nn - 1)) * W, y = (v) => H - (v / top) * H;
  const edge = (vals, rev) => { let pts = vals.map((v, i) => [x(i), y(v)]); if (rev) pts = pts.reverse();
    return pts.map(([px, py], i) => { if (!i) return `${px},${py}`; const [qx, qy] = pts[i - 1], mx = (qx + px) / 2; return `C${mx},${qy} ${mx},${py} ${px},${py}`; }).join(" "); };
  const base = SERIES.map(() => 0); let out = "";
  ["a", "h", "r", "x"].forEach((k, s) => { const lower = [...base]; SERIES.forEach((d, i) => { base[i] += d[s]; }); out += `<path class="f-${k}" d="M${edge(base, false)} L${edge(lower, true)}Z"/>`; });
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><g class="grid"><line x1="0" x2="${W}" y1="${H / 2}" y2="${H / 2}" vector-effect="non-scaling-stroke"/><line x1="0" x2="${W}" y1="1" y2="1" vector-effect="non-scaling-stroke"/></g>${out}</svg>`;
}
function spark(vals) {
  const top = Math.max(...vals, 1), pts = vals.map((v, i) => [(i / (vals.length - 1)) * 100, 38 - (v / top) * 30]);
  const line = pts.map((p, i) => (i ? "L" : "M") + p.join(",")).join(" ");
  return `<svg class="spark" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true"><path class="a" d="${line} L100,40 L0,40Z"/><path class="l" d="${line}"/></svg>`;
}
function dashboard(mobile) {
  // a change in volume or value is neither good nor bad news on its own, so these deltas stay neutral
  const tiles = [[L("Invoices received", "الفواتير المستلمة"), n(29), "", ["flat", "↑ 107%"], [3, 3, 6, 4, 5, 4, 4]],
    [L("Approved value", "القيمة المعتمدة"), n(194.5, 1), "k SAR", ["flat", "↓ 58%"], [5, 2, 6, 3, 1, 3, 2]],
    [L("Waiting for review", "بانتظار المراجعة"), n(350.2, 1), "k SAR", ["flat", L("new", "جديد")], [0, 1, 0, 1, 2, 1, 1]],
    [L("Rejected value", "القيمة المرفوضة"), n(152.7, 1), "k SAR", ["flat", "↑ 3%"], [1, 1, 2, 1, 2, 1, 1]]];
  const waiting = QUEUE.slice(0, mobile ? 3 : 5);
  const html = `<div class="dash">
    <div class="greet enter">
      <div class="grow"><div class="eyebrow">${L("Friday 11 December", "الجمعة 11 ديسمبر")}</div><h1>${L("Good evening, Noura", "مساء الخير، نورة")}</h1>
        <p class="greet-line"><a href="#"><b class="num">${QN}</b>${L("invoices need a person", "فواتير تحتاج إلى شخص")}</a><a href="#" class="risk">${I("shield", "s")}<b class="num">2</b>${L("marked high risk", "عالية الخطورة")}</a>
          <span><b class="num">${ltr("194,480 SAR")}</b> ${L("approved, due in 7 days", "معتمدة ومستحقة خلال 7 أيام")}</span></p></div>
      <div class="greet-ctrl"><div class="seg" role="group" aria-label="${L("Period", "الفترة")}">${[L("Today", "اليوم"), L("7 days", "7 أيام"), L("30 days", "30 يومًا"), L("90 days", "90 يومًا")].map((p, i) => `<button aria-pressed="${i === 1}">${p}</button>`).join("")}</div>
        <div class="seg src">${[L("Uploads", "المرفوعة"), L("Evaluation", "التقييم"), L("All", "الكل")].map((p, i) => `<button aria-pressed="${i === 0}">${p}</button>`).join("")}</div>
        ${mobile ? "" : `<button class="btn primary">${I("upload", "s")}${L("Upload invoices", "رفع الفواتير")}</button>`}</div>
    </div>
    <div class="tiles">${tiles.map(([l, v, u, [d, dt], sp], i) => `<div class="panel tile enter d${i + 1}"><span class="lbl">${l}</span><div class="val" dir="ltr">${v}${u ? `<small>${u}</small>` : ""}</div>
      <div class="row"><span class="delta ${d}">${dt}</span>${mobile ? "" : `<span class="muted small">${L("vs previous 7 days", "مقارنة بالأيام السبعة السابقة")}</span>`}</div>${NK ? `<span class="spark-w">${spark(sp)}</span>` : spark(sp)}</div>`).join("")}</div>
    <section class="panel hero enter d2">
      <div class="hero-big"><div class="eyebrow">${L("Straight-through rate", "نسبة الإنجاز التلقائي")}</div><div class="hero-fig" dir="ltr">${n(45, 0)}<span class="num pct">%</span></div>
        <p>${L("of invoices cleared without a person", "من الفواتير أُنجزت دون تدخل بشري")} <span class="delta up">↑ ${L("2 pts", "نقطتان")}</span></p>
        <div class="kpis"><div class="kpi">${n(QN)}<span>${L("waiting in the queue", "في قائمة المراجعة")}</span></div><div class="kpi"><span class="num">12.3h</span><span>${L("average time to decide", "متوسط وقت القرار")}</span></div><div class="kpi">${n(0)}<span>${L("fixed by a reviewer", "صحّحها مراجع")}</span></div></div></div>
      <div><div class="strip"><div class="c-a" style="flex-grow:13">13</div><div class="c-h" style="flex-grow:1"></div><div class="c-r" style="flex-grow:6">6</div><div class="c-x" style="flex-grow:9">9</div></div>
        <div class="legend"><span><i class="c-a"></i>${L("Approved automatically", "اعتُمدت تلقائيًا")}</span><span><i class="c-h"></i>${L("Approved by a person", "اعتمدها مراجع")}</span><span><i class="c-r"></i>${L("Waiting for review", "بانتظار المراجعة")}</span><span><i class="c-x"></i>${L("Rejected or failed", "مرفوضة أو تعذّرت")}</span></div>
        <div class="chart">${chart()}</div><div class="axis"><span>${ltr("5 Dec")}</span><span>${ltr("11 Dec")}</span></div></div>
    </section>
    <div class="g2">
      <section class="panel enter d3"><div class="p-head"><h2>${L("Oldest waiting", "الأقدم انتظارًا")}</h2><button class="btn ghost sm">${L("Open the queue", "فتح القائمة")}${I("chevR", "s", true)}</button></div>
        <ul class="wl">${waiting.map((q) => `<li><div class="grow"><div class="nm" dir="auto">${q.seller}</div><div class="muted small">${ltr(q.no)} · ${q.age}${q.risk ? ` <span class="pill risk" style="height:19px">${L("High risk", "عالية الخطورة")}</span>` : ""}</div></div>
          <bdi dir="ltr" class="num amt">${fmt(q.amt, 2)} <small class="muted">${q.cur}</small></bdi>${mobile ? "" : `<button class="btn sm">${L("Open", "فتح")}</button>`}</li>`).join("")}</ul></section>
      <section class="panel enter d4"><div class="p-head"><h2>${L("Recent activity", "آخر النشاطات")}</h2><button class="btn ghost sm">${L("Audit log", "سجل التدقيق")}</button></div>
        <ul class="feed">${[["FA", L("Faisal <span class=\"bad-t\">rejected</span> inv-032.txt", "<span class=\"bad-t\">رفض</span> فيصل inv-032.txt"), L("3 days ago", "منذ 3 أيام"), ""],
          ["NO", L("Noura <span class=\"ok-t\">approved</span> Red Sea Logistics", "<span class=\"ok-t\">اعتمدت</span> نورة Red Sea Logistics"), L("3 days ago", "منذ 3 أيام"), "73,248.00 USD"],
          ["NO", L("Noura <span class=\"bad-t\">rejected</span> Sahara Fleet Rentals", "<span class=\"bad-t\">رفضت</span> نورة Sahara Fleet Rentals"), L("5 days ago", "منذ 5 أيام"), "15,374.03 SAR"],
          ["FA", L("Faisal <span class=\"bad-t\">rejected</span> Gulf Horizon Consulting", "<span class=\"bad-t\">رفض</span> فيصل Gulf Horizon Consulting"), L("7 days ago", "منذ 7 أيام"), "6,608.57 SAR"]]
          .map(([a, t, w, v]) => `<li><span class="avatar">${a}</span><div class="grow"><div>${t}</div><div class="muted small">${w}${v ? ` · <span class="num">${ltr(v)}</span>` : ""}</div></div></li>`).join("")}</ul></section>
    </div>
    <section class="panel enter"><div class="p-head"><h2>${L("Rules that fail most", "القواعد الأكثر إخفاقًا")}</h2></div>
      <div class="bars">${[[L("VAT is 15% of subtotal", "الضريبة 15% من المجموع"), 4], [L("Total above 50,000 needs a second look", "الإجمالي أعلى من 50,000"), 3], [L("IBAN matches the vendor master", "الآيبان مطابق لسجل الموردين"), 2], [L("Currency is SAR", "العملة ريال سعودي"), 2]]
        .map(([t, c]) => `<div class="bar"><span>${t}</span><span class="t"><i style="width:${(c / 4) * 100}%"></i></span><b class="num">${c}</b></div>`).join("")}</div></section>
  </div>`;
  const body = NK && state.has("welcome") ? welcomeNK(mobile) : NK && state.has("loading") ? loadingNK(mobile) : html;
  const amb = NK ? AMB : "";
  if (mobile) {
    return `<div class="m dashm">${amb}<header class="m-top"><span class="logo">${I("check", "s")}</span><b style="flex:1">invoice-desk</b><button class="btn ghost sm icon" data-open-cmdk aria-label="${L("Search", "بحث")}">${I("search")}</button><span class="avatar">NA</span></header>
      <div class="dash-scroll">${body}</div>
      <nav class="m-nav">${[["dash", L("Home", "الرئيسية"), "on"], ["review", L("Review", "المراجعة"), "", QN], ["upload", L("Upload", "رفع"), "up"], ["runs", L("Runs", "العمليات")], ["more", L("More", "المزيد")]]
        .map(([ic, t, c, k]) => `<a href="#" class="${c || ""}">${I(ic)}<span>${t}</span>${k ? `<span class="count">${k}</span>` : ""}</a>`).join("")}</nav></div>`;
  }
  return `<div class="shell">${amb}${sidebar("dash", false)}<div class="main">${topbar(`${I("dash", "s")}<b>${L("Dashboard", "لوحة المتابعة")}</b>`)}<div class="dash-scroll">${body}</div></div></div>`;
}

// ---------- Nakheel revision 3: welcome card, loading, empty queue, settings ----------
const greetHead = () => `<div class="grow"><div class="eyebrow">${L("Friday 11 December", "الجمعة 11 ديسمبر")}</div><h1>${L("Good evening, Noura", "مساء الخير، نورة")}</h1>`;
/** First visit on an empty database: the welcome card, with its own slow light. */
function welcomeNK(mobile) {
  return `<div class="dash">
    <div class="greet enter">${greetHead()}</div></div>
    <section class="panel card-amb nk-welcome enter d1">${AMB}
      <h2>${L("Welcome to invoice-desk", "مرحبًا بك في invoice-desk")}</h2>
      <p>${L("invoice-desk reads Saudi e-invoices, checks them against rules you control, and approves, rejects or sends each one to a person. Load a set of sample invoices to see it work, or try an AI model with your own key.",
        "يقرأ invoice-desk الفواتير الإلكترونية السعودية ويفحصها وفق قواعد تتحكم بها، ثم يعتمد كل فاتورة أو يرفضها أو يحيلها إلى شخص. حمّل مجموعة من الفواتير النموذجية لترى كيف يعمل، أو جرّب نموذج ذكاء اصطناعي بمفتاحك الخاص.")}</p>
      <div class="row"><button class="btn primary">${I("upload", "s")}${L("Load sample invoices", "تحميل فواتير نموذجية")}</button><button class="btn">${L("Try with your own AI key", "جرّب بمفتاح الذكاء الاصطناعي الخاص بك")}</button></div>
      <p class="muted small">${L("Sample invoices in English and Arabic, dated over the last 30 days and read by the built-in reader. No key needed.",
        "فواتير نموذجية بالعربية والإنجليزية، مؤرخة على مدى آخر 30 يومًا ويقرؤها القارئ المدمج. لا حاجة إلى مفتاح.")}</p>
    </section>
  </div>`;
}
/** While the figures load: the same layout in skeletons, with a shimmer. */
function loadingNK(mobile) {
  const sk = (w, h, cls = "") => `<span class="sk ${cls}" style="width:${w};height:${h}px"></span>`;
  return `<div class="dash sk-page" aria-busy="true" aria-label="${L("Loading…", "جارٍ التحميل…")}">
    <div class="greet">${greetHead()}<div style="display:grid;gap:8px;margin-top:4px">${sk(mobile ? "90%" : "460px", 16, "on-bg")}</div></div></div>
    <div class="tiles">${[1, 2, 3, 4].map(() => `<div class="panel tile" style="padding-bottom:16px">${sk("55%", 12)}${sk("45%", 30)}${sk("70%", 12)}${sk("100%", 34)}</div>`).join("")}</div>
    <section class="panel hero"><div style="display:grid;gap:12px">${sk("60%", 12)}${sk("50%", 70)}${sk("80%", 14)}</div><div style="display:grid;gap:12px">${sk("100%", 30)}${sk("100%", mobile ? 120 : 190)}</div></section>
  </div>`;
}
/** The review queue with nothing in it: the one place on that screen where the light moves. */
function reviewEmptyNK(mobile) {
  const card = `<section class="panel card-amb nk-empty enter">${AMB}<span class="mark">${I("check")}</span>
    <h2>${L("The queue is clear", "لا توجد فواتير بانتظار المراجعة")}</h2><p>${L("Nothing is waiting for a person right now.", "لا يوجد حاليًا ما يحتاج إلى مراجعة بشرية.")}</p>
    <button class="btn">${I("dash", "s")}${L("Open the dashboard", "فتح لوحة المتابعة")}</button></section>`;
  if (mobile) return `<div class="m dashm">${AMB}<header class="m-top"><span class="logo">${I("check", "s")}</span><b style="flex:1">${L("Review queue", "قائمة المراجعة")}</b></header><div class="nk-emptywrap">${card}</div><span></span></div>`;
  return `<div class="shell">${AMB}${sidebar("review", true)}<div class="main nk-main"><div class="nk-emptywrap">${card}</div></div></div>`;
}
/** Settings, Appearance: theme, language and the Reduce motion switch. */
function settingsNK(mobile) {
  const seg = (items, on) => `<div class="seg" role="group">${items.map((x, i) => `<button aria-pressed="${i === on}">${x}</button>`).join("")}</div>`;
  const html = `<div class="nk-set"><h1>${L("Settings", "الإعدادات")}</h1>
    <section class="panel" aria-label="${L("Appearance", "المظهر العام")}"><div class="p-head" style="padding:16px 0 4px"><h2>${L("Appearance", "المظهر العام")}</h2></div>
      <div class="nk-setrow"><div class="grow"><b>${L("Theme", "المظهر")}</b><span>${L("Light is the default. Your choice is remembered on this browser.", "الفاتح هو الافتراضي. يُحفظ اختيارك في هذا المتصفح.")}</span></div>${seg([L("Light", "فاتح"), L("Dark", "داكن")], mode === "dark" ? 1 : 0)}</div>
      <div class="nk-setrow"><div class="grow"><b>${L("Language", "اللغة")}</b><span>${L("Arabic switches the whole portal to right to left.", "العربية تحوّل البوابة كلها من اليمين إلى اليسار.")}</span></div>${seg(["English", "العربية"], lang === "ar" ? 1 : 0)}</div>
      <div class="nk-setrow"><div class="grow"><b id="rm-l">${L("Reduce motion", "تقليل الحركة")}</b><span>${L("Turns off the moving light, count-ups and slides. Highlights still appear. Follows your device setting until you change it.",
        "يوقف الضوء المتحرك وعدّ الأرقام والانزلاق. يبقى التمييز ظاهرًا. يتبع إعداد جهازك إلى أن تغيّره.")}</span></div>
        <button class="switch" role="switch" aria-labelledby="rm-l" aria-checked="${motionPref === "reduce"}" data-motion-switch></button></div>
    </section></div>`;
  if (mobile) return `<div class="m dashm">${AMB}<header class="m-top"><span class="logo">${I("check", "s")}</span><b style="flex:1">invoice-desk</b></header><div class="dash-scroll">${html}</div><span></span></div>`;
  return `<div class="shell">${AMB}${sidebar("gear", false)}<div class="main">${topbar(`${I("gear", "s")}<b>${L("Settings", "الإعدادات")}</b>`)}<div class="dash-scroll">${html}</div></div></div>`;
}

// ---------- render and behaviour ----------
const app = document.getElementById("app");
const mob = device === "mobile";
app.innerHTML = screen === "dashboard" ? dashboard(mob)
  : NK && screen === "settings" ? settingsNK(mob)
  : NK && state.has("empty") ? reviewEmptyNK(mob)
  : mob ? (NK ? reviewMobileNK() : reviewMobile()) : (NK ? reviewDesktopNK() : reviewDesktop());

/** Nakheel v2: the original fills the width of its pane instead of sitting in a grey margin. */
function fitPaper() {
  const p = document.querySelector(".paper"), sc = document.getElementById("docScroll");
  if (!NK || !p || !sc) return;
  p.style.zoom = String(Math.min(1.5, (sc.clientWidth - 36) / 576));
}
fitPaper();

// Nakheel revision 3: a glow follows the pointer over tiles, cards and buttons; on the review screen it is softer.
if (NK) {
  const calm = screen === "review" && !state.has("empty");
  document.querySelectorAll(calm ? ".nk-qi, .nk-ck, .btn" : ".tile, .panel, .btn").forEach((el) => el.classList.add("glow", ...(calm ? ["soft"] : [])));
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest?.(".glow"); if (!el) return;
    const r = el.getBoundingClientRect();
    el.style.setProperty("--gx", `${e.clientX - r.left}px`); el.style.setProperty("--gy", `${e.clientY - r.top}px`);
  });
  document.addEventListener("click", (e) => {
    const sw = e.target.closest("[data-motion-switch]"); if (!sw) return;
    const on = sw.getAttribute("aria-checked") !== "true";
    sw.setAttribute("aria-checked", String(on));
    localStorage.setItem("v5-motion", on ? "reduce" : "full");
    if (on) root.dataset.motion = "reduce"; else delete root.dataset.motion;
  });
}
if (state.has("cmdk")) app.insertAdjacentHTML("beforeend", cmdk());

/** Draw the highlight around the place on the original that a check refers to. */
function highlight(id, clicked = false) {
  document.querySelectorAll(".hl-box, .hl-tag").forEach((e) => e.remove());
  document.querySelectorAll(".ck, .nk-ck").forEach((c) => c.classList.toggle("on", c.dataset.check === id));
  const paperEl = document.querySelector(".paper"), target = paperEl && paperEl.querySelector(`[data-anchor="${id}"]`);
  if (!paperEl && device === "mobile" && clicked) { P.set("state", `tab:document,hl:${id}`); location.search = P.toString(); return; } // the original lives on the Document tab
  if (!target) return;
  const c = CHECKS.find((x) => x.id === id), pad = 6;
  const box = document.createElement("div"); box.className = "hl-box";
  Object.assign(box.style, { left: `${target.offsetLeft - pad}px`, top: `${target.offsetTop - pad}px`, width: `${target.offsetWidth + pad * 2}px`, height: `${target.offsetHeight + pad * 2}px` });
  const tag = document.createElement("div"); tag.className = "hl-tag"; tag.innerHTML = `<i></i>${c ? c.tag : ""}`;
  Object.assign(tag.style, { left: `${target.offsetLeft - pad}px`, top: `${target.offsetTop - pad}px` });
  paperEl.append(box, tag);
  const sc = document.getElementById("docScroll");
  if (sc) { const zoom = parseFloat(getComputedStyle(paperEl).zoom) || 1; sc.scrollTo({ top: Math.max(0, (paperEl.offsetTop + target.offsetTop) * zoom - 140), behavior: reduced ? "auto" : "smooth" }); }
}
const hl0 = stateVal("hl", "");
// measure once the fonts are in, or the box lands where the text was before it reflowed
let current = hl0;
if (hl0) document.fonts.ready.then(() => requestAnimationFrame(() => highlight(hl0)));
addEventListener("resize", () => { fitPaper(); if (current) highlight(current); });
document.addEventListener("click", (e) => {
  const ck = e.target.closest("[data-check]"); if (ck) { current = ck.dataset.check; highlight(current, true); }
  if (e.target.closest("[data-open-cmdk]") && !document.querySelector(".cmdk-scrim")) app.insertAdjacentHTML("beforeend", cmdk());
  if (e.target.matches("[data-close-cmdk]")) e.target.remove();
  if (e.target.closest("[data-approve]")) approve();
  // the note stays out of the way until someone rejects or asks for it
  if (e.target.closest("[data-addnote], [data-reject]")) { const nt = document.querySelector(".nk-note"); if (nt) { nt.hidden = false; nt.focus(); } }
});
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); if (!document.querySelector(".cmdk-scrim")) app.insertAdjacentHTML("beforeend", cmdk()); }
  if (e.key === "Escape") document.querySelector(".cmdk-scrim")?.remove();
  if (e.key === "a" && !e.target.closest("textarea, input")) approve();
});
/** Approve: the row slides out of the queue, the next one takes its place, and Undo stays for a moment. */
function approve() {
  const row = document.querySelector(".q-item.on, .nk-qi.on");
  const done = () => { row?.remove(); document.querySelector(".q-item, .nk-qi")?.classList.add("on"); };
  if (NK && row && !reduced) approveNK(row, done);
  else if (row && !reduced) { row.style.height = row.offsetHeight + "px"; row.classList.add("leaving"); setTimeout(done, 300); } else done();
  document.querySelector(".toast")?.remove();
  app.insertAdjacentHTML("beforeend", `<div class="toast" role="status">${I("check", "s")}${L("Approved Sahara Fleet Rentals", "اعتُمدت Sahara Fleet Rentals")}<button>${L("Undo", "تراجع")}</button></div>`);
  setTimeout(() => document.querySelector(".toast")?.remove(), 8000);
}
/** Nakheel revision 3, transform and opacity only: a check mark draws on the row, the row slides out, then the rows
 *  below start where they were and glide up into the gap (measured first, so nothing animates height). */
function approveNK(row, done) {
  row.insertAdjacentHTML("beforeend", `<span class="nk-done" aria-hidden="true">${I("check")}</span>`);
  setTimeout(() => row.classList.add("out"), 380);
  setTimeout(() => {
    const below = [...row.parentElement.children].filter((r) => r !== row && r.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_PRECEDING);
    const before = new Map(below.map((r) => [r, r.getBoundingClientRect().top]));
    done();
    below.forEach((r) => { r.classList.remove("shift"); r.style.transform = `translateY(${before.get(r) - r.getBoundingClientRect().top}px)`; });
    requestAnimationFrame(() => requestAnimationFrame(() => below.forEach((r) => { r.classList.add("shift"); r.style.transform = ""; })));
  }, 660);
}
// Figures count up once on arrival, with tabular digits so the width never jumps.
if (!reduced) document.querySelectorAll("[data-count]").forEach((el) => {
  const to = +el.dataset.count, d = +el.dataset.dec, t0 = performance.now(), ms = 650;
  const step = (now) => { const k = Math.min(1, (now - t0) / ms); el.textContent = fmt(to * (1 - (1 - k) ** 3), d); if (k < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
});

import { tk, type Lang } from "./i18n";
import { reason } from "./reasons";
import type { RuleResult } from "./types";

type T = (s: string, v?: Record<string, string | number>) => string;
export type Tone = "risk" | "reject" | "review" | "clear";
export type Verdict = { tone: Tone; label: string; text: string; check: RuleResult | null };

/** Failed checks, most important first: high risk, then would reject, then sends to review. Order kept within each. */
export const rank = (r: RuleResult) => (r.risk === "high" ? 0 : r.severity === "reject" ? 1 : 2);
export const failedFirst = (results: RuleResult[]) => results.filter((r) => r.status === "fail").sort((a, b) => rank(a) - rank(b));

const LABEL: Record<Tone, string> = { risk: tk("High risk"), reject: tk("Would reject"), review: tk("Needs a look"), clear: tk("No check failed") };

/** What a failed check of each rule type found, in one sentence. Only what the check itself tests: no more.
 *  A type not listed here, or a check whose detail does not fit the sentence, falls back to the check's own words. */
function sentence(r: RuleResult): string | null {
  const d = r.detail || "";
  switch (r.type) {
    case "vendor_iban":
      return d.includes("vendor master has") ? tk("The bank account on this invoice is not the one in the vendor master. Verify it with the vendor before paying.")
        : d.includes("not valid") ? tk("The IBAN on this invoice is not a valid IBAN. Ask the vendor for a corrected invoice.") : null;
    case "vendor_vat": return tk("The seller VAT number on this invoice is not the one in the vendor master. Verify it with the vendor before paying.");
    case "vendor_blocked": return tk("This vendor is blocked in the vendor master.");
    case "vendor_known": return tk("The seller is not in the vendor master. Check who they are before deciding.");
    case "duplicate": return tk("An invoice with this number from this seller was already received. It may have been sent twice.");
    // a mismatch says "... vs printed ..."; a QR built wrongly (lengths, tags, base64) keeps its own words
    case "qr_match": return d.includes(" vs printed ") ? tk("The QR code does not agree with the printed values.") : null;
    case "totals": return tk("The total is not the subtotal plus VAT.");
    case "amount_limit": return d.includes(" exceeds ") ? tk("The amount is above the limit set in the rules, so it needs a second look.") : null;
    case "date_order": return tk("The due date is before the issue date.");
    default: return null;
  }
}

/** The verdict: one sentence from the most important failed check, or its own words when there is no sentence for it. */
export function verdict(results: RuleResult[], t: T, lang: Lang): Verdict {
  const top = failedFirst(results)[0];
  if (!top) return { tone: "clear", label: t(LABEL.clear), text: t("Nothing failed, but the invoice still waits for a person."), check: null };
  const tone: Tone = top.risk === "high" ? "risk" : top.severity === "reject" ? "reject" : "review";
  const s = sentence(top);
  // the fallback is the check's own finding; its name says what passing looks like, so it is shown only without one
  const own = top.detail ? reason(top.detail.replace(/^High risk: /, ""), t, lang) : "";
  const text = s ? t(s) : own ? own.charAt(0).toLocaleUpperCase() + own.slice(1) : t("Check failed: {name}.", { name: t(top.name) });
  return { tone, label: t(LABEL[tone]), text, check: top };
}

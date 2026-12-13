/** The address bar: #/<page>[/<id>][?query]. Pure, so it can be tested without a browser (tools/route.test.mjs). */
export interface Route { tab: string; arg?: string; risk: boolean }

/** The query that filters the review queue to high-risk invoices. The dashboard link and the command bar both use it. */
export const RISK_QUERY = "risk=high";

export function parseHash(hash: string, pages: string[]): Route {
  const [path, query = ""] = hash.replace(/^#\/?/, "").split("?", 2);
  const [tab, arg] = path.split("/");
  return { tab: pages.includes(tab) ? tab : "dashboard", arg: arg || undefined, risk: new URLSearchParams(query).get("risk") === "high" };
}

export const buildHash = (tab: string, arg?: string, query?: string) => `#/${tab}${arg ? "/" + arg : ""}${query ? "?" + query : ""}`;

interface Risky { high_risk?: boolean; failed_checks: number; total: number | null; created_at: string }

/** What the review queue lists. Normally the queue as it is; with the high-risk filter only the high-risk invoices, the
 *  riskiest first: most failed checks, then the larger amount, then the one that has waited longest. */
export function queueView<T extends Risky>(items: T[], riskOnly: boolean): T[] {
  if (!riskOnly) return items;
  return items.filter((i) => i.high_risk).sort((a, b) =>
    b.failed_checks - a.failed_checks || (b.total ?? 0) - (a.total ?? 0) || a.created_at.localeCompare(b.created_at));
}

/**
 * Funding progress as people read it.
 *
 * Client 2026-10-15: rounding to a whole number showed every opportunity under half a percent
 * as 0% although investors had bought in. Client 2026-12-03 (as on Capimax BRX): the figure is
 * the larger of what the admin entered (units sold or reserved outside the platform) and the
 * units sold on the platform / all its units, with two decimals, and an open page follows it
 * as investors buy.
 */

/** How often an open marketplace or property page fetches the listing's figures again, so the
 *  funding bar and the investors move as people buy without a reload. */
export const LIVE_REFRESH_MS = 30_000;

/** The funding percentage of a listing. The server's ``funded_pct`` is what it shows (the
 *  admin's figure or the platform's count, whichever is larger); a server from before it
 *  existed gave only the confirmed money, kept as the fallback. */
export function fundedPct(p: {
  funded_pct?: number | null;
  funded_amount?: number | null;
  total_value?: number | null;
  funding_progress?: number | null;
}): number {
  if (p.funded_pct != null && Number.isFinite(Number(p.funded_pct))) {
    return Math.min(100, Math.max(0, Number(p.funded_pct)));
  }
  const value = Number(p.total_value ?? 0);
  const funded = Number(p.funded_amount ?? 0);
  if (value > 0 && Number.isFinite(funded)) return Math.min(100, (funded / value) * 100);
  return Number(p.funding_progress ?? 0);
}

/** Up to two decimals ("0.04%", "35.5%", "12%"); never 0% once anything is sold, nor 100%
 *  before all of it is. */
export function fundingText(pct: number | null | undefined): string {
  const p = Number(pct ?? 0);
  if (!Number.isFinite(p) || p <= 0) return "0%";
  if (p >= 100) return "100%";
  const shown = Math.round(p * 100) / 100;
  if (shown <= 0) return "<0.01%";
  if (shown >= 100) return "99.99%"; // not fully funded yet
  return `${shown.toFixed(2).replace(/\.?0+$/, "")}%`;
}

/** The bar's width: a sliver as soon as anything is funded, so it is seen; the exact
 *  number is the text beside it. */
export function fundingBar(pct: number | null | undefined): number {
  const p = Number(pct ?? 0);
  if (!Number.isFinite(p) || p <= 0) return 0;
  return Math.min(100, Math.max(p, 1));
}

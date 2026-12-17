/** S-52 (P5-8): a list as at a month end. A role sees only the lists of its areas, the page
 * says where the figures were read from, and arrears of a month before the first snapshot are
 * "Not available" (never 0) and cannot be downloaded. */
import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import History from "./History";

const api = vi.hoisted(() => ({
  me: vi.fn(),
  history: vi.fn(),
  historyCsv: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (areas: Record<string, string>) => ({
  areas: Object.fromEntries(
    Object.entries(areas).map(([a, access]) => [a, { access, export: true }]),
  ),
});

const month = {
  as_of: "2026-11-30",
  taken_at: "2026-12-01T00:05:00Z",
  holdings: 22,
  balances: 17,
  arrears: 3,
};

const holdings = {
  kind: "holdings",
  as_of: "2026-11-30",
  source: "snapshot",
  taken_at: "2026-12-01T00:05:00Z",
  taken_late: false,
  first_snapshot: "2026-11-30",
  header: [
    "Account id",
    "Member",
    "Member email",
    "Property",
    "Units",
    "Unit price at the month end (USD)",
    "Value (USD)",
  ],
  total: 1,
  totals: { members: 1, units: 7, value: "630.00" },
  rows: [
    [
      "0123456789abcdef",
      "Laila Hassan",
      "laila@inv.com",
      "Marina Heights",
      7,
      "90.00",
      "630.00",
    ],
  ],
  opens_file: true,
  months: [month],
};

const wrap = () =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <History />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe("History", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("shows the lists of the role's areas and where the figures come from", async () => {
    api.me.mockResolvedValue(me({ after_sales: "view" }));
    api.history.mockResolvedValue(holdings);
    wrap();
    expect(await screen.findByText("Month-end snapshot")).toBeTruthy();
    expect(screen.getByText("Marina Heights")).toBeTruthy();
    expect(screen.getAllByText("$630.00")).toHaveLength(2); // the total and the row
    const tabs = screen.getAllByRole("tab").map((t) => t.textContent);
    expect(tabs).toEqual(["Holdings", "Overdue installments"]); // no finance
    expect(api.history).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "holdings" }),
    );
    const link = screen.getByRole("link", { name: "01234567" });
    expect(link.getAttribute("href")).toBe(
      "/control-center/investors/0123456789abcdef",
    );
  });

  it("says arrears before the first snapshot are not available, not 0", async () => {
    api.me.mockResolvedValue(me({ after_sales: "view", finance: "view" }));
    api.history.mockImplementation(async (p: { kind: string }) =>
      p.kind === "arrears"
        ? {
            ...holdings,
            kind: "arrears",
            source: null,
            taken_at: null,
            total: null,
            totals: null,
            rows: [],
          }
        : holdings,
    );
    wrap();
    await screen.findByText("Month-end snapshot");
    fireEvent.click(screen.getByRole("tab", { name: "Overdue installments" }));
    expect(await screen.findByText("Not available")).toBeTruthy();
    expect(screen.queryByText("0")).toBeNull();
    expect(
      (
        screen.getByRole("button", {
          name: "Download (R-29)",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });

  it("opens a kept month from the list of months", async () => {
    api.me.mockResolvedValue(me({ finance: "act" }));
    api.history.mockResolvedValue({ ...holdings, kind: "wallets" });
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: "2026-11" }));
    expect(api.history).toHaveBeenLastCalledWith(
      expect.objectContaining({ kind: "wallets", as_of: "2026-11" }),
    );
  });
});

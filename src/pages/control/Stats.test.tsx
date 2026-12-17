/** S-45 (P5-3): statistics by category: the counts, a count opening its records, and the
 * filters kept in the address. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import { StatsCategory, StatsOverview } from "./Stats";

const api = vi.hoisted(() => ({
  stats: vi.fn(),
  statsCategory: vi.fn(),
  statsRows: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const cat = (over: Record<string, unknown>) => ({
  key: "trades",
  title: "Secondary market trades",
  group: "Markets",
  area: "after_sales",
  words: "",
  dated: true,
  by: ["country", "month"],
  party_kind: "investor",
  active_words: null,
  screen: "secondary",
  total: 7,
  parties: 4,
  active: null,
  ...over,
});

const area = (access: string) => ({ access, export: false });
let me = {
  user_id: "s1",
  email: "s@x.com",
  roles: [],
  areas: { parties: area("view"), properties: area("view"), after_sales: area("view") },
  sees: ["personal"],
} as unknown as CcMe;

function wrap(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/control-center/stats" element={<StatsOverview />} />
          <Route path="/control-center/stats/:key" element={<StatsCategory me={me} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Statistics by category", () => {
  beforeEach(() => vi.clearAllMocks());

  it("shows each category's count, its people, and the active ones once a period is chosen", async () => {
    api.stats.mockResolvedValue({
      categories: [
        cat({}),
        cat({ key: "brokers", title: "Brokers", group: "Parties", total: 3, parties: 3, active: 2, active_words: "x" }),
      ],
      test_excluded: true,
    });
    wrap("/control-center/stats?start=2026-01-01&end=2026-01-31");
    expect(await screen.findByText("Secondary market trades")).toBeTruthy();
    expect(screen.getByText("7").closest("a")?.getAttribute("href")).toBe(
      "/control-center/stats/trades?start=2026-01-01&end=2026-01-31",
    );
    expect(screen.getByText("2")).toBeTruthy(); // brokers active in the period
    expect(api.stats).toHaveBeenCalledWith({ start: "2026-01-01", end: "2026-01-31", includeTest: false });
  });

  it("opens the records behind a count, each linking to its file", async () => {
    api.statsCategory.mockResolvedValue({
      ...cat({}),
      breakdown: {
        country: [
          { value: "AE", count: 5 },
          { value: null, count: 2 },
        ],
        month: [{ value: "2026-12", count: 7 }],
      },
      cut: [],
      test_excluded: true,
    });
    api.statsRows.mockResolvedValue({
      ...cat({}),
      total: 5,
      offset: 0,
      rows: [
        {
          id: "t1",
          label: "3 units, 300.00",
          record_kind: "trade",
          party: { id: "u1", name: "Laila Hassan", email: "laila@inv.com" },
          state: null,
          country: "AE",
          at: "2026-12-01T10:00:00Z",
          property: { id: "p1", title: "Marina Heights" },
        },
      ],
    });
    wrap("/control-center/stats/trades?test=1");
    expect(await screen.findByRole("heading", { name: "Records" })).toBeTruthy();
    expect(api.statsCategory).toHaveBeenCalledWith(
      "trades",
      expect.objectContaining({ includeTest: true, country: undefined }),
    );
    fireEvent.click(screen.getByText("5").closest("button")!);
    await waitFor(() =>
      expect(api.statsRows).toHaveBeenLastCalledWith(
        "trades",
        expect.objectContaining({ country: "AE", includeTest: true, offset: 0 }),
      ),
    );
    expect((await screen.findByText("3 units, 300.00")).closest("a")?.getAttribute("href")).toBe(
      "/control-center/secondary/trades/t1",
    );
    expect(screen.getByText("Laila Hassan").closest("a")?.getAttribute("href")).toBe("/control-center/investors/u1");
    expect(screen.getByText("Marina Heights").closest("a")?.getAttribute("href")).toBe("/control-center/properties/p1");
    // the breakdowns are then of the records in that country
    await waitFor(() =>
      expect(api.statsCategory).toHaveBeenLastCalledWith("trades", expect.objectContaining({ country: "AE" })),
    );
    // the records with no country are asked for with "-"
    fireEvent.click(screen.getByText("Not given").closest("button")!);
    await waitFor(() =>
      expect(api.statsRows).toHaveBeenLastCalledWith("trades", expect.objectContaining({ country: "-" })),
    );
  });
});

describe("Statistics links", () => {
  it("names a member or a listing without a link when the role does not open their part", async () => {
    me = { ...me, areas: { after_sales: area("view") } } as unknown as CcMe;
    api.statsCategory.mockResolvedValue({ ...cat({}), breakdown: {}, cut: [], test_excluded: true });
    api.statsRows.mockResolvedValue({
      ...cat({}),
      offset: 0,
      rows: [
        {
          id: "t1",
          label: "3 units",
          record_kind: "trade",
          party: { id: "u1", name: "Laila Hassan", email: null },
          state: null,
          country: null,
          at: null,
          property: { id: "p1", title: "Marina Heights" },
        },
      ],
    });
    wrap("/control-center/stats/trades");
    expect((await screen.findByText("3 units")).closest("a")).toBeTruthy();
    expect(screen.getByText("Laila Hassan").closest("a")).toBeNull();
    expect(screen.getByText("Marina Heights").closest("a")).toBeNull();
  });
});

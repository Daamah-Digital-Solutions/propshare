/** P6-1 (S-01 … S-08, AC-07): the executive dashboard: each card with the period before, each
 * number and each row of a breakdown opening its own records, and the records page. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe, KpiCard, KpiRecords, KpiTable } from "@/lib/controlApi";
import { Dashboard, KpiRecordsPage } from "./Dashboard";

const api = vi.hoisted(() => ({
  dashboard: vi.fn(),
  kpiRecords: vi.fn(),
  kpiCsv: vi.fn(),
  kpiExcel: vi.fn(),
  summaryFile: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));
const saved = vi.hoisted(() => vi.fn());
vi.mock("@/lib/certificates", () => ({ saveBlob: saved }));

const card = (over: Partial<KpiCard>): KpiCard => ({
  key: "sales",
  kpi: "K-12",
  label: "Primary sales",
  words: "Purchases from the listings that went through.",
  unit: "money",
  flow: true,
  measure: "sum",
  dims: ["kind", "property"],
  definition: null,
  value: [{ currency: "USD", value: "800.00" }],
  previous: [{ currency: "USD", value: "500.00" }],
  change: [{ currency: "USD", value: "300.00", pct: "60.00" }],
  ...over,
});

const table = (over: Partial<KpiTable>): KpiTable => ({
  key: "by_broker",
  title: "Sales by broker",
  figure: "sales",
  dim: "broker",
  rows: [
    { value: "b1", label: "Omar Broker", currency: "USD", figure: "600.00" },
    { value: null, label: null, currency: "USD", figure: "200.00" },
  ],
  more: false,
  total: [{ currency: "USD", value: "800.00" }],
  top: null,
  top_share: null,
  unit: "money",
  kpi: "K-23",
  definition: null,
  ...over,
});

const screenOf = (cards: KpiCard[], tables: KpiTable[] = [], key = "sales") => ({
  screen: key,
  code: "S-02",
  title: "Sales and collection",
  start: "2026-11-01",
  end: "2026-11-30",
  previous_start: "2026-10-02",
  previous_end: "2026-10-31",
  include_test: false,
  at: "2026-12-13T10:00:00Z",
  cards,
  tables,
});

const area = (access: string, exp = false) => ({ access, export: exp });
const meWith = (areas: Record<string, ReturnType<typeof area>>) =>
  ({ user_id: "s1", email: "s@x.com", roles: [], areas, sees: [] }) as unknown as CcMe;

function wrap(path: string, me: CcMe = meWith({ overview: area("view") })) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/control-center/dashboard" element={<Dashboard me={me} />} />
          <Route path="/control-center/dashboard/:screen" element={<Dashboard me={me} />} />
          <Route path="/control-center/kpis/:key" element={<KpiRecordsPage me={me} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Executive dashboard", () => {
  beforeEach(() => vi.clearAllMocks());

  it("shows each card with the period before, and opens its records with the same period", async () => {
    api.dashboard.mockResolvedValue(
      screenOf(
        [
          card({}),
          card({
            key: "sales_count",
            kpi: "K-12",
            label: "Sales made",
            unit: "count",
            measure: "count",
            value: 2,
            previous: 3,
            change: { value: -1, pct: "-33.33" },
          }),
          card({
            key: "client_money",
            kpi: "K-20",
            label: "Client money",
            flow: false,
            value: [{ currency: "USD", value: "90042.92" }],
            previous: null,
            change: null,
          }),
        ],
        [table({})],
      ),
    );
    wrap("/control-center/dashboard/sales?start=2026-11-01&end=2026-11-30");
    expect(await screen.findByText("Primary sales")).toBeTruthy();
    expect(api.dashboard).toHaveBeenCalledWith("sales", {
      start: "2026-11-01",
      end: "2026-11-30",
      includeTest: false,
    });
    expect(screen.getByText("800.00 USD").closest("a")?.getAttribute("href")).toBe(
      "/control-center/kpis/sales?start=2026-11-01&end=2026-11-30&from=sales",
    );
    // the period before opens its own records
    expect(screen.getByText("500.00 USD").closest("a")?.getAttribute("href")).toBe(
      "/control-center/kpis/sales?start=2026-10-02&end=2026-10-31&from=sales" +
        "&back_start=2026-11-01&back_end=2026-11-30&prev=1",
    );
    expect(screen.getByText(/\+300\.00 USD/).textContent).toContain("(+60.00%)");
    expect(screen.getByText(/^-1/).textContent).toContain("(-33.33%)");
    // a figure of what stands now is not compared
    expect(screen.getByText("As it stands now: no comparison.")).toBeTruthy();
    expect(screen.getByText("Worked out at:")).toBeTruthy();
    expect(screen.getByText("90,042.92 USD")).toBeTruthy();
    // each row of a breakdown opens its own records; no value is asked for with "-"
    expect(screen.getByText("Omar Broker").closest("a")?.getAttribute("href")).toBe(
      "/control-center/kpis/sales?start=2026-11-01&end=2026-11-30&from=sales&dim=broker&value=b1",
    );
    expect(screen.getByText("Not referred by a broker").closest("a")?.getAttribute("href")).toBe(
      "/control-center/kpis/sales?start=2026-11-01&end=2026-11-30&from=sales&dim=broker&value=-",
    );
    // the other screens keep the period
    expect(screen.getByText("Platform revenue").closest("a")?.getAttribute("href")).toBe(
      "/control-center/dashboard/revenue?start=2026-11-01&end=2026-11-30",
    );
  });

  it("prepares the executive summary of the period, for a role that downloads", async () => {
    api.dashboard.mockResolvedValue(screenOf([card({})]));
    api.summaryFile.mockResolvedValue({ id: "j1" });
    wrap("/control-center/dashboard/sales?start=2026-11-01&end=2026-11-30&test=1", meWith({ overview: area("view", true) }));
    expect(await screen.findByText("Primary sales")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Prepare as PDF" }));
    await waitFor(() =>
      expect(api.summaryFile).toHaveBeenCalledWith(
        { start: "2026-11-01", end: "2026-11-30", includeTest: true },
        "pdf",
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Prepare as Excel" }));
    await waitFor(() => expect(api.summaryFile).toHaveBeenLastCalledWith(expect.anything(), "xlsx"));
  });
  it("offers no summary to a role that does not download", async () => {
    api.dashboard.mockResolvedValue(screenOf([card({})]));
    wrap("/control-center/dashboard/sales");
    expect(await screen.findByText("Primary sales")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Prepare as PDF" })).toBeNull();
  });
  it("has no change line when neither period has a record", async () => {
    api.dashboard.mockResolvedValue(screenOf([card({ value: [], previous: [], change: [] })]));
    wrap("/control-center/dashboard/sales");
    expect(await screen.findByText("The period before:")).toBeTruthy();
    expect(screen.queryByText("Change:")).toBeNull();
  });

  it("says what a card counts, and asks again with test data when it is switched on", async () => {
    api.dashboard.mockResolvedValue(
      screenOf([
        card({
          definition: {
            label: "Primary sales",
            description: "x",
            calculation: "Sum of the purchases that went through.",
            sources: ["investments.amount", "installment_plans.units"],
          },
        }),
      ]),
    );
    wrap("/control-center/dashboard/sales");
    fireEvent.click(await screen.findByRole("button", { name: "What this counts" }));
    expect(screen.getByText("Sum of the purchases that went through.")).toBeTruthy();
    expect(screen.getByText("investments.amount, installment_plans.units")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Show test data"));
    await waitFor(() =>
      expect(api.dashboard).toHaveBeenLastCalledWith("sales", expect.objectContaining({ includeTest: true })),
    );
  });

  it("shows each step of the investor's journey as a share of those who signed up", async () => {
    api.dashboard.mockResolvedValue(
      screenOf(
        [
          card({ key: "funnel_signed_up", kpi: "K-21", label: "Signed up", unit: "count", value: 4, previous: 2, change: { value: 2, pct: "100.00" } }),
          card({ key: "funnel_verified", kpi: "K-21", label: "Verified", unit: "count", value: 2, previous: 1, change: { value: 1, pct: "100.00" } }),
        ],
        [],
        "funnel",
      ),
    );
    wrap("/control-center/dashboard/funnel");
    expect(await screen.findByText("Verified")).toBeTruthy();
    expect(screen.getAllByText("Of those who signed up:")).toHaveLength(1);
    expect(screen.getByText("50.0%")).toBeTruthy();
  });

  it("shows the share of the top five, and says when a breakdown is cut", async () => {
    api.dashboard.mockResolvedValue(
      screenOf(
        [card({})],
        [
          table({
            key: "top_listings",
            title: "Sales: the top five listings",
            dim: "property",
            top: 5,
            top_share: [{ currency: "USD", pct: "75.00" }],
            rows: [{ value: "p1", label: "Marina Heights", currency: "USD", figure: "600.00" }],
            more: true,
          }),
        ],
        "concentration",
      ),
    );
    wrap("/control-center/dashboard/concentration");
    expect(await screen.findByText("Marina Heights")).toBeTruthy();
    expect(screen.getByText("75.00% (USD)")).toBeTruthy();
    expect(screen.getByText("Only the largest 200 are shown.")).toBeTruthy();
  });

  it("draws a breakdown by month as columns, its figures a click away", async () => {
    api.dashboard.mockResolvedValue(
      screenOf(
        [card({})],
        [
          table({
            key: "due_by_month",
            title: "Installments due by month",
            dim: "month",
            rows: [
              { value: "2026-11", label: null, currency: "USD", figure: "120.00" },
              { value: "2026-12", label: null, currency: "USD", figure: "80.00" },
            ],
          }),
        ],
        "installments",
      ),
    );
    wrap("/control-center/dashboard/installments");
    const toggle = await screen.findByRole("button", { name: "Show the figures" });
    expect(document.querySelectorAll('[data-table="due_by_month"] li')).toHaveLength(0);
    fireEvent.click(toggle);
    expect(document.querySelectorAll('[data-table="due_by_month"] li')).toHaveLength(2);
    expect(screen.getByText("2026-11")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Hide the figures" }).getAttribute("aria-expanded")).toBe("true");
  });

  it("keeps a breakdown by name as a list", async () => {
    api.dashboard.mockResolvedValue(screenOf([card({})], [table({})]));
    wrap("/control-center/dashboard/sales");
    expect(await screen.findByText("Omar Broker")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show the figures" })).toBeNull();
  });

  it("shows the top five of a top-five table, and the others when asked", async () => {
    const rows: KpiTable["rows"] = ["a", "b", "c", "d", "e", "f", "g"].map((v, i) => ({
      value: v,
      label: `Listing ${v}`,
      currency: null,
      figure: 70 - i,
    }));
    // the group with no value (no owner, no developer) is not one of the five
    rows.splice(1, 0, { value: null, label: null, currency: null, figure: 69 });
    api.dashboard.mockResolvedValue(
      screenOf(
        [card({})],
        [
          table({
            key: "top_held",
            title: "Units held: the top five listings",
            figure: "holdings",
            dim: "property",
            unit: "units",
            top: 5,
            top_share: [{ currency: null, pct: "80.00" }],
            rows,
            total: 469,
          }),
        ],
        "concentration",
      ),
    );
    wrap("/control-center/dashboard/concentration");
    expect(await screen.findByText("Listing e")).toBeTruthy();
    expect(screen.queryByText("Listing f")).toBeNull();
    expect(document.querySelectorAll('[data-table="top_held"] li')).toHaveLength(5);
    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(screen.getByText("Listing g")).toBeTruthy();
    expect(document.querySelectorAll('[data-table="top_held"] li')).toHaveLength(8);
    fireEvent.click(screen.getByRole("button", { name: "Show the top five only" }));
    expect(screen.queryByText("Listing g")).toBeNull();
  });
});

const records = (over: Partial<KpiRecords>): KpiRecords => ({
  key: "sales",
  kpi: "K-12",
  label: "Primary sales",
  words: "Purchases from the listings that went through.",
  unit: "money",
  flow: true,
  measure: "sum",
  dims: ["kind", "broker"],
  definition: null,
  start: "2026-11-01",
  end: "2026-11-30",
  include_test: false,
  dim: null,
  dim_value: null,
  value: [{ currency: "USD", value: "800.00" }],
  total: 1,
  at: "2026-12-13T10:00:00Z",
  columns: [
    { key: "record", label: "Purchase or plan id", kind: "text" },
    { key: "kind", label: "Kind", kind: "text" },
    { key: "account", label: "Account id", kind: "account" },
    { key: "name", label: "Name", kind: "person" },
    { key: "amount", label: "Amount", kind: "money" },
    { key: "currency", label: "Currency", kind: "text" },
    { key: "at", label: "When (UTC)", kind: "when" },
  ],
  rows: [["i1", "purchase", "u1", "Laila Hassan", "800.00", "USD", "2026-11-10T09:00:00Z"]],
  ...over,
});

describe("The records behind a figure", () => {
  beforeEach(() => vi.clearAllMocks());

  it("lists the records with the figure, names opening their files, ids left out", async () => {
    api.kpiRecords.mockResolvedValue(records({}));
    wrap(
      "/control-center/kpis/sales?start=2026-11-01&end=2026-11-30&from=sales",
      meWith({ overview: area("view"), parties: area("view") }),
    );
    expect(await screen.findByText("(K-12)")).toBeTruthy();
    expect(api.kpiRecords).toHaveBeenCalledWith(
      "sales",
      expect.objectContaining({ start: "2026-11-01", end: "2026-11-30", offset: 0, limit: 50 }),
    );
    expect(screen.getByText("Laila Hassan").closest("a")?.getAttribute("href")).toBe("/control-center/investors/u1");
    expect(screen.queryByText("Account id")).toBeNull();
    expect(screen.queryByText("Purchase or plan id")).toBeNull();
    expect(screen.queryByText("i1")).toBeNull();
    expect(screen.getAllByText("800.00 USD").length).toBeGreaterThanOrEqual(2); // the figure and the row
    // no download without the export right
    expect(screen.queryByRole("button", { name: "Download the records" })).toBeNull();
    expect(screen.getByText("Executive dashboard").closest("a")?.getAttribute("href")).toBe(
      "/control-center/dashboard/sales?start=2026-11-01&end=2026-11-30",
    );
  });

  it("goes back to the period being looked at after opening the period before", async () => {
    api.kpiRecords.mockResolvedValue(records({}));
    wrap(
      "/control-center/kpis/sales?start=2026-10-02&end=2026-10-31&from=sales" +
        "&back_start=2026-11-01&back_end=2026-11-30&prev=1",
      meWith({ overview: area("view") }),
    );
    expect(await screen.findByText("(K-12)")).toBeTruthy();
    expect(api.kpiRecords).toHaveBeenCalledWith(
      "sales",
      expect.objectContaining({ start: "2026-10-02", end: "2026-10-31" }),
    );
    expect(screen.getByText("Executive dashboard").closest("a")?.getAttribute("href")).toBe(
      "/control-center/dashboard/sales?start=2026-11-01&end=2026-11-30",
    );
  });

  it("names a person without a link when the role does not open their part", async () => {
    api.kpiRecords.mockResolvedValue(records({ rows: [["i1", "purchase", "u1", "L••• H•••", "800.00", "USD", null]] }));
    wrap("/control-center/kpis/sales");
    expect((await screen.findByText("L••• H•••")).closest("a")).toBeNull();
  });

  it("downloads the records of the same period and breakdown", async () => {
    api.kpiRecords.mockResolvedValue(records({ dim: "broker", dim_value: "-" }));
    api.kpiCsv.mockResolvedValue(new Blob(["a"]));
    wrap(
      "/control-center/kpis/sales?start=2026-11-01&end=2026-11-30&dim=broker&value=-",
      meWith({ overview: area("view", true) }),
    );
    expect(await screen.findByText("Not referred by a broker")).toBeTruthy(); // the breakdown chosen
    fireEvent.click(screen.getByRole("button", { name: "Download the records" }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(expect.any(Blob), "kpi-sales.csv"));
    expect(api.kpiCsv).toHaveBeenCalledWith(
      "sales",
      expect.objectContaining({ start: "2026-11-01", end: "2026-11-30", dim: "broker", value: "-" }),
    );
    api.kpiExcel.mockResolvedValue({ id: "j1" });
    fireEvent.click(screen.getByRole("button", { name: "Prepare as Excel" }));
    await waitFor(() =>
      expect(api.kpiExcel).toHaveBeenCalledWith(
        "sales",
        expect.objectContaining({ start: "2026-11-01", end: "2026-11-30", dim: "broker", value: "-" }),
      ),
    );
  });

  it("has no period for a figure of what stands now", async () => {
    api.kpiRecords.mockResolvedValue(
      records({ key: "client_money", kpi: "K-20", label: "Client money", flow: false, total: 0, rows: [] }),
    );
    wrap("/control-center/kpis/client_money");
    expect(await screen.findByText("As it stands now: the period does not apply.")).toBeTruthy();
    expect(screen.queryByText("From")).toBeNull();
  });
});

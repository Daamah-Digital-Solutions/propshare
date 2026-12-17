/** S-46 (P5-2): the report library: a report taken whole, by its filters, or as chosen records
 * and columns, and an investor statement downloaded at once. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import Reports from "./Reports";

const api = vi.hoisted(() => ({
  reports: vi.fn(),
  requestExport: vi.fn(),
  investorStatement: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));
const saved = vi.hoisted(() => vi.fn());
vi.mock("@/lib/certificates", () => ({ saveBlob: saved }));

const report = (over: Record<string, unknown>) => ({
  code: "R-18",
  title: "Platform revenue",
  group: "Finance",
  address: "/api/v1/cc/money/revenue/export.csv",
  scope: null,
  statement: null,
  params: [
    { name: "period", kind: "period", label: "", choices: [], default: "" },
    { name: "include_test", kind: "test", label: "", choices: [], default: "" },
  ],
  formats: ["csv", "xlsx", "pdf"],
  columns: ["When (UTC)", "Kind", "Amount (USD)", "Member email"],
  columns_by: {},
  screen: "money",
  waits: null,
  ...over,
});

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Reports />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Reports library", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.requestExport.mockResolvedValue({ id: "j1" });
  });

  it("takes a report whole, by its filters, and as chosen records and columns", async () => {
    api.reports.mockResolvedValue({
      reports: [
        report({}),
        report({
          code: "R-24",
          title: "Data quality",
          group: "Service",
          address: "",
          params: [],
          formats: ["csv", "xlsx"],
          columns: [],
          screen: null,
          waits: "Comes with the data quality page (P5-7).",
        }),
      ],
    });
    wrap();
    expect(await screen.findByText("Platform revenue")).toBeTruthy();
    // a report still to come says so, and cannot be taken
    expect(
      screen.getByText("Comes with the data quality page (P5-7)."),
    ).toBeTruthy();
    expect(
      screen.getAllByRole("button", { name: /Take this report/ }),
    ).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: /Take this report/ }));
    // whole: no filters sent
    fireEvent.click(screen.getByRole("button", { name: "PDF" }));
    await waitFor(() =>
      expect(api.requestExport).toHaveBeenLastCalledWith(
        "/api/v1/cc/money/revenue/export.csv",
        "pdf",
        {},
      ),
    );

    // by its filters
    fireEvent.click(screen.getByLabelText(/results of these filters/));
    fireEvent.change(screen.getByLabelText("From"), {
      target: { value: "2026-11-01" },
    });
    fireEvent.click(screen.getByLabelText("Show test data"));
    fireEvent.click(screen.getByRole("button", { name: "Excel" }));
    await waitFor(() =>
      expect(api.requestExport).toHaveBeenLastCalledWith(
        "/api/v1/cc/money/revenue/export.csv?start=2026-11-01&include_test=true",
        "xlsx",
        {},
      ),
    );

    // chosen records and columns
    fireEvent.click(screen.getByLabelText(/Chosen records and columns/));
    fireEvent.click(screen.getByLabelText("Amount (USD)"));
    fireEvent.click(screen.getByLabelText("When (UTC)"));
    fireEvent.change(screen.getByLabelText(/Keep only the records whose/), {
      target: { value: "Member email" },
    });
    fireEvent.change(screen.getByLabelText(/one of these values/), {
      target: { value: "a@x.com\n b@x.com \nSmith, John\n" },
    });
    fireEvent.click(screen.getByRole("button", { name: "CSV" }));
    await waitFor(() =>
      expect(api.requestExport).toHaveBeenLastCalledWith(
        "/api/v1/cc/money/revenue/export.csv?start=2026-11-01&include_test=true",
        "csv",
        {
          columns: ["Amount (USD)", "When (UTC)"],
          pick_column: "Member email",
          pick_values: ["a@x.com", "b@x.com", "Smith, John"],
        },
      ),
    );
  });

  it("offers a country by its name, every country first (R-27)", async () => {
    api.reports.mockResolvedValue({
      reports: [
        report({
          code: "R-27",
          title: "Executive summary",
          group: "Management",
          address: "/api/v1/cc/executive-summary/export.csv",
          params: [
            { name: "period", kind: "period", label: "", choices: [], default: "" },
            {
              name: "property_country",
              kind: "choice",
              label: "Country of the property",
              choices: ["all", "AE", "EG"],
              default: "all",
            },
            { name: "include_test", kind: "test", label: "", choices: [], default: "" },
          ],
          columns: ["Screen", "Indicator code"],
          screen: "dashboard",
        }),
      ],
    });
    wrap();
    expect(await screen.findByText("Executive summary")).toBeTruthy();
    expect(screen.getByText("Management and funding")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Take this report/ }));
    fireEvent.click(screen.getByLabelText(/results of these filters/));
    const pick = screen.getByLabelText("Country of the property") as HTMLSelectElement;
    expect([...pick.options].map((o) => o.textContent)).toEqual([
      "Every country",
      "Egypt",
      "United Arab Emirates",
    ]);
    fireEvent.change(pick, { target: { value: "EG" } });
    fireEvent.click(screen.getByRole("button", { name: "PDF" }));
    await waitFor(() =>
      expect(api.requestExport).toHaveBeenLastCalledWith(
        expect.stringContaining("property_country=EG"),
        "pdf",
        {},
      ),
    );
  });

  it("asks for the record a report is about, and downloads a statement at once", async () => {
    api.reports.mockResolvedValue({
      reports: [
        report({
          code: "R-04",
          title: "A wallet statement",
          group: "Parties",
          address: "",
          scope: "investor",
          statement: "wallet",
          params: [
            {
              name: "period",
              kind: "period",
              label: "",
              choices: [],
              default: "",
              required: true,
            },
          ],
          formats: ["pdf", "xlsx"],
          columns: [],
          screen: "investors",
        }),
        report({
          code: "R-21",
          title: "After-sales",
          group: "After-sales",
          address: "/api/v1/cc/after-sales/export.csv",
          params: [
            {
              name: "kind",
              kind: "choice",
              label: "Kind",
              choices: ["installments", "gifts"],
              default: "installments",
            },
          ],
          formats: ["csv", "xlsx"],
          columns: [],
          columns_by: { installments: ["Investor"], gifts: ["Giver"] },
          screen: "after-sales",
        }),
      ],
    });
    api.investorStatement.mockResolvedValue(new Blob(["%PDF"]));
    wrap();
    const takes = await screen.findAllByRole("button", {
      name: /Take this report/,
    });
    fireEvent.click(takes[0]);
    // the statement's period is asked for, then the record it is about
    fireEvent.click(screen.getByRole("button", { name: "PDF" }));
    expect(
      await screen.findByText(/Choose the first and the last day/),
    ).toBeTruthy();
    fireEvent.change(screen.getByLabelText("From"), {
      target: { value: "2026-01-01" },
    });
    fireEvent.change(screen.getByLabelText("To"), {
      target: { value: "2026-01-31" },
    });
    fireEvent.click(screen.getByRole("button", { name: "PDF" }));
    expect(await screen.findByText(/Enter the id of the record/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Investor account id"), {
      target: { value: "u-1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "PDF" }));
    expect(await screen.findByText(/This is not a record id/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Investor account id"), {
      target: { value: " 6f1c2b3a-0d4e-4f5a-8b6c-7d8e9f0a1b2c " },
    });
    fireEvent.click(screen.getByRole("button", { name: "PDF" }));
    await waitFor(() =>
      expect(api.investorStatement).toHaveBeenCalledWith(
        "6f1c2b3a-0d4e-4f5a-8b6c-7d8e9f0a1b2c",
        "wallet",
        {
          format: "pdf",
          start: "2026-01-01",
          end: "2026-01-31",
        },
      ),
    );
    expect(saved).toHaveBeenCalledWith(
      expect.any(Blob),
      "wallet-statement.pdf",
    );

    // a kind changes the list and its columns, and is always sent
    fireEvent.click(takes[1]);
    fireEvent.change(screen.getByLabelText("Kind"), {
      target: { value: "gifts" },
    });
    fireEvent.click(screen.getByLabelText(/Chosen records and columns/));
    expect(screen.getByLabelText("Giver")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "CSV" }));
    await waitFor(() =>
      expect(api.requestExport).toHaveBeenLastCalledWith(
        "/api/v1/cc/after-sales/export.csv?kind=gifts",
        "csv",
        {},
      ),
    );
  });

  it("puts the record's id and the filters into a report's own address", async () => {
    api.reports.mockResolvedValue({
      reports: [
        report({
          code: "R-03",
          title: "An investor's installments",
          group: "Parties",
          address:
            "/api/v1/cc/after-sales/export.csv?kind=installments&party={id}",
          scope: "investor",
          params: [
            {
              name: "period",
              kind: "period",
              label: "",
              choices: [],
              default: "",
            },
          ],
          screen: "after-sales",
        }),
      ],
    });
    wrap();
    fireEvent.click(
      await screen.findByRole("button", { name: /Take this report/ }),
    );
    fireEvent.change(screen.getByLabelText("Investor account id"), {
      target: { value: "6F1C2B3A-0D4E-4F5A-8B6C-7D8E9F0A1B2C" },
    });
    fireEvent.click(screen.getByLabelText(/results of these filters/));
    fireEvent.change(screen.getByLabelText("From"), {
      target: { value: "2026-01-01" },
    });
    fireEvent.click(screen.getByRole("button", { name: "PDF" }));
    await waitFor(() =>
      expect(api.requestExport).toHaveBeenLastCalledWith(
        "/api/v1/cc/after-sales/export.csv?kind=installments&party=6F1C2B3A-0D4E-4F5A-8B6C-7D8E9F0A1B2C&start=2026-01-01",
        "pdf",
        {},
      ),
    );
  });
});

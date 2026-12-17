/**
 * S-18 / S-19 (P3-5): the property counts open their lists; the file's tabs load on demand and
 * a person links to the investor file only for a role that opens it.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcArea, CcMe } from "@/lib/controlApi";
import Properties from "./Properties";
import PropertyFile from "./PropertyFile";

const api = vi.hoisted(() => ({
  propertyCounts: vi.fn(),
  properties: vi.fn(),
  propertyFacets: vi.fn(),
  propertiesCsv: vi.fn(),
  property: vi.fn(),
  propertyTab: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));
vi.mock("@/lib/certificates", () => ({ saveBlob: vi.fn() }));

const me = (areas: Partial<Record<CcArea, { access: "view" | "act"; export: boolean }>>): CcMe => ({
  user_id: "u1",
  email: "list@capimax.com",
  roles: [{ key: "listings", name: "Listings" }],
  areas: areas as CcMe["areas"],
  sees: ["personal"],
});

const COUNTS = {
  counts: [
    { key: "K-05", segment: "all", label: "All listings", definition: "Every listing.", value: 3 },
    { key: "K-07", segment: "contracted", label: "Contracted", definition: "With the SPV document.", value: 1 },
    { key: "K-05", segment: "published", label: "Published", definition: "Shown.", value: 2 },
    { key: "K-08", segment: "open", label: "Open for purchase", definition: "Units left.", value: 1 },
    { key: "K-08", segment: "sold_out", label: "Sales complete", definition: "Funded.", value: 1 },
  ],
  by_status: [{ status: "active", label: "Active", value: 1 }],
  by_construction: [{ status: "ready", label: "Ready", value: 1 }],
  offered: [{ currency: "AED", value: "20000.00" }],
  test_excluded: true,
};

const ROW = {
  id: "p1",
  title: "Marina Heights",
  slug: "marina",
  location: "Dubai",
  country: "AE",
  status: "active",
  construction: "under_construction",
  currency: "AED",
  total_value: "10000.00",
  approved_value: null,
  unit_price: "100.00",
  total_units: 100,
  available_units: 90,
  sold_units: 9,
  investors: 2,
  developer: null,
  project: null,
  spv_document: true,
  test: false,
  created_at: "2026-11-01T00:00:00Z",
};

function wrap(ui: React.ReactNode, path = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.propertyCounts.mockResolvedValue(COUNTS);
  api.propertyFacets.mockResolvedValue({ countries: ["AE"], developers: [], projects: [], statuses: [], construction: [] });
  api.properties.mockImplementation((_f: unknown, segment: string) =>
    Promise.resolve({ segment, key: "K", label: "L", definition: "D", total: 1, rows: [ROW] }),
  );
});

describe("Properties", () => {
  it("shows each count with its definition and opens its list", async () => {
    wrap(<Properties me={me({ properties: { access: "act", export: true } })} />);
    expect(await screen.findByText("With the SPV document.")).toBeInTheDocument();
    expect(screen.getByText("20,000.00 AED")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Contracted/ }));
    await waitFor(() =>
      expect(api.properties).toHaveBeenLastCalledWith({}, "contracted", 0, 50),
    );
    expect(await screen.findByRole("link", { name: "Marina Heights" })).toHaveAttribute(
      "href",
      "/control-center/properties/p1",
    );
    expect(screen.getByText("SPV on file")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Download CSV/ })).toBeInTheDocument();
  });

  it("offers no download without the right", async () => {
    wrap(<Properties me={me({ properties: { access: "view", export: false } })} />);
    await screen.findByText("With the SPV document.");
    expect(screen.queryByRole("button", { name: /Download CSV/ })).toBeNull();
  });
});

describe("PropertyFile", () => {
  const OVERVIEW = {
    ...ROW,
    city: null,
    property_type: "residential",
    model: "rental",
    expected_completion: null,
    owner: null,
    spv: { name: "Marina SPV Ltd", registration: null, legal_structure: null },
    approved_value_at: null,
    minimum_investment: "100.00",
    expected_yield: "7.5",
    total_return: null,
    reviewed_at: null,
    dealings: { units_offered: 100, units_sold: 9, units_for_sale: 90, buyers: 2, holders: 2, units_held: 6 },
    documents: [],
    valuations: [],
  };
  const BUYERS = {
    purchases: 1,
    plans: 0,
    total: 1,
    people: 1,
    include_test: false,
    test_people: 1,
    rows: [
      {
        kind: "purchase",
        id: "i1",
        buyer: { id: "u9", name: "Laila Hassan", email: "laila@inv.com" },
        units: 5,
        amount: "500.00",
        charged: "510.00",
        method: "card",
        status: "confirmed",
        at: "2026-11-02T00:00:00Z",
      },
    ],
  };

  function renderFile(areas: Partial<Record<CcArea, { access: "view" | "act"; export: boolean }>>, path: string) {
    api.property.mockResolvedValue(OVERVIEW);
    api.propertyTab.mockResolvedValue(BUYERS);
    return wrap(
      <Routes>
        <Route path="/control-center/properties/:propertyId" element={<PropertyFile me={me(areas)} />} />
      </Routes>,
      path,
    );
  }

  it("opens the tab the address names and links the buyer to their file", async () => {
    renderFile(
      { properties: { access: "act", export: true }, parties: { access: "view", export: false } },
      "/control-center/properties/p1?tab=buyers",
    );
    const link = await screen.findByRole("link", { name: "Laila Hassan" });
    expect(link).toHaveAttribute("href", "/control-center/investors/u9");
    expect(api.propertyTab).toHaveBeenCalledWith("p1", "buyers", false);
  });

  it("leaves test accounts out of the buyers, says how many, and shows them on request", async () => {
    renderFile({ properties: { access: "act", export: true } }, "/control-center/properties/p1?tab=buyers");
    expect(await screen.findByText(/Test accounts left out here/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Show test data"));
    await waitFor(() => expect(api.propertyTab).toHaveBeenLastCalledWith("p1", "buyers", true));
  });

  it("names the buyer without a link for a role that does not open investor files", async () => {
    renderFile({ properties: { access: "act", export: true } }, "/control-center/properties/p1?tab=buyers");
    expect(await screen.findByText("Laila Hassan")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Laila Hassan" })).toBeNull();
  });

  it("shows the dealings on the data tab, and an unknown tab falls back to it", async () => {
    renderFile({ properties: { access: "view", export: false } }, "/control-center/properties/p1?tab=nope");
    expect(await screen.findByText("Units still for sale")).toBeInTheDocument();
    expect(screen.getByText("Marina SPV Ltd")).toBeInTheDocument();
    expect(api.propertyTab).not.toHaveBeenCalled();
  });
});

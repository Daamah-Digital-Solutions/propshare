/**
 * S-10 investor list (P3-1): the four counts with their definitions, each opening its list
 * under the same filters; the download only for a role with the right.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcArea, CcMe, InvestorSegment } from "@/lib/controlApi";
import Investors from "./Investors";

const api = vi.hoisted(() => ({
  investorCounts: vi.fn(),
  investors: vi.fn(),
  investorFacets: vi.fn(),
  investorsCsv: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));
vi.mock("@/lib/certificates", () => ({ saveBlob: vi.fn() }));

const COUNTS = [
  { key: "K-01", segment: "registered", label: "Registered investors", definition: "Accounts with the investor role.", value: 7 },
  { key: "K-02", segment: "verified", label: "Verified investors", definition: "Verified.", value: 2 },
  { key: "K-03", segment: "bought", label: "Investors who bought", definition: "Bought.", value: 3 },
  { key: "K-04", segment: "holding", label: "Investors holding units", definition: "Holding.", value: 1 },
];

const me = (exportRight: boolean): CcMe => ({
  user_id: "u1",
  email: "fin@capimax.com",
  roles: [{ key: "finance", name: "Finance" }],
  areas: { parties: { access: "view", export: exportRight } } as CcMe["areas"] &
    Record<CcArea, { access: "view"; export: boolean }>,
  sees: ["personal"],
});

function renderPage(exportRight = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Investors me={me(exportRight)} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Investors page", () => {
  beforeEach(() => {
    api.investorCounts.mockImplementation(async () => ({ counts: COUNTS, test_excluded: true }));
    api.investorFacets.mockImplementation(async () => ({
      countries: ["AE"],
      sources: ["email"],
      brokers: [],
      kyc: ["verified", "none"],
    }));
    api.investors.mockImplementation(async (_f: unknown, segment: InvestorSegment) => ({
      segment,
      key: COUNTS.find((c) => c.segment === segment)!.key,
      label: COUNTS.find((c) => c.segment === segment)!.label,
      definition: "def",
      total: 1,
      rows: [
        {
          id: "a1",
          name: "Laila Hassan",
          email: "laila@family.com",
          phone: null,
          country: "AE",
          kyc: "verified",
          source: "email",
          broker: null,
          joined_at: "2026-11-01T10:00:00Z",
          closed: false,
          test: false,
          bought: true,
          holding: segment === "holding",
        },
      ],
    }));
    api.investorsCsv.mockImplementation(async () => new Blob(["x"]));
  });

  it("shows each count with its definition and opens its list", async () => {
    renderPage();
    expect(await screen.findAllByText("Accounts with the investor role.")).toHaveLength(2); // the card and the list it opens
    expect(screen.getByText("7")).toBeInTheDocument();
    expect(await screen.findByText("Laila Hassan")).toBeInTheDocument();
    expect(api.investors).toHaveBeenLastCalledWith({}, "registered", 0, 50);

    fireEvent.click(screen.getByRole("button", { name: /Investors holding units/ }));
    await waitFor(() => expect(api.investors).toHaveBeenLastCalledWith({}, "holding", 0, 50));
    expect(await screen.findByText("Holding")).toBeInTheDocument();
  });

  it("searches and downloads the list it shows", async () => {
    renderPage();
    await screen.findByText("Laila Hassan");
    fireEvent.change(screen.getByLabelText("Name, email or phone"), { target: { value: "laila" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(api.investorCounts).toHaveBeenLastCalledWith({ q: "laila" }));
    expect(api.investors).toHaveBeenLastCalledWith({ q: "laila" }, "registered", 0, 50);
    fireEvent.click(screen.getByRole("button", { name: /Download CSV/ }));
    await waitFor(() => expect(api.investorsCsv).toHaveBeenCalledWith({ q: "laila" }, "registered"));
  });

  it("offers no download without the right", async () => {
    renderPage(false);
    await screen.findByText("Laila Hassan");
    expect(screen.queryByRole("button", { name: /Download CSV/ })).not.toBeInTheDocument();
  });
});

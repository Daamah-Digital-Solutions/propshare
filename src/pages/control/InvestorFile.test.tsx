/**
 * S-11 investor file (P3-2): the overview, and each tab read when it is opened.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import InvestorFile from "./InvestorFile";

const api = vi.hoisted(() => ({ investor: vi.fn(), investorTab: vi.fn() }));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const OVERVIEW = {
  id: "a1",
  name: "Laila Hassan",
  email: "laila@family.com",
  phone: "+971501234567",
  country: "AE",
  joined_at: "2026-11-01T10:00:00Z",
  source: "email",
  roles: ["investor"],
  investor: true,
  staff: false,
  closed: false,
  closed_at: null,
  closed_reason: null,
  test: false,
  two_factor: true,
  kyc: { status: "verified", submitted_at: null, verified_at: "2026-11-02T10:00:00Z", provider: "sumsub", manual_review: false, rejection_reason: null },
  broker: null,
  figures: { purchases: 2, properties_bought: 2, invested: "800.00", plans: 1, properties_held: 1, units_held: 5, returns_paid: "12.50" },
};

/** Customer service: the parties and support areas, not finance or audit. */
const ME = {
  user_id: "u1",
  email: "cs@capimax.com",
  roles: [{ key: "customer_service", name: "Customer service" }],
  areas: { parties: { access: "view", export: false }, support: { access: "act", export: true } },
  sees: ["personal"],
} as unknown as CcMe;

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/control-center/investors/a1"]}>
        <Routes>
          <Route path="/control-center/investors/:investorId" element={<InvestorFile me={ME} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Investor file", () => {
  beforeEach(() => {
    api.investor.mockImplementation(async () => OVERVIEW);
    api.investorTab.mockImplementation(async (_id: string, tab: string) => {
      if (tab === "returns")
        return {
          paid: "12.50",
          lines: [
            { id: "r1", property_id: "p1", property_title: "Marina Heights", kind: "rental", period: "2026-10", period_start: null, period_end: null, units: 5, gross: "13.50", management_fee: "1.00", net: "12.50", paid: true, wallet_entry: null },
          ],
        };
      return { plans: [] };
    });
  });

  it("shows the overview and reads a tab only when it is opened", async () => {
    renderPage();
    expect(await screen.findByText("Laila Hassan")).toBeInTheDocument();
    expect(screen.getByText("laila@family.com")).toBeInTheDocument();
    expect(screen.getByText("$800.00")).toBeInTheDocument();
    expect(api.investorTab).not.toHaveBeenCalled();

    fireEvent.mouseDown(screen.getByRole("tab", { name: "Returns" }));
    fireEvent.click(screen.getByRole("tab", { name: "Returns" }));
    await waitFor(() => expect(api.investorTab).toHaveBeenCalledWith("a1", "returns", {}));
    expect(await screen.findByText("Paid to the wallet")).toBeInTheDocument();
    expect(screen.getByText("Marina Heights")).toBeInTheDocument();
  });

  it("shows only the tabs the role's areas open", async () => {
    renderPage();
    await screen.findByText("Laila Hassan");
    expect(screen.getByRole("tab", { name: "Support" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Certificates" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Wallet" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Bank accounts and withdrawals" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Audit trail" })).not.toBeInTheDocument();
  });

  it("says when a tab has nothing", async () => {
    renderPage();
    await screen.findByText("Laila Hassan");
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Installments" }));
    fireEvent.click(screen.getByRole("tab", { name: "Installments" }));
    expect(await screen.findByText("Nothing here yet.")).toBeInTheDocument();
  });
});

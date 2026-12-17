/** S-24 / S-25 / S-26 (P3-7): a broker's file, the referrals split and the commissions by state. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import { BrokerFile } from "./Brokers";

const api = vi.hoisted(() => ({
  broker: vi.fn(),
  brokerReferrals: vi.fn(),
  brokerCommissions: vi.fn(),
  brokerStatementCsv: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (finance: boolean, exportRight: boolean) =>
  ({
    areas: {
      parties: { access: "view", export: exportRight },
      ...(finance ? { finance: { access: "act", export: false } } : {}),
    },
  }) as unknown as CcMe;

const FILE = {
  id: "b1",
  name: "Sara Broker",
  email: "sara@broker.com",
  phone: null,
  account: "active",
  role: true,
  test: false,
  joined_at: null,
  currency: "USD",
  investors: 2,
  invited: 1,
  cancelled_invitations: 0,
  properties: 2,
  codes: ["SARA2026"],
  commissions: { accrued: "0.00", approved: "0.00", paid: "22.00" },
  commission_count: 2,
  basis: "1100.00",
  remaining: "0.00",
  settlement: {
    wallet_balance: "7.00",
    withdrawn: "15.00",
    withdrawals: 1,
    in_progress: "0.00",
    withdrawals_in_progress: 0,
  },
};

function wrap(who: CcMe) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/control-center/brokers/b1"]}>
        <Routes>
          <Route path="/control-center/brokers/:brokerId" element={<BrokerFile me={who} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.broker.mockResolvedValue(FILE);
  api.brokerReferrals.mockResolvedValue({
    currency: "USD",
    investors_total: 1,
    investors: [
      {
        id: "r1",
        client: { id: "u1", name: "Laila Hassan", email: null },
        code: "SARA2026",
        at: null,
        state: "dealt",
        operations: 2,
        operations_value: "1100.00",
        commission: "22.00",
        test: false,
      },
    ],
    invited_total: 0,
    invited: [],
    cancelled_total: 0,
    cancelled: [],
    properties_total: 1,
    properties: [
      {
        id: "l1",
        kind: "property",
        state: "listed",
        name: "Marina Heights",
        email: null,
        phone: null,
        client_id: null,
        property_id: "p1",
        property: "Marina Heights",
        at: null,
        decided_at: null,
      },
    ],
  });
  api.brokerCommissions.mockResolvedValue({ currency: "USD", state: null, total: 0, rows: [] });
});

describe("Broker file", () => {
  it("shows the referrals split, and the settlement link only to a role that opens finance", async () => {
    wrap(me(true, false));
    expect(await screen.findByRole("heading", { name: "Sara Broker" })).toBeInTheDocument();
    expect(await screen.findByText("Dealt")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Marina Heights" })).toHaveAttribute("href", "/control-center/properties/p1");
    expect(
      screen.getByRole("link", { name: "The withdrawals, the accounts they went to and their bank references" }),
    ).toHaveAttribute("href", "/control-center/investors/b1?tab=payouts");
    expect(screen.queryByRole("button", { name: /Download CSV/ })).not.toBeInTheDocument();
  });

  it("filters the commissions by state and offers the statement with the right", async () => {
    // a role without finance gets no wallet figures from the server
    api.broker.mockResolvedValue({ ...FILE, settlement: null });
    wrap(me(false, true));
    await screen.findByRole("heading", { name: "Sara Broker" });
    expect(screen.queryByText("The broker's wallet")).toBeNull();
    expect(screen.queryByText("The withdrawals, the accounts they went to and their bank references")).toBeNull();
    expect(screen.getByRole("button", { name: /Download CSV/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Commissions" }));
    await waitFor(() => expect(api.brokerCommissions).toHaveBeenCalledWith("b1", null, { includeTest: false }));
    fireEvent.click(screen.getByRole("button", { name: "Paid" }));
    await waitFor(() => expect(api.brokerCommissions).toHaveBeenLastCalledWith("b1", "paid", { includeTest: false }));
  });
});

/**
 * S-11 investor file, bank accounts and withdrawals (P3-3): the trace WD- -> the withdrawal ->
 * the account it went to, with the bank's reference; and a long list says it is cut.
 */
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi } from "vitest";
import { Payouts, Wallet } from "./InvestorActivity";

const api = vi.hoisted(() => ({ investorTab: vi.fn() }));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

function renderTab(node: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{node}</QueryClientProvider>);
}

describe("Investor file, money tabs", () => {
  it("shows each withdrawal with the account it went to and the bank reference", async () => {
    api.investorTab.mockResolvedValueOnce({
      bank_accounts: [
        {
          id: "b1",
          label: null,
          bank_name: "Emirates NBD",
          holder: "Laila Hassan",
          number: "••••3456",
          swift: null,
          country: "AE",
          currency: "AED",
          default: true,
          added_at: "2026-10-01T00:00:00Z",
          withdrawals: 1,
          last_used_at: "2026-10-20T00:00:00Z",
        },
      ],
      crypto_wallets: [],
      stripe: null,
      total: 1,
      withdrawals: [
        {
          id: "w1",
          reference: "WD-0001",
          created_at: "2026-10-20T00:00:00Z",
          amount: "100.00",
          fee: "0.00",
          method: "bank",
          speed: "standard",
          provider: "manual",
          status: "completed",
          account: "Emirates NBD · ••••3456",
          account_id: "b1",
          bank_reference: "FT2612345",
          failure_reason: null,
          reviewed_by: null,
          reviewed_at: null,
          completed_at: "2026-10-21T00:00:00Z",
        },
      ],
    });
    renderTab(<Payouts id="a1" />);
    expect(await screen.findByText("WD-0001")).toBeInTheDocument();
    expect(screen.getByText("Emirates NBD · ••••3456")).toBeInTheDocument();
    expect(screen.getByText("FT2612345")).toBeInTheDocument();
    expect(screen.getByText("Default")).toBeInTheDocument();
    expect(api.investorTab).toHaveBeenCalledWith("a1", "payouts", {});
  });

  it("says when only the newest wallet entries are shown, and signs a debit", async () => {
    api.investorTab.mockResolvedValueOnce({
      wallet: { balance: "10.00", pending: "0.00", invested: "0.00", returns: "0.00" },
      total: 350,
      entries: [
        { id: "t1", at: null, type: "withdrawal", amount: "-75.00", status: "completed", method: null, description: null, source_type: null, source_id: null },
      ],
    });
    renderTab(<Wallet id="a1" />);
    expect(await screen.findByText("-$75.00")).toBeInTheDocument();
    expect(screen.getByText("The newest shown")).toBeInTheDocument();
  });
});

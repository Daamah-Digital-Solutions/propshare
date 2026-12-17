/** S-32 / S-37 (P4-4): bank accounts and the withdrawals desk. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import { BankAccounts, WithdrawalsDesk } from "./BankDesk";

const api = vi.hoisted(() => ({
  bankAccounts: vi.fn(),
  withdrawals: vi.fn(),
  withdrawalsCsv: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (admin: boolean) =>
  ({
    areas: { finance: { access: "view", export: true } },
    roles: admin ? [{ key: "platform_admin", name: "Admin" }] : [],
    sees: [],
  }) as unknown as CcMe;

function wrap(node: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.clearAllMocks());

describe("BankDesk", () => {
  it("lists the platform accounts with their deposits and the parties' accounts with their use", async () => {
    api.bankAccounts.mockResolvedValue({
      platform: [
        {
          id: "a1",
          bank_name: "Emirates NBD",
          holder: "Capimax",
          number: "AE07••••3456",
          swift: null,
          currency: "USD",
          country: null,
          active: true,
          deposits_claimed: 2,
          deposits_confirmed: 1,
          confirmed_amount: "1000.00",
          statements_imported: 0,
          last_import_at: null,
        },
      ],
      deposits_without_account: 0,
      party_banks_total: 1,
      party_wallets_total: 0,
      party_banks: [
        {
          id: "b1",
          party: { id: "u1", name: "Laila Hassan", email: null },
          label: null,
          bank_name: "ADCB",
          holder: "Laila Hassan",
          number: "AE45••••9012",
          swift: null,
          country: null,
          currency: "USD",
          default: true,
          added_at: null,
          withdrawals: 1,
          last_used_at: null,
        },
      ],
      party_wallets: [],
    });
    wrap(<BankAccounts me={me(false)} />);
    expect(await screen.findByText("Emirates NBD")).toBeInTheDocument();
    expect(screen.getByText("($1,000.00)")).toBeInTheDocument();
    expect(screen.getByText("ADCB")).toBeInTheDocument();
  });

  it("shows the withdrawals by state and opens each one in its file", async () => {
    api.withdrawals.mockResolvedValue({
      state: null,
      counts: { completed: 1, pending_review: 1 },
      in_flight: "200.00",
      paid_out: "495.00",
      total: 1,
      rows: [
        {
          id: "w1",
          reference: "WD-PAID",
          party: { id: "u1", name: "Laila Hassan", email: null },
          created_at: null,
          amount: "500.00",
          fee: "5.00",
          net: "495.00",
          method: "bank",
          speed: "standard",
          provider: "manual",
          state: "completed",
          account: "ADCB · AE45••••9012",
          transfer_reference: "FT-77",
          failure_reason: null,
          reviewed_by: null,
          reviewed_at: null,
          completed_at: null,
        },
      ],
    });
    const { unmount } = wrap(<WithdrawalsDesk me={me(true)} />);
    expect(await screen.findByText("WD-PAID")).toBeInTheDocument();
    expect(screen.getByText("FT-77")).toBeInTheDocument();
    // the old admin panel's English desk is gone: the number opens the withdrawal's file
    expect(screen.getByRole("link", { name: "WD-PAID" })).toHaveAttribute(
      "href",
      "/control-center/withdrawals/w1",
    );
    expect(screen.queryByRole("link", { name: /Withdrawals desk/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Not finished yet/ }));
    await waitFor(() =>
      expect(api.withdrawals).toHaveBeenLastCalledWith({ state: "in_flight" }),
    );
    unmount();
    wrap(<WithdrawalsDesk me={me(false)} />);
    expect(await screen.findByText("WD-PAID")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "WD-PAID" })).toBeInTheDocument();
  });
});

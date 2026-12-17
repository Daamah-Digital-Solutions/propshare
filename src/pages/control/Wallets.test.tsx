/** S-39 / S-40 (P4-3): the wallets and a wallet's statement. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import { WalletList, WalletStatement } from "./Wallets";

const api = vi.hoisted(() => ({
  wallets: vi.fn(),
  walletsCsv: vi.fn(),
  walletStatement: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = {
  areas: { finance: { access: "view", export: false } },
  roles: [],
  sees: [],
} as unknown as CcMe;

function wrap(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="/control-center/wallets"
            element={<WalletList me={me} />}
          />
          <Route
            path="/control-center/wallets/:id"
            element={<WalletStatement me={me} />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.clearAllMocks());

describe("Wallets", () => {
  it("lists the wallets with their differences and filters by list", async () => {
    api.wallets.mockResolvedValue({
      has: null,
      wallets: 2,
      available: "400.00",
      held: "50.00",
      lists: { balance: 2, held: 1, mismatch: 1, unknown_source: 1 },
      total: 1,
      rows: [
        {
          id: "u2",
          name: "Omar Said",
          email: null,
          available: "100.00",
          held: "0.00",
          invested: "0.00",
          returns: "0.00",
          ledger: "90.00",
          difference: "10.00",
          in_flight: "0.00",
          held_difference: "0.00",
          unknown_entries: 1,
          last_entry_at: null,
          test: false,
        },
      ],
    });
    wrap("/control-center/wallets");
    expect(await screen.findByText("Omar Said")).toBeInTheDocument();
    expect(screen.getByText("$10.00")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Download CSV/ })).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: /Does not agree with its ledger/ }),
    );
    await waitFor(() =>
      expect(api.wallets).toHaveBeenLastCalledWith({ has: "mismatch" }),
    );
  });

  it("shows the statement and says when the ledger does not reach the balance", async () => {
    api.walletStatement.mockResolvedValue({
      party: { id: "u2", name: "Omar Said", email: null },
      start: null,
      end: null,
      opening: "0.00",
      money_in: "90.00",
      money_out: "0.00",
      closing: "90.00",
      after_period: "0.00",
      balance_now: "100.00",
      held_now: "0.00",
      ties_to_wallet: false,
      difference: "10.00",
      unknown_entries: 1,
      entries: [
        {
          id: "t1",
          at: "2026-12-01T00:00:00+00:00",
          type: "deposit",
          amount: "90.00",
          running: "90.00",
          status: "completed",
          description: null,
          source_type: null,
          source_id: null,
        },
      ],
    });
    wrap("/control-center/wallets/u2");
    expect(
      await screen.findByText(/does not reach the wallet's balance/),
    ).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    expect(api.walletStatement).toHaveBeenCalledWith(
      "u2",
      expect.objectContaining({ start: expect.any(String), end: expect.any(String) }),
    );
  });
});

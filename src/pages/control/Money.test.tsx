/** S-38 (P4-5): client money, the parties' dues and the platform's revenue. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi, beforeEach } from "vitest";
import Money from "./Money";

const api = vi.hoisted(() => ({ money: vi.fn() }));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const data = (ties: boolean) => ({
  start: null,
  end: null,
  client_money: {
    wallets: 2,
    available: "300.00",
    held: "50.00",
    total: "350.00",
  },
  dues: {
    transfers: { count: 1, amount: "100.00" },
    gifts: { count: 1, amount: "40.00" },
    total: "140.00",
  },
  promised_from_wallets: { family_returns: { count: 1, amount: "25.00" } },
  revenue: {
    earned: [{ kind: "transfer_fee", count: 2, amount: "8.00" }],
    given_away: [],
    promotions: [],
    other: [],
    earned_total: "8.00",
    given_away_total: "0.00",
    promotions_total: "0.00",
    net: "8.00",
    net_after_promotions: "8.00",
    checks: {
      lines_twice: 0,
      counted_twice: ties ? 0 : 1,
      counted_twice_amount: ties ? "0.00" : "2.00",
      ok: ties,
    },
  },
});

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <Money />
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.clearAllMocks());

describe("Money", () => {
  it("shows the three amounts apart and filters the revenue by period", async () => {
    api.money.mockResolvedValue(data(true));
    wrap();
    expect(await screen.findByText("$350.00")).toBeInTheDocument();
    expect(screen.getByText("$140.00")).toBeInTheDocument();
    expect(screen.getByText(/\$25\.00 \(1\)/)).toBeInTheDocument();
    expect(screen.getByText("Transfer fee")).toBeInTheDocument();
    expect(screen.getByText("No revenue line is counted twice.")).toBeInTheDocument();
    fireEvent.change(screen.getAllByDisplayValue("")[0], {
      target: { value: "2026-12-01" },
    });
    await waitFor(() =>
      expect(api.money).toHaveBeenLastCalledWith({ start: "2026-12-01" }),
    );
  });

  it("says when a fee is counted twice", async () => {
    api.money.mockResolvedValue(data(false));
    wrap();
    expect(
      await screen.findByText(/counted both from the wallet/),
    ).toBeInTheDocument();
  });
});

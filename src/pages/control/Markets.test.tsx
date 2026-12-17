/** S-27 … S-31 (P3-8): the secondary market, a trade's file and the liquidity market. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import { LiquidityMarket, RequestFile, SecondaryMarket, TradeFile } from "./Markets";

const api = vi.hoisted(() => ({
  secondary: vi.fn(),
  offers: vi.fn(),
  trades: vi.fn(),
  tradesCsv: vi.fn(),
  trade: vi.fn(),
  liquidity: vi.fn(),
  lpRequests: vi.fn(),
  lpRequestsCsv: vi.fn(),
  lpRequest: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (exportRight: boolean, parties: boolean) =>
  ({
    areas: {
      after_sales: { access: "view", export: exportRight },
      ...(parties ? { parties: { access: "view", export: false } } : {}),
    },
  }) as unknown as CcMe;

const SELLER = { id: "s1", name: "Laila Hassan", email: null };
const BUYER = { id: "b1", name: "Omar Said", email: null };
const TRADE = {
  id: "t1",
  at: null,
  property_id: "p1",
  property: "Marina Heights",
  seller: SELLER,
  buyer: BUYER,
  units: 2,
  price: "110.00",
  plan: false,
  value: "220.00",
  buyer_fee: "2.20",
  seller_fee: "1.10",
  provider_units: 0,
  provider_share: "0.00",
  total_charged: "222.20",
  settlement: "settled_at_execution",
};

const LINA = { id: "l1", name: "Lina Provider", email: null };
const REQUEST = {
  id: "r1",
  seller: SELLER,
  providers: [LINA],
  property_id: "p1",
  property: "Marina Heights",
  plan: false,
  units: 2,
  unit_price: "100.00",
  discount_pct: "5",
  gross: "200.00",
  fee: "3.80",
  seller_net: "186.20",
  state: "filled",
  at: null,
  expires_at: null,
  filled_at: null,
};

function wrap(page: React.ReactNode, path = "/x", route = "/x") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={page} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.secondary.mockResolvedValue({
    currency: "USD",
    start: "2026-11-09",
    end: "2026-12-09",
    property_id: null,
    trades: 1,
    sellers: 1,
    buyers: 1,
    units: 2,
    value: "220.00",
    plan_trades: 0,
    plan_cash: "0.00",
    buyer_fees: "2.20",
    seller_fees: "1.10",
    provider_share: "0.00",
    avg_hours_to_trade: "5.0",
    offers: { active: 1, sold: 1, cancelled: 0 },
    open_now: 1,
    by_property: [],
    by_month: [],
  });
  api.offers.mockResolvedValue({ state: "active", counts: { active: 1, sold: 1, cancelled: 0, all: 2 }, rows: [] });
  api.trades.mockResolvedValue({ total: 1, rows: [TRADE] });
  api.trade.mockResolvedValue({
    ...TRADE,
    offer: { id: "o1", units: 5, remaining: 3, state: "active", at: null },
    hours_to_trade: "5.0",
    seller_held_after: 3,
    seller_holds_now: 3,
    plan_position: null,
    wallet_entries: [{ id: "w1", who: BUYER, type: "investment", amount: "-222.20", status: "completed", at: null }],
    unit_movements: [{ id: "m1", who: BUYER, units: 2, reason: "secondary_purchase", at: null }],
  });
  api.liquidity.mockResolvedValue({
    currency: "USD",
    start: "2026-11-09",
    end: "2026-12-09",
    providers: 1,
    active_providers: 1,
    incoming: 1,
    filled: 1,
    fills: 1,
    open_now: 0,
    incoming_by_state: { open: 0, filled: 1, cancelled: 0, expired: 0 },
    units: 2,
    value: "190.00",
    fees: "1.90",
    paid_to_sellers: "188.10",
    avg_hours_to_fill: null,
  });
  api.lpRequests.mockResolvedValue({
    state: "open",
    counts: { open: 0, filled: 1, cancelled: 0, expired: 0, all: 1 },
    rows: [REQUEST],
  });
  api.lpRequest.mockResolvedValue({
    ...REQUEST,
    units_remaining: 0,
    cancelled_at: null,
    hours_to_fill: "2.00",
    fills: [
      {
        id: "f1",
        provider: LINA,
        units: 2,
        paid: "190.00",
        fee: "3.80",
        state: "active",
        at: null,
        wallet_entries: [
          { id: "w1", who: LINA, type: "investment", amount: "-190.00", status: "completed", at: null },
          { id: "w2", who: SELLER, type: "secondary_sale", amount: "190.00", status: "completed", at: null },
        ],
        unit_movements: [
          { id: "m1", who: SELLER, units: -2, reason: "lp_buyback", at: null },
          { id: "m2", who: LINA, units: 2, reason: "lp_acquire", at: null },
        ],
      },
    ],
  });
});

describe("Secondary market", () => {
  it("lists the trades, opens a trade and offers the download only with the right", async () => {
    wrap(<SecondaryMarket me={me(false, false)} />);
    expect(await screen.findByRole("link", { name: "View the trade" })).toHaveAttribute("href", "/control-center/secondary/trades/t1");
    expect(screen.queryByRole("button", { name: /Download CSV/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Sold out/ }));
    await waitFor(() => expect(api.offers).toHaveBeenLastCalledWith("sold", false));
  });

  it("a trade's file shows what moved with it", async () => {
    wrap(<TradeFile me={me(true, false)} />, "/t/t1", "/t/:tradeId");
    expect(await screen.findByText("Bought on the secondary market")).toBeInTheDocument();
    expect(screen.getByText("Paid for units")).toBeInTheDocument();
    expect(screen.getByText("Settled at execution")).toBeInTheDocument();
  });
});

describe("Liquidity market", () => {
  it("switches the request state and links the providers only with the parties area", async () => {
    wrap(<LiquidityMarket me={me(true, false)} />);
    expect(await screen.findByText("Liquidity fees")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Liquidity providers" })).toBeNull();
    expect(screen.getByRole("button", { name: /Download CSV/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Request filled/ }));
    await waitFor(() => expect(api.lpRequests).toHaveBeenLastCalledWith("filled", false));
  });

  it("opens a request: each fill by its provider, with its entries and units", async () => {
    wrap(<LiquidityMarket me={me(true, false)} />);
    expect(await screen.findByRole("link", { name: "View the request" })).toHaveAttribute(
      "href",
      "/control-center/liquidity/requests/r1",
    );
  });

  it("a request's file shows each fill and what it moved", async () => {
    wrap(<RequestFile me={me(true, false)} />, "/r/r1", "/r/:requestId");
    expect(await screen.findByText("Exit request to the providers")).toBeInTheDocument();
    expect(api.lpRequest).toHaveBeenCalledWith("r1");
    expect(screen.getByText("Paid by the provider")).toBeInTheDocument();
    expect(screen.getByText("Paid for units")).toBeInTheDocument();
    expect(screen.getByText("Sale proceeds")).toBeInTheDocument();
    expect(screen.getByText("Bought by a liquidity provider")).toBeInTheDocument();
    expect(screen.getByText("Sold to a liquidity provider")).toBeInTheDocument();
    expect(screen.getByText("+2")).toBeInTheDocument();
  });
});

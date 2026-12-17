/** S-42 (P3-10): after-sales in one place, one tab per kind. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import AfterSales from "./AfterSales";

const api = vi.hoisted(() => ({
  afterSales: vi.fn(),
  afterSalesSummary: vi.fn(),
  afterSalesCsv: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (exportRight: boolean, parties = true) =>
  ({
    areas: {
      after_sales: { access: "view", export: exportRight },
      ...(parties ? { parties: { access: "view", export: false } } : {}),
    },
  }) as unknown as CcMe;

function wrap(who: CcMe, at = "/control-center/after-sales") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <AfterSales me={who} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.afterSalesSummary.mockResolvedValue({
    kinds: {
      installments: 3, returns: 0, certificates: 0, transfers: 2, balances: 1, gifts: 0, family: 0,
      beneficiaries: 0, claims: 1,
    },
    properties: [{ id: "p1", title: "Marina Heights" }],
    party: null,
  });
  api.afterSales.mockImplementation((kind: string) =>
    Promise.resolve({
      kind,
      title: kind,
      party_is: kind === "transfers" ? "Sender" : "Investor",
      other_is: kind === "transfers" ? "Recipient" : null,
      amount_is: "Value",
      dated: true,
      state: null,
      counts: kind === "transfers" ? { delivered: 1, cancelled: 1 } : { overdue: 1, paid: 1, scheduled: 1 },
      total: 1,
      rows: [
        {
          id: "r1",
          ref: kind === "transfers" ? "TR-1" : null,
          state: kind === "transfers" ? "delivered" : "overdue",
          at: "2026-12-01T00:00:00+00:00",
          party: { id: "u1", name: "Laila Hassan", email: null },
          other: kind === "transfers" ? { id: "u2", name: "Omar Said", email: null } : null,
          property_id: "p1",
          property: "Marina Heights",
          units: 1,
          amount: "104.00",
        },
      ],
    }),
  );
});

describe("AfterSales", () => {
  it("shows each kind with its count and the states in plain words", async () => {
    wrap(me(false));
    expect(await screen.findByText("Past due, not paid", { selector: "td" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Installments and collection \(3\)/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the record" })).toHaveAttribute(
      "href",
      "/control-center/investors/u1?tab=installments",
    );
    expect(screen.queryByRole("button", { name: /Download CSV/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Unit transfers/ }));
    expect(await screen.findByText("Omar Said")).toBeInTheDocument();
    expect(screen.getByText("Transfer delivered", { selector: "td" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Transfer cancelled/ }));
    await waitFor(() => expect(api.afterSales).toHaveBeenLastCalledWith("transfers", "cancelled", {}));
  });

  it("reads the party from the address and offers the download with the right", async () => {
    wrap(me(true, false), "/control-center/after-sales?party=u9");
    await screen.findByText("Past due, not paid", { selector: "td" });
    expect(api.afterSales).toHaveBeenLastCalledWith("installments", null, { party: "u9" });
    expect(screen.getByRole("button", { name: /Download CSV/ })).toBeInTheDocument();
    // a role without the parties area gets no link to a file
    expect(screen.queryByRole("link", { name: "Open the record" })).toBeNull();
  });
});

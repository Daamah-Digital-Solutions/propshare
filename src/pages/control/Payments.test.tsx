/** S-33 / S-34 (P4-2): the payments register and the gateway messages. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import Payments from "./Payments";

const api = vi.hoisted(() => ({
  payments: vi.fn(),
  paymentsCsv: vi.fn(),
  gatewayMessages: vi.fn(),
  gatewayMessage: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (exportRight: boolean) =>
  ({
    areas: { finance: { access: "act", export: exportRight } },
    roles: [],
    sees: [],
  }) as unknown as CcMe;

function wrap(who: CcMe) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Payments me={who} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const register = {
  state: null,
  counts: { succeeded: 1, pending: 1 },
  succeeded_by_purpose: { deposit: { count: 1, amount: "250.00" } },
  succeeded_other_currency: 0,
  total: 2,
  rows: [
    {
      id: "p1",
      party: { id: "u1", name: "Laila Hassan", email: null },
      provider: "manual_bank",
      method: "bank_transfer",
      purpose: "deposit",
      amount: "1000.00",
      captured: null,
      currency: "USD",
      state: "pending",
      reference: "CPX-REF-9",
      bank: "Emirates NBD",
      created_at: "2026-12-01T00:00:00+00:00",
      credited_at: null,
      bank_match: "reference",
      investment_id: null,
      plan_id: null,
    },
  ],
};

beforeEach(() => vi.clearAllMocks());

describe("Payments", () => {
  it("shows the register with the money taken in by purpose and filters by state", async () => {
    api.payments.mockResolvedValue(register);
    wrap(me(true));
    expect(await screen.findByText("Laila Hassan")).toBeInTheDocument();
    expect(screen.getByText("Matched by reference")).toBeInTheDocument();
    expect(screen.getByText("$250.00")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Download CSV/ }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Pending/ }));
    await waitFor(() =>
      expect(api.payments).toHaveBeenLastCalledWith({ state: "pending" }),
    );
  });

  it("opens a gateway message only for a role that sees it, and marks a payment not on the platform", async () => {
    api.payments.mockResolvedValue(register);
    api.gatewayMessages.mockResolvedValue({
      counts: { handled: 1 },
      total: 1,
      opens_body: true,
      rows: [
        {
          id: "m1",
          provider: "nowpayments",
          channel: "payment",
          received_at: "2026-12-01T00:00:00+00:00",
          event_key: "9999",
          bytes: 20,
          truncated: false,
          kind: "handled",
          outcome: "processed",
          error: null,
          handled_at: null,
          payment_key: "9999",
          payment_id: null,
        },
      ],
    });
    api.gatewayMessage.mockResolvedValue({
      id: "m1",
      body: '{"payment_id": 9999}',
      truncated: false,
      sha256: "h",
      result: null,
    });
    wrap(me(false));
    fireEvent.click(
      await screen.findByRole("button", { name: "Gateway messages" }),
    );
    expect(
      await screen.findByText("No payment on the platform"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open the message" }));
    expect(await screen.findByText('{"payment_id": 9999}')).toBeInTheDocument();
    expect(api.gatewayMessage).toHaveBeenCalledWith("m1");
  });
});

/** S-41 (P3-9): the certificates register and its watchlist. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import Certificates from "./Certificates";

const api = vi.hoisted(() => ({
  certificates: vi.fn(),
  certificatesCsv: vi.fn(),
  watchlist: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (exportRight: boolean) =>
  ({ areas: { after_sales: { access: "view", export: exportRight } } }) as unknown as CcMe;

function wrap(who: CcMe) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Certificates me={who} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.certificates.mockResolvedValue({
    state: "valid",
    payment: null,
    property_id: null,
    counts: { valid: 1, superseded: 1, revoked: 0, all: 2 },
    valid_by_payment: { final: 1, provisional: 0, unknown: 0 },
    verified_once_or_more: 1,
    total: 1,
    rows: [
      {
        id: "c1",
        number: "PS-2026-00002",
        holder: { id: "u1", name: "Laila Hassan", email: null },
        property_id: "p1",
        property: "Marina Heights",
        units: 10,
        ownership: "10%",
        value: "1000.00",
        state: "valid",
        payment: "final",
        source_type: "secondary_trade",
        source_id: "t1",
        issued_at: null,
        superseded_at: null,
        revoked_at: null,
        revocation_reason: null,
        verifications: 3,
        last_verified_at: null,
      },
    ],
  });
  api.watchlist.mockResolvedValue({
    kind: "missing",
    counts: { missing: 1, outdated: 2, no_units: 0 },
    total: 1,
    rows: [
      {
        holder: { id: "u2", name: "Omar Said", email: null },
        property_id: "p1",
        property: "Marina Heights",
        units_held: 4,
        certificate: null,
        why: [],
      },
    ],
  });
});

describe("Certificates", () => {
  it("lists the register with its source and switches the watchlist", async () => {
    wrap(me(false));
    expect(await screen.findByText("PS-2026-00002")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Secondary market trade" })).toHaveAttribute(
      "href",
      "/control-center/secondary/trades/t1",
    );
    expect(await screen.findByText("Omar Said")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Download CSV/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /The valid certificate no longer states the holding/ }));
    await waitFor(() => expect(api.watchlist).toHaveBeenLastCalledWith("outdated", false, undefined));
  });

  it("filters by state and payment, and offers the download with the right", async () => {
    wrap(me(true));
    await screen.findByText("PS-2026-00002");
    expect(screen.getByRole("button", { name: /Download CSV/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Replaced by a newer one/ }));
    await waitFor(() => expect(api.certificates).toHaveBeenLastCalledWith({ state: "superseded" }));
    fireEvent.click(screen.getByRole("button", { name: "Provisional (plan running)" }));
    await waitFor(() =>
      expect(api.certificates).toHaveBeenLastCalledWith({ state: "superseded", payment: "provisional" }),
    );
  });
});

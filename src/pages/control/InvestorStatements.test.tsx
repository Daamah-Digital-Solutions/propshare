/**
 * S-12 (P3-4): the statements box in the investor file.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import { opensStatements } from "./fileFormat";
import InvestorStatements from "./InvestorStatements";

const api = vi.hoisted(() => ({ investorStatement: vi.fn(), investorTab: vi.fn() }));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));
const saved = vi.hoisted(() => vi.fn());
vi.mock("@/lib/certificates", () => ({ saveBlob: saved }));

const me = (over: Partial<CcMe> = {}): CcMe =>
  ({
    user_id: "u1",
    email: "fin@capimax.com",
    roles: [{ key: "finance", name: "Finance" }],
    areas: { parties: { access: "view", export: true }, finance: { access: "act", export: true } },
    sees: ["personal", "bank"],
    ...over,
  }) as unknown as CcMe;

describe("Investor statements", () => {
  it("is offered only to a role that downloads and sees personal data", () => {
    expect(opensStatements(me())).toBe(true);
    expect(opensStatements(me({ sees: [] }))).toBe(false);
    expect(
      opensStatements(me({ areas: { parties: { access: "view", export: false } } } as Partial<CcMe>)),
    ).toBe(false);
  });

  it("downloads the unit statement for the period and saves it", async () => {
    api.investorStatement.mockResolvedValue(new Blob(["%PDF"]));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <InvestorStatements id="a1b2c3d4-0000" me={me()} />
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByLabelText("From (UTC)"), { target: { value: "2026-01-01" } });
    fireEvent.change(screen.getByLabelText("To (UTC)"), { target: { value: "2026-03-31" } });
    fireEvent.click(screen.getByRole("button", { name: /Download/ }));
    await waitFor(() =>
      expect(api.investorStatement).toHaveBeenCalledWith("a1b2c3d4-0000", "units", {
        format: "pdf",
        start: "2026-01-01",
        end: "2026-03-31",
      }),
    );
    await waitFor(() =>
      expect(saved).toHaveBeenCalledWith(expect.any(Blob), "units-statement-a1b2c3d4-2026-01-01_2026-03-31.pdf"),
    );
  });
});

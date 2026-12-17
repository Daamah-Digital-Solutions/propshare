/**
 * S-55 audit log page (P2-4): the filters go to the server as they are, an entry opens with its
 * values before and after, and the download button shows only to a role that may download.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { auditQuery, type CcMe } from "@/lib/controlApi";
import AuditLog from "./AuditLog";

const api = vi.hoisted(() => ({
  audit: vi.fn(),
  auditEntry: vi.fn(),
  auditFacets: vi.fn(),
  auditCsv: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const none = { access: "none", export: false } as const;
const me = (exportAudit: boolean): CcMe => ({
  user_id: "u1",
  email: "aud@capimax.com",
  roles: [{ key: "auditor", name: "Auditor" }],
  areas: {
    overview: none,
    reports: none,
    parties: none,
    properties: none,
    finance: none,
    after_sales: none,
    compliance: none,
    support: none,
    audit: { access: "view", export: exportAudit },
    staff: none,
    costs: none,
    tech: none,
    rights: none,
  },
  sees: [],
});

const row = {
  id: "e1",
  created_at: "2026-11-05T10:00:00Z",
  actor_id: "a1",
  actor_email: "f•••@capimax.com",
  action: "withdrawal.marked_paid",
  entity_type: "withdrawal",
  entity_id: "w-1",
  ip: null,
  has_changes: true,
};

function renderPage(exportAudit = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuditLog me={me(exportAudit)} />
    </QueryClientProvider>,
  );
}

describe("Audit log page", () => {
  beforeEach(() => {
    api.audit.mockImplementation(async () => ({ total: 1, rows: [row], limit: 50, offset: 0 }));
    api.auditFacets.mockImplementation(async () => ({ actions: [], entity_types: [] }));
    api.auditEntry.mockImplementation(async () => ({
      ...row,
      before: { status: "processing" },
      after: { status: "completed", iban: "••••0123" },
    }));
  });

  it("builds the query from the filters, leaving the empty ones out", () => {
    expect(auditQuery({ actor: "", action: "withdrawal", money: false })).toBe("?action=withdrawal");
    expect(auditQuery({ money: true, from: "2026-11-01" }, { limit: 50, offset: 0 })).toBe(
      "?money=true&from=2026-11-01&limit=50&offset=0",
    );
  });

  it("searches with the filters and opens an entry with before and after", async () => {
    renderPage();
    expect(await screen.findByText("withdrawal.marked_paid")).toBeInTheDocument();
    expect(screen.getByText("f•••@capimax.com")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Action"), { target: { value: "withdrawal" } });
    fireEvent.click(screen.getByLabelText("Money only (balance changes)"));
    fireEvent.click(screen.getByRole("button", { name: /Search/ }));
    await waitFor(() =>
      expect(api.audit).toHaveBeenLastCalledWith({ action: "withdrawal", money: true }, 50, 0),
    );

    fireEvent.click(screen.getByText("withdrawal.marked_paid"));
    expect(await screen.findByText("Audit entry")).toBeInTheDocument();
    expect(await screen.findByText(/"completed"/)).toBeInTheDocument();
    expect(screen.getByText(/••••0123/)).toBeInTheDocument();
    expect(api.auditEntry).toHaveBeenCalledWith("e1");
  });

  it("shows the download only to a role that may download", async () => {
    const { unmount } = renderPage(false);
    await screen.findByText("withdrawal.marked_paid");
    expect(screen.queryByRole("button", { name: /Download CSV/ })).not.toBeInTheDocument();
    unmount();
    renderPage(true);
    expect(await screen.findByRole("button", { name: /Download CSV/ })).toBeInTheDocument();
  });
});

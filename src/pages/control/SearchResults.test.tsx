/**
 * S-09 search (P2-5): the box in the header opens the results page with what was typed, and
 * the results come grouped as the server sent them.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import ControlCenter from "./ControlCenter";

const api = vi.hoisted(() => ({ me: vi.fn(), search: vi.fn() }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ signOut: vi.fn() }) }));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const none = { access: "none", export: false } as const;
const me: CcMe = {
  user_id: "u1",
  email: "fin@capimax.com",
  roles: [{ key: "finance", name: "Finance" }],
  areas: {
    overview: none,
    reports: none,
    parties: { access: "view", export: false },
    properties: none,
    finance: { access: "act", export: true },
    after_sales: none,
    compliance: none,
    support: none,
    audit: none,
    staff: none,
    costs: none,
    tech: none,
    rights: none,
  },
  sees: ["personal", "bank"],
};

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/control-center/*" element={<ControlCenter />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Control Center search", () => {
  it("searches what was typed in the header and shows the groups", async () => {
    api.me.mockImplementation(async () => me);
    api.search.mockImplementation(async (q: string) => ({
      q,
      groups: [
        {
          type: "withdrawal",
          label: "Withdrawals",
          area: "finance",
          more: true,
          items: [{ id: "w1", title: "WD-7Q2K9 · 120 USD · pending_review", detail: "Laila Hassan" }],
        },
        {
          type: "account",
          label: "Accounts",
          area: "parties",
          more: false,
          items: [{ id: "a1", title: "Test Laila · laila@test.com", detail: null, test: true }],
        },
      ],
    }));
    renderAt("/control-center");
    const box = await screen.findByRole("textbox", { name: "Search the Control Center" });
    fireEvent.change(box, { target: { value: "  wd-7q " } });
    fireEvent.submit(box.closest("form") as HTMLFormElement);

    await waitFor(() => expect(api.search).toHaveBeenCalledWith("wd-7q"));
    expect(await screen.findByText("WD-7Q2K9 · 120 USD · pending_review")).toBeInTheDocument();
    expect(screen.getAllByText("Withdrawals").some((e) => !e.closest("nav"))).toBe(true);
    expect(screen.getByText(/More match/)).toBeInTheDocument();
    expect(screen.getByText("Test data")).toBeInTheDocument();
  });

  it("does not search one character", async () => {
    api.me.mockImplementation(async () => me);
    api.search.mockClear();
    renderAt("/control-center/search?q=w");
    expect(await screen.findByText("Type at least 2 characters in the search box.")).toBeInTheDocument();
    expect(api.search).not.toHaveBeenCalled();
  });
});

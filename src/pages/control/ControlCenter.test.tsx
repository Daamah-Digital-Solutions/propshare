/**
 * Control Center shell (P2-3): the server's answer decides everything. No staff role or no
 * two-factor sign-in shows why and where to go; a staff member sees their roles, what each area
 * allows and which kinds of data are hidden for them.
 */
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi } from "vitest";
import { ApiError } from "@/lib/api";
import type { CcMe } from "@/lib/controlApi";
import ControlCenter from "./ControlCenter";

const api = vi.hoisted(() => ({ me: vi.fn() }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ signOut: vi.fn() }) }));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const none = { access: "none", export: false } as const;
const me = (over: Partial<CcMe> = {}): CcMe => ({
  user_id: "u1",
  email: "cs@capimax.com",
  roles: [{ key: "customer_service", name: "Customer service" }],
  areas: {
    overview: none,
    reports: none,
    parties: { access: "view", export: false },
    properties: none,
    finance: none,
    after_sales: none,
    compliance: none,
    support: { access: "act", export: true },
    audit: none,
    staff: none,
    costs: none,
    tech: none,
    rights: none,
  },
  sees: ["personal"],
  ...over,
});

function renderAt(path = "/control-center") {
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

describe("Control Center shell", () => {


  it("asks for two-factor sign-in when it is off", async () => {
    api.me.mockImplementation(async () => {
      throw new ApiError("CC_MFA_REQUIRED", "x", 403);
    });
    renderAt();
    expect(await screen.findByText("Turn on two-factor sign-in")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Account settings/ })).toHaveAttribute("href", "/settings");
  });

  it("asks to sign in again when this session skipped the code", async () => {
    api.me.mockImplementation(async () => {
      throw new ApiError("CC_MFA_SESSION", "x", 403);
    });
    renderAt();
    expect(await screen.findByText("Sign in again with your code")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in again" })).toBeInTheDocument();
  });

  it("tells a member it is for staff only", async () => {
    api.me.mockImplementation(async () => {
      throw new ApiError("CC_FORBIDDEN", "x", 403);
    });
    renderAt();
    expect(await screen.findByText("For platform staff only")).toBeInTheDocument();
    expect(screen.queryByText("What your roles open")).not.toBeInTheDocument();
  });

  it("shows the roles, each area's access, and what is hidden", async () => {
    api.me.mockResolvedValue(me());
    const { container } = renderAt();
    expect(await screen.findByText("Customer service")).toBeInTheDocument();
    const row = (area: string) => container.querySelector(`[data-area="${area}"]`)!;
    expect(row("support").textContent).toContain("View and act");
    expect(row("support").textContent).toContain("Yes");
    expect(row("parties").textContent).toContain("View");
    expect(row("finance").textContent).toContain("No access");
    expect(screen.getByText("Bank details")).toBeInTheDocument();
    expect(screen.getByText("Identity documents")).toBeInTheDocument();
    expect(screen.queryByText("Personal details")).not.toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Control Center" })).toBeInTheDocument();
  });

  it("groups the menu and keeps a page lit on its sub-pages", async () => {
    api.me.mockResolvedValue(me());
    renderAt("/control-center/investors/u9");
    const nav = await screen.findByRole("navigation", { name: "Control Center" });
    expect(nav.textContent).toContain("People and properties");
    expect(nav.textContent).toContain("Compliance and support");
    // no finance view: that group has nothing to show
    expect(nav.textContent).not.toContain("Finance");
    const link = (name: string) =>
      [...nav.querySelectorAll("a")].find((x) => x.textContent === name)!;
    expect(link("Investors").getAttribute("aria-current")).toBe("page");
    expect(link("Home").getAttribute("aria-current")).toBeNull();
  });

  it("opens an area from its tile, the reports only for a role that downloads", async () => {
    const areas = { ...me().areas, reports: { access: "view", export: false } } as CcMe["areas"];
    for (const k of Object.keys(areas)) areas[k as keyof typeof areas] = { ...areas[k as keyof typeof areas], export: false };
    api.me.mockResolvedValue(me({ areas }));
    const { container } = renderAt();
    await screen.findByText("Customer service");
    const tile = (area: string) => container.querySelector(`[data-area="${area}"]`)!;
    expect(tile("support").tagName).toBe("A");
    expect(tile("support").getAttribute("href")).toBe("/control-center/requests");
    expect(tile("reports").tagName).toBe("DIV");
    expect(tile("finance").tagName).toBe("DIV");
  });

  it("an unknown page says so inside the shell", async () => {
    api.me.mockResolvedValue(me());
    renderAt("/control-center/nowhere");
    expect(await screen.findByText("This page does not exist in the Control Center.")).toBeInTheDocument();
  });
});

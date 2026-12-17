/**
 * S-54 roles page (P2-6): the platform admin gives and takes roles and changes a role's rights;
 * a locked role and a role that only views stay read-only.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcAccess, CcArea, CcMe, StaffRoleRights } from "@/lib/controlApi";
import StaffRoles from "./StaffRoles";

const api = vi.hoisted(() => ({
  staffRoles: vi.fn(),
  staffMembers: vi.fn(),
  grantRole: vi.fn(),
  revokeRole: vi.fn(),
  updateRole: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const AREAS: CcArea[] = [
  "overview",
  "reports",
  "parties",
  "properties",
  "finance",
  "after_sales",
  "compliance",
  "support",
  "audit",
  "staff",
  "costs",
  "tech",
  "rights",
];
const rights = (over: Partial<Record<CcArea, CcAccess>>, exp: CcArea[] = []) =>
  Object.fromEntries(
    AREAS.map((a) => [a, { access: over[a] ?? "none", export: exp.includes(a) }]),
  ) as StaffRoleRights["areas"];

const roles: StaffRoleRights[] = [
  {
    key: "platform_admin",
    name: "Platform admin",
    name_ar: "",
    locked: true,
    sees: ["bank", "documents", "personal"],
    areas: rights(Object.fromEntries(AREAS.map((a) => [a, "act"]))),
    members: 1,
  },
  {
    key: "finance",
    name: "Finance",
    name_ar: "",
    locked: false,
    sees: ["bank", "personal"],
    areas: rights({ finance: "act", parties: "view" }, ["finance"]),
    members: 1,
  },
];

const me = (staffAccess: CcAccess): CcMe => ({
  user_id: "u1",
  email: "admin@capimax.com",
  roles: [{ key: "platform_admin", name: "Platform admin" }],
  areas: rights({ staff: staffAccess }),
  sees: [],
});

function renderPage(staffAccess: CcAccess = "act") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <StaffRoles me={me(staffAccess)} />
    </QueryClientProvider>,
  );
}

describe("Roles and rights page", () => {
  beforeEach(() => {
    Object.values(api).forEach((f) => f.mockReset());
    api.staffRoles.mockImplementation(async () => roles);
    api.staffMembers.mockImplementation(async () => [
      {
        grant_id: null,
        user_id: "a1",
        email: "admin@capimax.com",
        name: "Admin",
        role_key: "platform_admin",
        closed: false,
        granted_at: null,
        from_admin_panel: true,
      },
      {
        grant_id: "g1",
        user_id: "f1",
        email: "fin@capimax.com",
        name: "Fin",
        role_key: "finance",
        closed: false,
        granted_at: "2026-12-09T10:00:00Z",
        from_admin_panel: false,
      },
    ]);
    api.updateRole.mockImplementation(async () => ({ changed: true }));
    api.revokeRole.mockImplementation(async () => undefined);
  });

  it("changes a role's rights, sending only what changed", async () => {
    renderPage();
    await screen.findByText("fin@capimax.com");
    const card = document.querySelector('[data-role="finance"]') as HTMLElement;
    const save = within(card).getByRole("button", { name: "Save changes" });
    expect(save).toBeDisabled();
    // a section it does not open cannot be downloaded from
    expect(within(card).getByLabelText("Finance: Audit log: Download")).toBeDisabled();
    fireEvent.click(within(card).getByLabelText("Finance: Investors and parties: Download"));
    expect(save).toBeEnabled();
    fireEvent.click(within(card).getByRole("checkbox", { name: "Identity documents" }));
    // once saved, the page reads the role again as the server now has it
    const saved = roles.map((r) =>
      r.key === "finance"
        ? {
            ...r,
            sees: ["bank", "documents", "personal"],
            areas: { ...r.areas, parties: { access: "view" as CcAccess, export: true } },
          }
        : r,
    );
    api.updateRole.mockImplementation(async () => {
      api.staffRoles.mockImplementation(async () => saved);
      return { changed: true };
    });
    fireEvent.click(save);
    await waitFor(() => expect(api.updateRole).toHaveBeenCalled());
    expect(await within(card).findByText("Saved.")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Save changes" })).toBeDisabled();
    const [key, body] = api.updateRole.mock.calls[0];
    expect(key).toBe("finance");
    expect(body.areas).toEqual({ parties: { access: "view", export: true } });
    expect([...body.sees].sort()).toEqual(["bank", "documents", "personal"]);
  });

  it("keeps the locked role read-only and takes a role away after a second click", async () => {
    renderPage();
    const locked = (await screen.findByText("Fixed")).closest("[data-role]") as HTMLElement;
    expect(within(locked).queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(screen.getByText("Given in the admin panel")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(api.revokeRole).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Take the role away" }));
    await waitFor(() => expect(api.revokeRole).toHaveBeenCalledWith("g1"));
  });

  it("shows a role that only views nothing to change", async () => {
    renderPage("view");
    await screen.findByText("fin@capimax.com");
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Give the role/ })).not.toBeInTheDocument();
  });
});

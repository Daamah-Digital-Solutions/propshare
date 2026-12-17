/** S-50 (P5-6): the dictionary page: indicators with their screen or "Not available" (never
 * 0), report fields with meaning and source, search across all of it. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi } from "vitest";
import Dictionary from "./Dictionary";

const api = vi.hoisted(() => ({ dictionary: vi.fn(), me: vi.fn() }));
const me = (investors: "none" | "view") => ({
  user_id: "u",
  email: "s@example.com",
  roles: [],
  areas: { parties: { access: investors, export: false } },
  sees: [],
});
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const page = {
  kpis: [
    {
      code: "K-01",
      label: "Registered investors",
      description: "Open accounts with the investor role, staff accounts left out.",
      calculation: "Count of distinct open accounts holding the investor role, less staff.",
      sources: ["user_roles.role"],
      area: "parties",
      screen: "investors",
      available: true,
      waits: null,
    },
    {
      code: "K-30",
      label: "Identity documents",
      description: "Documents missing, expired or not archived.",
      calculation: "Counts of the identity documents by their state.",
      sources: ["kyc_documents"],
      area: "compliance",
      screen: "",
      available: false,
      waits: "Waits on the identity document archive (DF-10).",
    },
  ],
  reports: [
    {
      code: "R-18",
      title: "Platform revenue",
      group: "Money",
      areas: ["finance"],
      screen: "money",
      formats: ["csv", "xlsx", "pdf"],
      personal: false,
      available: true,
      waits: null,
      columns: [
        {
          name: "Kind",
          meaning: "The kind of fee earned.",
          source: "platform_revenue_entries.fee_kind",
        },
      ],
    },
  ],
  categories: [],
  terms: [{ label: "Not available", description: "The data is not in the source." }],
  owners: { parties: [{ key: "operations", name: "Operations", name_ar: "" }] },
  not_available: "Not available",
};

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Dictionary />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Data dictionary", () => {
  it("shows each indicator's screen, or that it is not available", async () => {
    api.dictionary.mockResolvedValue(page);
    api.me.mockResolvedValue(me("view"));
    wrap();
    const rows = await screen.findAllByRole("row");
    const k01 = rows.find((r) => within(r).queryByText("K-01"))!;
    expect(within(k01).getByText("Open the screen").getAttribute("href")).toBe(
      "/control-center/investors",
    );
    expect(within(k01).getByText("Operations")).toBeTruthy();
    const k30 = rows.find((r) => within(r).queryByText("K-30"))!;
    expect(within(k30).getByText("Not available")).toBeTruthy();
    expect(within(k30).queryByText("0")).toBeNull();
    expect(within(k30).getByText("Waits on the identity document archive (DF-10).")).toBeTruthy();
  });

  it("lists report fields and finds them by search", async () => {
    api.dictionary.mockResolvedValue(page);
    api.me.mockResolvedValue(me("view"));
    wrap();
    fireEvent.click(await screen.findByRole("tab", { name: /Reports and their fields/ }));
    fireEvent.change(screen.getByLabelText("Search the dictionary"), {
      target: { value: "fee_kind" },
    });
    expect(screen.getByText("The kind of fee earned.")).toBeTruthy();
    expect(screen.getByText("platform_revenue_entries.fee_kind")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Search the dictionary"), {
      target: { value: "nothing like it" },
    });
    expect(screen.queryByText("The kind of fee earned.")).toBeNull();
  });

  it("does not link a screen the role cannot open", async () => {
    api.dictionary.mockResolvedValue(page);
    api.me.mockResolvedValue(me("none"));
    wrap();
    expect(await screen.findByText("On a screen your role does not open")).toBeTruthy();
    expect(screen.queryByText("Open the screen")).toBeNull();
  });
});

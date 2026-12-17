/** S-21 / S-22 / S-23 (P3-6): a developer's file, an owner's file and the submissions by state. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { DeveloperFile, OwnerFile, SubmissionList } from "./Listers";

const api = vi.hoisted(() => ({ developer: vi.fn(), owner: vi.fn(), ownerSubmissions: vi.fn() }));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const FIGURES = {
  units_offered: 200,
  units_for_sale: 91,
  units_sold: 9,
  investors: 2,
  sales: [{ currency: "USD", value: "900.00" }],
  collected: [{ currency: "USD", value: "600.00" }],
};
const SETTLEMENTS = { managed: false, note: "Payments to owners are not made through PropShare today." };
const LISTING = {
  id: "p1",
  title: "Marina Heights",
  slug: "marina",
  location: "Dubai",
  country: "AE",
  status: "active",
  construction: "ready",
  currency: "USD",
  total_value: "10000.00",
  approved_value: null,
  unit_price: "100.00",
  total_units: 100,
  available_units: 91,
  sold_units: 9,
  investors: 2,
  developer: null,
  project: null,
  spv_document: true,
  test: false,
  entered_investors: 0,
  created_at: null,
};

function wrap(path: string, route: string, el: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={el} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.clearAllMocks());

describe("Developer and owner files", () => {
  it("shows a developer's projects, figures and that settlements are not managed", async () => {
    api.developer.mockResolvedValue({
      id: "d1",
      name: "Emaar",
      slug: "emaar",
      profile: { rating: "4.6" },
      created_at: null,
      updated_at: null,
      figures: FIGURES,
      offered: [
        { currency: "AED", value: "10000.00" },
        { currency: "USD", value: "10000.00" },
      ],
      projects: [{ id: "pr1", name: "Marina Phase 1", stage: "ready", currency: "USD", value: null, listings: [LISTING] }],
      without_project: [],
      documents: [],
      settlements: SETTLEMENTS,
    });
    wrap("/control-center/developers/d1", "/control-center/developers/:developerId", <DeveloperFile />);
    expect(await screen.findByRole("heading", { name: "Emaar" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Marina Phase 1" })).toHaveAttribute("href", "/control-center/projects/pr1");
    expect(screen.getByRole("link", { name: "Marina Heights" })).toHaveAttribute("href", "/control-center/properties/p1");
    expect(screen.getByText("600.00 USD")).toBeInTheDocument();
    expect(screen.getByText("10,000.00 AED")).toBeInTheDocument();
    expect(screen.getByText(SETTLEMENTS.note)).toBeInTheDocument();
  });

  it("shows where each of an owner's submissions stands", async () => {
    api.owner.mockResolvedValue({
      id: "o1",
      name: "Karim Nabil",
      email: "karim@owner.com",
      phone: null,
      kyc: "verified",
      joined_at: null,
      figures: FIGURES,
      offered: [],
      listings: [{ ...LISTING, state: "changes_requested", submitted_at: null, reviewed_at: null }],
      documents: [],
      settlements: SETTLEMENTS,
    });
    wrap("/control-center/owners/o1", "/control-center/owners/:ownerId", <OwnerFile />);
    expect(await screen.findByText("Changes requested, waiting for the owner")).toBeInTheDocument();
  });
});

describe("Listing submissions", () => {
  it("opens the list a state names and links each one to its review", async () => {
    api.ownerSubmissions.mockImplementation((show: string) =>
      Promise.resolve({
        show,
        counts: { review: 1, changes: 0, drafts: 0, decided: 2, all: 3 },
        rows: [
          {
            id: "s1",
            title: "Villa A",
            location: "Dubai",
            state: "waiting_review",
            owner: { id: "o1", name: "Karim Nabil", email: null },
            submitted_at: null,
            reviewed_at: null,
            created_at: null,
            test: false,
          },
        ],
      }),
    );
    wrap("/control-center/owner-submissions", "/control-center/owner-submissions", <SubmissionList />);
    expect(await screen.findByRole("link", { name: "Review" })).toHaveAttribute(
      "href",
      "/control-center/owner-submissions/s1",
    );
    expect(api.ownerSubmissions).toHaveBeenCalledWith("review");
    fireEvent.click(screen.getByRole("button", { name: /Decided/ }));
    await waitFor(() => expect(api.ownerSubmissions).toHaveBeenLastCalledWith("decided"));
  });
});

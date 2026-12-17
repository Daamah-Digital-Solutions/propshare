/** S-43 / S-44 (P3-10): requests and support, and the exceptions watchlist. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import { Exceptions, Requests } from "./SupportDesk";

const api = vi.hoisted(() => ({
  supportRequests: vi.fn(),
  supportRequestsCsv: vi.fn(),
  exceptions: vi.fn(),
  exceptionsCsv: vi.fn(),
  assignException: vi.fn(),
  handleException: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (areas: Record<string, { access: string; export: boolean }>, roles: string[] = []) =>
  ({ areas, roles: roles.map((key) => ({ key, name: key })) }) as unknown as CcMe;

function wrap(page: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const base = {
  id: "t1",
  ticket_no: "CPX-001001",
  state: "in_progress",
  priority: "high",
  subject: "Where is my certificate?",
  created_at: "2026-12-01T10:00:00+00:00",
  resolved_at: null,
  hours: 5.5,
  open: true,
  assignee: { id: "s1", name: "Nour Support", email: null },
  assigned_at: null,
  linked: { type: "payment", id: "abcdef12-0000", ref: null },
  file_url: "/control-center/support/tickets/t1",
};

beforeEach(() => {
  vi.clearAllMocks();
  api.supportRequests.mockResolvedValue({
    state: null,
    counts: { open: 1, in_progress: 1 },
    open_now: 2,
    open_unassigned: 1,
    resolved: 0,
    avg_hours_to_resolve: null,
    total: 1,
    assignees: [{ id: "s1", name: "Nour Support", email: null }],
    rows: [{ ...base, requester: { id: "u1", name: "Laila Hassan", email: null }, category: null }],
  });
  api.exceptions.mockResolvedValue({
    state: null,
    type: null,
    types: { payment_unlinked: { open: 1, all: 2 }, installment: { open: 0, all: 0 } },
    counts: { open: 1, closed: 1 },
    open_now: 1,
    open_unassigned: 0,
    scope: "assigned to me",
    total: 1,
    assignees: [],
    can_assign: false,
    handlers: [],
    outcomes: ["fixed", "refunded"],
    rows: [
      { ...base, type: "payment_unlinked", action_taken: "Refunded by hand", outcome: "refunded", can_handle: false },
    ],
  });
  api.assignException.mockResolvedValue({});
  api.handleException.mockResolvedValue({});
});

describe("Requests", () => {
  it("shows who asked, who has it, and opens the ticket's file", async () => {
    wrap(<Requests me={me({ support: { access: "act", export: false } }, ["platform_admin"])} />);
    expect(await screen.findByText("Laila Hassan")).toBeInTheDocument();
    expect(screen.getByText("Being handled", { selector: "td" })).toBeInTheDocument();
    expect(screen.getByText("High priority")).toBeInTheDocument();
    expect(screen.getByText("Payment record")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the ticket" })).toHaveAttribute(
      "href",
      "/control-center/support/tickets/t1",
    );
    expect(screen.queryByRole("button", { name: /Download CSV/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Open \(1\)/ }));
    await waitFor(() => expect(api.supportRequests).toHaveBeenLastCalledWith({ state: "open" }));
  });
});

describe("Exceptions", () => {
  it("shows the type, the action and outcome, and the scope of the role", async () => {
    wrap(<Exceptions me={me({ finance: { access: "act", export: true } })} />);
    expect(await screen.findByText("Refunded by hand")).toBeInTheDocument();
    expect(screen.getByText("Money refunded")).toBeInTheDocument();
    expect(screen.getByText("Your role sees the exceptions assigned to you only.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Download CSV/ })).toBeInTheDocument();
    // nothing opens the old admin panel any more
    expect(screen.queryByRole("link", { name: /admin desk/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Overdue installment/ }));
    await waitFor(() => expect(api.exceptions).toHaveBeenLastCalledWith({ type: "installment" }));
    // a role that neither gives cases out nor holds this one has no Handle button
    expect(screen.queryByRole("button", { name: "Handle" })).toBeNull();
  });

  it("gives a case to a person, then records the action and outcome and closes it", async () => {
    api.exceptions.mockResolvedValue({
      state: null,
      type: null,
      types: { installment: { open: 1, all: 1 } },
      counts: { open: 1 },
      open_now: 1,
      open_unassigned: 1,
      scope: "all",
      total: 1,
      assignees: [],
      can_assign: true,
      handlers: [
        { id: "s1", name: "Nour Support", email: null },
        { id: "s2", name: "Omar Finance", email: null },
      ],
      outcomes: ["fixed", "refunded"],
      rows: [{ ...base, state: "open", assignee: null, type: "installment", action_taken: null, outcome: null, can_handle: true }],
    });
    wrap(<Exceptions me={me({ finance: { access: "act", export: false } })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Handle" }));
    fireEvent.change(screen.getByLabelText("Assign to"), { target: { value: "s2" } });
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(api.assignException).toHaveBeenCalledWith("t1", "s2"));
    // closing needs both the action and the outcome
    const close = screen.getByRole("button", { name: "Close the case" });
    expect(close).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Action taken"), { target: { value: "Called the investor" } });
    fireEvent.change(screen.getByLabelText("Outcome"), { target: { value: "fixed" } });
    fireEvent.click(close);
    await waitFor(() =>
      expect(api.handleException).toHaveBeenCalledWith("t1", {
        action_taken: "Called the investor",
        outcome: "fixed",
        close: true,
      }),
    );
  });
});

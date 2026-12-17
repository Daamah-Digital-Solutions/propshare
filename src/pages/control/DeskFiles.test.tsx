/** R6: the three pages of the old admin panel, now files in the Control Center. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import { WithdrawalFile } from "./BankDesk";
import { SubmissionFile } from "./Listers";
import { TicketFile } from "./SupportDesk";

const api = vi.hoisted(() => ({
  withdrawal: vi.fn(),
  withdrawalStep: vi.fn(),
  ownerSubmission: vi.fn(),
  decideSubmission: vi.fn(),
  ticket: vi.fn(),
  ticketReply: vi.fn(),
  ticketStatus: vi.fn(),
  ticketTake: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = {
  areas: {
    finance: { access: "act", export: true },
    properties: { access: "act", export: true },
    support: { access: "act", export: true },
  },
  roles: [],
  sees: ["personal", "bank"],
} as unknown as CcMe;

function wrap(path: string, route: string, page: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={page} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.clearAllMocks());

const withdrawal = (over: Record<string, unknown> = {}) => ({
  id: "w1",
  reference: "WD-000123",
  party: { id: "u1", name: "Mona Ali", email: "mona@x.com" },
  created_at: "2026-12-16T10:00:00Z",
  amount: "70.00",
  fee: "0.00",
  net: "70.00",
  method: "bank",
  speed: "standard",
  provider: "manual",
  state: "pending_review",
  account: "CIB · EG38••••4321",
  transfer_reference: null,
  failure_reason: null,
  reviewed_by: null,
  reviewed_at: null,
  completed_at: null,
  pay_to: [
    { key: "swift_bic", label: "SWIFT / BIC", value: "CIBEEGCX" },
    { key: "account_holder", label: "Account holder", value: "Mona Ali" },
  ],
  with_provider: false,
  steps: { processing: true, paid: true, failed: true },
  history: [{ at: "2026-12-16T10:00:00Z", action: "withdrawal.requested", by: "mona@x.com" }],
  ...over,
});

describe("Withdrawal file", () => {
  it("shows where to pay and marks it paid only with a transfer number", async () => {
    api.withdrawal.mockResolvedValue(withdrawal());
    api.withdrawalStep.mockResolvedValue(
      withdrawal({
        state: "completed",
        transfer_reference: "FT-77",
        steps: { processing: false, paid: false, failed: false },
      }),
    );
    wrap("/withdrawals/w1", "/withdrawals/:withdrawalId", <WithdrawalFile me={me} />);
    expect(await screen.findByText("CIBEEGCX")).toBeInTheDocument();
    expect(screen.getByText("Asked for")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mark as paid" }));
    const dialog = await screen.findByRole("dialog");
    const submit = dialog.querySelector("button[type=submit]") as HTMLButtonElement;
    expect(submit).toBeDisabled(); // no transfer number yet
    fireEvent.change(screen.getByLabelText("Bank transfer number or transaction hash"), {
      target: { value: "FT-77" },
    });
    expect(submit).not.toBeDisabled();
    fireEvent.click(submit);
    await waitFor(() =>
      expect(api.withdrawalStep).toHaveBeenCalledWith("w1", "paid", {
        reference: "FT-77",
        reason: undefined,
      }),
    );
    expect(await screen.findByText("FT-77")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark as failed" })).toBeNull();
  });
});

const submission = (over: Record<string, unknown> = {}) => ({
  id: "s1",
  title: "Villa A",
  location: "Dubai",
  state: "waiting_review",
  status: "under_review",
  submitted_at: "2026-12-15T10:00:00Z",
  reviewed_at: null,
  documents: 2,
  photos: 3,
  owner: { id: "o1", name: "Karim Nabil", email: "karim@owner.com", kyc: "verified" },
  test: false,
  can_decide: true,
  waiting: true,
  history: [{ at: "2026-12-15T10:00:00Z", action: "property.submit", by: "karim@owner.com", note: null }],
  ...over,
});

describe("Submission file", () => {
  it("asks for changes only with a message to the owner", async () => {
    api.ownerSubmission.mockResolvedValue(submission());
    api.decideSubmission.mockResolvedValue(
      submission({
        state: "changes_requested",
        history: [
          {
            at: "2026-12-16T10:00:00Z",
            action: "property.request_changes",
            by: "admin@x.com",
            note: "Upload the title deed.",
          },
        ],
      }),
    );
    wrap("/owner-submissions/s1", "/owner-submissions/:submissionId", <SubmissionFile />);
    expect(await screen.findByText("Karim Nabil")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open the property file/ })).toHaveAttribute(
      "href",
      "/control-center/properties/s1",
    );
    fireEvent.click(screen.getByRole("button", { name: "Request changes" }));
    const dialog = await screen.findByRole("dialog");
    const submit = dialog.querySelector("button[type=submit]") as HTMLButtonElement;
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Message to the owner (required)"), {
      target: { value: "Upload the title deed." },
    });
    fireEvent.click(submit);
    await waitFor(() =>
      expect(api.decideSubmission).toHaveBeenCalledWith("s1", "request_changes", "Upload the title deed."),
    );
    expect(await screen.findByText("Upload the title deed.")).toBeInTheDocument();
  });
});

const ticket = (over: Record<string, unknown> = {}) => ({
  id: "t1",
  ticket_no: "TCK-0001",
  kind: "support",
  requester: { id: "u1", name: "Laila Hassan", email: "laila@inv.com" },
  created_at: "2026-12-16T09:00:00Z",
  updated_at: null,
  state: "open",
  open: true,
  priority: "high",
  category: null,
  source: "form",
  subject: "Where is my certificate?",
  summary: null,
  assignee: null,
  assigned_at: null,
  mine: false,
  resolved_at: null,
  csat: null,
  linked: null,
  action_taken: null,
  outcome: null,
  messages: [
    {
      at: "2026-12-16T09:00:00Z",
      author_type: "user",
      author: null,
      internal: false,
      body: "I paid last week.",
    },
  ],
  history: [],
  can: { reply: true, status: true, take: true, release: false },
  statuses: ["open", "in_progress", "waiting_user", "resolved", "closed"],
  outcomes: ["fixed", "other"],
  ...over,
});

describe("Ticket file", () => {
  it("reads the conversation and sends a reply", async () => {
    api.ticket.mockResolvedValue(ticket());
    api.ticketReply.mockResolvedValue(
      ticket({
        state: "waiting_user",
        messages: [
          ...ticket().messages,
          {
            at: "2026-12-16T10:00:00Z",
            author_type: "staff",
            author: null,
            internal: false,
            body: "It is issued now.",
          },
        ],
      }),
    );
    wrap("/support/tickets/t1", "/support/tickets/:ticketId", <TicketFile me={me} />);
    expect(await screen.findByText("I paid last week.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Take it" })).toBeInTheDocument();
    const send = screen.getByRole("button", { name: "Send the reply" });
    expect(send).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Your reply"), { target: { value: "It is issued now." } });
    fireEvent.click(send);
    await waitFor(() =>
      expect(api.ticketReply).toHaveBeenCalledWith("t1", {
        body: "It is issued now.",
        internal: false,
        status: undefined,
        action_taken: undefined,
        outcome: undefined,
      }),
    );
    expect(await screen.findByText("It is issued now.")).toBeInTheDocument();
  });

  it("offers no reply on an exception: it is handled from the exceptions list", async () => {
    api.ticket.mockResolvedValue(
      ticket({ kind: "ops_case", can: { reply: false, status: false, take: false, release: false } }),
    );
    wrap("/support/tickets/t1", "/support/tickets/:ticketId", <TicketFile me={me} />);
    expect(
      await screen.findByText("An exception is given out, handled and closed from the exceptions list."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send the reply" })).toBeNull();
  });
});

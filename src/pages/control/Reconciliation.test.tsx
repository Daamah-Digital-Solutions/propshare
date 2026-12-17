/** S-35 / S-36 (P4-6): bank statements matched to records, and the money differences. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import Reconciliation, { MoneyDifferences } from "./Reconciliation";

const api = vi.hoisted(() => ({
  statements: vi.fn(),
  statementLines: vi.fn(),
  statementLinesCsv: vi.fn(),
  lineCandidates: vi.fn(),
  lineAction: vi.fn(),
  importStatement: vi.fn(),
  autoMatch: vi.fn(),
  differences: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (access: "view" | "act") =>
  ({
    areas: { finance: { access, export: true } },
    roles: [],
    sees: [],
  }) as unknown as CcMe;

function wrap(node: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const zero = {
  unmatched: 0,
  matched: 0,
  duplicate: 0,
  reversed: 0,
  excluded: 0,
};
const line = {
  id: "l1",
  account: "Test Bank · AE07…0123 · USD",
  account_id: "a1",
  statement: "april.csv",
  statement_id: "s1",
  row_no: 3,
  booked_on: "2026-04-10",
  amount: "700.00",
  currency: "USD",
  description: "Incoming transfer Rami",
  reference: null,
  counterparty: null,
  balance_after: "2200.00",
  state: "unmatched",
  note: null,
  duplicate_of: null,
  reversal_of: null,
  reviewed_at: null,
  reviewed_by: null,
  match: null,
};
const record = {
  type: "payment",
  id: "p1",
  label: "Bank transfer deposit",
  reference: null,
  sender: "Somebody Else",
  amount: "700.00",
  state: "pending",
  date: "2026-04-09T09:00:00+00:00",
  party: null,
  in_window: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  api.statements.mockResolvedValue({
    accounts: [
      {
        id: "a1",
        label: "Test Bank · AE07…0123 · USD",
        currency: "USD",
        active: true,
        auto_match: true,
      },
    ],
    total: 1,
    rows: [
      {
        id: "s1",
        account: "Test Bank · AE07…0123 · USD",
        account_id: "a1",
        file_name: "april.csv",
        file_format: "csv",
        period_from: "2026-04-09",
        period_to: "2026-04-10",
        lines: 6,
        by_state: { ...zero, matched: 2, unmatched: 4 },
        skipped_rows: 0,
        imported_by: "fin@x.com",
        imported_at: "2026-04-11T09:00:00+00:00",
      },
    ],
  });
  api.statementLines.mockResolvedValue({
    counts: { ...zero, unmatched: 1 },
    total: 1,
    rows: [line],
  });
  api.lineCandidates.mockResolvedValue({
    line,
    other_currency: false,
    records: [record],
    reversals: [],
  });
  api.lineAction.mockResolvedValue({ id: "l1", state: "matched" });
});

describe("Reconciliation", () => {
  it("lists the statements and lines, and staff match a line by hand", async () => {
    wrap(<Reconciliation me={me("act")} />);
    expect(
      await screen.findByText("Import a bank statement"),
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Incoming transfer Rami"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Work on it" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Match to this record" }),
    );
    await waitFor(() =>
      expect(api.lineAction).toHaveBeenCalledWith("l1", "match", {
        target_type: "payment",
        target_id: "p1",
      }),
    );
    // excluding needs a note
    fireEvent.click(await screen.findByRole("button", { name: "Work on it" }));
    const exclude = await screen.findByRole("button", {
      name: "Exclude with this note",
    });
    expect(exclude).toBeDisabled();
  });

  it("a role that only views sees no import and no actions; a state chip filters", async () => {
    wrap(<Reconciliation me={me("view")} />);
    expect(
      await screen.findByText("Incoming transfer Rami"),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Import a bank statement"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Work on it" }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Duplicate/ }));
    await waitFor(() =>
      expect(api.statementLines).toHaveBeenLastCalledWith(
        { state: "duplicate" },
        100,
        0,
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "april.csv" }));
    await waitFor(() =>
      expect(api.statementLines).toHaveBeenLastCalledWith(
        { state: "duplicate", statement: "s1" },
        100,
        0,
      ),
    );
  });
});

describe("MoneyDifferences", () => {
  it("shows both sides", async () => {
    const sum = (count: number) => ({
      count,
      oldest: null,
      by_currency: [{ currency: "USD", money_in: "0.00", money_out: "0.00" }],
    });
    api.differences.mockResolvedValue({
      lines: {
        unmatched: sum(4),
        duplicate: sum(1),
        reversed: sum(0),
        excluded: sum(0),
      },
      deposits_not_on_statement: {
        count: 1,
        amount: "333.00",
        rows: [{ ...record, id: "p9", amount: "333.00", state: "succeeded" }],
      },
      withdrawals_not_on_statement: { count: 0, amount: "0.00", rows: [] },
    });
    wrap(<MoneyDifferences me={me("view")} />);
    expect(
      await screen.findByText("Deposits confirmed but not on a statement"),
    ).toBeInTheDocument();
    expect(screen.getByText("$333.00 (1)")).toBeInTheDocument();
    expect(screen.getAllByText(/^Confirmed/).length).toBeGreaterThan(0);
  });
});

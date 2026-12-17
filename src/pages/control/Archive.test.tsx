/** S-53 (P5-9): approved reports: each with what it supports and who approved it, the result of
 * the last "run again and compare", and the corrections recorded since. */
import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import Archive from "./Archive";

const api = vi.hoisted(() => ({
  archive: vi.fn(),
  archiveFile: vi.fn(),
  archiveCheck: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const run = {
  id: "r-1",
  code: "R-29",
  title: "Holdings at the end of a month (R-29)",
  filters: "as at 2026-11-30 (end of day, UTC)",
  format: "csv",
  file_name: "holdings-2026-11-30.csv",
  rows: 2,
  sha256: "a".repeat(64),
  fingerprint: "b".repeat(64),
  approved_by: "admin@cc.com",
  approved_at: "2026-12-13T10:00:00Z",
  note: "Board pack, November",
  checked_at: null,
  check_same: null,
  check_exact: null,
  check_rows: null,
  corrections: [
    {
      check_key: "Q-10",
      label: "Unit movements not linked to their event",
      field: "ownership_ledger.source_type",
      reason: "Linked the movement",
      corrected_at: "2026-12-14T10:00:00Z",
      fixed_at: null,
    },
  ],
};

const wrap = () =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <Archive />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe("Archive", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("shows an approved report with its note, approver and later corrections", async () => {
    api.archive.mockResolvedValue({ rows: [run] });
    wrap();
    expect(await screen.findByText("Board pack, November")).toBeTruthy();
    expect(screen.getByText("As at the end of a month")).toBeTruthy();
    expect(screen.getByText("admin@cc.com")).toBeTruthy();
    expect(screen.getByText("Not run yet")).toBeTruthy();
    expect(screen.getByText("Linked the movement")).toBeTruthy();
    expect(screen.getByText("Still flagged")).toBeTruthy();
  });

  it("runs the report again and asks for the list again", async () => {
    api.archive.mockResolvedValue({ rows: [run] });
    api.archiveCheck.mockResolvedValue({
      same: true,
      rows_then: 2,
      rows_now: 2,
      checked_at: "2026-12-14T10:00:00Z",
    });
    wrap();
    fireEvent.click(
      await screen.findByRole("button", { name: "Run again and compare" }),
    );
    await vi.waitFor(() =>
      expect(api.archiveCheck).toHaveBeenCalledWith("r-1"),
    );
    await vi.waitFor(() => expect(api.archive).toHaveBeenCalledTimes(2));
  });

  it("says when the figures changed", async () => {
    api.archive.mockResolvedValue({
      rows: [
        {
          ...run,
          check_same: false,
          check_rows: 3,
          checked_at: run.approved_at,
        },
      ],
    });
    wrap();
    expect(
      await screen.findByText("The figures differ from the approved copy"),
    ).toBeTruthy();
  });

  it("tells same figures with changed names apart", async () => {
    api.archive.mockResolvedValue({
      rows: [
        {
          ...run,
          check_same: true,
          check_exact: false,
          check_rows: 2,
          checked_at: run.approved_at,
        },
      ],
    });
    wrap();
    expect(await screen.findByText("Same figures")).toBeTruthy();
    expect(
      screen.getByText("Names or other text have changed since the approval."),
    ).toBeTruthy();
    expect(screen.getByText(run.title)).toBeTruthy();
  });
});

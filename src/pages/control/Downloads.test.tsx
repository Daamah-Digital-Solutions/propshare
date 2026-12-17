/** S-49 (P5-1): files prepared in the background, and a long download sent there. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import Downloads from "./Downloads";

const api = vi.hoisted(() => ({
  exports: vi.fn(),
  exportFile: vi.fn(),
  exportAgain: vi.fn(),
  approveExport: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));
const saved = vi.hoisted(() => vi.fn());
vi.mock("@/lib/certificates", () => ({ saveBlob: saved }));

const job = (over: Record<string, unknown>) => ({
  id: "j1",
  list: "wallets",
  address: "/api/v1/cc/wallets/export.csv?include_test=true",
  format: "csv",
  status: "done",
  rows: 120000,
  file_name: "wallets-20261210.csv",
  file_bytes: 2048,
  error: null,
  columns: [],
  picked: 0,
  created_at: "2026-12-10T10:00:00Z",
  finished_at: "2026-12-10T10:01:00Z",
  expires_at: "2027-01-09T10:01:00Z",
  ...over,
});

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Downloads />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Downloads", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("lists the files with their state and downloads a ready one", async () => {
    api.exports.mockResolvedValue({
      keep_days: 30,
      rows: [
        job({}),
        job({
          id: "j2",
          list: "audit",
          status: "failed",
          format: "pdf",
          rows: null,
          file_bytes: null,
          error: "Not your list.",
          columns: ["Email", "Name"],
          picked: 3,
        }),
        job({
          id: "j3",
          list: "brokers/b1/statement",
          status: "running",
          rows: null,
          file_bytes: null,
        }),
      ],
    });
    api.exportFile.mockResolvedValue(new Blob(["x"]));
    wrap();
    expect(await screen.findByText("Wallets")).toBeTruthy();
    expect(screen.getByText("Audit log")).toBeTruthy();
    expect(screen.getByText("Broker statement")).toBeTruthy();
    expect(screen.getByText("Ready")).toBeTruthy();
    expect(screen.getByText("Not your list.")).toBeTruthy();
    expect(screen.getByText("Being prepared")).toBeTruthy();
    expect(screen.getByText("120,000")).toBeTruthy();
    expect(screen.getByText("2.0 KB")).toBeTruthy();
    expect(screen.getByText("PDF")).toBeTruthy();
    expect(screen.getByText("Chosen columns:")).toBeTruthy();
    expect(screen.getByText("Chosen records:")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /^Download$/ }));
    await waitFor(() =>
      expect(saved).toHaveBeenCalledWith(
        expect.any(Blob),
        "wallets-20261210.csv",
      ),
    );
    expect(api.exportFile).toHaveBeenCalledWith("j1");

    // the same list again, as Excel; a failed one prepared again as it was
    api.exportAgain.mockResolvedValue(job({ id: "j4", status: "queued" }));
    fireEvent.click(screen.getByRole("button", { name: /Also as Excel/ }));
    await waitFor(() =>
      expect(api.exportAgain).toHaveBeenCalledWith("j1", "xlsx"),
    );
    // with its records and columns, kept on the server
    fireEvent.click(screen.getByRole("button", { name: /Prepare again/ }));
    await waitFor(() =>
      expect(api.exportAgain).toHaveBeenLastCalledWith("j2", "pdf"),
    );
  });

  it("says when there is nothing yet", async () => {
    api.exports.mockResolvedValue({ keep_days: 30, rows: [] });
    wrap();
    expect(await screen.findByText("Nothing here yet.")).toBeTruthy();
  });

  it("approves a ready file with what it supports", async () => {
    api.exports.mockResolvedValue({
      keep_days: 30,
      rows: [job({ approved: null, may_approve: true })],
    });
    api.approveExport.mockResolvedValue({ id: "r-1" });
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    const keep = screen.getByRole("button", { name: "Approve and keep" });
    expect((keep as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "Board pack" },
    });
    fireEvent.click(keep);
    await waitFor(() =>
      expect(api.approveExport).toHaveBeenCalledWith("j1", "Board pack"),
    );
  });

  it("offers no approval to a role that may only read the file", async () => {
    api.exports.mockResolvedValue({
      keep_days: 30,
      rows: [job({ approved: null, may_approve: false })],
    });
    wrap();
    expect(await screen.findByRole("button", { name: "Download" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });

  it("links an approved file to its kept copy", async () => {
    api.exports.mockResolvedValue({
      keep_days: 30,
      rows: [job({ approved: "r-1" })],
    });
    wrap();
    expect(await screen.findByRole("link", { name: "Approved" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });
});

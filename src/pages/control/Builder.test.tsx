/** S-47 (P5-4): the report builder: choices sent as the server reads them, the preview, the
 * file, and a template saved, run again and deleted. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import Builder from "./Builder";

const api = vi.hoisted(() => ({
  builder: vi.fn(),
  buildPreview: vi.fn(),
  buildDownload: vi.fn(),
  saveTemplate: vi.fn(),
  deleteTemplate: vi.fn(),
  runTemplate: vi.fn(),
  downloadTemplate: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const revenue = {
  code: "R-18",
  title: "Platform revenue",
  group: "Finance",
  address: "/api/v1/cc/money/revenue/export.csv",
  scope: null,
  statement: null,
  params: [
    { name: "period", kind: "period", label: "", choices: [], default: "" },
    { name: "include_test", kind: "test", label: "", choices: [], default: "" },
  ],
  formats: ["csv", "xlsx", "pdf"],
  columns: ["When (UTC)", "Group", "Kind", "Amount (USD)"],
  columns_by: {},
  screen: "money",
  waits: null,
};

const spec = {
  dataset: "R-18",
  record: null,
  choice: {},
  start: "2026-01-01",
  end: null,
  include_test: false,
  conditions: [{ column: "Group", op: "is", value: "Earned" }],
  group_by: ["Kind"],
  totals: ["Amount (USD)"],
  columns: [],
};

const preview = (over: Record<string, unknown> = {}) => ({
  spec,
  title: "Platform revenue (R-18)",
  filters: "conditions: Group is Earned; grouped by: Kind",
  header: ["Kind", "Records", "Total Amount (USD)"],
  rows: [
    ["Transfer fee", 2, "8.00"],
    ["Withdrawal fee", 1, "2.00"],
  ],
  total: 2,
  shown: 2,
  source_rows: 3,
  fingerprint: "abcdef0123456789ffff",
  formats: ["csv", "xlsx", "pdf"],
  ...over,
});

const template = (over: Record<string, unknown> = {}) => ({
  id: "t1",
  name: "Fees by kind",
  dataset: "R-18",
  dataset_title: "Platform revenue",
  spec,
  shared: false,
  mine: true,
  usable: true,
  created_at: "2026-12-10T10:00:00Z",
  updated_at: "2026-12-10T10:00:00Z",
  ...over,
});

const page = (templates: unknown[] = []) => ({
  datasets: [revenue],
  ops: [],
  no_value: ["empty", "not_empty"],
  limits: { conditions: 10, group_by: 3, totals: 6, preview_rows: 200, preview_max: 50000 },
  templates,
});

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Builder />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Report builder", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.buildDownload.mockResolvedValue({ id: "j1" });
    api.downloadTemplate.mockResolvedValue({ id: "j2" });
  });

  it("builds, previews, downloads and saves a report", async () => {
    api.builder.mockResolvedValue(page());
    api.buildPreview.mockResolvedValue(preview());
    api.saveTemplate.mockResolvedValue(template());
    wrap();
    expect(await screen.findByText(/No template yet/)).toBeTruthy();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "R-18" } });
    fireEvent.change(screen.getByLabelText("From"), {
      target: { value: "2026-01-01" },
    });
    fireEvent.click(screen.getByText("Add a condition"));
    fireEvent.change(screen.getByLabelText("Column"), { target: { value: "Group" } });
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "Earned" } });
    const groupBy = screen.getByText("Group by (at most 3 columns)").parentElement!;
    fireEvent.click(within(groupBy).getByLabelText("Kind"));
    const totals = screen
      .getByText("Add up these columns in each group (numbers only)")
      .parentElement!;
    fireEvent.click(within(totals).getByLabelText("Amount (USD)"));
    // grouped: the columns to keep are the groups and the totals
    expect(screen.queryByText(/Columns to keep/)).toBeNull();
    fireEvent.click(screen.getByText("Preview"));
    await waitFor(() => expect(api.buildPreview).toHaveBeenCalled());
    expect(api.buildPreview.mock.calls[0][0]).toEqual(spec);

    expect(await screen.findByText("Withdrawal fee")).toBeTruthy();
    expect(screen.getByText("abcdef0123456789")).toBeTruthy();
    expect(screen.getByText("8.00")).toBeTruthy();

    fireEvent.click(screen.getByText("Excel"));
    await waitFor(() =>
      expect(api.buildDownload).toHaveBeenCalledWith(spec, "xlsx", ""),
    );

    // a template needs a name
    fireEvent.click(screen.getByText("Save as a new template"));
    expect(await screen.findByText("Give the template a name.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Name"), {
      target: { value: "Fees by kind" },
    });
    fireEvent.click(screen.getByText(/Share with the team/));
    fireEvent.click(screen.getByText("Save as a new template"));
    await waitFor(() =>
      expect(api.saveTemplate).toHaveBeenCalledWith(
        { name: "Fees by kind", shared: true, spec },
        undefined,
      ),
    );
    // saved: it can now be changed in place
    expect(await screen.findByText("Save changes")).toBeTruthy();
  });

  it("runs a template again, downloads it, and deletes only one's own", async () => {
    api.builder.mockResolvedValue(
      page([
        template(),
        template({ id: "t2", name: "Team fees", mine: false, shared: true }),
        template({ id: "t3", name: "Old people", dataset: "R-01", usable: false }),
      ]),
    );
    api.runTemplate.mockResolvedValue(preview({ template: template() }));
    api.deleteTemplate.mockResolvedValue({ deleted: "t1" });
    wrap();
    expect(await screen.findByText("Team fees")).toBeTruthy();
    expect(screen.getByText("Shared by a colleague")).toBeTruthy();
    expect(screen.getByText("Your role no longer downloads this dataset")).toBeTruthy();
    const runs = screen.getAllByText("Run again");
    expect((runs[2] as HTMLButtonElement).disabled).toBe(true);
    // a colleague's template has no delete
    expect(screen.getAllByLabelText("Delete the template")).toHaveLength(2);

    fireEvent.click(runs[0]);
    await waitFor(() => expect(api.runTemplate).toHaveBeenCalledWith("t1"));
    expect(await screen.findByText("Transfer fee")).toBeTruthy();
    fireEvent.click(screen.getByText("PDF"));
    await waitFor(() =>
      expect(api.downloadTemplate).toHaveBeenCalledWith("t1", "pdf"),
    );
    expect(api.buildDownload).not.toHaveBeenCalled();

    // a run that fails still puts the template's choices in the form, and says why
    api.runTemplate.mockRejectedValueOnce(new Error("This dataset has no column named: Kind"));
    fireEvent.click(screen.getAllByText("Run again")[0]);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect((screen.getByLabelText("Value") as HTMLInputElement).value).toBe("Earned");

    // deleting asks once more
    fireEvent.click(screen.getAllByLabelText("Delete the template")[0]);
    fireEvent.click(screen.getByText("Delete it"));
    await waitFor(() => expect(api.deleteTemplate).toHaveBeenCalledWith("t1"));
  });
});

/** S-51 (P5-7): the data quality page: a count not kept is "Not available" (never 0), a
 * check opens to its records with where to correct them, and a correction is recorded only by
 * a role allowed to. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import Quality from "./Quality";

const api = vi.hoisted(() => ({
  quality: vi.fn(),
  qualityRecords: vi.fn(),
  qualityCorrections: vi.fn(),
  recordCorrection: vi.fn(),
  qualityCsv: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const check = {
  key: "Q-01",
  kind: "missing",
  label: "Investors with no country of residence",
  meaning: "Open investor accounts whose country of residence is empty.",
  table: "users",
  field: "users.country_of_residence",
  area: "parties",
  fix: "investor",
  reports: ["R-01"],
  count: 2,
  week_ago: 5,
  month_ago: null,
  corrections: 1,
  fixed: 1,
};
const records = (canRecord: boolean) => ({
  check,
  total: 1,
  shown: 1,
  can_record: canRecord,
  opens_file: true,
  rows: [
    {
      record_id: "u-1",
      person: { id: "u-1", name: "Inv Estor", email: "a@q.com" },
      property: null,
      detail: null,
      at: null,
      corrections: [],
    },
  ],
});

const wrap = () =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <Quality />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe("Quality", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    api.quality.mockResolvedValue({ checks: [check], at: null });
  });

  it("shows a count that was not kept as not available, never 0", async () => {
    wrap();
    const button = await screen.findByRole("button", {
      name: /Investors with no country/,
    });
    expect(within(button).getByText("5")).toBeTruthy();
    expect(within(button).getByText("Not available")).toBeTruthy();
    expect(within(button).queryByText("0")).toBeNull();
  });

  it("opens the records and records a correction", async () => {
    api.qualityRecords.mockResolvedValue(records(true));
    api.recordCorrection.mockResolvedValue({ id: "c", fixed_at: null });
    wrap();
    fireEvent.click(
      await screen.findByRole("button", { name: /Investors with no country/ }),
    );
    expect(
      (await screen.findByText("Open the file")).getAttribute("href"),
    ).toBe("/control-center/investors/u-1");
    fireEvent.click(screen.getByText("Record a correction"));
    const save = screen.getByRole("button", { name: "Record the correction" });
    expect(save.hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByLabelText("What was corrected and why"), {
      target: { value: "Asked the investor" },
    });
    fireEvent.change(screen.getByLabelText("Value after"), {
      target: { value: "Egypt" },
    });
    fireEvent.click(save);
    expect(api.recordCorrection).toHaveBeenCalledWith("Q-01", {
      record_id: "u-1",
      before: undefined,
      after: "Egypt",
      reason: "Asked the investor",
    });
  });

  it("offers no correction to a role that only views", async () => {
    api.qualityRecords.mockResolvedValue(records(false));
    wrap();
    fireEvent.click(
      await screen.findByRole("button", { name: /Investors with no country/ }),
    );
    await screen.findByText("Open the file");
    expect(screen.queryByText("Record a correction")).toBeNull();
  });
});

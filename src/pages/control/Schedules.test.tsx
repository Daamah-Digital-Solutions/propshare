/** S-48 (P5-5): scheduled reports: a schedule made from a template, listed with its last run
 * (and who was left out), paused, and deleted. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import Schedules from "./Schedules";

const api = vi.hoisted(() => ({
  schedules: vi.fn(),
  saveSchedule: vi.fn(),
  deleteSchedule: vi.fn(),
  scheduleActive: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const template = {
  id: "t1",
  name: "Fees by kind",
  dataset: "R-18",
  dataset_title: "Platform revenue",
  spec: { dataset: "R-18", group_by: ["Kind"], totals: ["Amount (USD)"] },
  shared: true,
  mine: true,
  usable: true,
  formats: ["csv", "xlsx", "pdf"],
  created_at: "2026-12-10T10:00:00Z",
  updated_at: "2026-12-10T10:00:00Z",
};
const people = [
  { user_id: "u1", email: "owner@x.com", name: "Owner" },
  { user_id: "u2", email: "fin@cc.com", name: "Fin" },
];
const schedule = {
  id: "s1",
  template: { id: "t1", name: "Fees by kind", dataset: "R-18" },
  frequency: "weekly",
  weekday: 0,
  month_day: null,
  hour: 7,
  file_format: "pdf",
  recipients: ["u1", "u2"],
  active: true,
  next_run_at: "2026-12-14T07:00:00Z",
  last_run_at: "2026-12-07T07:00:05Z",
  last_result: {
    run_for: "2026-12-07T07:00:00Z",
    files: 1,
    left_out: { u2: "Their role does not run this template." },
  },
  mine: true,
};

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Schedules />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Scheduled reports", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.saveSchedule.mockResolvedValue(schedule);
    api.deleteSchedule.mockResolvedValue({ deleted: "s1" });
    api.scheduleActive.mockResolvedValue({ ...schedule, active: false });
  });

  it("makes a monthly schedule from a template", async () => {
    api.schedules.mockResolvedValue({
      schedules: [],
      templates: [template],
      recipients: people,
      weekdays: [],
    });
    wrap();
    expect(await screen.findByText("No schedule yet.")).toBeTruthy();
    fireEvent.click(screen.getByText("Save the schedule"));
    expect(await screen.findByText("Choose a saved template.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Template"), { target: { value: "t1" } });
    expect(screen.getByText("The month before")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Day of the month"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("File"), { target: { value: "pdf" } });
    fireEvent.click(screen.getByText("fin@cc.com"));
    fireEvent.click(screen.getByText("Save the schedule"));
    await waitFor(() =>
      expect(api.saveSchedule).toHaveBeenCalledWith(
        {
          template_id: "t1",
          frequency: "monthly",
          hour: 6,
          weekday: null,
          month_day: 5,
          file_format: "pdf",
          recipients: ["u2"],
          active: true,
        },
        undefined,
      ),
    );
  });

  it("lists a schedule with its last run, pauses and deletes it", async () => {
    api.schedules.mockResolvedValue({
      schedules: [schedule],
      templates: [template],
      recipients: people,
      weekdays: [],
    });
    wrap();
    const item = await screen.findByRole("listitem");
    expect(within(item).getByText("Monday")).toBeTruthy();
    expect(within(item).getByText("07:00 UTC")).toBeTruthy();
    expect(screen.getByText("Their role does not run this template.")).toBeTruthy();
    expect(screen.getAllByText("fin@cc.com").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByText("Pause"));
    await waitFor(() => expect(api.scheduleActive).toHaveBeenCalledWith("s1", false));
    fireEvent.click(screen.getByLabelText("Delete the schedule"));
    fireEvent.click(screen.getByText("Delete it"));
    await waitFor(() => expect(api.deleteSchedule).toHaveBeenCalledWith("s1"));
  });
});

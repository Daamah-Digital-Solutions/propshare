/** S-57 (P6-6, P6-7): the funding pack, internal and external, prepared in the background. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import FundingPack from "./FundingPack";

const api = vi.hoisted(() => ({ fundingPack: vi.fn() }));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const area = (access: string, exp = false) => ({ access, export: exp });
const meWith = (areas: Record<string, ReturnType<typeof area>>) =>
  ({ user_id: "s1", email: "s@x.com", roles: [], areas, sees: [] }) as unknown as CcMe;

function wrap(me: CcMe) {
  return render(
    <MemoryRouter>
      <FundingPack me={me} />
    </MemoryRouter>,
  );
}

describe("Funding pack", () => {
  beforeEach(() => vi.clearAllMocks());

  it("says what it holds and prepares each version with the scope chosen", async () => {
    api.fundingPack.mockResolvedValue({ id: "j1" });
    wrap(meWith({ reports: area("view", true) }));
    expect(screen.getByText("Ownership reconciliation")).toBeTruthy();
    expect(screen.getByText("Data still being completed (S-51)")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-01-01" } });
    fireEvent.change(screen.getByLabelText("Reference date"), { target: { value: "2026-06-30" } });
    fireEvent.change(screen.getByLabelText("Country of the property"), {
      target: { value: "AE" },
    });
    const external = document.querySelector('[data-pack="external"]') as HTMLElement;
    fireEvent.click(external.querySelector("button") as HTMLElement); // as PDF
    await waitFor(() =>
      expect(api.fundingPack).toHaveBeenCalledWith(
        "external",
        { start: "2026-01-01", end: "2026-06-30", country: "AE", includeTest: false },
        "pdf",
      ),
    );
    const internal = document.querySelector('[data-pack="internal"]') as HTMLElement;
    await waitFor(() => expect(internal.querySelectorAll("button")[1]).toHaveProperty("disabled", false));
    fireEvent.click(internal.querySelectorAll("button")[1]); // as Excel
    await waitFor(() =>
      expect(api.fundingPack).toHaveBeenLastCalledWith(
        "internal",
        expect.objectContaining({ country: "AE" }),
        "xlsx",
      ),
    );
  });

  it("refuses a period that ends before it starts", () => {
    wrap(meWith({ reports: area("view", true) }));
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-07-01" } });
    fireEvent.change(screen.getByLabelText("Reference date"), { target: { value: "2026-06-30" } });
    expect(screen.getByText("The period is not valid.")).toBeTruthy();
    const buttons = screen.getAllByRole("button");
    expect(buttons.every((b) => (b as HTMLButtonElement).disabled)).toBe(true);
  });

  it("is not offered to a role that does not download reports", () => {
    wrap(meWith({ reports: area("view"), finance: area("act", true) }));
    expect(
      screen.getByText("Your role does not download from this part of the Control Center."),
    ).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });
});

/** S-13 / S-15 / S-17 (P4-1): the verification register. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, beforeEach } from "vitest";
import type { CcMe } from "@/lib/controlApi";
import Verification from "./Verification";

const api = vi.hoisted(() => ({
  verification: vi.fn(),
  verificationCsv: vi.fn(),
  openInSumsub: vi.fn(),
}));
vi.mock("@/lib/controlApi", async (orig) => ({
  ...(await orig<typeof import("@/lib/controlApi")>()),
  ccApi: api,
}));

const me = (exportRight: boolean) =>
  ({
    areas: { compliance: { access: "act", export: exportRight } },
    roles: [],
    sees: [],
  }) as unknown as CcMe;

function wrap(who: CcMe) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <Verification me={who} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const reg = (opens: boolean) => ({
  role: null,
  state: null,
  attention: null,
  stuck_days: 7,
  counts: { verified: 1, submitted: 1 },
  needs_attention: { none: 0, rejected: 0, manual_review: 0, stuck: 1 },
  total: 1,
  opens_sumsub: opens,
  rows: [
    {
      id: "u1",
      name: "Sara Broker",
      email: null,
      roles: ["investor", "broker"],
      state: "submitted",
      provider: "sumsub",
      applicant_id: "APP-S",
      started_at: null,
      submitted_at: "2026-11-20T00:00:00+00:00",
      documents_sent_at: "2026-11-21T00:00:00+00:00",
      verified_at: null,
      rejection_reason: null,
      review_answer: null,
      manual_review: false,
      why: ["stuck"],
      joined_at: null,
      test: false,
    },
  ],
});

beforeEach(() => vi.clearAllMocks());

describe("Verification", () => {
  it("lists the states and what needs a person, and opens the Sumsub file through the log", async () => {
    api.verification.mockResolvedValue(reg(true));
    api.openInSumsub.mockResolvedValue({ url: "https://sumsub.example/APP-S" });
    const tab = { opener: {}, location: { href: "" }, close: vi.fn() };
    const opened = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    wrap(me(true));
    expect(await screen.findByText("Sara Broker")).toBeInTheDocument();
    expect(screen.getByText("Broker", { selector: "div" })).toBeInTheDocument();
    expect(
      screen.getByText("Documents sent, undecided for too long", { selector: "td" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Download CSV/ }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Open in Sumsub/ }));
    await waitFor(() => expect(tab.location.href).toBe("https://sumsub.example/APP-S"));
    expect(opened).toHaveBeenCalledTimes(1);
    expect(tab.opener).toBeNull();
    expect(api.openInSumsub).toHaveBeenCalledWith("u1");
    fireEvent.click(screen.getByRole("button", { name: /^Broker$/ }));
    await waitFor(() =>
      expect(api.verification).toHaveBeenLastCalledWith({ role: "broker" }),
    );
  });

  it("shows no Sumsub link to a role that does not see documents", async () => {
    api.verification.mockResolvedValue(reg(false));
    wrap(me(false));
    expect(await screen.findByText("File at Sumsub")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Open in Sumsub/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Download CSV/ })).toBeNull();
  });
});

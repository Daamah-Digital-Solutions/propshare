/** P5-1: a Control Center download too long for one go is asked for in the background. */
import { describe, it, expect, vi, beforeEach } from "vitest";

const http = vi.hoisted(() => ({ fetchBlob: vi.fn(), apiRequest: vi.fn() }));
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof import("@/lib/api")>()),
  fetchBlob: http.fetchBlob,
  apiRequest: http.apiRequest,
}));
const toast = vi.hoisted(() => ({ success: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

import { ApiError } from "@/lib/api";
import { ccApi, EXPORT_QUEUED } from "@/lib/controlApi";

describe("long Control Center downloads", () => {
  beforeEach(() => vi.clearAllMocks());

  it("asks for the same download in the background and says where to find it", async () => {
    http.fetchBlob.mockRejectedValue(
      new ApiError("CC_EXPORT_TOO_LARGE", "too long", 422, {
        rows: 80000,
        limit: 50000,
      }),
    );
    http.apiRequest.mockResolvedValue({ id: "j1" });
    const err = await ccApi.walletsCsv({ includeTest: true }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe(EXPORT_QUEUED);
    expect(err.message).toBe(""); // the page shows no error
    const [path, init] = http.apiRequest.mock.calls[0];
    expect(path).toBe("/api/v1/cc/exports");
    expect(init.body.address).toBe(http.fetchBlob.mock.calls[0][0]);
    expect(init.body.address).toContain("/api/v1/cc/wallets/export.csv");
    expect(init.body.address).toContain("include_test=true");
    expect(toast.success).toHaveBeenCalledOnce();
  });

  it("leaves every other failure as it was", async () => {
    http.fetchBlob.mockRejectedValue(new ApiError("CC_FORBIDDEN", "no", 403));
    await expect(ccApi.walletsCsv({})).rejects.toMatchObject({
      code: "CC_FORBIDDEN",
    });
    // the background limit itself is not sent again to the background
    http.fetchBlob.mockRejectedValue(
      new ApiError("CC_EXPORT_TOO_LARGE", "too long", 422),
    );
    await expect(ccApi.walletsCsv({})).rejects.toMatchObject({
      code: "CC_EXPORT_TOO_LARGE",
    });
    // a statement (not a list download) keeps its own error
    http.fetchBlob.mockRejectedValue(
      new ApiError("CC_EXPORT_TOO_LARGE", "choose a shorter period", 422, {
        rows: 90000,
        limit: 50000,
      }),
    );
    await expect(
      ccApi.investorStatement("u1", "wallet", { format: "pdf" }),
    ).rejects.toMatchObject({
      message: "choose a shorter period",
    });
    expect(http.apiRequest).not.toHaveBeenCalled();
  });
});

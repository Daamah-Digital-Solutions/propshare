import { describe, expect, it } from "vitest";
import { plainDate } from "./fileFormat";

// written as escapes on purpose: an editor could strip the invisible marks themselves
const RLM = "\u200f";
const LRM = "\u200e";
const ALM = "\u061c";

describe("plainDate", () => {
  it("drops the direction marks an Arabic date carries", () => {
    expect(plainDate(`15${RLM}/11${RLM}/2026`)).toBe("15/11/2026");
    expect(plainDate(`${ALM}14/12/2026${LRM}`)).toBe("14/12/2026");
  });

  it("leaves a date with no marks as it is", () => {
    expect(plainDate("Nov 15, 2026")).toBe("Nov 15, 2026");
  });
});

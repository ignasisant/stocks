import { describe, expect, it } from "vitest";

import { initials } from "./Profile";
import { progress } from "../../shell/setup";

describe("the identity card's initials", () => {
  it("come off the display name when the provider gave one", () => {
    expect(initials("jane.doe@example.com", "Ada Lovelace")).toBe("AL");
  });

  it("fall back to the address", () => {
    expect(initials("jane.doe@example.com", null)).toBe("JD");
    expect(initials("jane.doe@example.com", "  ")).toBe("JD");
  });

  it("never draw an empty avatar", () => {
    expect(initials("", null)).toBe("?");
  });
});

describe("the tour card's setup progress", () => {
  it("counts what is on, of everything", () => {
    expect(progress({ login: true, import: true, ai: false, notify: false })).toEqual([
      2, 4,
    ]);
  });

  it("draws nothing for nothing to count", () => {
    expect(progress({})).toBeNull();
  });
});

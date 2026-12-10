/**
 * The investor profile's one write, shared by the wizard, the daily nudge and
 * the Profile page.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

const send = vi.fn();
vi.mock("./api", () => ({
  get: vi.fn(),
  send: (...args: unknown[]) => send(...args),
}));

import { optionKey, profileWrite, saveProfile, toggled } from "./investorProfile";

const stored = {
  risk: "medium",
  horizon: "long",
  knowledge: "intermediate",
  focus: ["etf"],
  constraints: ["eur"],
  notes: "  Index funds first.\n",
  set: true,
  persona: "A balanced investor…",
};

beforeEach(() => {
  send.mockReset();
  send.mockResolvedValue(stored);
});

describe("the profile write", () => {
  it("sends the six answers only, the notes trimmed", () => {
    expect(profileWrite(stored)).toEqual({
      risk: "medium",
      horizon: "long",
      knowledge: "intermediate",
      focus: ["etf"],
      constraints: ["eur"],
      notes: "Index funds first.",
    });
  });

  it("is one PUT /profile, whichever surface saves", async () => {
    await saveProfile(stored);
    expect(send).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledWith("PUT", "/profile", profileWrite(stored));
  });
});

describe("picking options", () => {
  it("adds an option, and takes it out on a second press", () => {
    expect(toggled(["etf"], "crypto")).toEqual(["etf", "crypto"]);
    expect(toggled(["etf", "crypto"], "etf")).toEqual(["crypto"]);
  });

  it("leaves the list it was given alone", () => {
    const list = ["etf"];
    toggled(list, "crypto");
    expect(list).toEqual(["etf"]);
  });

  it("keys a label the way the locale files do", () => {
    expect(optionKey("risk", "low")).toBe("profile.iv_risk_low");
    expect(optionKey("constraints", "us_tax")).toBe("profile.iv_constraints_us_tax");
  });
});

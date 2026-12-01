import { describe, expect, it } from "vitest";
import { target } from "./Go";

describe("target", () => {
  it("splits a path with its tab", () => {
    expect(target("/plan?tab=goals")).toEqual({
      page: "plan",
      params: { tab: "goals" },
      name: "home.daily_go_plan",
    });
    expect(target("/plan?tab=rules")?.name).toBe("home.daily_go_rules");
  });

  it("still names a card written before Mi plan was a page", () => {
    expect(target("/profile?tab=plan")?.name).toBe("home.daily_go_plan");
    expect(target("/profile?tab=journal")?.name).toBe("home.daily_go_journal");
    expect(target("/review?tab=journal")?.params).toEqual({ tab: "journal" });
  });

  it("keeps a bare page bare", () => {
    expect(target("/review")).toEqual({
      page: "review",
      params: undefined,
      name: "home.daily_go_review",
    });
  });

  it("draws nothing for a context line or a path it cannot name", () => {
    expect(target("")).toBeNull();
    expect(target(undefined)).toBeNull();
    expect(target("/ticker?ticker=NVDA")).toBeNull();
    expect(target("/profile?tab=keys")).toBeNull();
  });
});

import { describe, expect, it } from "vitest";

import { inAppPath } from "./inApp";

describe("inAppPath", () => {
  it("keeps a path in the app, with its query and fragment", () => {
    expect(inAppPath("/portfolio?tab=risk#var")).toBe("/portfolio?tab=risk#var");
    expect(inAppPath("/")).toBe("/");
  });

  it.each([
    "//evil.example",
    "//evil.example/portfolio",
    "/\\evil.example",
    "/\t/evil.example",
    "/\n/evil.example",
    "https://evil.example/",
    "javascript:alert(1)",
    "portfolio",
    "",
  ])("refuses %j, which would leave the app", (url) => {
    expect(inAppPath(url)).toBeNull();
  });
});

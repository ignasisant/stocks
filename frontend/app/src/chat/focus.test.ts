import { describe, expect, it } from "vitest";
import { focusMove } from "./Drawer";

describe("focusMove", () => {
  it("leaves the focus alone when a load restores the drawer shut", () => {
    expect(focusMove(false, false)).toBeNull();
  });
  it("leaves the focus alone when a load restores the drawer open", () => {
    expect(focusMove(true, true)).toBeNull();
  });
  it("moves into the panel when the reader opens it", () => {
    expect(focusMove(false, true)).toBe("panel");
  });
  it("hands it back to the launcher when the reader closes it", () => {
    expect(focusMove(true, false)).toBe("fab");
  });
});

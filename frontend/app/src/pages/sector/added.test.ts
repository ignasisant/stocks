import { describe, expect, it } from "vitest";
import { readAdded } from "./added";

describe("readAdded", () => {
  it("reads back what was kept, sector by sector", () => {
    expect(readAdded('{"Financial Services":["ISP.MI","UCG.MI"]}')).toEqual({
      "Financial Services": ["ISP.MI", "UCG.MI"],
    });
  });

  it("drops what the server would refuse the whole page over", () => {
    expect(readAdded('{"Energy":["XOM","not a ticker",3],"Utilities":"NEE"}')).toEqual({
      Energy: ["XOM"],
    });
    expect(readAdded("{broken")).toEqual({});
    expect(readAdded(null)).toEqual({});
  });
});

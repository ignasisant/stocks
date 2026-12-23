import { describe, expect, it } from "vitest";

import { groupOf, stack } from "./origins.ts";

describe("origins", () => {
  it("counts a tag per video as its network, and unknown tags together", () => {
    expect(groupOf("tiktok-dia3").key).toBe("tiktok");
    expect(groupOf("instagram").key).toBe("instagram");
    expect(groupOf("rankia").label).toBe("otras etiquetas");
    expect(groupOf("").label).toBe("sin etiqueta");
  });

  it("stacks every view once, with the untagged on top", () => {
    const slices = stack(
      {
        "": [5, 0, 2],
        tiktok: [1, 0, 0],
        "tiktok-dia3": [2, 0, 0],
        rankia: [0, 1, 0],
        producthunt: [0, 1, 0],
      },
      3,
    );
    expect(slices.map((s) => [s.label, s.values])).toEqual([
      ["tiktok", [3, 0, 0]],
      ["otras etiquetas", [0, 2, 0]],
      ["sin etiqueta", [5, 0, 2]],
    ]);
  });
});

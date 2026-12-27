import { describe, expect, it } from "vitest";

import { byOrigin, groupOf, stack } from "./origins.ts";

describe("origins", () => {
  it("counts a tag per video as its network, and unknown tags together", () => {
    expect(groupOf("tiktok-dia3").key).toBe("tiktok");
    expect(groupOf("instagram").key).toBe("instagram");
    expect(groupOf("rankia").label).toBe("otras etiquetas");
    expect(groupOf("").label).toBe("sin etiqueta");
  });

  it("takes ig for instagram, as a tag of its own or per video", () => {
    expect(groupOf("ig-dia3").key).toBe("instagram");
    const rows = [
      { source: "instagram", n: 15 },
      { source: "ig", n: 1 },
      { source: "", n: 4 },
    ];
    expect([...byOrigin(rows)]).toEqual([
      ["instagram", 16],
      ["", 4],
    ]);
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

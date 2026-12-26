import { describe, expect, it } from "vitest";

import { budgetLine, byDaysLeft, chartPoints } from "./spending";
import type { PantryRow } from "./types";

// Weeks and pantry rows are test inputs

describe("spending", () => {
  it("puts the oldest week on the left", () => {
    const points = chartPoints([
      { week_start: "2026-12-14", total_paise: 50000, by_category: {}, over_budget: true },
      { week_start: "2026-12-07", total_paise: 30000, by_category: {}, over_budget: false },
    ]);
    expect(points.map((p) => [p.weekStart, p.rupees, p.over])).toEqual([
      ["2026-12-07", 300, false],
      ["2026-12-14", 500, true],
    ]);
    expect(points[1].label).toBe("14 Dec");
  });

  it("sorts the pantry by what runs out first", () => {
    const row = (name: string, days_left: number | null): PantryRow => ({
      name,
      category: "Test",
      stock: null,
      days_left,
      needs_info: days_left === null,
    });
    const sorted = byDaysLeft([row("Rice", 12), row("Salt", null), row("Milk", 1), row("Atta", null)]);
    expect(sorted.map((r) => r.name)).toEqual(["Milk", "Rice", "Atta", "Salt"]);
  });

  it("works out the budget bar: left, over, and none without a budget", () => {
    expect(budgetLine(184000, 250000)).toEqual({ budget: 250000, over: false, gap: 66000, share: 74 });
    expect(budgetLine(300000, 250000)).toEqual({ budget: 250000, over: true, gap: 50000, share: 100 });
    expect(budgetLine(1000, null)).toBeNull();
    expect(budgetLine(1000, 0)).toBeNull();
  });
});

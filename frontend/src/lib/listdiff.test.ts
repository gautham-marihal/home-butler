import { describe, expect, it } from "vitest";

import { changesBetween, markItems, spokenItem } from "./listdiff";
import type { ShoppingList } from "./types";

// Lists and replies are test inputs

function list(lines: [string, number][]): ShoppingList {
  return {
    source: "plan",
    store: "swiggy",
    store_name: "Swiggy",
    checkout_id: null,
    cart_store: null,
    cart_store_name: null,
    fees_extra: false,
    groups: [{ category: "Test", lines: lines.map(([name, quantity]) => ({ name, detail: null, quantity, price_paise: null })) }],
    total_paise: null,
    this_week_paise: 0,
    last_week_paise: 0,
    note: null,
    proposals: [],
    board: null,
    dishes: null,
  };
}

describe("listdiff", () => {
  it("finds new and changed items", () => {
    const before = list([["Milk", 4], ["Rice", 1]]);
    const after = list([["Milk", 6], ["Rice", 1], ["Eggs", 1]]);
    expect(changesBetween(before, after)).toEqual({ milk: "updated", eggs: "new" });
    expect(changesBetween(null, after)).toEqual({}); // the first list is not "new"
  });

  it("marks item names in the reply, longest first and whole words only", () => {
    const pieces = markItems("Toned milk and Rice, not Price.", ["Milk", "Toned milk", "Rice"]);
    expect(pieces.map((p) => [p.text, p.item ?? null])).toEqual([
      ["Toned milk", "toned milk"],
      [" and ", null],
      ["Rice", "rice"],
      [", not Price.", null],
    ]);
    expect(markItems("Nothing here", [])).toEqual([{ text: "Nothing here", start: 0 }]);
    // After punctuation, and at the very start
    expect(markItems("(Milk) Rice", ["Milk", "Rice"]).map((p) => [p.text, p.start])).toEqual([
      ["(", 0],
      ["Milk", 1],
      [") ", 5],
      ["Rice", 7],
    ]);
  });

  it("follows the spoken reply", () => {
    const text = "First Milk, then Rice at the end";
    const pieces = markItems(text, ["Milk", "Rice"]);
    expect(spokenItem(pieces, text.length, 0)).toBeNull();
    expect(spokenItem(pieces, text.length, 0.3)).toBe("milk");
    expect(spokenItem(pieces, text.length, 0.9)).toBe("rice");
  });
});

import { describe, expect, it } from "vitest";

import { itemIcon } from "./categories";

// Item names and categories are test inputs

describe("itemIcon", () => {
  it("uses the name first, then the category", () => {
    expect(itemIcon("Toned milk", "Other")).toBe("🥛");
    expect(itemIcon("Toor dal", "Staples")).toBe("🫘");
    expect(itemIcon("Something new", "Fruits")).toBe("🍎");
    expect(itemIcon("Onion", "Vegetables")).toBe("🧅");
    expect(itemIcon("Methi", "Vegetables")).toBe("🥦");
    expect(itemIcon("Something new", "Other")).toBe("🛒");
  });

  it("matches words from their start only", () => {
    expect(itemIcon("Sunflower oil", "")).toBe("🫒");
    expect(itemIcon("Toilet cleaner", "")).toBe("🧴"); // not oil
  });
});

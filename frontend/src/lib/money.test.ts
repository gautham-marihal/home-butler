import { describe, expect, it } from "vitest";

import { againstLastWeek, rupees, shortRupees } from "./money";

// Amounts are test inputs, in paise like the backend sends them

describe("money", () => {
  it("shows paise as rupees", () => {
    expect(rupees(21000)).toBe("₹210.00");
    expect(rupees(123456)).toBe("₹1,234.56");
    expect(rupees(null)).toBe("—");
  });

  it("compares with last week", () => {
    expect(againstLastWeek(50000, 38000)).toBe("₹120.00 more than last week");
    expect(againstLastWeek(35000, 38000)).toBe("₹30.00 less than last week");
    expect(againstLastWeek(100, 100)).toBe("Same as last week");
  });

  it("keeps axis labels short", () => {
    expect(shortRupees(950)).toBe("₹950");
    expect(shortRupees(1250)).toBe("₹1.3k");
    expect(shortRupees(2000)).toBe("₹2k");
  });
});

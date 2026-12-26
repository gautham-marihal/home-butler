import { describe, expect, it } from "vitest";

import { dish, ingredient } from "../test-dishes";
import { addedNote, applyFilters, dayLabel, peopleLabel, planSummary, timeLabel } from "./meals";

// Test inputs only: dates, dishes and products are made up

describe("meal words", () => {
  const today = new Date(2026, 11, 15); // a Tuesday

  it("names days the way people say them", () => {
    expect(dayLabel("2026-12-15", today)).toBe("Today");
    expect(dayLabel("2026-12-16", today)).toBe("Tomorrow");
    expect(dayLabel("2026-12-19", today)).toBe("Saturday");
    expect(dayLabel("2027-01-02", today)).toMatch(/Sat.*2.*Jan/);
    expect(dayLabel(null, today)).toBe("Any day");
  });

  it("counts guests on top of the family", () => {
    expect(peopleLabel(9, 4)).toBe("Your family + 5 guests");
    expect(peopleLabel(5, 4)).toBe("Your family + 1 guest");
    expect(peopleLabel(4, 4)).toBe("Your family");
    expect(peopleLabel(2, 4)).toBe("2 people");
  });

  it("joins cooking and waiting time", () => {
    expect(timeLabel({ minutes: 35, time_note: "1 hour to marinate" })).toBe("35 min + 1 hour to marinate");
    expect(timeLabel({ minutes: null, time_note: null })).toBe("");
  });
});

describe("the plan on the board", () => {
  it("counts one ingredient once across planned dishes", () => {
    const tikka = dish(1, "Test tikka", { status: "planned" });
    const bhurji = dish(2, "Test bhurji", {
      status: "planned",
      ingredients: [ingredient("paneer", "buy"), ingredient("Onion", "at_home")],
    });
    const idea = dish(3, "Test idea", { ingredients: [ingredient("Saffron", "buy")] });
    const summary = planSummary([tikka, bhurji, idea]);
    expect(summary.planned.map((d) => d.name)).toEqual(["Test tikka", "Test bhurji"]);
    expect(summary.toBuy).toBe(1); // paneer, once; saffron is not planned
    expect(summary.atHome).toBe(3); // capsicum, salt, onion
  });

  it("filters by what the assistant said, and puts the fewest to buy first", () => {
    const jain = dish(1, "Test jain", { tags: ["Vegetarian", "jain"], minutes: 20, to_buy: 3 });
    const slow = dish(2, "Test slow", { tags: ["Vegetarian"], minutes: 50, to_buy: 0 });
    expect(applyFilters([jain, slow], ["jain"]).map((d) => d.id)).toEqual([1]);
    expect(applyFilters([jain, slow], ["quick"]).map((d) => d.id)).toEqual([1]);
    expect(applyFilters([jain, slow], ["kids"])).toEqual([]);
    expect(applyFilters([jain, slow], ["home"]).map((d) => d.id)).toEqual([2, 1]);
  });

  it("says what Add did and what it could not add", () => {
    const note = addedNote(
      {
        added: [{ for: "Paneer", product: "Test Paneer", packs: 2 }],
        not_added: [{ for: "Saffron", why: "Not found on Zepto" }],
      },
      "Zepto",
    );
    expect(note).toBe(
      "Added 1 thing to your Zepto cart. Nothing is ordered until you confirm. " +
        "Not added: Saffron (Not found on Zepto).",
    );
  });
});

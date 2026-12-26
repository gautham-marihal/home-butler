import type { AddMissing, Dish } from "./types";

// Words and sums for dish ideas and the food plan, shared by the Shop and Meals pages

// --------------------------------------------------
// 1. DAYS, PEOPLE AND TIME
// --------------------------------------------------

function localDate(day: string) {
  // "2026-12-19" as a date where the household is (no time zone shift)
  const [year, month, date] = day.split("-").map(Number);
  return new Date(year, month - 1, date);
}

// "Today", "Tomorrow", "Saturday" within the week ahead, else "Sat 2 Jan"
export function dayLabel(day: string | null, today = new Date()) {
  if (!day) return "Any day";
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const days = Math.round((localDate(day).getTime() - start.getTime()) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  if (days > 1 && days < 7) return localDate(day).toLocaleDateString("en-IN", { weekday: "long" });
  return localDate(day).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
}

// "Your family + 5 guests", "Your family", or "3 people" when fewer than live there
export function peopleLabel(people: number, household: number) {
  const guests = people - household;
  if (guests > 0) return `Your family + ${guests} ${guests === 1 ? "guest" : "guests"}`;
  if (guests === 0) return "Your family";
  return `${people} ${people === 1 ? "person" : "people"}`;
}

// "35 min + 1 hour to marinate", "15 min", or the note alone
export function timeLabel(dish: Pick<Dish, "minutes" | "time_note">) {
  const parts = [dish.minutes ? `${dish.minutes} min` : null, dish.time_note].filter(Boolean);
  return parts.join(" + ");
}

// --------------------------------------------------
// 2. THE PLAN ON THE BOARD
// --------------------------------------------------

// Planned dishes on the board: how many things to buy and how many are at home.
// One ingredient in two dishes counts once (the backend adds the amounts up).
export function planSummary(dishes: Dish[]) {
  const planned = dishes.filter((dish) => dish.status === "planned");
  const toBuy = new Set<string>();
  const atHome = new Set<string>();
  for (const dish of planned) {
    for (const ingredient of dish.ingredients) {
      const key = ingredient.name.trim().toLowerCase();
      if (ingredient.state === "buy") toBuy.add(key);
      else atHome.add(key);
    }
  }
  for (const key of toBuy) atHome.delete(key);
  return { planned, toBuy: toBuy.size, atHome: atHome.size };
}

// --------------------------------------------------
// 3. FILTERS ON THE IDEAS
// --------------------------------------------------
// They look at what the assistant said about each dish (its tags and time); "Uses what's
// at home" puts the dishes with the fewest things to buy first.

export type Filter = { id: string; label: string; keep?: (dish: Dish) => boolean };

const tagged = (tag: string) => (dish: Dish) =>
  dish.tags.some((t) => t.toLowerCase() === tag.toLowerCase());

export const FILTERS: Filter[] = [
  { id: "veg", label: "Vegetarian", keep: tagged("Vegetarian") },
  { id: "jain", label: "Jain", keep: tagged("Jain") },
  { id: "quick", label: "Quick, under 30 min", keep: (dish) => dish.minutes !== null && dish.minutes < 30 },
  { id: "kids", label: "Kid-friendly", keep: tagged("Kid-friendly") },
  { id: "no-fry", label: "No deep-frying", keep: tagged("No deep-frying") },
  { id: "home", label: "Uses what's at home" },
];

export function applyFilters(dishes: Dish[], chosen: string[]) {
  let shown = dishes;
  for (const filter of FILTERS) {
    if (chosen.includes(filter.id) && filter.keep) shown = shown.filter(filter.keep);
  }
  if (chosen.includes("home")) shown = [...shown].sort((a, b) => a.to_buy - b.to_buy);
  return shown;
}

// --------------------------------------------------
// 4. WHAT "ADD TO CART" DID
// --------------------------------------------------

// "Added 3 things to your Zepto cart. Not added: Saffron (Not found on Zepto)."
export function addedNote(answer: Pick<AddMissing, "added" | "not_added">, storeName: string) {
  const count = answer.added.length;
  const parts = [
    count > 0
      ? `Added ${count} ${count === 1 ? "thing" : "things"} to your ${storeName} cart. Nothing is ordered until you confirm.`
      : `Nothing new went to your ${storeName} cart.`,
  ];
  if (answer.not_added.length > 0) {
    parts.push(`Not added: ${answer.not_added.map((n) => `${n.for} (${n.why})`).join(", ")}.`);
  }
  return parts.join(" ");
}

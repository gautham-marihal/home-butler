import type { Dish, DishBoard, DishIngredient, FoodPlan, MealsAnswer, ShoppingList } from "./lib/types";

// Dishes for the tests: every name, amount and photo here is a test input

export function ingredient(name: string, state: DishIngredient["state"], text = "1", takeOff?: [number, string]): DishIngredient {
  return {
    name,
    text,
    state,
    note: state === "buy" ? "About 100 g at home" : null,
    take_off: takeOff ? { amount: takeOff[0], unit: takeOff[1], text: `${takeOff[0]} ${takeOff[1]}` } : null,
  };
}

export function dish(id: number, name: string, extra: Partial<Dish> = {}): Dish {
  return {
    id,
    title: "Test party snacks",
    day: null,
    meal: "snacks",
    people: 9,
    name,
    kind: "Starter",
    minutes: 35,
    time_note: "1 hour to marinate",
    tags: ["Vegetarian"],
    status: "suggested",
    ingredients: [
      ingredient("Paneer", "buy", "900 g", [900, "g"]),
      ingredient("Capsicum", "at_home", "5", [5, "pc"]),
      ingredient("Salt", "staple", "to taste"),
    ],
    steps: ["Test step one", "Test step two"],
    at_home: 2,
    total: 3,
    to_buy: 1,
    photo: null,
    used: null,
    cooked_at: null,
    ...extra,
  };
}

export function ideas(dishes: Dish[]): DishBoard {
  return { title: "Test party snacks", day: null, meal: "snacks", people: 9, household_people: 4, dishes };
}

export function shopList(extra: Partial<ShoppingList> = {}): ShoppingList {
  return {
    source: "plan",
    store: "zepto",
    store_name: "Zepto",
    checkout_id: null,
    cart_store: null,
    cart_store_name: null,
    fees_extra: false,
    groups: [],
    total_paise: null,
    this_week_paise: 0,
    last_week_paise: 0,
    note: null,
    proposals: [],
    board: null,
    dishes: null,
    ...extra,
  };
}

export function mealsAnswer(plan: Partial<FoodPlan> = {}, list: Partial<ShoppingList> = {}): MealsAnswer {
  return {
    list: shopList(list),
    meals: { planned: [], cooked: [], household_people: 4, ...plan },
  };
}

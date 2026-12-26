import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import type { Dashboard, ShoppingList } from "../lib/types";
import { dish, ideas, mealsAnswer, shopList } from "../test-dishes";
import Shop from "./Shop";

// Dish ideas on the Shop page. The backend calls are fakes; dishes and amounts are test inputs.

const TIKKA = dish(1, "Test paneer tikka");
const CHAAT = dish(2, "Test corn chaat", { tags: ["Vegetarian", "Jain"], minutes: 15 });

function withIdeas(dishes = [TIKKA, CHAAT]): ShoppingList {
  return shopList({ dishes: ideas(dishes) });
}

function dashboard(): Dashboard {
  return { household: "Test home", budget_paise: null, weeks: [], pantry: [], pantry_note: null, purchases: [] };
}

describe("Shop: dish ideas", () => {
  beforeEach(() => {
    vi.spyOn(api, "getList").mockResolvedValue(shopList());
    vi.spyOn(api, "getDashboard").mockResolvedValue(dashboard());
    vi.spyOn(api, "getDishPhoto").mockResolvedValue({ photo: null });
  });
  afterEach(() => vi.restoreAllMocks());

  async function askForIdeas() {
    render(<Shop name="Test person" onSignedOut={vi.fn()} />);
    await act(async () => undefined);
    vi.spyOn(api, "sendText").mockResolvedValue({
      reply: "Test paneer tikka and test corn chaat would work. Shall I plan them?",
      cut_short: false,
      proposals: [],
      list: withIdeas(),
      dishes_shown: true,
      follow_ups: ["Make it Jain"],
    });
    fireEvent.change(screen.getByLabelText("Or type a message"), { target: { value: "Test: 5 guests Saturday" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
  }

  it("shows the ideas, plans one and puts what is missing in the cart", async () => {
    await askForIdeas();
    expect(screen.getByRole("heading", { name: "Test party snacks" })).toBeInTheDocument();
    expect(screen.getByText(/Your family \+ 5 guests · every recipe scaled to everyone/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Test party snacks", pressed: true })).toBeInTheDocument();

    const planned = { ...TIKKA, status: "planned" as const };
    const plan = vi.spyOn(api, "planDish").mockResolvedValue(mealsAnswer({}, { dishes: ideas([planned, CHAAT]) }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add Test paneer tikka to your plan" })));
    expect(plan).toHaveBeenCalledWith(1);
    expect(screen.getByRole("button", { name: "Test paneer tikka is in your plan: take it off" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByText("1 to buy · 2 already at home")).toBeInTheDocument();

    const add = vi.spyOn(api, "addDishIngredients").mockResolvedValue({
      ...mealsAnswer({}, { dishes: ideas([planned, CHAAT]) }),
      added: [{ for: "Paneer", product: "Test Paneer", packs: 5 }],
      not_added: [],
    });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add 1 to Zepto cart" })));
    expect(add).toHaveBeenCalledWith([1]);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Added 1 thing to your Zepto cart. Nothing is ordered until you confirm.",
    );
  });

  it("filters the ideas and says when none fits", async () => {
    await askForIdeas();
    fireEvent.click(screen.getByRole("button", { name: "Jain" }));
    // The cards' headings (the names are also pills in the assistant's reply)
    expect(screen.queryByRole("heading", { name: "Test paneer tikka" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Test corn chaat" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Kid-friendly" }));
    expect(screen.getByText(/None of these ideas fits/)).toBeInTheDocument();
  });

  it("opens a recipe and scales it, and closing keeps the list", async () => {
    await askForIdeas();
    fireEvent.click(screen.getByRole("button", { name: "Recipe for Test paneer tikka" }));
    const sheet = screen.getByRole("dialog", { name: "Test paneer tikka" });
    expect(within(sheet).getByText("900 g")).toBeInTheDocument();
    expect(within(sheet).getByText("Buy · about 100 g at home")).toBeInTheDocument();
    expect(within(sheet).getByText("Usually at home")).toBeInTheDocument();

    const people = vi.spyOn(api, "setDishPeople").mockResolvedValue(mealsAnswer({}, { dishes: ideas([TIKKA, CHAAT]) }));
    await act(async () => fireEvent.click(within(sheet).getByRole("button", { name: "One person more" })));
    expect(people).toHaveBeenCalledWith(1, 10);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    const close = vi.spyOn(api, "closeDishIdeas").mockResolvedValue(mealsAnswer());
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Close these ideas" })));
    expect(close).toHaveBeenCalled();
    expect(screen.queryByRole("heading", { name: "Test party snacks" })).not.toBeInTheDocument();
  });
});

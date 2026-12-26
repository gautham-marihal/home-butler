import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import { dish, mealsAnswer } from "../test-dishes";
import Meals from "./Meals";

// The backend calls are fakes; dishes, amounts and photos are test inputs

const TIKKA = dish(1, "Test paneer tikka", { status: "planned" });
const PULAO = dish(2, "Test veg pulao", {
  status: "cooked",
  people: 4,
  cooked_at: "2026-12-14T08:00:00Z",
  used: [{ name: "Rice", text: "400 g" }],
});

describe("Meals", () => {
  afterEach(() => vi.restoreAllMocks());

  async function open(onAsk = vi.fn(), planned = [TIKKA]) {
    vi.spyOn(api, "getMeals").mockResolvedValue(mealsAnswer({ planned, cooked: [PULAO] }));
    if (!vi.isMockFunction(api.getDishPhoto)) vi.spyOn(api, "getDishPhoto").mockResolvedValue({ photo: null });
    render(<Meals onSignedOut={vi.fn()} onAsk={onAsk} />);
    await act(async () => undefined);
  }

  it("shows the plan by day and what was cooked", async () => {
    await open();
    expect(screen.getByRole("heading", { name: "Any day · Test party snacks" })).toBeInTheDocument();
    expect(screen.getByText("Your family + 5 guests")).toBeInTheDocument();
    expect(screen.getByText("1 to buy")).toBeInTheDocument();
    expect(screen.getByText(/took off rice 400 g/)).toBeInTheDocument();
  });

  it("asks before cooked, takes off changed amounts, and can undo", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Mark Test paneer tikka as cooked" }));
    const form = screen.getByRole("form", { name: "Cooked test paneer tikka?" });
    expect(within(form).getByText("900 g")).toBeInTheDocument();
    expect(within(form).getByText("Spices, salt and oil: kept as they are.")).toBeInTheDocument();

    fireEvent.click(within(form).getByRole("button", { name: "Change amounts" }));
    fireEvent.change(within(form).getByLabelText("Paneer used, in g"), { target: { value: "700" } });
    const cooked = vi.spyOn(api, "markCooked").mockResolvedValue(mealsAnswer({ cooked: [PULAO] }));
    await act(async () => fireEvent.click(within(form).getByRole("button", { name: "Yes, cooked" })));
    expect(cooked).toHaveBeenCalledWith(1, [{ name: "Paneer", amount: 700, unit: "g" }]); // capsicum as given
    expect(screen.queryByRole("form")).not.toBeInTheDocument();

    const undo = vi.spyOn(api, "undoCooked").mockResolvedValue(mealsAnswer({ planned: [TIKKA] }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Undo: Test veg pulao not cooked" })));
    expect(undo).toHaveBeenCalledWith(2);
  });

  it("opens the recipe with the photo's credit and takes a dish off the plan", async () => {
    // Its own dish: photos are asked for once per dish while the page is open
    const kabab = dish(7, "Test hara bhara kabab", { status: "planned" });
    vi.spyOn(api, "getDishPhoto").mockResolvedValue({
      photo: {
        url: "https://images.unsplash.com/photo-test",
        source: "unsplash",
        alt: "test photo",
        photographer: "Test Photographer",
        photographer_url: "https://unsplash.com/@test?utm_source=pantrio&utm_medium=referral",
      },
    });
    await open(vi.fn(), [kabab]);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Recipe for Test hara bhara kabab" })));
    const sheet = screen.getByRole("dialog", { name: "Test hara bhara kabab" });
    expect(within(sheet).getByRole("link", { name: "Test Photographer" })).toHaveAttribute(
      "href",
      "https://unsplash.com/@test?utm_source=pantrio&utm_medium=referral",
    );
    expect(within(sheet).getByText("Written by Pantrio's AI. Check amounts and timings before you cook.")).toBeInTheDocument();

    const off = vi.spyOn(api, "unplanDish").mockResolvedValue(mealsAnswer());
    await act(async () => fireEvent.click(within(sheet).getByRole("button", { name: "Take off the plan" })));
    expect(off).toHaveBeenCalledWith(7);
    expect(screen.getByText("Nothing planned yet")).toBeInTheDocument();
  });

  it("new dishes come from the assistant", async () => {
    const onAsk = vi.fn();
    await open(onAsk);
    fireEvent.click(screen.getByRole("button", { name: "Plan a meal" }));
    fireEvent.click(screen.getByRole("button", { name: "+ Add a dish to Test party snacks" }));
    expect(onAsk.mock.calls).toEqual([["Help me plan a meal"], ["Suggest another dish for Test party snacks"]]);
  });
});

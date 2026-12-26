import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import type { Group, ShoppingList } from "../lib/types";
import Cart from "./Cart";
import { zeptoPreview } from "../test-preview";

// The backend calls are fakes; names, prices, ids and amounts are test inputs

const PLAN: Group = {
  category: "Dairy",
  lines: [{ name: "Milk", detail: "4 l", quantity: 4, price_paise: null }],
};

function pasta(packs: number): Group {
  return {
    category: "For White sauce pasta",
    lines: [{ name: "Test Penne", detail: "500 g", quantity: packs, price_paise: 9900 * packs, pick_id: 5 }],
  };
}

function cartList(groups: Group[], extra: Partial<ShoppingList> = {}): ShoppingList {
  return {
    source: "plan",
    store: "zepto",
    store_name: "Zepto",
    checkout_id: null,
    cart_store: null,
    cart_store_name: null,
    fees_extra: false,
    groups,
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

async function open(shown: ShoppingList, props: Partial<Parameters<typeof Cart>[0]> = {}) {
  vi.spyOn(api, "getList").mockResolvedValue(shown);
  await act(async () => {
    render(<Cart onSignedOut={vi.fn()} onOrder={vi.fn()} onShop={vi.fn()} {...props} />);
  });
}

describe("Cart", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows the plan and the added products, and changes packs", async () => {
    await open(cartList([PLAN, pasta(1)]));
    expect(screen.getByRole("heading", { name: "Your cart" })).toBeInTheDocument();
    expect(screen.getByText("Your next order goes to Zepto")).toBeInTheDocument();
    expect(screen.getAllByText("₹99.00")[0]).toBeInTheDocument();
    expect(screen.getByText("1 item is priced when the cart is built")).toBeInTheDocument();
    // Plan items show the packs the plan worked out; only added products have − +
    expect(screen.getByText("× 4")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Packs of Milk" })).toBeNull();

    const packs = vi.spyOn(api, "setPickPacks").mockResolvedValue(cartList([PLAN, pasta(3)]));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "One pack more of Test Penne" })));
    expect(packs).toHaveBeenCalledWith(5, 2);
    expect(within(screen.getByRole("group", { name: "Packs of Test Penne" })).getByText("3")).toBeInTheDocument();
    expect(screen.getAllByText("₹297.00")).toHaveLength(2); // the line and the total

    const remove = vi.spyOn(api, "removePick").mockResolvedValue(cartList([PLAN, pasta(1)]));
    remove.mockResolvedValueOnce(cartList([PLAN]));
    packs.mockResolvedValue(cartList([PLAN, pasta(1)]));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "One pack less of Test Penne" })));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Remove Test Penne from the list" })));
    expect(remove).toHaveBeenCalledWith(5);
    expect(screen.queryByText("Test Penne")).toBeNull();
  });

  it("orders through the assistant", async () => {
    const onOrder = vi.fn();
    await open(cartList([PLAN, pasta(1)]), { onOrder });
    fireEvent.click(screen.getByRole("button", { name: "Order this list" }));
    expect(onOrder).toHaveBeenCalledTimes(1);
  });

  it("says what went wrong and keeps the packs", async () => {
    await open(cartList([pasta(1)]));
    vi.spyOn(api, "setPickPacks").mockRejectedValue(new Error("Packs must be a whole number from 1 to 20"));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "One pack more of Test Penne" })));
    expect(screen.getByRole("alert")).toHaveTextContent("Packs must be a whole number from 1 to 20");
    expect(within(screen.getByRole("group", { name: "Packs of Test Penne" })).getByText("1")).toBeInTheDocument();
  });

  it("locks a cart waiting for the OK and reviews it", async () => {
    const waiting = cartList([{ category: "Pasta", lines: [{ name: "Test Penne", detail: "500 g", quantity: 2, price_paise: 19800 }] }], {
      source: "cart",
      checkout_id: 4,
      cart_store: "zepto",
      cart_store_name: "Zepto",
      fees_extra: true,
      total_paise: 19800,
      proposals: [{ id: 8, summary: "2 x Test Penne (500 g)\nPay with: Cash on delivery", store: "zepto" }],
    });
    await open(waiting);
    expect(screen.getByText("Waiting for your OK · Zepto")).toBeInTheDocument();
    expect(screen.getByText("+ fees")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: /Packs of/ })).toBeNull();

    const confirm = vi.spyOn(api, "confirmProposal").mockResolvedValue({
      proposal_status: "confirmed",
      store: "zepto",
      checkout_id: 4,
      status: "placed",
      message: "Test order placed. Track it in the Zepto app.",
      payment_url: null,
    });
    vi.spyOn(api, "getOrderPreview").mockResolvedValue(zeptoPreview(8));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Review order" })));
    expect(screen.getByRole("dialog", { name: "Check your order" })).toHaveTextContent("Test Penne");
    vi.spyOn(api, "getList").mockResolvedValue(cartList([]));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm order" })));
    expect(confirm).toHaveBeenCalledWith(8);
    expect(screen.getByText("Test order placed. Track it in the Zepto app.")).toBeInTheDocument();
  });

  it("an empty cart sends you to Shop", async () => {
    const onShop = vi.fn();
    await open(cartList([]), { onShop });
    expect(screen.getByText("Your cart is empty")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Go to Shop" }));
    expect(onShop).toHaveBeenCalledTimes(1);
  });
});

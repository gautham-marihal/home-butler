import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import type { ShoppingList, Turn } from "../lib/types";
import Shop from "./Shop";

// The backend calls are fakes; names, messages, ids and amounts are test inputs

function list(lines: [string, string, number][]): ShoppingList {
  return {
    source: "plan",
    checkout_id: null,
    groups: lines.length ? [{ category: "Dairy", lines: lines.map(([name, detail, quantity]) => ({ name, detail, quantity, price_paise: null })) }] : [],
    total_paise: null,
    this_week_paise: 0,
    last_week_paise: 0,
    note: null,
    proposals: [],
  };
}

const EMPTY = list([]);

function turn(reply: string, after: ShoppingList, proposals: Turn["proposals"] = []): Turn {
  return { reply, cut_short: false, proposals, list: after };
}

describe("Shop", () => {
  beforeEach(() => vi.spyOn(api, "getList").mockResolvedValue(EMPTY));
  afterEach(() => vi.restoreAllMocks());

  async function open() {
    render(<Shop name="Test person" onSignedOut={vi.fn()} />);
    await act(async () => undefined);
  }

  async function type(text: string) {
    fireEvent.change(screen.getByLabelText("Or type a message"), { target: { value: text } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
  }

  it("greets first, then shows the list next to the answer", async () => {
    await open();
    expect(screen.getByText("Hi Test. What do we need this week?")).toBeInTheDocument();

    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Added Milk for the week.", list([["Milk", "4 l", 4]])),
    );
    await type("We need milk");
    expect(screen.getByText("You said “We need milk”")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "This week's list" })).toBeInTheDocument();
    // The item named in the answer is a pill that lights up its card
    const pill = screen.getByRole("button", { name: "Milk" });
    fireEvent.mouseEnter(pill);
    const card = screen.getByText("4 l").closest("li")!;
    expect(card.className).toContain("ring-accent");
  });

  it("tags what the last turn added or changed", async () => {
    vi.spyOn(api, "getList").mockResolvedValue(list([["Milk", "4 l", 4], ["Rice", "5 kg", 1]]));
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Done.", list([["Milk", "6 l", 6], ["Rice", "5 kg", 1], ["Eggs", "12 pc", 1]])),
    );
    await type("More milk and some eggs");
    expect(within(screen.getByText("6 l").closest("li")!).getByText("Updated")).toBeInTheDocument();
    expect(within(screen.getByText("12 pc").closest("li")!).getByText("New")).toBeInTheDocument();
    expect(within(screen.getByText("5 kg").closest("li")!).queryByText(/New|Updated/)).toBeNull();
  });

  it("orders only after Confirm is tapped", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Please confirm the order.", list([["Milk", "4 l", 4]]), [
        { id: 7, summary: "7 x Test Toned Milk\nTotal: Rs 210.00\nPay with: Cash on delivery" },
      ]),
    );
    const confirm = vi.spyOn(api, "confirmProposal").mockResolvedValue({
      proposal_status: "confirmed",
      checkout_id: 3,
      status: "placed",
      message: "Instamart order placed successfully",
      payment_url: null,
    });
    await type("Order milk");

    // The review opens by itself; nothing is ordered yet
    const review = screen.getByRole("dialog", { name: "Review your order" });
    expect(within(review).getByText("7 x Test Toned Milk")).toBeInTheDocument();
    expect(within(review).getByText("Rs 210.00")).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();

    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm order" })));
    expect(confirm).toHaveBeenCalledWith(7);
    expect(screen.getByText("Instamart order placed successfully")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm order" })).toBeNull();
  });

  it("can close the review and open it again from the bottom bar", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Please confirm.", list([["Milk", "4 l", 4]]), [{ id: 7, summary: "7 x Test Toned Milk" }]),
    );
    await type("Order milk");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Review order" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("shows the UPI step while payment is waiting", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Please confirm.", list([["Milk", "4 l", 4]]), [{ id: 7, summary: "7 x Test Toned Milk" }]),
    );
    vi.spyOn(api, "confirmProposal").mockResolvedValue({
      proposal_status: "confirmed",
      checkout_id: 3,
      status: "awaiting_payment",
      message: null,
      payment_url: "https://pay.example/test",
    });
    const check = vi.spyOn(api, "checkPayment").mockResolvedValue({ status: "placed", message: "Paid" });
    await type("Order milk");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm order" })));
    expect(screen.getByRole("link", { name: "Pay with UPI" })).toHaveAttribute("href", "https://pay.example/test");

    await act(async () => fireEvent.click(screen.getByRole("button", { name: "I've paid – check" })));
    expect(check).toHaveBeenCalledWith(3);
    expect(screen.getByText("Paid")).toBeInTheDocument();
  });

  it("an order still waiting shows after opening the page again", async () => {
    vi.spyOn(api, "getList").mockResolvedValue({
      ...list([["Milk", "4 l", 4]]),
      proposals: [{ id: 9, summary: "4 x Test Toned Milk" }],
    });
    await open();
    expect(screen.queryByRole("dialog")).toBeNull(); // not pushed in your face on opening
    fireEvent.click(screen.getByRole("button", { name: "Review order" }));
    expect(within(screen.getByRole("dialog")).getByText("4 x Test Toned Milk")).toBeInTheDocument();
  });

  it("a refused Confirm explains itself inside the review", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Please confirm.", list([["Milk", "4 l", 4]]), [{ id: 7, summary: "7 x Test Toned Milk" }]),
    );
    vi.spyOn(api, "confirmProposal").mockRejectedValue(new api.ApiError("The Swiggy cart changed; review it again"));
    await type("Order milk");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm order" })));
    const review = screen.getByRole("dialog");
    expect(within(review).getByRole("alert")).toHaveTextContent("The Swiggy cart changed; review it again");
  });

  it("a waiting UPI payment can be reached again after closing", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Please confirm.", list([["Milk", "4 l", 4]]), [{ id: 7, summary: "7 x Test Toned Milk" }]),
    );
    vi.spyOn(api, "confirmProposal").mockResolvedValue({
      proposal_status: "confirmed",
      checkout_id: 3,
      status: "awaiting_payment",
      message: null,
      payment_url: "https://pay.example/test",
    });
    await type("Order milk");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm order" })));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Finish payment" }));
    expect(screen.getByRole("button", { name: "I've paid – check" })).toBeInTheDocument();
  });

  it("the order button asks the assistant in words", async () => {
    vi.spyOn(api, "getList").mockResolvedValue(list([["Milk", "4 l", 4]]));
    await open();
    const send = vi.spyOn(api, "sendText").mockResolvedValue(turn("Building the cart.", list([["Milk", "4 l", 4]])));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Order this list" })));
    expect(send).toHaveBeenCalledWith("Order this list");
  });

  it("opens the Swiggy sheet when a reply needs Swiggy", async () => {
    const onSwiggyNeeded = vi.fn();
    render(<Shop name="Test person" onSignedOut={vi.fn()} onSwiggyNeeded={onSwiggyNeeded} />);
    await act(async () => undefined);
    vi.spyOn(api, "sendText").mockResolvedValue({
      ...turn("Swiggy is not connected yet.", EMPTY),
      swiggy_setup_needed: true,
    });
    await type("How can I pay?");
    expect(onSwiggyNeeded).toHaveBeenCalledTimes(1);
  });

  it("sends words asked for elsewhere once", async () => {
    const send = vi.spyOn(api, "sendText").mockResolvedValue(turn("Which item is it?", EMPTY));
    const onAsked = vi.fn();
    const ask = { id: 1, text: "Help me match my products" };
    const { rerender } = render(<Shop name="Test person" onSignedOut={vi.fn()} ask={ask} onAsked={onAsked} />);
    await act(async () => undefined);
    rerender(<Shop name="Test person" onSignedOut={vi.fn()} ask={ask} onAsked={onAsked} />);
    await act(async () => undefined);
    expect(send).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledWith("Help me match my products");
    expect(onAsked).toHaveBeenCalledTimes(1);
    expect(screen.getByText("You said “Help me match my products”")).toBeInTheDocument();
  });
});

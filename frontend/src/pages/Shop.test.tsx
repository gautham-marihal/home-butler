import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import type { Board, Pick, ShoppingList, Turn } from "../lib/types";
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
    board: null,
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
    expect(screen.getByText("We need milk")).toBeInTheDocument(); // what you said, as a bubble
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
    expect(screen.getByText("Help me match my products")).toBeInTheDocument();
  });

  it("a long answer is laid out in the panel, not as the big greeting", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("For pasta you need:\n1. **Penne**\n2. Butter", EMPTY),
    );
    await type("What do I need for pasta?");
    expect(screen.queryByText("Hi Test. What do we need this week?")).toBeNull();
    const items = within(screen.getByRole("list", { name: "" }) as HTMLElement).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual(["Penne", "Butter"]);
    expect(screen.getByText("Nothing on your list yet")).toBeInTheDocument();
    expect(screen.getByLabelText("Or type a message")).toBeInTheDocument(); // still on screen
  });

  describe("Swiggy products on the board", () => {
    function pick(id: number, wanted: string, extra: Partial<Pick> = {}): Pick {
      return {
        id,
        wanted,
        state: "to_buy",
        note: null,
        name: `Test ${wanted}`,
        brand: "Test Brand",
        size: "500 g",
        price_paise: 9900,
        mrp_paise: 12000,
        image_url: `https://images.test/${id}.png`,
        in_stock: true,
        quantity: 1,
        status: "suggested",
        ...extra,
      };
    }

    function withBoard(picks: Pick[], after = list([["Milk", "4 l", 4]])): ShoppingList {
      const board: Board = { title: "White sauce pasta", picks };
      return { ...after, board };
    }

    const PICKS = [
      pick(1, "Penne"),
      pick(2, "Butter", { size: "100 g", price_paise: 5600, mrp_paise: null }),
      pick(3, "Milk", { state: "at_home", note: "About 1 l at home" }),
      pick(4, "Cheese", { in_stock: false }),
    ];

    async function ask() {
      await open();
      vi.spyOn(api, "sendText").mockResolvedValue({
        ...turn("You have Milk. I picked Penne and Butter.", withBoard(PICKS)),
        picks_shown: true,
        follow_ups: ["Make it for 4"],
      });
      await type("White sauce pasta?");
    }

    it("shows one card per thing with its photo, price and what is at home", async () => {
      await ask();
      expect(screen.getByRole("heading", { name: "White sauce pasta" })).toBeInTheDocument();
      const penne = screen.getByText("Test Penne").closest("li")!;
      expect(penne.querySelector("img")).toHaveAttribute("src", "https://images.test/1.png");
      expect(within(penne).getByText("₹99.00")).toBeInTheDocument();
      expect(within(penne).getByText("₹120.00")).toBeInTheDocument(); // the MRP, struck through
      const milk = screen.getByText("Test Milk").closest("li")!;
      expect(within(milk).getByText("At home")).toBeInTheDocument();
      expect(within(milk).getByText("About 1 l at home")).toBeInTheDocument();
      expect(within(milk).getByRole("button", { name: "Add Milk anyway" })).toBeInTheDocument();
      expect(within(screen.getByText("Test Cheese").closest("li")!).getByText("Out of stock")).toBeInTheDocument();

      // The answer's pills light up their cards
      fireEvent.mouseEnter(screen.getByRole("button", { name: "Penne" }));
      expect(penne.className).toContain("ring-accent");
    });

    it("adds one, adds all, and takes one off again", async () => {
      await ask();
      const added = (ids: number[]) =>
        withBoard(PICKS.map((p) => (ids.includes(p.id) ? { ...p, status: "added" as const } : p)));
      const addOne = vi.spyOn(api, "addPick").mockResolvedValue(added([1]));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add Penne" })));
      expect(addOne).toHaveBeenCalledWith(1);
      expect(screen.getByRole("button", { name: "Remove Penne from the list" })).toHaveAttribute("aria-pressed", "true");

      const addAll = vi.spyOn(api, "addAllPicks").mockResolvedValue(added([1, 2]));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add all 1" })));
      expect(addAll).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("button", { name: /^Add all/ })).toBeNull(); // nothing left

      const remove = vi.spyOn(api, "removePick").mockResolvedValue(added([2]));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Remove Penne from the list" })));
      expect(remove).toHaveBeenCalledWith(1);
      expect(screen.getByRole("button", { name: "Add Penne" })).toBeInTheDocument();
    });

    it("switches to the list and back, and closes", async () => {
      await ask();
      fireEvent.click(screen.getByRole("button", { name: "Your list · 1" }));
      expect(screen.getByRole("heading", { name: "This week's list" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "White sauce pasta" }));
      expect(screen.getByRole("heading", { name: "White sauce pasta" })).toBeInTheDocument();

      const close = vi.spyOn(api, "closeBoard").mockResolvedValue(list([["Milk", "4 l", 4]]));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Close these products" })));
      expect(close).toHaveBeenCalledTimes(1);
      expect(screen.getByRole("heading", { name: "This week's list" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Your list · 1" })).toBeNull();
    });

    it("suggestions from the assistant send their words", async () => {
      await ask();
      const send = vi.spyOn(api, "sendText").mockResolvedValue(turn("Done.", withBoard(PICKS)));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Make it for 4" })));
      expect(send).toHaveBeenCalledWith("Make it for 4");
    });

    it("products still on show come back when the page opens", async () => {
      vi.spyOn(api, "getList").mockResolvedValue(withBoard(PICKS));
      await open();
      expect(screen.getByRole("heading", { name: "White sauce pasta" })).toBeInTheDocument();
      expect(screen.queryByText("Hi Test. What do we need this week?")).toBeNull();
    });

    it("a photo that does not load falls back to an icon", async () => {
      await ask();
      const penne = screen.getByText("Test Penne").closest("li")!;
      fireEvent.error(penne.querySelector("img")!);
      expect(penne.querySelector("img")).toBeNull();
    });
  });
});

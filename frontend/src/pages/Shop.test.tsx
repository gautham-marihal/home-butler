import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import type { Board, Dashboard, Pick, ShoppingList, Turn } from "../lib/types";
import Shop from "./Shop";
import { contact, previewFor, swiggyPreview, zeptoPreview } from "../test-preview";

// The backend calls are fakes; names, messages, ids and amounts are test inputs

function list(lines: [string, string, number][]): ShoppingList {
  return {
    source: "plan",
    store: "swiggy",
    store_name: "Swiggy",
    checkout_id: null,
    cart_store: null,
    cart_store_name: null,
    fees_extra: false,
    groups: lines.length ? [{ category: "Dairy", lines: lines.map(([name, detail, quantity]) => ({ name, detail, quantity, price_paise: null })) }] : [],
    total_paise: null,
    this_week_paise: 0,
    last_week_paise: 0,
    note: null,
    proposals: [],
    board: null,
    dishes: null,
  };
}

const EMPTY = list([]);

function dashboard(extra: Partial<Dashboard> = {}): Dashboard {
  return { household: "Test home", budget_paise: null, weeks: [], pantry: [], pantry_note: null, purchases: [], ...extra };
}

const GREETING = /What do we need this week\?/;

function turn(reply: string, after: ShoppingList, proposals: Turn["proposals"] = []): Turn {
  return { reply, cut_short: false, proposals, list: after };
}

describe("Shop", () => {
  beforeEach(() => {
    vi.spyOn(api, "getList").mockResolvedValue(EMPTY);
    vi.spyOn(api, "getDashboard").mockResolvedValue(dashboard());
    vi.spyOn(api, "getOrderPreview").mockImplementation(previewFor("swiggy"));
  });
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
    expect(screen.getByRole("heading", { name: GREETING })).toHaveTextContent(/, Test\./);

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
        { id: 7, summary: "7 x Test Toned Milk\nTotal: Rs 210.00\nPay with: Cash on delivery", store: "swiggy" },
      ]),
    );
    const confirm = vi.spyOn(api, "confirmProposal").mockResolvedValue({
      proposal_status: "confirmed",
      store: "swiggy",
      checkout_id: 3,
      status: "placed",
      message: "Instamart order placed successfully",
      payment_url: null,
    });
    await type("Order milk");

    // The preview page opens by itself; nothing is ordered yet
    const review = screen.getByRole("dialog", { name: "Check your order" });
    expect(api.getOrderPreview).toHaveBeenCalledWith(7);
    expect(within(review).getByText("Test Toned Milk")).toBeInTheDocument();
    expect(within(review).getByText(/500 ml · 7 packs ×/)).toBeInTheDocument();
    expect(within(review).getByText("Item total")).toBeInTheDocument(); // Swiggy's own bill
    expect(within(review).getAllByText("₹210.00").length).toBeGreaterThan(1);
    expect(within(review).getByText("Cash on delivery")).toBeInTheDocument();
    expect(within(review).getByText("+91 90000 00001")).toBeInTheDocument();
    expect(within(review).getByText("1 Test Street, Test Town, 560000")).toBeInTheDocument();
    expect(within(review).getByText(/The address is from your Swiggy account/)).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();

    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm order" })));
    expect(confirm).toHaveBeenCalledWith(7);
    expect(screen.getByText("Instamart order placed successfully")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm order" })).toBeNull();
  });

  it("shows a Zepto order with its preview, the AI note and Zepto's answer", async () => {
    await open();
    const cart: ShoppingList = {
      ...list([["Test Penne", "500 g", 2]]),
      source: "cart",
      checkout_id: 4,
      cart_store: "zepto",
      cart_store_name: "Zepto",
      fees_extra: true,
      total_paise: 19800,
    };
    const summary = [
      "2 x Test Penne (500 g)",
      "Items: Rs 198.00 (Zepto's prices, before fees)",
      "Zepto preview: Test preview: items Rs 198, delivery Rs 0, to pay Rs 198 (COD)",
      "Pay with: Cash on delivery",
      "Pantrio is AI and can make mistakes. Check the cart before you confirm.",
    ].join("\n");
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Please confirm the order.", cart, [{ id: 8, summary, store: "zepto" }]),
    );
    vi.spyOn(api, "getOrderPreview").mockImplementation(previewFor("zepto"));
    vi.spyOn(api, "confirmProposal").mockResolvedValue({
      proposal_status: "confirmed",
      store: "zepto",
      checkout_id: 4,
      status: "failed",
      message: "Test store closed. Nothing was ordered.",
      payment_url: null,
    });
    await type("Order penne");

    expect(screen.getByRole("heading", { name: "Your Zepto cart" })).toBeInTheDocument();
    expect(screen.getByText("+ fees")).toBeInTheDocument();
    const review = screen.getByRole("dialog", { name: "Check your order" });
    expect(within(review).getByText("Ordering from Zepto")).toBeInTheDocument();
    expect(within(review).getByText("Items (2 packs)")).toBeInTheDocument();
    expect(within(review).getByText("−₹5.00")).toBeInTheDocument();
    expect(within(review).getByText("Delivery fee").nextSibling).toHaveTextContent("Free");
    expect(within(review).getByText("Test Handling Fee").nextSibling).toHaveTextContent("₹15.00");
    expect(within(review).getAllByText("₹208.00").length).toBeGreaterThan(0);
    expect(within(review).getByText("Test Person")).toBeInTheDocument();
    expect(within(review).getByText(/Pantrio is AI and can make mistakes/)).toBeInTheDocument();
    expect(within(review).getAllByRole("listitem")).toHaveLength(1); // one product

    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm order" })));
    expect(screen.getByText("Zepto did not place the order")).toBeInTheDocument();
    expect(screen.getByText("Test store closed. Nothing was ordered.")).toBeInTheDocument();
  });

  it("can close the review and open it again from the bottom bar", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Please confirm.", list([["Milk", "4 l", 4]]), [{ id: 7, summary: "7 x Test Toned Milk", store: "swiggy" }]),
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
      turn("Please confirm.", list([["Milk", "4 l", 4]]), [{ id: 7, summary: "7 x Test Toned Milk", store: "swiggy" }]),
    );
    vi.spyOn(api, "confirmProposal").mockResolvedValue({
      proposal_status: "confirmed",
      store: "swiggy",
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
      proposals: [{ id: 9, summary: "4 x Test Toned Milk", store: "swiggy" }],
    });
    await open();
    expect(screen.queryByRole("dialog")).toBeNull(); // not pushed in your face on opening
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Review order" })));
    expect(api.getOrderPreview).toHaveBeenCalledWith(9);
    expect(within(screen.getByRole("dialog")).getByText("Test Toned Milk")).toBeInTheDocument();
  });

  it("shows the proposal's own lines when the preview can't be read", async () => {
    vi.spyOn(api, "getList").mockResolvedValue({
      ...list([["Milk", "4 l", 4]]),
      proposals: [{ id: 9, summary: "4 x Test Toned Milk\nTotal: Rs 120.00", store: "swiggy" }],
    });
    vi.spyOn(api, "getOrderPreview").mockRejectedValue(new api.ApiError("Test outage"));
    await open();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Review order" })));
    const review = screen.getByRole("dialog");
    expect(within(review).getByText("4 x Test Toned Milk")).toBeInTheDocument();
    expect(within(review).getByRole("alert")).toHaveTextContent("Couldn't load the full preview: Test outage");
    expect(within(review).getByRole("button", { name: "Confirm order" })).toBeEnabled();
  });

  it("asks for a phone number once, and Confirm waits for it", async () => {
    vi.spyOn(api, "getList").mockResolvedValue({
      ...list([["Milk", "4 l", 4]]),
      proposals: [{ id: 9, summary: "4 x Test Toned Milk", store: "zepto" }],
    });
    vi.spyOn(api, "getOrderPreview").mockResolvedValue(zeptoPreview(9, { contact: contact({ phone: null }) }));
    const save = vi.spyOn(api, "savePhone").mockResolvedValue({ phone: "+91 90000 00002" });
    await open();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Review order" })));
    const review = screen.getByRole("dialog");
    const confirm = within(review).getByRole("button", { name: "Confirm order" });
    expect(confirm).toBeDisabled();
    expect(within(review).getByText("Save a phone number first.")).toBeInTheDocument();

    const field = within(review).getByLabelText("Phone number for the delivery");
    fireEvent.change(field, { target: { value: "12345" } });
    expect(within(review).getByText("10 digits, starting with 6, 7, 8 or 9")).toBeInTheDocument();
    expect(within(review).getByRole("button", { name: "Save number" })).toBeDisabled();

    fireEvent.change(field, { target: { value: "+91 90000 00002" } });
    await act(async () => fireEvent.click(within(review).getByRole("button", { name: "Save number" })));
    expect(save).toHaveBeenCalledWith("9000000002");
    expect(within(review).getByText("+91 90000 00002")).toBeInTheDocument();
    expect(confirm).toBeEnabled();

    // It can be changed later, and Cancel keeps the saved one
    fireEvent.click(within(review).getByRole("button", { name: "Edit phone number" }));
    fireEvent.click(within(review).getByRole("button", { name: "Cancel" }));
    expect(within(review).getByText("+91 90000 00002")).toBeInTheDocument();
  });

  it("shows repeated fee names, products without a price, and Swiggy's missing address", async () => {
    vi.spyOn(api, "getList").mockResolvedValue({
      ...list([["Milk", "4 l", 4]]),
      proposals: [{ id: 9, summary: "4 x Test Toned Milk", store: "swiggy" }],
    });
    vi.spyOn(api, "getOrderPreview").mockResolvedValue(
      swiggyPreview(9, {
        items: [{ name: "Test Toned Milk", size: "500 ml", packs: 1, each_paise: null, total_paise: null }],
        packs: 1,
        bill: [
          { label: "Test Fee", paise: null, text: "₹5.00", kind: "fee" },
          { label: "Test Fee", paise: null, text: "₹7.00", kind: "fee" },
        ],
        contact: contact({ name: null, address_line: null, read_failed: true }),
      }),
    );
    const problems = vi.spyOn(console, "error").mockImplementation(() => undefined);
    await open();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Review order" })));
    expect(screen.getByText("500 ml · 1 pack")).toBeInTheDocument(); // no "× —"
    expect(screen.getAllByText("Test Fee")).toHaveLength(2);
    expect(screen.getByText("₹7.00")).toBeInTheDocument();
    expect(
      screen.getByText("Couldn't read the full address from Swiggy just now. The order still goes to your saved address (Home)."),
    ).toBeInTheDocument();
    expect(problems).not.toHaveBeenCalled(); // no clashing keys
  });

  it("says when the name and address could not be read", async () => {
    vi.spyOn(api, "getList").mockResolvedValue({
      ...list([["Milk", "4 l", 4]]),
      proposals: [{ id: 9, summary: "4 x Test Toned Milk", store: "zepto" }],
    });
    vi.spyOn(api, "getOrderPreview").mockResolvedValue(
      zeptoPreview(9, { contact: contact({ name: null, address_line: null, read_failed: true }) }),
    );
    await open();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Review order" })));
    expect(
      screen.getByText("Couldn't read the name and full address from Zepto just now. The order still goes to your saved address (Home)."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm order" })).toBeEnabled();
  });

  it("a refused Confirm explains itself inside the review", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("Please confirm.", list([["Milk", "4 l", 4]]), [{ id: 7, summary: "7 x Test Toned Milk", store: "swiggy" }]),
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
      turn("Please confirm.", list([["Milk", "4 l", 4]]), [{ id: 7, summary: "7 x Test Toned Milk", store: "swiggy" }]),
    );
    vi.spyOn(api, "confirmProposal").mockResolvedValue({
      proposal_status: "confirmed",
      store: "swiggy",
      checkout_id: 3,
      status: "awaiting_payment",
      message: null,
      payment_url: "https://pay.example/test",
    });
    await type("Order milk");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm order" })));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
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

  it("opens the Zepto sheet when a reply needs Zepto", async () => {
    const onSwiggyNeeded = vi.fn();
    const onZeptoNeeded = vi.fn();
    render(
      <Shop
        name="Test person"
        onSignedOut={vi.fn()}
        onSwiggyNeeded={onSwiggyNeeded}
        onZeptoNeeded={onZeptoNeeded}
      />,
    );
    await act(async () => undefined);
    vi.spyOn(api, "sendText").mockResolvedValue({
      ...turn("Zepto is not connected yet.", EMPTY),
      zepto_setup_needed: true,
    });
    await type("What do I usually buy?");
    expect(onZeptoNeeded).toHaveBeenCalledTimes(1);
    expect(onSwiggyNeeded).not.toHaveBeenCalled();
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

  it("the first screen shows what is running low and sends Add as words", async () => {
    vi.spyOn(api, "getDashboard").mockResolvedValue(
      dashboard({
        budget_paise: 250000,
        pantry: [
          { name: "Rice", category: "Staples", stock: "3 kg", days_left: 20, needs_info: false },
          { name: "Milk", category: "Dairy", stock: "1 l", days_left: 1, needs_info: false },
          { name: "Eggs", category: "Dairy", stock: "4", days_left: 2, needs_info: false },
          { name: "Curd", category: "Dairy", stock: "200 g", days_left: 2, needs_info: false },
        ],
      }),
    );
    await open();
    const low = screen.getByRole("region", { name: "Running low at home" });
    expect(within(low).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Milk1 day leftAdd",
      "Eggs2 days leftAdd", // soonest first; two at most
    ]);
    expect(screen.getByText("of ₹2,500.00 budget")).toBeInTheDocument();

    const send = vi.spyOn(api, "sendText").mockResolvedValue(turn("Added Milk.", list([["Milk", "1 l", 1]])));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add Milk to the list" })));
    expect(send).toHaveBeenCalledWith("We're running low on Milk. Add it to this week's list.");
    expect(screen.getByRole("heading", { name: "This week's list" })).toBeInTheDocument();
  });

  it("the first screen shows nothing around the plate when nothing is low", async () => {
    await open();
    expect(screen.queryByRole("region", { name: "Running low at home" })).toBeNull();
    expect(screen.getByText("spent so far")).toBeInTheDocument(); // no budget set
  });

  it("a long answer is laid out in the panel, not as the big greeting", async () => {
    await open();
    vi.spyOn(api, "sendText").mockResolvedValue(
      turn("For pasta you need:\n1. **Penne**\n2. Butter", EMPTY),
    );
    await type("What do I need for pasta?");
    expect(screen.queryByRole("heading", { name: GREETING })).toBeNull();
    const items = within(screen.getByRole("list", { name: "" }) as HTMLElement).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual(["Penne", "Butter"]);
    expect(screen.getByText("Nothing on your list yet")).toBeInTheDocument();
    expect(screen.getByLabelText("Or type a message")).toBeInTheDocument(); // still on screen
  });

  describe("Store products on the board", () => {
    function pick(id: number, wanted: string, extra: Partial<Pick> = {}): Pick {
      return {
        id,
        store: "swiggy",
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

    function withBoard(
      picks: Pick[],
      after = list([["Milk", "4 l", 4]]),
      store: Board["store"] = "swiggy",
      range = false,
    ): ShoppingList {
      const storeName = store === "swiggy" ? "Swiggy" : "Zepto";
      const title = range ? "TestCone ice cream" : "White sauce pasta";
      const board: Board = { title, store, store_name: storeName, range, picks };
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
      expect(within(screen.getByText("Test Cheese").closest("li")!).getByText("Sold out")).toBeInTheDocument();

      // The answer's pills light up their cards
      fireEvent.mouseEnter(screen.getByRole("button", { name: "Penne" }));
      expect(penne.className).toContain("ring-accent");
    });

    it("a brand's range is chosen card by card: no Add all, no repeated name", async () => {
      await open();
      const range = [
        pick(1, "TestCone Truffle Stick", { name: "TestCone Truffle Stick" }),
        pick(2, "TestCone Brownie Stick", { name: "TestCone Brownie Stick" }),
      ];
      vi.spyOn(api, "sendText").mockResolvedValue({
        ...turn("There are 2 TestCone choices.", withBoard(range, EMPTY, "zepto", true)),
        picks_shown: true,
      });
      await type("Test: testcone");
      expect(screen.getByRole("heading", { name: "TestCone ice cream" })).toBeInTheDocument();
      expect(screen.getByText("2 choices")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /Add all/ })).not.toBeInTheDocument();
      expect(screen.queryByText(/on your list$/)).not.toBeInTheDocument();
      expect(screen.getAllByText("TestCone Truffle Stick")).toHaveLength(1); // no label above it
      expect(screen.getByRole("button", { name: "Add TestCone Brownie Stick" })).toBeInTheDocument();
    });

    it("adds one, adds all, and takes one off again", async () => {
      await ask();
      const added = (ids: number[]) =>
        withBoard(PICKS.map((p) => (ids.includes(p.id) ? { ...p, status: "added" as const } : p)));
      const addOne = vi.spyOn(api, "addPick").mockResolvedValue(added([1]));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Add Penne" })));
      expect(addOne).toHaveBeenCalledWith(1);
      expect(screen.getByRole("group", { name: "Packs of Penne" })).toBeInTheDocument();

      // More than one pack: + asks for 2, and the card shows what the backend says
      const more = vi.spyOn(api, "setPickPacks").mockResolvedValue(
        withBoard(PICKS.map((p) => (p.id === 1 ? { ...p, status: "added" as const, quantity: 2 } : p))),
      );
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "One pack more of Penne" })));
      expect(more).toHaveBeenCalledWith(1, 2);
      expect(within(screen.getByRole("group", { name: "Packs of Penne" })).getByText("2")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "One pack less of Penne" })).toBeInTheDocument();
      more.mockResolvedValue(added([1]));
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "One pack less of Penne" })));
      expect(more).toHaveBeenLastCalledWith(1, 1);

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
      expect(screen.queryByRole("heading", { name: GREETING })).toBeNull();
    });

    it("a Zepto board names Zepto for what it does not have", async () => {
      const zeptoPicks = [
        pick(1, "Penne", { store: "zepto" }),
        pick(2, "Saffron", { store: "zepto", state: "not_found", name: null, in_stock: false }),
      ];
      vi.spyOn(api, "getList").mockResolvedValue(withBoard(zeptoPicks, undefined, "zepto"));
      await open();
      expect(screen.getByText(/1 not on Zepto/)).toBeInTheDocument();
      const saffron = screen.getAllByText("Saffron")[0].closest("li")!;
      expect(within(saffron).getByText("Not on Zepto")).toBeInTheDocument();
      expect(screen.queryByText(/Swiggy/)).toBeNull();
    });

    it("a photo that does not load falls back to an icon", async () => {
      await ask();
      const penne = screen.getByText("Test Penne").closest("li")!;
      fireEvent.error(penne.querySelector("img")!);
      expect(penne.querySelector("img")).toBeNull();
    });
  });
});

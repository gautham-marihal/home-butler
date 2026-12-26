import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { StoreKey, StoreStatus } from "../lib/types";
import StorePicker from "./StorePicker";

// The labels and dates are test inputs

const READY = (label: string): StoreStatus => ({
  connected: true,
  login_expires_at: "2027-01-02T07:00:00Z",
  address_label: label,
  address_chosen: true,
  works_only_here: true,
});
const NOT_CONNECTED: StoreStatus = {
  connected: false,
  login_expires_at: null,
  address_label: null,
  address_chosen: false,
  works_only_here: true,
};

function open(chosen: StoreKey, statuses: Record<StoreKey, StoreStatus | null>) {
  const onChoose = vi.fn().mockResolvedValue(undefined);
  const onManage = vi.fn();
  render(<StorePicker chosen={chosen} statuses={statuses} onChoose={onChoose} onManage={onManage} />);
  return { onChoose, onManage };
}

describe("StorePicker", () => {
  it("shows only the store orders go to, and switches in the menu", async () => {
    const { onChoose, onManage } = open("swiggy", { swiggy: READY("Home"), zepto: READY("Work") });
    const toggle = screen.getByRole("button", { name: "Order from Swiggy · Delivering to Home" });
    expect(screen.queryByText("Zepto")).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("radio", { name: /Swiggy/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: /Swiggy/ })).toHaveFocus();
    expect(screen.getByRole("radio", { name: /Zepto/ })).toHaveTextContent("Delivering to Work");

    await act(async () => fireEvent.click(screen.getByRole("radio", { name: /Zepto/ })));
    expect(onChoose).toHaveBeenCalledWith("zepto");
    expect(onManage).not.toHaveBeenCalled(); // Zepto is ready: nothing to set up
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument();
  });

  it("opens the store's panel when the chosen store still needs setting up", async () => {
    const { onChoose, onManage } = open("swiggy", { swiggy: READY("Home"), zepto: NOT_CONNECTED });
    fireEvent.click(screen.getByRole("button", { name: /Order from Swiggy/ }));
    await act(async () => fireEvent.click(screen.getByRole("radio", { name: /Zepto/ })));
    expect(onChoose).toHaveBeenCalledWith("zepto");
    expect(onManage).toHaveBeenCalledWith("zepto");
  });

  it("connects or manages each store from the menu", () => {
    const { onManage } = open("swiggy", { swiggy: READY("Home"), zepto: NOT_CONNECTED });
    fireEvent.click(screen.getByRole("button", { name: /Order from Swiggy/ }));
    fireEvent.click(screen.getByRole("button", { name: "Connect Zepto" }));
    expect(onManage).toHaveBeenCalledWith("zepto");

    fireEvent.click(screen.getByRole("button", { name: /Order from Swiggy/ }));
    fireEvent.click(screen.getByRole("button", { name: "Manage Swiggy" }));
    expect(onManage).toHaveBeenCalledWith("swiggy");
  });

  it("says when the chosen store is not ready, and that Zepto ordering comes next", () => {
    open("zepto", { swiggy: READY("Home"), zepto: NOT_CONNECTED });
    const toggle = screen.getByRole("button", { name: "Order from Zepto · Not connected" });
    fireEvent.click(toggle);
    expect(screen.getByText(/Ordering through Zepto is being built/)).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument();
    expect(toggle).toHaveFocus();
  });

  it("keeps the menu open with the reason when switching fails", async () => {
    const onChoose = vi.fn().mockRejectedValue(new Error("Could not reach Pantrio"));
    render(
      <StorePicker
        chosen="swiggy"
        statuses={{ swiggy: READY("Home"), zepto: READY("Work") }}
        onChoose={onChoose}
        onManage={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Order from Swiggy/ }));
    await act(async () => fireEvent.click(screen.getByRole("radio", { name: /Zepto/ })));
    expect(screen.getByRole("alert")).toHaveTextContent("Could not reach Pantrio");
    expect(screen.getByRole("radio", { name: /Swiggy/ })).toHaveAttribute("aria-checked", "true");
  });
});

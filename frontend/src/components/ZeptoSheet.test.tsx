import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import type { ZeptoImport, ZeptoStatus } from "../lib/types";
import ZeptoSheet, { ZEPTO_MATCH_WORDS } from "./ZeptoSheet";

// The backend calls are fakes; the URL, addresses, labels and dates are test inputs

const NOT_CONNECTED: ZeptoStatus = {
  connected: false,
  login_expires_at: null,
  address_label: null,
  address_chosen: false,
  works_only_here: true,
  orders_imported: 0,
};
const CONNECTED: ZeptoStatus = { ...NOT_CONNECTED, connected: true, login_expires_at: "2027-01-02T07:00:00Z" };
const READY: ZeptoStatus = { ...CONNECTED, address_chosen: true, address_label: "Home" };
const LOGIN_URL = "https://auth.test/authorize?state=test";

function open(status: ZeptoStatus | null) {
  const props = { onStatus: vi.fn(), onClose: vi.fn(), onAsk: vi.fn() };
  render(<ZeptoSheet status={status} onSignedOut={vi.fn()} {...props} />);
  return props;
}

describe("ZeptoSheet", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("logs in on Zepto's page, says Pantrio is AI, and notices when it is done", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "startZeptoLogin").mockResolvedValue({ login_url: LOGIN_URL });
    vi.spyOn(api, "getZepto").mockResolvedValue(CONNECTED);
    const { onStatus } = open(NOT_CONNECTED);
    await act(async () => undefined);

    expect(screen.getByRole("heading", { name: "Connect Zepto" })).toBeInTheDocument();
    expect(screen.getByText(/Pantrio is AI and can make mistakes/)).toBeInTheDocument();
    expect(screen.getByText(/Nothing is ordered unless you confirm it/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Log in to Zepto" });
    expect(link).toHaveAttribute("href", LOGIN_URL);

    fireEvent.click(link);
    expect(screen.getByRole("heading", { name: "Log in on Zepto" })).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(3000));
    expect(onStatus).toHaveBeenCalledWith(CONNECTED);
  });

  it("chooses the delivery address", async () => {
    vi.spyOn(api, "getZeptoAddresses").mockResolvedValue({
      addresses: [
        { id: "addr-home", label: "Home", line: "1 Test Street" },
        { id: "addr-work", label: "Work", line: "2 Test Road" },
      ],
      chosen_id: null,
    });
    const choose = vi.spyOn(api, "chooseZeptoAddress").mockResolvedValue(READY);
    const { onStatus } = open(CONNECTED);
    await act(async () => undefined);

    expect(screen.getByRole("heading", { name: "Where should Zepto deliver?" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Home/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("radio", { name: /Work/ }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Deliver here" })));
    expect(choose).toHaveBeenCalledWith("addr-work");
    expect(onStatus).toHaveBeenCalledWith(READY);
  });

  it("once connected, says where orders go and nothing about Swiggy", () => {
    open(READY);
    expect(screen.getByRole("heading", { name: "Zepto is connected" })).toBeInTheDocument();
    expect(screen.getByText("Home")).toBeInTheDocument();
    expect(screen.queryByText(/Swiggy/)).not.toBeInTheDocument();
    expect(screen.getByRole("dialog")).toHaveAccessibleName("Zepto is connected");
  });

  it("brings in past orders and offers to match the new products", async () => {
    const result: ZeptoImport = {
      imported: 2,
      already_recorded: 0,
      not_delivered: 1,
      refunded: 0,
      unreadable: 0,
      more_waiting: 3,
      unlinked_names: ["Test Bread", "Test Milk"],
    };
    const bringIn = vi.spyOn(api, "importZeptoOrders").mockResolvedValue(result);
    vi.spyOn(api, "getZepto").mockResolvedValue({ ...READY, orders_imported: 2 });
    const { onStatus, onAsk } = open(READY);

    expect(screen.getByText(/Bring in your delivered Zepto orders/)).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Bring in past orders" })));
    expect(bringIn).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Added 2 orders to Spending. 3 more waiting. Tap again to bring them in.",
    );
    expect(onStatus).toHaveBeenCalledWith({ ...READY, orders_imported: 2 });
    expect(screen.getByText("2 products aren't matched to pantry items yet.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Match them with Pantrio" }));
    expect(onAsk).toHaveBeenCalledWith(ZEPTO_MATCH_WORDS);
  });

  it("says how many orders are in and shows a failed import", async () => {
    vi.spyOn(api, "importZeptoOrders").mockRejectedValue(new Error("Zepto is not answering"));
    open({ ...READY, orders_imported: 1 });

    expect(screen.getByText("1 Zepto order is in Spending.")).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Bring in past orders" })));
    expect(screen.getByRole("alert")).toHaveTextContent("Zepto is not answering");
    expect(screen.getByRole("button", { name: "Bring in past orders" })).toBeEnabled();
  });
});

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import type { SwiggyStatus } from "../lib/types";
import SwiggySheet, { MATCH_WORDS } from "./SwiggySheet";

// The backend calls are fakes; the URL, addresses, labels and dates are test inputs

const NOT_CONNECTED: SwiggyStatus = {
  connected: false,
  login_expires_at: null,
  address_label: null,
  address_chosen: false,
  works_only_here: true,
  to_link: 0,
};
const CONNECTED: SwiggyStatus = {
  ...NOT_CONNECTED,
  connected: true,
  login_expires_at: "2026-12-27T07:00:00Z",
};
const READY: SwiggyStatus = { ...CONNECTED, address_chosen: true, address_label: "Home", to_link: 2 };
const LOGIN_URL = "https://login.test/authorize?state=test";

function open(status: SwiggyStatus | null, handlers: Partial<Record<"onStatus" | "onAsk" | "onClose", () => void>> = {}) {
  const props = { onStatus: vi.fn(), onAsk: vi.fn(), onClose: vi.fn(), ...handlers };
  render(<SwiggySheet status={status} onSignedOut={vi.fn()} {...props} />);
  return props;
}

describe("SwiggySheet", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("logs in on Swiggy's page and notices when it is done", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "startSwiggyLogin").mockResolvedValue({ login_url: LOGIN_URL });
    const check = vi.spyOn(api, "getSwiggy").mockResolvedValueOnce(NOT_CONNECTED).mockResolvedValue(CONNECTED);
    const { onStatus } = open(NOT_CONNECTED);
    await act(async () => undefined);

    expect(screen.getByRole("heading", { name: "Connect Swiggy" })).toBeInTheDocument();
    expect(screen.getByText(/only in a browser on the computer that runs Pantrio/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Log in to Swiggy" });
    expect(link).toHaveAttribute("href", LOGIN_URL);
    expect(link).toHaveAttribute("target", "_blank");

    fireEvent.click(link);
    expect(screen.getByRole("heading", { name: "Log in on Swiggy" })).toBeInTheDocument();

    await act(async () => vi.advanceTimersByTimeAsync(3000)); // still logging in
    expect(onStatus).not.toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTimeAsync(3000)); // done
    expect(check).toHaveBeenCalledTimes(2);
    expect(onStatus).toHaveBeenCalledWith(CONNECTED);
  });

  it("chooses the delivery address", async () => {
    vi.spyOn(api, "getSwiggyAddresses").mockResolvedValue({
      addresses: [
        { id: "addr-home", label: "Home", line: "1 Test Street" },
        { id: "addr-work", label: "Work", line: "2 Test Road" },
      ],
      suggested_id: "addr-work",
      chosen_id: null,
    });
    const choose = vi.spyOn(api, "chooseSwiggyAddress").mockResolvedValue(READY);
    const { onStatus } = open(CONNECTED);
    await act(async () => undefined);

    expect(screen.getByRole("heading", { name: "Where should Swiggy deliver?" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Work/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("radio", { name: /Home/ }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Deliver here" })));
    expect(choose).toHaveBeenCalledWith("addr-home");
    expect(onStatus).toHaveBeenCalledWith(READY);
  });

  it("moves on when the only saved address was chosen by itself", async () => {
    vi.spyOn(api, "getSwiggyAddresses").mockResolvedValue({
      addresses: [{ id: "addr-home", label: "Home", line: "1 Test Street" }],
      suggested_id: "addr-home",
      chosen_id: "addr-home",
    });
    vi.spyOn(api, "getSwiggy").mockResolvedValue(READY);
    const { onStatus } = open(CONNECTED);
    await act(async () => undefined);
    expect(onStatus).toHaveBeenCalledWith(READY);
  });

  it("swaps an unused login link before it runs out", async () => {
    vi.useFakeTimers();
    const start = vi
      .spyOn(api, "startSwiggyLogin")
      .mockResolvedValueOnce({ login_url: LOGIN_URL })
      .mockResolvedValue({ login_url: `${LOGIN_URL}-2` });
    open(NOT_CONNECTED);
    await act(async () => undefined);
    expect(screen.getByRole("link", { name: "Log in to Swiggy" })).toHaveAttribute("href", LOGIN_URL);

    await act(async () => vi.advanceTimersByTimeAsync(9 * 60_000));
    expect(start).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("link", { name: "Log in to Swiggy" })).toHaveAttribute("href", `${LOGIN_URL}-2`);
  });

  it("once connected, offers to match past products", () => {
    const { onAsk } = open(READY);
    expect(screen.getByRole("heading", { name: "Swiggy is connected" })).toBeInTheDocument();
    expect(screen.getByText("Home")).toBeInTheDocument();
    expect(screen.getByText(/2 products from your Swiggy orders/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Match them with Pantrio" }));
    expect(onAsk).toHaveBeenCalledWith(MATCH_WORDS);
  });

  it("shows why the login link could not be made, with a way to try again", async () => {
    const start = vi
      .spyOn(api, "startSwiggyLogin")
      .mockRejectedValueOnce(new api.ApiError("Swiggy could not be reached"))
      .mockResolvedValue({ login_url: LOGIN_URL });
    open(NOT_CONNECTED);
    await act(async () => undefined);
    expect(screen.getByRole("alert")).toHaveTextContent("Swiggy could not be reached");

    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Try again" })));
    expect(start).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("link", { name: "Log in to Swiggy" })).toBeInTheDocument();
  });

  it("closes with Escape", () => {
    const { onClose } = open(READY);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});

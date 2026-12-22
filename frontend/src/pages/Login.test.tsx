import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "../lib/api";
import Login from "./Login";

// The backend calls are fakes; the code and link are test inputs

describe("Login", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(window, "open").mockReturnValue(null);
    vi.spyOn(api, "startLogin").mockResolvedValue({
      code: "test-code",
      link: "https://t.me/test_bot?start=login_test-code",
      expires_at: "2026-12-22T10:05:00Z",
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("signs in once the bot approves", async () => {
    const check = vi
      .spyOn(api, "checkLogin")
      .mockResolvedValueOnce({ status: "waiting" })
      .mockResolvedValueOnce({ status: "done", token: "test-session", name: "Test" });
    const onSignedIn = vi.fn();
    render(<Login problem="" onSignedIn={onSignedIn} />);

    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Log in with Telegram" })));
    expect(window.open).toHaveBeenCalledWith("https://t.me/test_bot?start=login_test-code", "_blank", "noopener");
    expect(screen.getByRole("link", { name: "Open the bot" })).toBeInTheDocument();

    await act(async () => vi.advanceTimersByTime(2000));
    expect(onSignedIn).not.toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTime(2000));
    expect(check).toHaveBeenCalledWith("test-code");
    expect(onSignedIn).toHaveBeenCalledWith("test-session");
  });

  it("offers a fresh start when the code runs out", async () => {
    vi.spyOn(api, "checkLogin").mockResolvedValue({ status: "expired" });
    render(<Login problem="" onSignedIn={vi.fn()} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Log in with Telegram" })));
    await act(async () => vi.advanceTimersByTime(2000));
    expect(screen.getByText("That login link ran out. Start again.")).toBeInTheDocument();
  });
});

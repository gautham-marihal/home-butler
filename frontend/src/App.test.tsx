import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import * as api from "./lib/api";

// Inside Telegram, with a session that has run out. The backend calls are fakes; the
// sign-in data, tokens and names are test inputs.

const LIST = {
  source: "plan" as const,
  checkout_id: null,
  groups: [],
  total_paise: null,
  this_week_paise: 0,
  last_week_paise: 0,
  note: null,
  proposals: [],
  board: null,
};

describe("App inside Telegram", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    delete (window as { Telegram?: unknown }).Telegram;
    localStorage.clear();
  });

  it("signs in again by itself when the session has run out", async () => {
    (window as { Telegram?: unknown }).Telegram = {
      WebApp: { initData: "test-init-data", ready: vi.fn(), expand: vi.fn() },
    };
    localStorage.setItem("pantrio.session", "test-old-session");
    vi.spyOn(api, "getMe")
      .mockRejectedValueOnce(new api.SignInNeeded("Please sign in again"))
      .mockResolvedValue({ name: "Test Person", household: "Test home", bot_username: null });
    const login = vi.spyOn(api, "loginInTelegram").mockResolvedValue({ token: "test-new-session", name: "Test Person" });
    vi.spyOn(api, "getList").mockResolvedValue(LIST);

    render(<App />);
    await act(async () => undefined);
    await act(async () => undefined);

    expect(login).toHaveBeenCalledWith("test-init-data");
    expect(localStorage.getItem("pantrio.session")).toBe("test-new-session");
    expect(await screen.findByText("Hi Test. What do we need this week?")).toBeInTheDocument();
  });
});

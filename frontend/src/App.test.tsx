import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import * as api from "./lib/api";

// Inside Telegram, with a session that has run out. The backend calls are fakes; the
// sign-in data, tokens and names are test inputs.

const LIST = {
  source: "plan" as const,
  store: "swiggy" as const,
  store_name: "Swiggy",
  checkout_id: null,
  cart_store: null,
  cart_store_name: null,
  fees_extra: false,
  groups: [],
  total_paise: null,
  this_week_paise: 0,
  last_week_paise: 0,
  note: null,
  proposals: [],
  board: null,
  dishes: null,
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
      .mockResolvedValue({ name: "Test Person", household: "Test home", bot_username: null, store: "swiggy" });
    const login = vi.spyOn(api, "loginInTelegram").mockResolvedValue({ token: "test-new-session", name: "Test Person" });
    vi.spyOn(api, "getList").mockResolvedValue(LIST);
    vi.spyOn(api, "getDashboard").mockResolvedValue({
      household: "Test home", budget_paise: null, weeks: [], pantry: [], pantry_note: null, purchases: [],
    });

    render(<App />);
    await act(async () => undefined);
    await act(async () => undefined);

    expect(login).toHaveBeenCalledWith("test-init-data");
    expect(localStorage.getItem("pantrio.session")).toBe("test-new-session");
    expect(await screen.findByRole("heading", { name: /What do we need this week\?/ })).toBeInTheDocument();
  });
});

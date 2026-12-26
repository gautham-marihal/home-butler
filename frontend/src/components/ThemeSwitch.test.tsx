import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import ThemeSwitch from "./ThemeSwitch";

// jsdom has no device setting, so "nothing picked" means light here

afterEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

describe("ThemeSwitch", () => {
  it("starts from the device's setting and picks nothing by itself", () => {
    render(<ThemeSwitch />);
    expect(screen.getByRole("switch", { name: "Dark mode" })).not.toBeChecked();
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(localStorage.getItem("pantrio.theme")).toBeNull();
  });

  it("flips the page between dark and light and remembers the pick", () => {
    render(<ThemeSwitch />);
    const toggle = screen.getByRole("switch", { name: "Dark mode" });

    fireEvent.click(toggle);
    expect(toggle).toBeChecked();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("pantrio.theme")).toBe("dark");

    fireEvent.click(toggle);
    expect(toggle).not.toBeChecked();
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(localStorage.getItem("pantrio.theme")).toBe("light");
  });

  it("shows a pick saved earlier", () => {
    localStorage.setItem("pantrio.theme", "dark");
    render(<ThemeSwitch />);
    expect(screen.getByRole("switch", { name: "Dark mode" })).toBeChecked();
  });
});

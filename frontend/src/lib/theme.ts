// Light or dark. Until someone picks one, the page follows the device's setting (the
// CSS does that by itself). A pick is kept in this browser and set on <html> as
// data-theme, which the colours in index.css read. Inside Telegram, Telegram's own
// colours are used instead, so none of this runs there.

// --------------------------------------------------
// 1. THE SAVED CHOICE
// --------------------------------------------------
const THEME_KEY = "pantrio.theme";

export type Theme = "light" | "dark";

export function savedTheme(): Theme | null {
  const value = localStorage.getItem(THEME_KEY);
  return value === "light" || value === "dark" ? value : null;
}

// --------------------------------------------------
// 2. THE DEVICE'S SETTING
// --------------------------------------------------
export const DARK_QUERY = "(prefers-color-scheme: dark)";

export function deviceTheme(): Theme {
  if (typeof window.matchMedia !== "function") return "light";
  return window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
}

// --------------------------------------------------
// 3. PUTTING IT ON THE PAGE
// --------------------------------------------------
export function applyTheme(theme: Theme | null) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
}

export function chooseTheme(theme: Theme) {
  localStorage.setItem(THEME_KEY, theme);
  applyTheme(theme);
}

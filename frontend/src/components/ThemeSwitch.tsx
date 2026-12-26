import { useEffect, useState } from "react";

import { chooseTheme, DARK_QUERY, deviceTheme, savedTheme, type Theme } from "../lib/theme";
import { MoonIcon, SunIcon } from "./Icons";

// The light / dark switch: a round button with a moon (in light) or a sun (in dark).
// Screen readers hear "Dark mode, switch, on/off".

export default function ThemeSwitch({ className = "" }: { className?: string }) {
  const [theme, setTheme] = useState<Theme>(() => savedTheme() ?? deviceTheme());

  // Nothing picked yet: keep up when the device changes between light and dark
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const query = window.matchMedia(DARK_QUERY);
    const follow = () => {
      if (!savedTheme()) setTheme(query.matches ? "dark" : "light");
    };
    query.addEventListener("change", follow);
    return () => query.removeEventListener("change", follow);
  }, []);

  const dark = theme === "dark";

  function flip() {
    const next: Theme = dark ? "light" : "dark";
    chooseTheme(next);
    setTheme(next);
  }

  return (
    <button
      type="button"
      role="switch"
      aria-checked={dark}
      aria-label="Dark mode"
      title={dark ? "Switch to light mode" : "Switch to dark mode"}
      onClick={flip}
      className={`grid size-8 shrink-0 place-items-center rounded-full text-hint transition hover:bg-track hover:text-ink max-[359px]:size-7 sm:size-9 ${className}`}
    >
      {dark ? <SunIcon /> : <MoonIcon />}
    </button>
  );
}

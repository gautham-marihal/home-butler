import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

// The two typefaces, served from our own site (no font CDN): Fraunces for titles and
// Pantrio's words, Inter for everything else
import "@fontsource-variable/fraunces/opsz.css";
import "@fontsource-variable/fraunces/opsz-italic.css";
import "@fontsource-variable/inter";

import App from "./App";
import "./index.css";
import { telegramApp } from "./lib/telegram";
import { applyTheme, savedTheme } from "./lib/theme";

// Light or dark as picked last time in this browser (inside Telegram, Telegram decides)
if (!telegramApp()) applyTheme(savedTheme());

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

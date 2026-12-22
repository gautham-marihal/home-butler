// Telegram's Mini App object, added by telegram-web-app.js (see index.html).
// In a normal browser the script still loads, but initData is empty.

type TelegramWebApp = {
  initData: string;
  colorScheme?: "light" | "dark";
  ready: () => void;
  expand: () => void;
  openTelegramLink?: (url: string) => void;
  openLink?: (url: string) => void;
};

type WithTelegram = { Telegram?: { WebApp?: TelegramWebApp } };

export function telegramApp() {
  const app = (window as WithTelegram).Telegram?.WebApp;
  return app && app.initData ? app : null;
}

// A page outside Pantrio (like Swiggy's login): Telegram opens it in the browser.
// Elsewhere it is a normal link, so this returns false and the link opens itself.
export function openOutside(url: string) {
  const app = telegramApp();
  if (!app?.openLink) return false;
  app.openLink(url);
  return true;
}

// Inside Telegram: tell it the page is ready, use the full height and its colour scheme
export function setUpTelegram() {
  const app = telegramApp();
  if (!app) return;
  app.ready();
  app.expand();
  if (app.colorScheme) document.documentElement.dataset.theme = app.colorScheme;
}

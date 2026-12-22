import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";

import Orb from "./components/Orb";
import { forgetToken, getMe, loginInTelegram, savedToken, saveToken, SignInNeeded } from "./lib/api";
import { setUpTelegram, telegramApp } from "./lib/telegram";
import type { Me } from "./lib/types";
import Login from "./pages/Login";
import Shop from "./pages/Shop";

// The dashboard (with the chart library) loads only when it is opened
const Spending = lazy(() => import("./pages/Spending"));

// Signed out: the login page (inside Telegram the sign-in happens by itself).
// Signed in: one full screen with two tabs, Shop (talk and shop) and Spending.

type Tab = "shop" | "spending";

const TABS: { id: Tab; label: string }[] = [
  { id: "shop", label: "Shop" },
  { id: "spending", label: "Spending" },
];

export default function App() {
  const [token, setToken] = useState(savedToken());
  const [me, setMe] = useState<Me | null>(null);
  const [tab, setTab] = useState<Tab>("shop");
  const [problem, setProblem] = useState("");
  const inTelegram = telegramApp() !== null;
  const telegramTries = useRef(0);

  const signedIn = useCallback((newToken: string) => {
    saveToken(newToken);
    setToken(newToken);
    setProblem("");
  }, []);

  const signedOut = useCallback(() => {
    forgetToken();
    setToken(null);
    setMe(null);
  }, []);

  useEffect(() => setUpTelegram(), []);

  // Inside Telegram and signed out (first visit, or the session ran out): sign in with
  // the data Telegram signed for this page. Twice at most, so a refusal cannot loop.
  useEffect(() => {
    const app = telegramApp();
    if (!app || token || telegramTries.current >= 2) return;
    telegramTries.current += 1;
    loginInTelegram(app.initData)
      .then((result) => signedIn(result.token))
      .catch((e: Error) => setProblem(e.message));
  }, [token, signedIn]);

  useEffect(() => {
    if (!token) return;
    getMe()
      .then(setMe)
      .catch((e: Error) => (e instanceof SignInNeeded ? signedOut() : setProblem(e.message)));
  }, [token, signedOut]);

  if (!token) {
    if (inTelegram && !problem) {
      return (
        <div className="grid h-dvh place-items-center">
          <Orb state="thinking" className="size-20" />
        </div>
      );
    }
    return <Login problem={problem} onSignedIn={signedIn} />;
  }

  return (
    <div className="flex h-dvh flex-col overflow-hidden">
      <header className="shrink-0 border-b border-line">
        <div className="mx-auto flex h-14 max-w-7xl items-center gap-4 px-4 lg:px-8">
          <div className="flex items-center gap-2">
            <Orb state="idle" className="size-6" />
            <span className="font-display text-xl">Pantrio</span>
          </div>

          <nav aria-label="Pages" className="mx-auto flex rounded-full bg-card p-1 shadow-sm ring-1 ring-line">
            {TABS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                aria-current={tab === item.id ? "page" : undefined}
                className={`rounded-full px-4 py-1.5 text-sm font-semibold transition ${
                  tab === item.id ? "bg-accent text-on-accent" : "text-hint hover:text-ink"
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>

          <div className="flex min-w-0 items-center gap-4">
            {me && (
              <p className="hidden truncate text-sm text-hint md:block">
                {me.household} · {me.name}
              </p>
            )}
            {!inTelegram && (
              <button type="button" onClick={signedOut} className="text-sm font-medium text-link">
                Log out
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="min-h-0 flex-1">
        {tab === "shop" ? (
          <Shop name={me?.name ?? ""} onSignedOut={signedOut} />
        ) : (
          <Suspense fallback={<p className="p-6 text-center text-sm text-hint">Loading…</p>}>
            <Spending onSignedOut={signedOut} />
          </Suspense>
        )}
      </main>
    </div>
  );
}

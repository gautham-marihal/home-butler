import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";

import { LogOutIcon } from "./components/Icons";
import Orb from "./components/Orb";
import StorePicker from "./components/StorePicker";
import SwiggySheet from "./components/SwiggySheet";
import ThemeSwitch from "./components/ThemeSwitch";
import ZeptoSheet from "./components/ZeptoSheet";
import {
  chooseStore,
  forgetToken,
  getMe,
  getSwiggy,
  getZepto,
  loginInTelegram,
  savedToken,
  saveToken,
  SignInNeeded,
} from "./lib/api";
import { setUpTelegram, telegramApp } from "./lib/telegram";
import type { Me, StoreKey, SwiggyStatus, ZeptoStatus } from "./lib/types";
import Login from "./pages/Login";
import Cart from "./pages/Cart";
import Meals from "./pages/Meals";
import Shop, { ORDER_WORDS } from "./pages/Shop";

// The dashboard (with the chart library) loads only when it is opened
const Spending = lazy(() => import("./pages/Spending"));

// Signed out: the login page (inside Telegram the sign-in happens by itself).
// Signed in: one full screen with four tabs, Shop (talk and shop), Cart (what the next
// order holds: packs can change), Meals (the food plan) and Spending, and the
// store menu in the header (Swiggy or Zepto: which one orders go to, connect, choose the
// address). Outside Telegram the header
// also has the light / dark switch and Log out.

type Tab = "shop" | "cart" | "meals" | "spending";

const TABS: { id: Tab; label: string }[] = [
  { id: "shop", label: "Shop" },
  { id: "cart", label: "Cart" },
  { id: "meals", label: "Meals" },
  { id: "spending", label: "Spending" },
];

export default function App() {
  const [token, setToken] = useState(savedToken());
  const [me, setMe] = useState<Me | null>(null);
  const [tab, setTab] = useState<Tab>("shop");
  const [problem, setProblem] = useState("");
  const [swiggy, setSwiggy] = useState<SwiggyStatus | null>(null);
  const [swiggyOpen, setSwiggyOpen] = useState(false);
  const [zepto, setZepto] = useState<ZeptoStatus | null>(null);
  const [zeptoOpen, setZeptoOpen] = useState(false);
  const [ask, setAsk] = useState<{ id: number; text: string } | null>(null);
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
    setSwiggy(null);
    setSwiggyOpen(false);
    setZepto(null);
    setZeptoOpen(false);
  }, []);

  // Swiggy's state, checked again whenever the sheet closes or a reply says it is needed
  const checkSwiggy = useCallback(() => {
    getSwiggy()
      .then(setSwiggy)
      .catch((e: Error) => (e instanceof SignInNeeded ? signedOut() : undefined));
  }, [signedOut]);

  const openSwiggy = useCallback(() => {
    checkSwiggy();
    setSwiggyOpen(true);
  }, [checkSwiggy]);

  const closeSwiggy = useCallback(() => {
    setSwiggyOpen(false);
    checkSwiggy();
  }, [checkSwiggy]);

  // Zepto's state, the same way
  const checkZepto = useCallback(() => {
    getZepto()
      .then(setZepto)
      .catch((e: Error) => (e instanceof SignInNeeded ? signedOut() : undefined));
  }, [signedOut]);

  const openZepto = useCallback(() => {
    checkZepto();
    setZeptoOpen(true);
  }, [checkZepto]);

  const closeZepto = useCallback(() => {
    setZeptoOpen(false);
    checkZepto();
  }, [checkZepto]);

  // The store orders go to, saved for the household (the bot and the assistant use it too)
  const pickStore = useCallback(async (store: StoreKey) => {
    const saved = await chooseStore(store);
    setMe((now) => (now ? { ...now, store: saved.store } : now));
  }, []);

  // "Match them with Pantrio": the Shop page sends it to the assistant
  const askPantrio = useCallback((text: string) => {
    setSwiggyOpen(false);
    setZeptoOpen(false);
    setTab("shop");
    setAsk({ id: Date.now(), text });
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
      .then((found) => {
        setMe(found);
        checkSwiggy();
        checkZepto();
      })
      .catch((e: Error) => (e instanceof SignInNeeded ? signedOut() : setProblem(e.message)));
  }, [token, signedOut, checkSwiggy, checkZepto]);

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
      <header className="shrink-0">
        {/* On a phone the four tabs get their own row under the logo and the store menu */}
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-1.5 gap-y-2 px-3 pt-2.5 pb-1 max-[359px]:px-1.5 sm:h-16 sm:flex-nowrap sm:gap-4 sm:px-4 sm:py-0 lg:px-8">
          <div className="flex shrink-0 items-center gap-2.5">
            <Orb state="idle" className="size-6 sm:size-7" />
            <span className="font-display text-xl font-semibold tracking-tight max-[379px]:hidden sm:text-2xl">Pantrio</span>
          </div>

          <nav aria-label="Pages" className="order-last flex w-full gap-0.5 rounded-full bg-card p-1 shadow-lift ring-1 ring-line sm:order-none sm:mx-auto sm:w-auto">
            {TABS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                aria-current={tab === item.id ? "page" : undefined}
                className={`flex-1 rounded-full px-2 py-1.5 text-sm font-semibold transition sm:flex-none sm:px-5 ${
                  tab === item.id ? "bg-ink text-card" : "text-hint hover:text-ink"
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>

          <div className="ml-auto flex min-w-0 items-center gap-1 sm:ml-0 sm:gap-4">
            {me && (
              <StorePicker
                chosen={me.store}
                statuses={{ swiggy, zepto }}
                onChoose={pickStore}
                onManage={(store) => (store === "swiggy" ? openSwiggy() : openZepto())}
              />
            )}
            {me && (
              <p className="hidden truncate text-sm text-hint xl:block">
                {me.household} · {me.name}
              </p>
            )}
            {!inTelegram && <ThemeSwitch />}
            {!inTelegram && (
              <button
                type="button"
                onClick={signedOut}
                aria-label="Log out"
                title="Log out"
                className="grid size-8 shrink-0 place-items-center rounded-full text-sm font-medium text-hint transition hover:bg-track hover:text-ink max-[359px]:size-7 sm:size-auto sm:px-2 sm:py-1.5 sm:hover:bg-transparent"
              >
                {/* On a phone the words do not fit next to the switch: a door icon instead */}
                <LogOutIcon className="size-[18px] sm:hidden" />
                <span className="hidden sm:inline">Log out</span>
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="min-h-0 flex-1">
        {tab === "shop" ? (
          <Shop
            name={me?.name ?? ""}
            onSignedOut={signedOut}
            onSwiggyNeeded={openSwiggy}
            onZeptoNeeded={openZepto}
            ask={ask}
            onAsked={() => setAsk(null)}
          />
        ) : tab === "cart" ? (
          <Cart onSignedOut={signedOut} onOrder={() => askPantrio(ORDER_WORDS)} onShop={() => setTab("shop")} />
        ) : tab === "meals" ? (
          <Meals onSignedOut={signedOut} onAsk={askPantrio} />
        ) : (
          <Suspense fallback={<p className="p-6 text-center text-sm text-hint">Loading…</p>}>
            <Spending onSignedOut={signedOut} />
          </Suspense>
        )}
      </main>

      {swiggyOpen && (
        <SwiggySheet
          status={swiggy}
          onStatus={setSwiggy}
          onAsk={askPantrio}
          onClose={closeSwiggy}
          onSignedOut={signedOut}
        />
      )}
      {zeptoOpen && (
        <ZeptoSheet
          status={zepto}
          onStatus={setZepto}
          onAsk={askPantrio}
          onClose={closeZepto}
          onSignedOut={signedOut}
        />
      )}
    </div>
  );
}

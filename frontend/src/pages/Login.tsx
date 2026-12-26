import { useEffect, useState } from "react";

import Orb from "../components/Orb";
import ThemeSwitch from "../components/ThemeSwitch";
import { checkLogin, startLogin } from "../lib/api";
import { telegramApp } from "../lib/telegram";
import type { LoginStart } from "../lib/types";

// Signing in from a normal browser: open the bot with a one-time code, tap
// "Log in on the web" there, and this page signs in by itself.

const POLL_MS = 2000;

type Step = "idle" | "waiting" | "expired";

export default function Login({
  problem,
  onSignedIn,
}: {
  problem: string;
  onSignedIn: (token: string) => void;
}) {
  const [login, setLogin] = useState<LoginStart | null>(null);
  const [step, setStep] = useState<Step>("idle");
  const [error, setError] = useState("");

  async function start() {
    setError("");
    try {
      const started = await startLogin();
      setLogin(started);
      setStep("waiting");
      window.open(started.link, "_blank", "noopener");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start; try again");
    }
  }

  // While waiting, ask the backend every two seconds whether the bot said yes
  useEffect(() => {
    if (step !== "waiting" || !login) return;
    const timer = window.setInterval(() => {
      checkLogin(login.code)
        .then((result) => {
          if (result.status === "done") onSignedIn(result.token);
          else if (result.status === "expired") setStep("expired");
        })
        .catch((e: Error) => setError(e.message));
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [step, login, onSignedIn]);

  return (
    <main className="mx-auto flex min-h-dvh max-w-md flex-col items-center justify-center gap-8 px-6 text-center">
      {!telegramApp() && <ThemeSwitch className="fixed top-4 right-4" />}
      <div className="flex flex-col items-center gap-6">
        <Orb state={step === "waiting" ? "thinking" : "idle"} className="orb-glow size-28" />
        <div>
          <h1 className="title text-5xl font-semibold">Pantrio</h1>
          <p className="mt-3 text-lg text-hint">Say what you need. Get one finished list.</p>
        </div>
      </div>

      {(problem || error) && (
        <p role="alert" className="rounded-xl bg-card p-3 text-sm text-danger">
          {problem || error}
        </p>
      )}

      {step === "waiting" && login ? (
        <div className="w-full space-y-3 rounded-3xl bg-card p-6 shadow-lift ring-1 ring-line" aria-live="polite">
          <p className="font-medium">Waiting for Telegram…</p>
          <p className="text-sm text-hint">
            In the chat with the bot, tap <b>Log in on the web</b>. Telegram did not open?
          </p>
          <a href={login.link} target="_blank" rel="noreferrer" className="text-link underline">
            Open the bot
          </a>
        </div>
      ) : (
        <div className="w-full space-y-3">
          {step === "expired" && (
            <p className="text-sm text-hint">That login link ran out. Start again.</p>
          )}
          <button
            type="button"
            onClick={start}
            className="w-full rounded-full bg-accent px-4 py-3.5 font-semibold text-on-accent shadow-lift-high transition hover:brightness-110 active:scale-[0.98]"
          >
            Log in with Telegram
          </button>
          <p className="text-center text-xs text-hint">
            For people in your household only. Inside Telegram, open Pantrio from the bot's menu.
          </p>
        </div>
      )}
    </main>
  );
}

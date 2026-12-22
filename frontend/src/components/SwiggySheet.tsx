import { useEffect, useState, type MouseEvent } from "react";

import { chooseSwiggyAddress, explain, getSwiggy, getSwiggyAddresses, startSwiggyLogin } from "../lib/api";
import { openOutside } from "../lib/telegram";
import type { SwiggyAddresses, SwiggyStatus } from "../lib/types";
import Orb from "./Orb";

// Connecting Swiggy in a few taps: log in on Swiggy's own page (phone number + OTP), then
// choose where it delivers. The page notices the login by itself; nothing to copy or type.

const POLL_MS = 3000;
const LOGIN_MINUTES = 10; // how long a login link works (the backend's LOGIN_TIMEOUT)
export const MATCH_WORDS = "Help me match the products from my Swiggy orders to my pantry items.";

type Step = "loading" | "login" | "waiting" | "address" | "done";

export default function SwiggySheet({
  status,
  onStatus,
  onAsk,
  onClose,
  onSignedOut,
}: {
  status: SwiggyStatus | null;
  onStatus: (status: SwiggyStatus) => void;
  onAsk: (text: string) => void;
  onClose: () => void;
  onSignedOut: () => void;
}) {
  const [loginUrl, setLoginUrl] = useState<string | null>(null);
  const [loginMadeAt, setLoginMadeAt] = useState(0);
  const [waitingSince, setWaitingSince] = useState<number | null>(null);
  const [loginBefore, setLoginBefore] = useState<string | null>(null);
  const [relogin, setRelogin] = useState(false);
  const [changing, setChanging] = useState(false);
  const [addresses, setAddresses] = useState<SwiggyAddresses | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [tries, setTries] = useState(0);

  const step: Step = !status
    ? "loading"
    : waitingSince !== null
      ? "waiting"
      : !status.connected || relogin
        ? "login"
        : !status.address_chosen || changing
          ? "address"
          : "done";

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // A fresh login link whenever the login step shows without one
  useEffect(() => {
    if (step !== "login" || loginUrl) return;
    let live = true;
    startSwiggyLogin()
      .then((started) => {
        if (!live) return;
        setLoginUrl(started.login_url);
        setLoginMadeAt(Date.now());
      })
      .catch((e: unknown) => live && setError(explain(e, onSignedOut)));
    return () => {
      live = false;
    };
  }, [step, loginUrl, tries, onSignedOut]);

  // A link left unused runs out after LOGIN_MINUTES: swap it for a fresh one a minute before
  useEffect(() => {
    if (!loginUrl || waitingSince !== null) return;
    const left = loginMadeAt + (LOGIN_MINUTES - 1) * 60_000 - Date.now();
    const timer = window.setTimeout(() => setLoginUrl(null), Math.max(left, 0));
    return () => window.clearTimeout(timer);
  }, [loginUrl, loginMadeAt, waitingSince]);

  // While they log in on Swiggy's page: ask every few seconds whether it has finished
  useEffect(() => {
    if (waitingSince === null) return;
    const timer = window.setInterval(() => {
      if (Date.now() - loginMadeAt > LOGIN_MINUTES * 60_000) {
        setWaitingSince(null);
        setLoginUrl(null);
        setError("That login link ran out. Try again.");
        return;
      }
      getSwiggy()
        .then((now) => {
          if (now.connected && now.login_expires_at !== loginBefore) {
            setWaitingSince(null);
            setRelogin(false);
            setLoginUrl(null);
            setError("");
            onStatus(now);
          }
        })
        .catch((e: unknown) => setError(explain(e, onSignedOut)));
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [waitingSince, loginMadeAt, loginBefore, onStatus, onSignedOut]);

  // The saved addresses, when one is to be chosen
  useEffect(() => {
    if (step !== "address" || addresses) return;
    let live = true;
    getSwiggyAddresses()
      .then((found) => {
        if (!live) return;
        setAddresses(found);
        setPicked(found.chosen_id ?? found.suggested_id ?? found.addresses[0]?.id ?? null);
        // With one saved address the backend chose it: show the connected view
        if (found.chosen_id && !changing) return getSwiggy().then((now) => live && onStatus(now));
      })
      .catch((e: unknown) => live && setError(explain(e, onSignedOut)));
    return () => {
      live = false;
    };
  }, [step, addresses, tries, changing, onStatus, onSignedOut]);

  function onLoginClick(event: MouseEvent<HTMLAnchorElement>) {
    if (!loginUrl) return;
    if (openOutside(loginUrl)) event.preventDefault(); // inside Telegram: its own browser
    setError("");
    setLoginBefore(status?.login_expires_at ?? null);
    setWaitingSince(Date.now());
  }

  async function onDeliverHere() {
    if (!picked) return;
    setBusy(true);
    setError("");
    try {
      onStatus(await chooseSwiggyAddress(picked));
      setChanging(false);
      setAddresses(null);
    } catch (e) {
      setError(explain(e, onSignedOut));
    } finally {
      setBusy(false);
    }
  }

  function retry() {
    setError("");
    setAddresses(null);
    setTries((n) => n + 1);
  }

  const title = {
    loading: "Swiggy",
    login: relogin ? "Log in to Swiggy again" : "Connect Swiggy",
    waiting: "Log in on Swiggy",
    address: "Where should Swiggy deliver?",
    done: "Swiggy is connected",
  }[step];

  const onlyHere = status?.works_only_here && (step === "login" || step === "waiting") && (
    <p className="mt-4 rounded-xl bg-page p-3 text-sm text-hint">
      For now Swiggy accepts this login only in a browser on the computer that runs Pantrio.
    </p>
  );

  const loginLink = (label: string, primary: boolean) =>
    loginUrl ? (
      <a
        href={loginUrl}
        target="_blank"
        rel="noopener noreferrer"
        onClick={onLoginClick}
        className={
          primary
            ? "block rounded-xl bg-accent px-4 py-3 text-center font-semibold text-on-accent"
            : "text-sm font-medium text-link"
        }
      >
        {label}
      </a>
    ) : (
      <button
        type="button"
        disabled
        className="w-full rounded-xl bg-accent px-4 py-3 font-semibold text-on-accent opacity-60"
      >
        Getting Swiggy ready…
      </button>
    );

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 sm:items-center sm:p-6" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="swiggy-title"
        onClick={(event) => event.stopPropagation()}
        className="rise-in flex max-h-[90dvh] w-full max-w-md flex-col rounded-t-3xl bg-card p-6 shadow-2xl sm:rounded-3xl"
      >
        <div className="flex items-start justify-between gap-3">
          <h2 id="swiggy-title" className="font-display text-2xl">
            {title}
          </h2>
          <button type="button" onClick={onClose} aria-label="Close" className="rounded-full px-2 text-2xl leading-none text-hint">
            ×
          </button>
        </div>

        {step === "loading" && <p className="mt-4 text-sm text-hint">Checking Swiggy…</p>}

        {step === "login" && (
          <>
            <p className="mt-3 text-hint">
              Pantrio fills your Swiggy Instamart cart and orders only after you confirm. Log in
              once with your phone number and the OTP Swiggy sends.
            </p>
            {onlyHere}
            <div className="mt-5">{loginLink("Log in to Swiggy", true)}</div>
            {relogin && (
              <button type="button" onClick={() => setRelogin(false)} className="mt-3 w-full text-sm font-medium text-hint">
                Cancel
              </button>
            )}
          </>
        )}

        {step === "waiting" && (
          <>
            <div className="mt-4 flex items-center gap-4">
              <Orb state="thinking" className="size-12 shrink-0" />
              <p>
                Finish logging in on Swiggy's page. This updates by itself when you're done.
              </p>
            </div>
            {onlyHere}
            <div className="mt-5 flex items-center justify-between gap-3">
              {loginLink("Open Swiggy's page again", false)}
              <button type="button" onClick={() => setWaitingSince(null)} className="text-sm font-medium text-hint">
                Cancel
              </button>
            </div>
          </>
        )}

        {step === "address" && (
          <>
            {!addresses && !error && <p className="mt-4 text-sm text-hint">Reading your saved addresses…</p>}
            {addresses && addresses.addresses.length === 0 && (
              <p className="mt-3 text-hint">
                Your Swiggy account has no saved address. Add one in the Swiggy app, then come back
                here.
              </p>
            )}
            {addresses && addresses.addresses.length > 0 && (
              <>
                <ul role="radiogroup" aria-label="Saved addresses" className="-mx-1 mt-4 min-h-0 space-y-2 overflow-y-auto px-1 py-1">
                  {addresses.addresses.map((address) => (
                    <li key={address.id}>
                      <button
                        type="button"
                        role="radio"
                        aria-checked={picked === address.id}
                        onClick={() => setPicked(address.id)}
                        className={`w-full rounded-xl p-3 text-left ring-1 transition ${
                          picked === address.id ? "bg-tint ring-2 ring-accent" : "ring-line hover:bg-page"
                        }`}
                      >
                        <span className="block font-semibold">{address.label ?? "Saved address"}</span>
                        {address.line && <span className="line-clamp-2 text-sm text-hint">{address.line}</span>}
                      </button>
                    </li>
                  ))}
                </ul>
                <div className="mt-5 flex gap-3">
                  <button
                    type="button"
                    onClick={onDeliverHere}
                    disabled={!picked || busy}
                    className="flex-1 rounded-xl bg-accent px-4 py-3 font-semibold text-on-accent disabled:opacity-60"
                  >
                    Deliver here
                  </button>
                  {changing && (
                    <button
                      type="button"
                      onClick={() => setChanging(false)}
                      className="rounded-xl px-4 py-3 font-medium ring-1 ring-line"
                    >
                      Cancel
                    </button>
                  )}
                </div>
              </>
            )}
          </>
        )}

        {step === "done" && status && (
          <>
            <p className="mt-3 flex items-center gap-2">
              <span aria-hidden className="grid size-6 shrink-0 place-items-center rounded-full bg-accent text-sm text-on-accent">
                ✓
              </span>
              <span>
                Orders go to <strong>{status.address_label ?? "your saved address"}</strong>.
              </span>
            </p>
            {status.to_link > 0 && (
              <div className="mt-4 rounded-2xl bg-page p-4">
                <p className="text-sm">
                  {status.to_link === 1
                    ? "1 product from your Swiggy orders isn't matched to a pantry item yet."
                    : `${status.to_link} products from your Swiggy orders aren't matched to pantry items yet.`}{" "}
                  Matching helps Pantrio learn how fast you use things.
                </p>
                <button
                  type="button"
                  onClick={() => onAsk(MATCH_WORDS)}
                  className="mt-3 w-full rounded-xl bg-accent px-4 py-2.5 font-semibold text-on-accent"
                >
                  {status.to_link === 1 ? "Match it with Pantrio" : "Match them with Pantrio"}
                </button>
              </div>
            )}
            <div className="mt-5 flex gap-3">
              <button
                type="button"
                onClick={() => setChanging(true)}
                className="flex-1 rounded-xl px-4 py-3 font-medium ring-1 ring-line"
              >
                Change address
              </button>
              <button type="button" onClick={() => setRelogin(true)} className="rounded-xl px-4 py-3 font-medium text-link">
                Log in again
              </button>
            </div>
          </>
        )}

        {error && (
          <div role="alert" className="mt-4 flex items-center justify-between gap-3 rounded-xl bg-page p-3 text-sm">
            <span className="text-danger">{error}</span>
            {(step === "login" || step === "address") && (
              <button type="button" onClick={retry} className="shrink-0 font-medium text-link">
                Try again
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

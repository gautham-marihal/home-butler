import { useEffect, useRef, useState } from "react";

import type { StoreKey, StoreStatus } from "../lib/types";
import { ChevronDownIcon } from "./Icons";

// The store menu in the header: one button for the store orders go to (Swiggy or Zepto),
// and a menu to switch, connect or manage each one. The dot is green when the chosen store
// is connected with an address, red while something is still to do.

const STORE_NAMES: Record<StoreKey, string> = { swiggy: "Swiggy", zepto: "Zepto" };
const ORDER: StoreKey[] = ["swiggy", "zepto"];

function ready(status: StoreStatus | null) {
  return Boolean(status?.connected && status.address_chosen);
}

function statusLine(status: StoreStatus | null) {
  if (!status) return "Checking…";
  if (!status.connected) return "Not connected";
  if (!status.address_chosen) return "Choose an address";
  return `Delivering to ${status.address_label ?? "your address"}`;
}

export default function StorePicker({
  chosen,
  statuses,
  onChoose,
  onManage,
}: {
  chosen: StoreKey;
  statuses: Record<StoreKey, StoreStatus | null>;
  onChoose: (store: StoreKey) => Promise<void>;
  onManage: (store: StoreKey) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);

  const status = statuses[chosen];
  const name = STORE_NAMES[chosen];
  const where = status?.address_label ?? "your address";
  const summary = ready(status) ? `${name} · Delivering to ${where}` : `${name} · ${statusLine(status)}`;

  // Closes on a click outside or Escape (focus goes back to the button)
  useEffect(() => {
    if (!open) return;
    const onDown = (event: PointerEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      toggle.current?.focus();
    };
    document.addEventListener("pointerdown", onDown);
    window.addEventListener("keydown", onKey);
    box.current?.querySelector<HTMLElement>('[aria-checked="true"]')?.focus();
    return () => {
      document.removeEventListener("pointerdown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  async function choose(store: StoreKey) {
    setError("");
    if (store !== chosen) {
      setBusy(true);
      try {
        await onChoose(store);
      } catch (e) {
        setError(e instanceof Error ? e.message : "That did not work. Try again.");
        return;
      } finally {
        setBusy(false);
      }
    }
    setOpen(false);
    if (!ready(statuses[store])) onManage(store); // finish setting it up
  }

  function manage(store: StoreKey) {
    setOpen(false);
    onManage(store);
  }

  return (
    <div ref={box} className="relative shrink-0">
      <button
        ref={toggle}
        type="button"
        onClick={() => setOpen((now) => !now)}
        aria-expanded={open}
        aria-haspopup="true"
        aria-label={`Order from ${summary}`}
        className="flex h-9 items-center gap-1.5 rounded-full bg-card px-3 text-sm font-semibold shadow-lift ring-1 ring-line transition hover:ring-accent max-[359px]:gap-1 max-[359px]:px-2"
      >
        <span aria-hidden className={`size-2 rounded-full ${ready(status) ? "bg-accent ring-4 ring-tint" : "bg-danger"}`} />
        <span aria-hidden>{name}</span>
        <span aria-hidden className="hidden max-w-56 truncate font-normal text-hint lg:inline">
          · {ready(status) ? `Delivering to ${where}` : statusLine(status)}
        </span>
        <ChevronDownIcon className={`size-4 text-hint transition max-[359px]:size-3.5 ${open ? "rotate-180" : ""}`} />
      </button>

      {/* On a phone the menu spans the screen under the header; from sm it hangs from the button */}
      {open && (
        <div className="rise-in fixed inset-x-3 top-16 z-40 rounded-2xl bg-card p-2 shadow-2xl ring-1 ring-line sm:absolute sm:inset-x-auto sm:top-auto sm:right-0 sm:mt-2 sm:w-80">
          <p id="store-menu-title" className="px-2 pt-1 pb-2 text-xs font-semibold tracking-wide text-hint uppercase">
            Order from
          </p>
          <div role="radiogroup" aria-labelledby="store-menu-title" className="space-y-1">
            {ORDER.map((store) => {
              const storeStatus = statuses[store];
              return (
                <div
                  key={store}
                  className={`flex items-center gap-2 rounded-xl p-1 ${store === chosen ? "bg-tint" : ""}`}
                >
                  <button
                    type="button"
                    role="radio"
                    aria-checked={store === chosen}
                    disabled={busy}
                    onClick={() => choose(store)}
                    className="flex min-w-0 flex-1 items-center gap-3 rounded-lg p-2 text-left transition hover:bg-page disabled:opacity-60"
                  >
                    <span
                      aria-hidden
                      className={`grid size-4 shrink-0 place-items-center rounded-full ring-2 ${
                        store === chosen ? "ring-accent" : "ring-line"
                      }`}
                    >
                      {store === chosen && <span className="size-2 rounded-full bg-accent" />}
                    </span>
                    <span className="min-w-0">
                      <span className="block font-semibold">{STORE_NAMES[store]}</span>
                      <span className="block text-sm text-hint">{statusLine(storeStatus)}</span>
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => manage(store)}
                    aria-label={`${storeStatus?.connected ? "Manage" : "Connect"} ${STORE_NAMES[store]}`}
                    className="shrink-0 rounded-lg px-2.5 py-2 text-sm font-medium text-link hover:bg-page"
                  >
                    {storeStatus?.connected ? "Manage" : "Connect"}
                  </button>
                </div>
              );
            })}
          </div>
          {chosen === "zepto" && (
            <p className="mt-2 rounded-xl bg-page p-3 text-sm text-hint">
              Ordering through Zepto is being built and comes next. Until then, Pantrio can't place
              Zepto orders.
            </p>
          )}
          {error && (
            <p role="alert" className="mt-2 px-2 text-sm text-danger">
              {error}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

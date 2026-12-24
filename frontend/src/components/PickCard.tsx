import type { ReactNode } from "react";

import { rupees } from "../lib/money";
import type { Pick } from "../lib/types";
import Thumb from "./Thumb";

// One Swiggy product for one thing asked about: its photo, name, pack and price, and Add.
// Things at home or already on the week's list are greyed with a tag ("Add anyway" stays).
// `lit` when the assistant's answer points at it.

const TAGS: Record<string, string> = { at_home: "At home", on_list: "On your list" };

function Check() {
  return (
    <svg viewBox="0 0 24 24" className="size-3.5" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M5 12l5 5 9-10" />
    </svg>
  );
}

function Tag({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-page px-2.5 py-1 text-xs font-semibold text-ink/80">
      {children}
    </span>
  );
}

export default function PickCard({
  pick,
  lit,
  busy,
  onAdd,
  onRemove,
}: {
  pick: Pick;
  lit: boolean;
  busy: boolean;
  onAdd: (pick: Pick) => void;
  onRemove: (pick: Pick) => void;
}) {
  const inPantry = pick.state === "at_home" || pick.state === "on_list";
  const added = pick.status === "added";
  const buyable = pick.name !== null && pick.in_stock;
  const greyed = (inPantry && pick.status === "suggested") || pick.state === "not_found";
  const price = pick.price_paise !== null ? pick.price_paise * pick.quantity : null;
  const was = pick.mrp_paise !== null && pick.price_paise !== null && pick.mrp_paise > pick.price_paise
    ? pick.mrp_paise * pick.quantity
    : null;

  const detail = [pick.size, pick.quantity > 1 ? `${pick.quantity} packs` : null].filter(Boolean).join(" · ");

  let action: ReactNode = null;
  if (pick.status === "ordered") {
    action = <Tag><Check />Ordered</Tag>;
  } else if (added) {
    action = (
      <button
        type="button"
        onClick={() => onRemove(pick)}
        disabled={busy}
        aria-pressed="true"
        aria-label={`Remove ${pick.wanted} from the list`}
        className="inline-flex min-h-9 items-center gap-1 rounded-full bg-accent px-3.5 text-sm font-semibold text-on-accent disabled:opacity-60"
      >
        <Check />
        Added
      </button>
    );
  } else if (pick.state === "not_found") {
    action = <Tag>Not on Swiggy</Tag>;
  } else if (!pick.in_stock) {
    action = <Tag>Out of stock</Tag>;
  } else if (inPantry) {
    action = (
      <button
        type="button"
        onClick={() => onAdd(pick)}
        disabled={busy}
        aria-label={`Add ${pick.wanted} anyway`}
        className="min-h-9 rounded-full px-1 text-sm font-semibold text-link disabled:opacity-60"
      >
        Add anyway
      </button>
    );
  } else if (buyable) {
    action = (
      <button
        type="button"
        onClick={() => onAdd(pick)}
        disabled={busy}
        aria-pressed="false"
        aria-label={`Add ${pick.wanted}`}
        className="min-h-9 rounded-full bg-tint px-4 text-sm font-semibold text-link transition hover:brightness-95 disabled:opacity-60"
      >
        Add
      </button>
    );
  }

  return (
    <li
      className={`relative flex flex-col gap-2 rounded-2xl p-2.5 transition duration-300 ${
        greyed ? "bg-card/60" : "bg-card"
      } ${lit ? "-translate-y-0.5 shadow-md ring-2 ring-accent" : "shadow-sm ring-1 ring-line"}`}
    >
      <Thumb
        key={pick.image_url ?? "none"}
        src={pick.image_url}
        name={pick.wanted}
        className={`aspect-[4/3] w-full rounded-xl text-4xl ${greyed ? "opacity-70" : ""}`}
      />
      {inPantry && pick.status === "suggested" && (
        <span className="absolute top-4 left-4">
          <Tag><Check />{TAGS[pick.state]}</Tag>
        </span>
      )}
      <div className="min-w-0">
        <p className="truncate text-[11px] font-semibold tracking-wider text-hint uppercase">{pick.wanted}</p>
        <p className="line-clamp-2 text-[15px] leading-snug font-medium" title={pick.name ?? undefined}>
          {pick.name ?? pick.wanted}
        </p>
        <p className="truncate text-sm text-hint">
          {inPantry && pick.status === "suggested" ? pick.note : detail || pick.note}
        </p>
      </div>
      <div className="mt-auto flex min-h-9 items-center justify-between gap-2">
        <p className="text-sm tabular-nums">
          {price !== null && pick.state !== "not_found" && <span className="font-semibold">{rupees(price)}</span>}
          {was !== null && <span className="ml-1.5 text-xs text-hint line-through">{rupees(was)}</span>}
        </p>
        {action}
      </div>
    </li>
  );
}

import type { ReactNode } from "react";

import { itemKey } from "../lib/listdiff";
import { rupees } from "../lib/money";
import type { Pick } from "../lib/types";
import { CheckIcon, PlusIcon } from "./Icons";
import Stepper from "./Stepper";
import Thumb from "./Thumb";

// One store product for one thing asked about: its photo, name, pack and price, and Add.
// Once added, Add becomes − packs + (at one pack, − takes it off the list).
// Things at home or already on the week's list are greyed with a tag ("Add anyway" stays).
// A saffron chip shows the saving when the store's price is under the MRP.
// `lit` when the assistant's answer points at it.

const TAGS: Record<string, string> = { at_home: "At home", on_list: "On your list" };

function Tag({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-page px-2.5 py-1 text-xs font-semibold text-ink/80">
      {children}
    </span>
  );
}

export default function PickCard({
  pick,
  storeName,
  lit,
  busy,
  onAdd,
  onRemove,
  onPacks,
}: {
  pick: Pick;
  storeName: string; // "Swiggy" or "Zepto"
  lit: boolean;
  busy: boolean;
  onAdd: (pick: Pick) => void;
  onRemove: (pick: Pick) => void;
  onPacks: (pick: Pick, packs: number) => void;
}) {
  const inPantry = pick.state === "at_home" || pick.state === "on_list";
  const added = pick.status === "added";
  const buyable = pick.name !== null && pick.in_stock;
  const greyed = (inPantry && pick.status === "suggested") || pick.state === "not_found";
  const price = pick.price_paise !== null ? pick.price_paise * pick.quantity : null;
  const cheaper = pick.mrp_paise !== null && pick.price_paise !== null && pick.mrp_paise > pick.price_paise;
  const was = cheaper ? pick.mrp_paise! * pick.quantity : null;
  const saving = cheaper ? Math.round((1 - pick.price_paise! / pick.mrp_paise!) * 100) : 0;

  // An added pick shows its packs on the stepper
  const packs = pick.quantity > 1 && !added ? `${pick.quantity} packs` : null;
  const detail = [pick.size, packs].filter(Boolean).join(" · ");

  let action: ReactNode = null;
  if (pick.status === "ordered") {
    action = <Tag><CheckIcon />Ordered</Tag>;
  } else if (added) {
    action = (
      <Stepper
        name={pick.wanted}
        count={pick.quantity}
        busy={busy}
        onChange={(n) => onPacks(pick, n)}
        onRemove={() => onRemove(pick)}
      />
    );
  } else if (pick.state === "not_found") {
    action = <Tag>Not on {storeName}</Tag>;
  } else if (!pick.in_stock) {
    action = <Tag>Sold out</Tag>;
  } else if (inPantry) {
    action = (
      <button
        type="button"
        onClick={() => onAdd(pick)}
        disabled={busy}
        aria-label={`Add ${pick.wanted} anyway`}
        className="min-h-9 rounded-full px-2 text-sm font-semibold text-link underline-offset-4 hover:underline disabled:opacity-60"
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
        className="inline-flex min-h-9 items-center gap-1.5 rounded-full bg-tint px-4 text-sm font-semibold text-link transition hover:brightness-95 active:scale-95 disabled:opacity-60"
      >
        <PlusIcon />
        Add
      </button>
    );
  }

  return (
    <li
      className={`card-lift relative flex flex-col gap-2.5 rounded-[20px] p-2 duration-300 ${
        greyed ? "bg-card/60" : "bg-card"
      } ${lit ? "-translate-y-0.5 shadow-lift-high ring-2 ring-accent" : "shadow-lift ring-1 ring-line"}`}
    >
      <Thumb
        key={pick.image_url ?? "none"}
        src={pick.image_url}
        name={pick.wanted}
        className={`aspect-[4/3] w-full rounded-[14px] text-4xl ${
          greyed ? "[&:not(:has(img))]:opacity-60 [&>img]:opacity-45 [&>img]:grayscale" : ""
        }`}
      />
      {inPantry && pick.status === "suggested" && (
        <span className="absolute top-3.5 left-3.5">
          <Tag><CheckIcon />{TAGS[pick.state]}</Tag>
        </span>
      )}
      {saving > 0 && !greyed && (
        <span className="absolute top-3.5 right-3.5 rounded-full bg-save-bg px-2 py-0.5 text-xs font-semibold text-save-ink money">
          <span aria-hidden="true">−{saving}%</span>
          <span className="sr-only">{saving}% off</span>
        </span>
      )}
      <div className="min-w-0 px-1">
        {/* What was asked for, unless it is the product's own name (a brand's range) */}
        {(pick.name === null || itemKey(pick.wanted) !== itemKey(pick.name)) && (
          <p className="truncate text-[11px] font-semibold tracking-[0.08em] text-hint uppercase">{pick.wanted}</p>
        )}
        <p className="mt-0.5 line-clamp-2 text-[15px] leading-snug font-medium" title={pick.name ?? undefined}>
          {pick.name ?? pick.wanted}
        </p>
        <p className="mt-0.5 truncate text-sm text-hint">
          {inPantry && pick.status === "suggested" ? pick.note : detail || pick.note}
        </p>
      </div>
      <div className="mt-auto flex min-h-9 flex-wrap items-center justify-between gap-x-2 gap-y-1 pl-1">
        <p className="money flex flex-col text-[15px] leading-tight">
          {price !== null && pick.state !== "not_found" && <span className="font-semibold">{rupees(price)}</span>}
          {was !== null && <span className="text-xs text-hint line-through">{rupees(was)}</span>}
        </p>
        {action}
      </div>
    </li>
  );
}

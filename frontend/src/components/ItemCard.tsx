import type { Change } from "../lib/listdiff";
import { rupees } from "../lib/money";
import type { Line } from "../lib/types";
import Thumb from "./Thumb";

// One item of the list: what, how much, and (for a Swiggy cart) the price.
// `lit` when the assistant names it; a tag when the last turn added or changed it.
// A Swiggy pick the household added shows its photo and can be taken off the list.

export default function ItemCard({
  line,
  category,
  change,
  lit,
  busy = false,
  onRemove,
}: {
  line: Line;
  category: string;
  change?: Change;
  lit: boolean;
  busy?: boolean;
  onRemove?: (pickId: number) => void;
}) {
  const pickId = line.pick_id ?? null;
  return (
    <li
      className={`relative flex flex-col gap-2 rounded-2xl bg-card p-2.5 transition duration-300 sm:flex-row sm:items-center sm:gap-3 sm:p-3 ${
        lit ? "-translate-y-0.5 shadow-md ring-2 ring-accent" : "shadow-sm ring-1 ring-line"
      }`}
    >
      <Thumb
        key={line.image_url ?? "none"}
        src={line.image_url}
        name={line.name}
        category={category}
        className="size-9 shrink-0 rounded-xl text-xl sm:size-11 sm:text-2xl"
      />
      <div className="min-w-0 flex-1">
        <p className="leading-tight font-medium break-words">{line.name}</p>
        {line.detail && <p className="truncate text-sm text-hint">{line.detail}</p>}
        {pickId !== null && onRemove && (
          <button
            type="button"
            onClick={() => onRemove(pickId)}
            disabled={busy}
            aria-label={`Take ${line.name} off the list`}
            className="mt-0.5 text-xs font-medium text-hint underline-offset-2 hover:text-ink hover:underline disabled:opacity-60"
          >
            Remove
          </button>
        )}
      </div>
      <div className="absolute top-2.5 right-3 text-right sm:static sm:shrink-0">
        {line.quantity !== null && (
          <p className="text-sm font-semibold tabular-nums">× {line.quantity}</p>
        )}
        {line.price_paise !== null && (
          <p className="text-sm text-hint tabular-nums">{rupees(line.price_paise)}</p>
        )}
      </div>
      {change && (
        <span className="rise-in absolute -top-2 left-2.5 rounded-full sm:right-3 sm:left-auto bg-accent px-2 py-0.5 text-[11px] font-semibold text-on-accent">
          {change === "new" ? "New" : "Updated"}
        </span>
      )}
    </li>
  );
}

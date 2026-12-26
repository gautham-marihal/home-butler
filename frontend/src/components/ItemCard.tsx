import type { Change } from "../lib/listdiff";
import { rupees } from "../lib/money";
import type { Line } from "../lib/types";
import Stepper from "./Stepper";
import Thumb from "./Thumb";

// One item of the list: what, how much, and (for a store cart) the price.
// `lit` when the assistant names it; a tag when the last turn added or changed it.
// A store pick the household added shows its photo and − packs + (at one, − takes it off).
// Plan items show the packs the plan worked out.

export default function ItemCard({
  line,
  category,
  change,
  lit,
  busy = false,
  onRemove,
  onPacks,
}: {
  line: Line;
  category: string;
  change?: Change;
  lit: boolean;
  busy?: boolean;
  onRemove?: (pickId: number) => void;
  onPacks?: (pickId: number, packs: number) => void;
}) {
  const pickId = line.pick_id ?? null;
  const stepper = pickId !== null && onRemove && onPacks && line.quantity !== null;
  return (
    <li
      className={`card-lift relative flex flex-col gap-2 rounded-[18px] bg-card p-2.5 sm:flex-row sm:items-center sm:gap-3 sm:p-3 ${
        lit ? "-translate-y-0.5 shadow-lift-high ring-2 ring-accent" : "shadow-lift ring-1 ring-line"
      }`}
    >
      <Thumb
        key={line.image_url ?? "none"}
        src={line.image_url}
        name={line.name}
        category={category}
        className="size-10 shrink-0 rounded-xl text-xl sm:size-12 sm:text-2xl"
      />
      <div className="min-w-0 flex-1">
        <p className="leading-tight font-medium break-words">{line.name}</p>
        {line.detail && <p className="truncate text-sm text-hint">{line.detail}</p>}
        {pickId !== null && onRemove && !stepper && (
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
      {stepper ? (
        <div className="flex items-center justify-between gap-2 sm:shrink-0 sm:flex-col sm:items-end sm:gap-1">
          <Stepper
            name={line.name}
            count={line.quantity!}
            busy={busy}
            size="sm"
            onChange={(n) => onPacks!(pickId!, n)}
            onRemove={() => onRemove!(pickId!)}
          />
          {line.price_paise !== null && <p className="money text-sm text-hint">{rupees(line.price_paise)}</p>}
        </div>
      ) : (
        <div className="absolute top-2.5 right-3 text-right sm:static sm:shrink-0">
          {line.quantity !== null && <p className="money text-sm font-semibold">× {line.quantity}</p>}
          {line.price_paise !== null && <p className="money text-sm text-hint">{rupees(line.price_paise)}</p>}
        </div>
      )}
      {change && (
        <span className="rise-in absolute -top-2 left-2.5 rounded-full sm:right-3 sm:left-auto bg-accent px-2 py-0.5 text-[11px] font-semibold text-on-accent">
          {change === "new" ? "New" : "Updated"}
        </span>
      )}
    </li>
  );
}

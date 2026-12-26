import { againstLastWeek, rupees } from "../lib/money";
import type { ShoppingList } from "../lib/types";
import MicButton, { type MicState } from "./MicButton";
import Waveform from "./Waveform";

// The bar along the bottom: the money on the left, the mic on the sound wave in the
// middle, and the next step (order, or review the proposed order) on the right

export default function Dock({
  list,
  mic,
  analyser,
  waveMoving,
  onMic,
  next,
  onReview,
  onOrder,
}: {
  list: ShoppingList | null;
  mic: MicState;
  analyser: AnalyserNode | null;
  waveMoving: boolean;
  onMic: () => void;
  next: "order" | "review" | "payment"; // order this list, review a proposed order, or pay
  onReview: () => void;
  onOrder: () => void;
}) {
  const count = (list?.groups ?? []).reduce((sum, group) => sum + group.lines.length, 0);
  const cartTotal = list?.source === "cart" ? list.total_paise : null;

  return (
    <footer className="relative shrink-0 border-t border-line bg-card/75 backdrop-blur-xl">
      <Waveform analyser={analyser} moving={waveMoving} />
      <div className="relative mx-auto grid h-24 max-w-7xl grid-cols-[1fr_auto_1fr] items-center gap-3 px-4 sm:h-28 lg:px-8">
        <div className="min-w-0">
          {list && count === 0 && (
            <>
              <p className="truncate text-xs text-hint sm:text-sm">Spent this week</p>
              <p className="money truncate font-display text-lg font-medium sm:text-xl">{rupees(list.this_week_paise)}</p>
            </>
          )}
          {list && count > 0 && (
            <>
              <p className="money truncate font-display text-xl font-medium sm:text-2xl">
                {cartTotal !== null ? rupees(cartTotal) : `${count} ${count === 1 ? "item" : "items"}`}
                {cartTotal !== null && list.fees_extra && <span className="text-sm text-hint"> + fees</span>}
                {cartTotal === null && <span className="hidden sm:inline"> on your list</span>}
              </p>
              <p className="money truncate text-xs text-hint sm:text-sm">
                <span className="hidden sm:inline">Spent this week {rupees(list.this_week_paise)} · </span>
                {againstLastWeek(list.this_week_paise, list.last_week_paise)}
              </p>
            </>
          )}
        </div>

        <MicButton state={mic} onClick={onMic} />

        <div className="flex justify-end">
          {next !== "order" ? (
            <button
              type="button"
              onClick={onReview}
              className="h-12 rounded-full bg-accent px-6 font-semibold text-on-accent shadow-lift-high transition hover:brightness-110 active:scale-95"
            >
              {next === "review" ? "Review order" : "Finish payment"}
            </button>
          ) : (
            count > 0 && <button
              type="button"
              onClick={onOrder}
              aria-label="Order this list"
              disabled={count === 0 || mic !== "idle"}
              className="h-12 rounded-full bg-ink px-6 font-semibold text-card shadow-lift-high transition hover:opacity-90 active:scale-95 disabled:opacity-40"
            >
              <span className="sm:hidden" aria-hidden="true">Order</span>
              <span className="hidden sm:inline" aria-hidden="true">Order this list</span>
            </button>
          )}
        </div>
      </div>
    </footer>
  );
}

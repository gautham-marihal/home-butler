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
    <footer className="relative shrink-0 border-t border-line bg-card/70 backdrop-blur">
      <Waveform analyser={analyser} moving={waveMoving} />
      <div className="relative mx-auto grid h-24 max-w-7xl grid-cols-[1fr_auto_1fr] items-center gap-3 px-4 lg:px-8">
        <div className="min-w-0">
          {list && count === 0 && (
            <p className="truncate text-xs text-hint">Spent this week {rupees(list.this_week_paise)}</p>
          )}
          {list && count > 0 && (
            <>
              <p className="truncate text-lg font-semibold tabular-nums">
                {cartTotal !== null ? rupees(cartTotal) : `${count} ${count === 1 ? "item" : "items"}`}
              </p>
              <p className="truncate text-xs text-hint">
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
              className="rounded-full bg-accent px-5 py-3 font-semibold text-on-accent shadow-sm"
            >
              {next === "review" ? "Review order" : "Finish payment"}
            </button>
          ) : (
            count > 0 && <button
              type="button"
              onClick={onOrder}
              aria-label="Order this list"
              disabled={count === 0 || mic !== "idle"}
              className="rounded-full bg-ink px-5 py-3 font-semibold text-card shadow-sm disabled:opacity-40"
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

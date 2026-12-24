import { itemKey } from "../lib/listdiff";
import type { Board, Pick } from "../lib/types";
import PickCard from "./PickCard";

// The Swiggy products for what was asked ("White sauce pasta"): one card per thing, the
// ones at home marked, and Add all for the rest. Closing it goes back to the list.

export default function PickBoard({
  board,
  lit,
  busy,
  onAdd,
  onRemove,
  onAddAll,
  onClose,
}: {
  board: Board;
  lit: string | null;
  busy: boolean;
  onAdd: (pick: Pick) => void;
  onRemove: (pick: Pick) => void;
  onAddAll: () => void;
  onClose: () => void;
}) {
  const picks = board.picks;
  const have = picks.filter((p) => p.state === "at_home" || p.state === "on_list").length;
  const toAdd = picks.filter(
    (p) => p.state === "to_buy" && p.status === "suggested" && p.in_stock && p.name !== null,
  ).length;
  const added = picks.filter((p) => p.status !== "suggested").length;

  const counts = [
    have > 0 ? `${have} at home or listed` : null,
    added > 0 ? `${added} added` : null,
  ].filter(Boolean);

  return (
    <section aria-labelledby="board-title" className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2 pb-3">
        <div className="min-w-0">
          <h2 id="board-title" className="font-display text-2xl leading-tight">
            {board.title}
          </h2>
          <p className="text-sm text-hint">
            {picks.length} {picks.length === 1 ? "item" : "items"}
            {counts.length > 0 && ` · ${counts.join(" · ")}`}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {toAdd > 0 && (
            <button
              type="button"
              onClick={onAddAll}
              disabled={busy}
              className="min-h-11 rounded-full bg-accent px-5 text-sm font-semibold text-on-accent shadow-sm disabled:opacity-60"
            >
              Add all {toAdd}
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="Close these products"
            title="Close these products"
            className="grid size-11 place-items-center rounded-full text-hint ring-1 ring-line hover:text-ink disabled:opacity-60"
          >
            <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
      </div>

      <div className="-mx-1 min-h-0 flex-1 overflow-y-auto px-1 pt-2 pb-4">
        <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3 sm:gap-3 xl:grid-cols-4">
          {picks.map((pick) => (
            <PickCard
              key={pick.id}
              pick={pick}
              lit={lit === itemKey(pick.wanted)}
              busy={busy}
              onAdd={onAdd}
              onRemove={onRemove}
            />
          ))}
        </ul>
      </div>
    </section>
  );
}

import { itemKey } from "../lib/listdiff";
import { rupees } from "../lib/money";
import type { Board, Pick } from "../lib/types";
import { CloseIcon, PlusIcon } from "./Icons";
import PickCard from "./PickCard";

// The store's products for what was asked ("White sauce pasta"): one card per thing, the
// ones at home marked, and Add all for the rest. A thin bar shows how many of the ones
// to buy are on the list so far. A brand's range ("magnum") is chosen card by card: no Add
// all and no bar. Closing it goes back to the list.

export default function PickBoard({
  board,
  lit,
  busy,
  onAdd,
  onRemove,
  onPacks,
  onAddAll,
  onClose,
}: {
  board: Board;
  lit: string | null;
  busy: boolean;
  onAdd: (pick: Pick) => void;
  onRemove: (pick: Pick) => void;
  onPacks: (pick: Pick, packs: number) => void;
  onAddAll: () => void;
  onClose: () => void;
}) {
  const picks = board.picks;
  const have = picks.filter((p) => p.state === "at_home" || p.state === "on_list").length;
  const soldOut = picks.filter((p) => p.state !== "not_found" && p.name !== null && !p.in_stock).length;
  const missing = picks.filter((p) => p.state === "not_found").length;
  const toAdd = picks.filter(
    (p) => p.state === "to_buy" && p.status === "suggested" && p.in_stock && p.name !== null,
  ).length;
  const onList = picks.filter((p) => p.status !== "suggested");
  const goal = onList.length + toAdd;
  const soFar = onList.reduce((sum, p) => sum + (p.price_paise ?? 0) * p.quantity, 0);

  const meta = [
    board.range
      ? `${picks.length} ${picks.length === 1 ? "choice" : "choices"}`
      : `${picks.length} ${picks.length === 1 ? "thing" : "things"}`,
    board.range && onList.length > 0 ? `${onList.length} on your list` : null,
    have > 0 ? `${have} already covered` : null,
    soldOut > 0 ? `${soldOut} sold out` : null,
    missing > 0 ? `${missing} not on ${board.store_name}` : null,
  ].filter(Boolean);

  return (
    <section aria-labelledby="board-title" className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-3 pb-3">
        <div className="min-w-0">
          <h2 id="board-title" className="title text-3xl sm:text-[44px]">
            {board.title}
          </h2>
          <p className="mt-1.5 text-sm text-hint">{meta.join(" · ")}</p>
        </div>
        <div className="flex items-center gap-2">
          {toAdd > 0 && !board.range && (
            <button
              type="button"
              onClick={onAddAll}
              disabled={busy}
              className="inline-flex min-h-11 items-center gap-2 rounded-full bg-accent px-5 text-sm font-semibold text-on-accent shadow-lift-high transition hover:brightness-110 active:scale-95 disabled:opacity-60"
            >
              <PlusIcon className="size-4" />
              Add all {toAdd}
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="Close these products"
            title="Close these products"
            className="grid size-11 place-items-center rounded-full bg-card text-hint shadow-lift ring-1 ring-line transition hover:text-ink disabled:opacity-60"
          >
            <CloseIcon />
          </button>
        </div>
      </div>

      {goal > 0 && !board.range && (
        <div className="flex items-center gap-3 pb-2">
          <div aria-hidden="true" className="h-1 max-w-56 flex-1 overflow-hidden rounded-full bg-track">
            <div
              className="h-full rounded-full bg-accent transition-[width] duration-500"
              style={{ width: `${Math.round((onList.length / goal) * 100)}%` }}
            />
          </div>
          <p className="money shrink-0 text-sm text-hint">
            <span className="font-semibold text-ink">{onList.length} of {goal}</span> on your list
            {soFar > 0 && ` · ${rupees(soFar)} so far`}
          </p>
        </div>
      )}

      <div className="-mx-2 min-h-0 flex-1 overflow-y-auto px-2 pt-2 pb-6">
        <ul className="stagger grid grid-cols-2 gap-2.5 sm:grid-cols-3 sm:gap-4 xl:grid-cols-4">
          {picks.map((pick) => (
            <PickCard
              key={pick.id}
              pick={pick}
              storeName={board.store_name}
              lit={lit === itemKey(pick.wanted)}
              busy={busy}
              onAdd={onAdd}
              onRemove={onRemove}
              onPacks={onPacks}
            />
          ))}
        </ul>
      </div>
    </section>
  );
}

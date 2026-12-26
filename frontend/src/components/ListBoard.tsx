import { itemKey, type Change } from "../lib/listdiff";
import type { ShoppingList } from "../lib/types";
import ItemCard from "./ItemCard";

// The finished list on one board, grouped by category: one pick per item, no search results

export default function ListBoard({
  list,
  changes,
  lit,
  busy = false,
  onRemove,
  onPacks,
}: {
  list: ShoppingList;
  changes: Record<string, Change>;
  lit: string | null;
  busy?: boolean;
  onRemove?: (pickId: number) => void; // take an added store pick off the list
  onPacks?: (pickId: number, packs: number) => void; // packs of an added store pick
}) {
  const count = list.groups.reduce((sum, group) => sum + group.lines.length, 0);
  return (
    <section aria-labelledby="list-title" className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 pb-3">
        <h2 id="list-title" className="title text-3xl sm:text-[44px]">
          {list.source === "cart" ? `Your ${list.cart_store_name ?? "store"} cart` : "This week's list"}
        </h2>
        <p className="money text-sm text-hint">
          {count} {count === 1 ? "item" : "items"}
        </p>
      </div>
      {list.note && <p className="pb-3 text-sm text-hint">{list.note}</p>}

      <div className="-mx-2 min-h-0 flex-1 space-y-6 overflow-y-auto px-2 pt-2 pb-6">
        {list.groups.map((group) => (
          <div key={group.category}>
            <h3 className="mb-2.5 text-[11px] font-semibold tracking-[0.08em] text-hint uppercase">
              {group.category}
            </h3>
            <ul className="stagger grid grid-cols-2 gap-2.5 sm:gap-3 xl:grid-cols-3">
              {group.lines.map((line, index) => (
                <ItemCard
                  key={`${line.name}|${line.detail}|${index}`}
                  line={line}
                  category={group.category}
                  change={changes[itemKey(line.name)]}
                  lit={lit === itemKey(line.name)}
                  busy={busy}
                  onRemove={onRemove}
                  onPacks={onPacks}
                />
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}

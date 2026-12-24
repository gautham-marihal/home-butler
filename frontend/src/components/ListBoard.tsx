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
}: {
  list: ShoppingList;
  changes: Record<string, Change>;
  lit: string | null;
  busy?: boolean;
  onRemove?: (pickId: number) => void; // take an added Swiggy pick off the list
}) {
  const count = list.groups.reduce((sum, group) => sum + group.lines.length, 0);
  return (
    <section aria-labelledby="list-title" className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-baseline justify-between gap-3 pb-3">
        <h2 id="list-title" className="font-display text-2xl">
          {list.source === "cart" ? "Your Swiggy cart" : "This week's list"}
        </h2>
        <p className="text-sm text-hint">
          {count} {count === 1 ? "item" : "items"}
        </p>
      </div>
      {list.note && <p className="pb-3 text-sm text-hint">{list.note}</p>}

      <div className="-mx-1 min-h-0 flex-1 space-y-5 overflow-y-auto px-1 pt-2 pb-4">
        {list.groups.map((group) => (
          <div key={group.category}>
            <h3 className="mb-2 text-xs font-semibold tracking-wider text-hint uppercase">
              {group.category}
            </h3>
            <ul className="grid grid-cols-2 gap-2 sm:gap-3 xl:grid-cols-3">
              {group.lines.map((line, index) => (
                <ItemCard
                  key={`${line.name}|${line.detail}|${index}`}
                  line={line}
                  category={group.category}
                  change={changes[itemKey(line.name)]}
                  lit={lit === itemKey(line.name)}
                  busy={busy}
                  onRemove={onRemove}
                />
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}

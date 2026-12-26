import { useState } from "react";

import { itemKey } from "../lib/listdiff";
import type { Dish, DishPhoto as Photo } from "../lib/types";
import DishPhoto, { PhotoCredit } from "./DishPhoto";
import { CheckIcon, PlusIcon } from "./Icons";

// One dish idea: its photo (with the kind and time on it, and the photo's credit), the
// name, how many ingredients are at home, Recipe, and Add to plan (or In plan, which takes
// it off again). `lit` when the assistant's answer points at it.

function Chip({ children }: { children: React.ReactNode }) {
  return (
    <span className="rounded-full bg-card/90 px-2.5 py-1 text-xs font-semibold text-ink shadow-sm backdrop-blur">
      {children}
    </span>
  );
}

export default function DishCard({
  dish,
  lit,
  busy,
  onRecipe,
  onPlan,
}: {
  dish: Dish;
  lit: boolean;
  busy: boolean;
  onRecipe: (dish: Dish) => void;
  onPlan: (dish: Dish, planned: boolean) => void;
}) {
  const [photo, setPhoto] = useState<Photo | null>(dish.photo);
  const planned = dish.status === "planned";
  const share = dish.total > 0 ? Math.round((dish.at_home / dish.total) * 100) : 0;

  return (
    <li
      data-key={itemKey(dish.name)}
      className={`card-lift flex flex-col overflow-hidden rounded-[20px] bg-card duration-300 ${
        lit ? "-translate-y-0.5 shadow-lift-high ring-2 ring-accent" : "shadow-lift ring-1 ring-line"
      }`}
    >
      <DishPhoto dish={dish} onPhoto={setPhoto} className="aspect-[4/3] w-full">
        <span className="absolute top-2.5 left-2.5 flex flex-wrap gap-1.5">
          {dish.kind && <Chip>{dish.kind}</Chip>}
          {dish.minutes && <Chip>{dish.minutes} min</Chip>}
        </span>
        {photo && (
          <PhotoCredit
            photo={photo}
            className="absolute right-2 bottom-2 max-w-[calc(100%-1rem)] truncate rounded-full bg-black/55 px-2 py-0.5 text-[11px] text-white"
          />
        )}
      </DishPhoto>

      <div className="flex flex-1 flex-col gap-2 p-3 sm:p-3.5">
        <h3 className="title text-xl leading-tight">{dish.name}</h3>
        <div className="flex items-center gap-2">
          <div aria-hidden="true" className="h-1.5 flex-1 overflow-hidden rounded-full bg-track">
            <div className="h-full rounded-full bg-accent" style={{ width: `${share}%` }} />
          </div>
          <p className="shrink-0 text-xs font-semibold text-hint">
            {dish.at_home} of {dish.total} at home
          </p>
        </div>
        <div className="mt-auto flex flex-wrap items-center justify-between gap-2 pt-1">
          <button
            type="button"
            onClick={() => onRecipe(dish)}
            aria-label={`Recipe for ${dish.name}`}
            className="min-h-9 rounded-full px-1 text-sm font-semibold text-link underline-offset-4 hover:underline"
          >
            Recipe
          </button>
          <button
            type="button"
            onClick={() => onPlan(dish, !planned)}
            disabled={busy}
            aria-pressed={planned}
            aria-label={planned ? `${dish.name} is in your plan: take it off` : `Add ${dish.name} to your plan`}
            className={`inline-flex min-h-9 items-center gap-1.5 rounded-full px-4 text-sm font-semibold transition active:scale-95 disabled:opacity-60 ${
              planned ? "bg-accent text-on-accent" : "bg-tint text-link hover:brightness-95"
            }`}
          >
            {planned ? <CheckIcon /> : <PlusIcon />}
            {planned ? "In plan" : "Add to plan"}
          </button>
        </div>
      </div>
    </li>
  );
}

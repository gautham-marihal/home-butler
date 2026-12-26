import { useState } from "react";

import { itemKey } from "../lib/listdiff";
import { applyFilters, dayLabel, FILTERS, peopleLabel, planSummary } from "../lib/meals";
import type { Dish, DishBoard as Board } from "../lib/types";
import DishCard from "./DishCard";
import { CartIcon, CloseIcon } from "./Icons";

// Dish ideas for a meal or a party ("Snacks for your party"): filters, the party plan
// (the dishes chosen, what they need to buy, and one button to put it all in the cart),
// and a card per dish. On a phone the plan sits in a bar at the bottom.
// Nothing is ordered here: the button puts the missing things on the list for the cart.

export default function DishBoard({
  board,
  storeName,
  lit,
  busy,
  note,
  onRecipe,
  onPlan,
  onAddMissing,
  onClose,
}: {
  board: Board;
  storeName: string; // the store orders go to, e.g. "Zepto"
  lit: string | null;
  busy: boolean;
  note: string; // what the last Add did, e.g. "Added 5 things to your Zepto cart"
  onRecipe: (dish: Dish) => void;
  onPlan: (dish: Dish, planned: boolean) => void;
  onAddMissing: (dishes: Dish[]) => void;
  onClose: () => void;
}) {
  const [chosen, setChosen] = useState<string[]>([]);
  const shown = applyFilters(board.dishes, chosen);
  const plan = planSummary(board.dishes);
  const eyebrow = [dayLabel(board.day), board.meal ? capital(board.meal) : null].filter(Boolean).join(" · ");

  const toggle = (id: string) =>
    setChosen((now) => (now.includes(id) ? now.filter((x) => x !== id) : [...now, id]));

  const addButton = (compact: boolean) =>
    plan.toBuy > 0 ? (
      <button
        type="button"
        onClick={() => onAddMissing(plan.planned)}
        disabled={busy}
        className="inline-flex min-h-11 shrink-0 items-center gap-2 rounded-full bg-accent px-5 text-sm font-semibold text-on-accent shadow-lift-high transition hover:brightness-110 active:scale-95 disabled:opacity-60"
      >
        <CartIcon className="size-4" />
        {compact ? `Add to ${storeName} cart` : `Add ${plan.toBuy} to ${storeName} cart`}
      </button>
    ) : null;

  return (
    <section aria-labelledby="dishes-title" className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-start justify-between gap-3 pb-3">
        <div className="min-w-0">
          <p className="text-xs font-semibold tracking-[0.08em] text-link uppercase">{eyebrow}</p>
          <h2 id="dishes-title" className="title mt-1 text-3xl sm:text-[44px]">
            {board.title}
          </h2>
          <p className="mt-1.5 text-sm text-hint">
            {peopleLabel(board.people, board.household_people)} · every recipe scaled to everyone · pick as many as
            you like
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          disabled={busy}
          aria-label="Close these ideas"
          title="Close these ideas (planned dishes stay in Meals)"
          className="grid size-11 shrink-0 place-items-center rounded-full bg-card text-hint shadow-lift ring-1 ring-line transition hover:text-ink disabled:opacity-60"
        >
          <CloseIcon />
        </button>
      </div>

      <div role="group" aria-label="Show only" className="-mx-1 flex shrink-0 gap-2 overflow-x-auto px-1 pb-3">
        {FILTERS.map((filter) => {
          const on = chosen.includes(filter.id);
          return (
            <button
              key={filter.id}
              type="button"
              aria-pressed={on}
              onClick={() => toggle(filter.id)}
              className={`shrink-0 rounded-full px-3.5 py-1.5 text-sm font-semibold ring-1 transition ${
                on ? "bg-ink text-card ring-ink" : "bg-card text-ink ring-line hover:ring-ink/40"
              }`}
            >
              {filter.label}
            </button>
          );
        })}
      </div>

      {plan.planned.length > 0 && (
        <div className="mb-3 hidden shrink-0 flex-wrap items-center gap-x-4 gap-y-2 rounded-[20px] bg-tint p-3 pl-4 sm:flex">
          <p className="text-sm font-semibold">Your plan</p>
          <ul className="flex min-w-0 flex-1 flex-wrap gap-1.5">
            {plan.planned.map((dish) => (
              <li key={dish.id} className="inline-flex items-center gap-1 rounded-full bg-card py-1 pr-1 pl-3 text-sm shadow-sm">
                {dish.name}
                <button
                  type="button"
                  onClick={() => onPlan(dish, false)}
                  disabled={busy}
                  aria-label={`Take ${dish.name} off the plan`}
                  className="grid size-6 place-items-center rounded-full text-hint hover:bg-track hover:text-ink disabled:opacity-60"
                >
                  <CloseIcon className="size-3.5" />
                </button>
              </li>
            ))}
          </ul>
          <p className="text-sm text-hint">
            {plan.toBuy > 0 ? `${plan.toBuy} to buy · ` : "Everything is at home · "}
            {plan.atHome} already at home
          </p>
          {addButton(false)}
        </div>
      )}

      {note && (
        <p role="status" className="mb-3 shrink-0 rounded-2xl bg-card px-4 py-2.5 text-sm shadow-lift ring-1 ring-line">
          {note}
        </p>
      )}

      <div className="-mx-2 min-h-0 flex-1 overflow-y-auto px-2 pt-1 pb-6">
        {shown.length > 0 ? (
          <ul className="stagger grid grid-cols-2 gap-2.5 sm:grid-cols-2 sm:gap-4 xl:grid-cols-3">
            {shown.map((dish) => (
              <DishCard
                key={dish.id}
                dish={dish}
                lit={lit === itemKey(dish.name)}
                busy={busy}
                onRecipe={onRecipe}
                onPlan={onPlan}
              />
            ))}
          </ul>
        ) : (
          <p className="rounded-2xl border border-dashed border-line p-6 text-center text-sm text-hint">
            None of these ideas fits. Clear a filter, or ask Pantrio for other dishes.
          </p>
        )}
        <p className="mt-4 text-xs text-hint">Recipes are written by Pantrio's AI. Check them before you cook.</p>
      </div>

      {plan.planned.length > 0 && (
        <div className="-mx-3 flex shrink-0 items-center justify-between gap-3 border-t border-line bg-card px-4 py-2.5 sm:hidden">
          <p className="text-sm">
            <span className="font-semibold">
              {plan.planned.length} {plan.planned.length === 1 ? "dish" : "dishes"}
            </span>
            <span className="text-hint"> · {plan.toBuy > 0 ? `${plan.toBuy} to buy` : "all at home"}</span>
          </p>
          {addButton(true)}
        </div>
      )}
    </section>
  );
}

function capital(word: string) {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

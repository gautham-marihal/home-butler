import { useEffect, useState } from "react";

import { dayLabel, peopleLabel } from "../lib/meals";
import type { Dish, DishPhoto as Photo } from "../lib/types";
import DishPhoto, { PhotoCredit } from "./DishPhoto";
import { CartIcon, CheckIcon, MinusIcon, PlusIcon } from "./Icons";

// A dish's recipe: the photo and its credit, how many people it is for (− and + scale
// every amount), each ingredient marked at home or to buy, the method, and the plan and
// cart buttons. Recipes are written by Pantrio's AI, and the sheet says so.

const MAX_PEOPLE = 50; // the backend's limit (MAX_PEOPLE in meals/dishes.py)

const STATES: Record<string, string> = { at_home: "At home", buy: "Buy", staple: "Usually at home" };

export default function RecipeSheet({
  dish,
  householdPeople,
  storeName,
  busy,
  error,
  onPeople,
  onPlan,
  onAddMissing,
  onClose,
}: {
  dish: Dish;
  householdPeople: number;
  storeName: string;
  busy: boolean;
  error: string;
  onPeople: (people: number) => void;
  onPlan: (planned: boolean) => void;
  onAddMissing: () => void;
  onClose: () => void;
}) {
  const [photo, setPhoto] = useState<Photo | null>(dish.photo);
  const cooked = dish.status === "cooked";
  const planned = dish.status === "planned";
  const time = [dish.minutes ? `${dish.minutes} min cooking` : null, dish.time_note].filter(Boolean).join(" · ");
  const eyebrow = [dish.kind, ...dish.tags].filter(Boolean).join(" · ");

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 backdrop-blur-sm sm:items-center sm:p-6" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="recipe-title"
        onClick={(event) => event.stopPropagation()}
        className="rise-in flex max-h-[92dvh] w-full max-w-3xl flex-col overflow-hidden rounded-t-[28px] bg-card shadow-2xl sm:rounded-[28px]"
      >
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="relative">
            <DishPhoto dish={dish} onPhoto={setPhoto} className="aspect-[16/7] w-full" />
            <button
              type="button"
              onClick={onClose}
              autoFocus
              aria-label="Close the recipe"
              className="absolute top-3 right-3 grid size-10 place-items-center rounded-full bg-card/90 text-2xl leading-none text-ink shadow-lift"
            >
              ×
            </button>
          </div>
          {photo && <PhotoCredit photo={photo} className="block px-6 pt-2 text-xs text-hint sm:px-8" />}

          <div className="px-6 pt-4 pb-6 sm:px-8">
            {eyebrow && <p className="text-xs font-semibold tracking-[0.08em] text-link uppercase">{eyebrow}</p>}
            <div className="mt-1 flex flex-wrap items-end justify-between gap-4">
              <div className="min-w-0">
                <h2 id="recipe-title" className="title text-[34px] leading-tight">
                  {dish.name}
                </h2>
                {time && <p className="mt-1 text-sm text-hint">{time}</p>}
              </div>
              <div className="flex items-center gap-3 rounded-2xl bg-page px-4 py-2.5">
                <div className="text-sm leading-tight">
                  <p className="text-hint">Makes enough for</p>
                  <p className="font-semibold">{peopleLabel(dish.people, householdPeople)}</p>
                </div>
                <div role="group" aria-label="People" className="inline-flex items-center rounded-full bg-card ring-1 ring-line">
                  <button
                    type="button"
                    onClick={() => onPeople(dish.people - 1)}
                    disabled={busy || cooked || dish.people <= 1}
                    aria-label="One person fewer"
                    className="grid size-9 place-items-center rounded-full transition hover:bg-track disabled:opacity-40"
                  >
                    <MinusIcon />
                  </button>
                  <span aria-live="polite" className="money min-w-20 text-center text-sm font-semibold">
                    {dish.people} {dish.people === 1 ? "person" : "people"}
                  </span>
                  <button
                    type="button"
                    onClick={() => onPeople(dish.people + 1)}
                    disabled={busy || cooked || dish.people >= MAX_PEOPLE}
                    aria-label="One person more"
                    className="grid size-9 place-items-center rounded-full transition hover:bg-track disabled:opacity-40"
                  >
                    <PlusIcon />
                  </button>
                </div>
              </div>
            </div>

            <div className="mt-6 grid gap-8 md:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
              <section aria-labelledby="ingredients-title">
                <div className="flex items-baseline justify-between gap-3 border-b border-line pb-2">
                  <h3 id="ingredients-title" className="title text-xl">
                    Ingredients
                  </h3>
                  <p className="text-xs font-semibold text-hint">
                    {dish.at_home} of {dish.total} at home
                  </p>
                </div>
                <ul className="divide-y divide-line">
                  {dish.ingredients.map((ingredient) => (
                    <li key={ingredient.name} className="py-2.5">
                      <p className="flex justify-between gap-3 text-[15px]">
                        <span>{ingredient.name}</span>
                        <span className="money shrink-0 text-hint">{ingredient.text}</span>
                      </p>
                      <p
                        className={`mt-0.5 text-xs font-semibold ${
                          ingredient.state === "buy" ? "text-save-ink" : "text-link"
                        }`}
                      >
                        {STATES[ingredient.state]}
                        {ingredient.state === "buy" && ingredient.note ? ` · ${ingredient.note.toLowerCase()}` : ""}
                      </p>
                    </li>
                  ))}
                </ul>
                <p className="mt-2 text-xs text-hint">
                  Amounts change with the number of people. Packs are worked out from what {storeName} sells when you
                  add them.
                </p>
              </section>

              <section aria-labelledby="method-title">
                <h3 id="method-title" className="title border-b border-line pb-2 text-xl">
                  Method
                </h3>
                <ol className="mt-3 space-y-3">
                  {dish.steps.map((step, index) => (
                    <li key={index} className="flex gap-3 text-[15px] leading-relaxed">
                      <span aria-hidden="true" className="grid size-6 shrink-0 place-items-center rounded-full bg-tint text-xs font-semibold text-link">
                        {index + 1}
                      </span>
                      <span>{step}</span>
                    </li>
                  ))}
                </ol>
                <p className="mt-4 rounded-2xl bg-page px-4 py-3 text-xs text-hint">
                  Written by Pantrio's AI. Check amounts and timings before you cook.
                </p>
              </section>
            </div>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-line px-6 py-4 sm:px-8">
          <p className="text-sm text-hint">
            {cooked ? "Cooked" : planned ? `In your plan · ${dayLabel(dish.day)}` : "Not in your plan yet"}
          </p>
          {!cooked && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => onPlan(!planned)}
                disabled={busy}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-full px-4 text-sm font-semibold text-link ring-1 ring-line transition hover:bg-tint disabled:opacity-60"
              >
                {planned ? "Take off the plan" : <><CheckIcon />Add to plan</>}
              </button>
              {dish.to_buy > 0 && (
                <button
                  type="button"
                  onClick={onAddMissing}
                  disabled={busy}
                  className="inline-flex min-h-11 items-center gap-2 rounded-full bg-accent px-5 text-sm font-semibold text-on-accent shadow-lift-high transition hover:brightness-110 active:scale-95 disabled:opacity-60"
                >
                  <CartIcon className="size-4" />
                  Add {dish.to_buy} missing to {storeName} cart
                </button>
              )}
            </div>
          )}
          {error && (
            <p role="alert" className="w-full text-sm text-danger">
              {error}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

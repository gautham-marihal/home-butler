import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import DishPhoto from "../components/DishPhoto";
import RecipeSheet from "../components/RecipeSheet";
import {
  addDishIngredients,
  explain,
  getMeals,
  markCooked,
  setDishPeople,
  undoCooked,
  unplanDish,
} from "../lib/api";
import { addedNote, dayLabel, peopleLabel, timeLabel } from "../lib/meals";
import type { AddMissing, Dish, FoodPlan, MealsAnswer } from "../lib/types";

// The food plan: dishes planned (grouped by day and occasion) and the ones cooked lately.
// "Cooked" asks first: it lists what comes off the pantry (amounts can be changed), and
// Undo puts it back. New dishes come from the assistant, so "Plan a meal" asks it.

type Group = { key: string; day: string | null; title: string; dishes: Dish[] };

function groupsOf(planned: Dish[]) {
  const groups: Group[] = [];
  for (const dish of planned) {
    const key = `${dish.day ?? ""}|${dish.title}`;
    const found = groups.find((group) => group.key === key);
    if (found) found.dishes.push(dish);
    else groups.push({ key, day: dish.day, title: dish.title, dishes: [dish] });
  }
  return groups;
}

function cookedDay(cookedAt: string | null) {
  if (!cookedAt) return "";
  const at = new Date(cookedAt);
  const day = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, "0")}-${String(at.getDate()).padStart(2, "0")}`;
  return dayLabel(day);
}

export default function Meals({
  onSignedOut,
  onAsk,
}: {
  onSignedOut: () => void;
  onAsk: (text: string) => void; // words for the assistant (on the Shop page)
}) {
  const [plan, setPlan] = useState<FoodPlan | null>(null);
  const [storeName, setStoreName] = useState("");
  const [recipeId, setRecipeId] = useState<number | null>(null);
  const [cooking, setCooking] = useState<Dish | null>(null);
  const [amounts, setAmounts] = useState<Record<string, string> | null>(null); // while changing
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const cookedCard = useRef<HTMLFormElement | null>(null);

  const fail = useCallback((e: unknown) => setError(explain(e, onSignedOut)), [onSignedOut]);

  const show = useCallback((answer: MealsAnswer) => {
    setPlan(answer.meals);
    setStoreName(answer.list.store_name);
  }, []);

  useEffect(() => {
    getMeals().then(show).catch(fail);
  }, [show, fail]);

  // On a phone the question sits under the plan: bring it into view
  useEffect(() => {
    if (cooking) cookedCard.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }, [cooking]);

  async function change(run: () => Promise<MealsAnswer>) {
    setError("");
    setBusy(true);
    try {
      const answer = await run();
      show(answer);
      return answer;
    } catch (e) {
      fail(e);
      return null;
    } finally {
      setBusy(false);
    }
  }

  const askCooked = (dish: Dish) => {
    setCooking(dish);
    setAmounts(null);
    setNote("");
  };

  async function confirmCooked(event: FormEvent) {
    event.preventDefault();
    if (!cooking) return;
    const used: { name: string; amount: number; unit: string }[] = [];
    for (const ingredient of cooking.ingredients) {
      const given = amounts?.[ingredient.name];
      if (!ingredient.take_off || given === undefined || given.trim() === "") continue;
      const amount = Number(given);
      if (amount !== ingredient.take_off.amount) {
        used.push({ name: ingredient.name, amount, unit: ingredient.take_off.unit });
      }
    }
    const answer = await change(() => markCooked(cooking.id, used));
    if (answer) {
      setCooking(null);
      setAmounts(null);
    }
  }

  async function addMissing(dish: Dish) {
    const answer = await change(() => addDishIngredients([dish.id]));
    if (answer) setNote(addedNote(answer as AddMissing, storeName));
  }

  const all = plan ? [...plan.planned, ...plan.cooked] : [];
  const recipe = all.find((dish) => dish.id === recipeId) ?? null;
  const household = plan?.household_people ?? 0;

  if (!plan) {
    return <p className="p-6 text-center text-sm text-hint">{error || "Loading your food plan…"}</p>;
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto grid max-w-7xl gap-8 px-4 py-6 lg:grid-cols-[minmax(0,1fr)_380px] lg:px-8">
        <section aria-labelledby="meals-title" className="min-w-0">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div>
              <h1 id="meals-title" className="title text-3xl sm:text-[44px]">
                Your food plan
              </h1>
              <p className="mt-1.5 max-w-xl text-sm text-hint">
                What you're cooking next and what you've cooked. Marking a dish cooked takes its ingredients off what's
                at home.
              </p>
            </div>
            <button
              type="button"
              onClick={() => onAsk("Help me plan a meal")}
              className="min-h-11 rounded-full bg-accent px-5 text-sm font-semibold text-on-accent shadow-lift-high transition hover:brightness-110 active:scale-95"
            >
              Plan a meal
            </button>
          </div>

          {(error || note) && (
            <p role={error ? "alert" : "status"} className={`mt-4 text-sm ${error ? "text-danger" : "text-ink"}`}>
              {error || note}
            </p>
          )}

          {plan.planned.length === 0 ? (
            <div className="mt-6 rounded-3xl border border-dashed border-line p-8 text-center">
              <p className="title text-2xl">Nothing planned yet</p>
              <p className="mt-1.5 text-sm text-hint">
                Tell Pantrio what's coming up, like “5 people are coming on Saturday, I need snacks”.
              </p>
            </div>
          ) : (
            <div className="mt-6 space-y-6">
              {groupsOf(plan.planned).map((group) => (
                <section key={group.key} aria-label={`${dayLabel(group.day)} · ${group.title}`} className="rounded-3xl bg-card p-4 shadow-lift ring-1 ring-line sm:p-5">
                  <div className="flex flex-wrap items-baseline justify-between gap-2 pb-2">
                    <h2 className="title text-2xl">
                      {dayLabel(group.day)} · {group.title}
                    </h2>
                    <p className="text-sm text-hint">{peopleLabel(group.dishes[0].people, household)}</p>
                  </div>
                  <ul className="divide-y divide-line">
                    {group.dishes.map((dish) => (
                      <li key={dish.id} className="flex flex-wrap items-center gap-3 py-3">
                        <DishPhoto dish={dish} className="size-16 shrink-0 rounded-2xl" />
                        <div className="min-w-44 flex-1">
                          <p className="font-semibold">{dish.name}</p>
                          <p className="text-sm text-hint">
                            {dish.people} {dish.people === 1 ? "person" : "people"}
                            {timeLabel(dish) ? ` · ${timeLabel(dish)}` : ""}
                          </p>
                          <p
                            className={`mt-1 inline-block rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                              dish.to_buy > 0 ? "bg-save-bg text-save-ink" : "bg-tint text-link"
                            }`}
                          >
                            {dish.to_buy > 0 ? `${dish.to_buy} to buy` : "Everything is at home"}
                          </p>
                        </div>
                        <div className="ml-auto flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => setRecipeId(dish.id)}
                            aria-label={`Recipe for ${dish.name}`}
                            className="min-h-9 rounded-full px-3 text-sm font-semibold text-link underline-offset-4 hover:underline"
                          >
                            Recipe
                          </button>
                          <button
                            type="button"
                            onClick={() => askCooked(dish)}
                            disabled={busy}
                            aria-label={`Mark ${dish.name} as cooked`}
                            className="min-h-9 rounded-full px-4 text-sm font-semibold ring-1 ring-line transition hover:bg-tint disabled:opacity-60"
                          >
                            Cooked
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                  <button
                    type="button"
                    onClick={() =>
                      onAsk(`Suggest another dish for ${group.title}${group.day ? ` on ${dayLabel(group.day)}` : ""}`)
                    }
                    className="mt-1 min-h-9 text-sm font-semibold text-link underline-offset-4 hover:underline"
                  >
                    + Add a dish to {group.day ? dayLabel(group.day) : group.title}
                  </button>
                </section>
              ))}
            </div>
          )}
        </section>

        <aside className="space-y-6">
          {cooking && (
            <form
              ref={cookedCard}
              onSubmit={confirmCooked}
              aria-labelledby="cooked-title"
              className="rise-in rounded-3xl bg-card p-5 shadow-lift-high ring-2 ring-accent"
            >
              <h2 id="cooked-title" className="title text-2xl">
                Cooked {cooking.name.toLowerCase()}?
              </h2>
              <CookedList dish={cooking} amounts={amounts} onAmounts={setAmounts} />
              <div className="mt-4 flex flex-wrap gap-2">
                <button
                  type="submit"
                  disabled={busy}
                  className="min-h-11 rounded-full bg-accent px-5 text-sm font-semibold text-on-accent transition hover:brightness-110 disabled:opacity-60"
                >
                  Yes, cooked
                </button>
                {amounts === null && cooking.ingredients.some((i) => i.take_off) ? (
                  <button
                    type="button"
                    onClick={() => setAmounts({})}
                    className="min-h-11 rounded-full px-4 text-sm font-semibold text-link ring-1 ring-line hover:bg-tint"
                  >
                    Change amounts
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => setCooking(null)}
                  className="min-h-11 rounded-full px-4 text-sm font-semibold text-hint hover:text-ink"
                >
                  Not yet
                </button>
              </div>
            </form>
          )}

          <section aria-labelledby="cooked-list-title" className="rounded-3xl bg-card p-5 shadow-lift ring-1 ring-line">
            <h2 id="cooked-list-title" className="title text-2xl">
              Cooked
            </h2>
            {plan.cooked.length === 0 ? (
              <p className="mt-2 text-sm text-hint">Dishes you mark as cooked show here, with what came off.</p>
            ) : (
              <ul className="mt-2 divide-y divide-line">
                {plan.cooked.map((dish) => (
                  <li key={dish.id} className="flex items-start justify-between gap-3 py-3">
                    <div className="min-w-0">
                      <p className="font-semibold">
                        {dish.name} <span className="font-normal text-hint">{cookedDay(dish.cooked_at)}</span>
                      </p>
                      <p className="text-sm text-hint">
                        {dish.people} {dish.people === 1 ? "person" : "people"} ·{" "}
                        {dish.used && dish.used.length > 0
                          ? `took off ${dish.used.map((u) => `${u.name.toLowerCase()} ${u.text.replace(" ", "\u00a0")}`).join(", ")}`
                          : "nothing tracked was taken off"}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void change(() => undoCooked(dish.id))}
                      disabled={busy}
                      aria-label={`Undo: ${dish.name} not cooked`}
                      className="min-h-9 shrink-0 rounded-full px-3 text-sm font-semibold text-link ring-1 ring-line hover:bg-tint disabled:opacity-60"
                    >
                      Undo
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>

      {recipe && (
        <RecipeSheet
          dish={recipe}
          householdPeople={household}
          storeName={storeName}
          busy={busy}
          error={error}
          onPeople={(people) => void change(() => setDishPeople(recipe.id, people))}
          onPlan={(planned) => {
            if (!planned) {
              setRecipeId(null);
              void change(() => unplanDish(recipe.id));
            }
          }}
          onAddMissing={() => void addMissing(recipe)}
          onClose={() => setRecipeId(null)}
        />
      )}
    </div>
  );
}

// What "Cooked" takes off: each tracked ingredient (an amount box when changing), then
// what stays (staples) and what Pantrio does not track
function CookedList({
  dish,
  amounts,
  onAmounts,
}: {
  dish: Dish;
  amounts: Record<string, string> | null;
  onAmounts: (amounts: Record<string, string>) => void;
}) {
  const tracked = dish.ingredients.filter((i) => i.take_off);
  const staples = dish.ingredients.filter((i) => i.state === "staple");
  const untracked = dish.ingredients.filter((i) => !i.take_off && i.state !== "staple");
  return (
    <>
      <p className="mt-1 text-sm text-hint">
        {tracked.length > 0
          ? "Pantrio takes these off what's at home. Change any amount you used differently."
          : "Pantrio does not track these ingredients yet, so nothing comes off."}
      </p>
      {tracked.length > 0 && (
        <ul className="mt-3 divide-y divide-line">
          {tracked.map((ingredient) => (
            <li key={ingredient.name} className="flex items-center justify-between gap-3 py-2 text-[15px]">
              <span>{ingredient.name}</span>
              {amounts === null ? (
                <span className="money text-hint">{ingredient.take_off!.text}</span>
              ) : (
                <span className="flex items-center gap-1.5 text-sm text-hint">
                  <input
                    aria-label={`${ingredient.name} used, in ${ingredient.take_off!.unit}`}
                    type="number"
                    min={0}
                    step="any"
                    inputMode="decimal"
                    defaultValue={Math.round(ingredient.take_off!.amount * 10) / 10}
                    onChange={(event) => onAmounts({ ...amounts, [ingredient.name]: event.target.value })}
                    className="money w-20 rounded-lg bg-page px-2 py-1 text-right text-ink ring-1 ring-line focus:ring-2 focus:ring-accent focus:outline-none"
                  />
                  <span aria-hidden="true">{ingredient.take_off!.unit}</span>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {staples.length > 0 && <p className="mt-2 text-xs text-hint">Spices, salt and oil: kept as they are.</p>}
      {untracked.length > 0 && (
        <p className="mt-1 text-xs text-hint">Not tracked, so not taken off: {untracked.map((i) => i.name).join(", ")}.</p>
      )}
    </>
  );
}

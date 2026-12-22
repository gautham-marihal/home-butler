import { useEffect, useState } from "react";

import SpendChart from "../components/SpendChart";
import { explain, getDashboard } from "../lib/api";
import { rupees } from "../lib/money";
import { byDaysLeft, RUNNING_LOW_DAYS, weekLabel } from "../lib/spending";
import type { Dashboard } from "../lib/types";

// The dashboard: this week's spending, the weekly chart, what is left at home, and
// the latest purchases

const SOURCES: Record<string, string> = { swiggy: "Swiggy", bill: "Shop bill", manual: "Added by hand" };

export default function Spending({ onSignedOut }: { onSignedOut: () => void }) {
  const [board, setBoard] = useState<Dashboard | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    getDashboard()
      .then(setBoard)
      .catch((e) => setError(explain(e, onSignedOut)));
  }, [onSignedOut]);

  if (error) {
    return (
      <p role="alert" className="m-6 rounded-xl bg-card p-3 text-sm text-danger">
        {error}
      </p>
    );
  }
  if (!board) return <p className="p-6 text-center text-sm text-hint">Loading…</p>;

  const thisWeek = board.weeks[0];
  return (
    <div className="h-full overflow-y-auto">
    <div className="mx-auto grid max-w-7xl gap-4 px-4 py-4 lg:grid-cols-2 lg:gap-6 lg:px-8 lg:py-6">
      <div className="space-y-4 lg:space-y-6">
      <section className="rounded-2xl bg-card p-5 shadow-sm">
        <p className="text-sm text-hint">Spent this week</p>
        <p className="mt-1 font-display text-4xl tabular-nums">{rupees(thisWeek?.total_paise ?? 0)}</p>
        {board.budget_paise !== null && (
          <p className={`mt-1 text-sm ${thisWeek?.over_budget ? "text-danger" : "text-hint"}`}>
            {thisWeek?.over_budget ? "⚠ Over the " : "Within the "}
            {rupees(board.budget_paise)} weekly budget
          </p>
        )}
      </section>

      <SpendChart weeks={board.weeks} budget={board.budget_paise} />
      </div>

      <div className="space-y-4 lg:space-y-6">
      <section className="rounded-2xl bg-card p-5 shadow-sm" aria-labelledby="pantry-title">
        <h2 id="pantry-title" className="font-semibold">
          At home
        </h2>
        {board.pantry_note && <p className="mt-1 text-sm text-hint">{board.pantry_note}</p>}
        <ul className="mt-2 divide-y divide-line">
          {byDaysLeft(board.pantry).map((row) => {
            const low = row.days_left !== null && row.days_left <= RUNNING_LOW_DAYS;
            return (
              <li key={row.name} className="flex items-center justify-between gap-3 py-2">
                <div className="min-w-0">
                  <p className="truncate font-medium">{row.name}</p>
                  <p className="text-sm text-hint">
                    {row.category}
                    {row.stock && ` · ${row.stock}`}
                  </p>
                </div>
                <p className={`shrink-0 text-sm tabular-nums ${low ? "font-medium text-danger" : "text-hint"}`}>
                  {row.days_left !== null
                    ? `${low ? "⚠ " : ""}${row.days_left} ${row.days_left === 1 ? "day" : "days"} left`
                    : row.needs_info
                      ? "Tell me more"
                      : "—"}
                </p>
              </li>
            );
          })}
        </ul>
        {board.pantry.length === 0 && !board.pantry_note && (
          <p className="mt-1 text-sm text-hint">No items yet. Tell the bot what you have at home.</p>
        )}
      </section>

      <section className="rounded-2xl bg-card p-5 shadow-sm" aria-labelledby="bought-title">
        <h2 id="bought-title" className="font-semibold">
          Recent purchases
        </h2>
        {board.purchases.length === 0 ? (
          <p className="mt-1 text-sm text-hint">Nothing in the last 30 days.</p>
        ) : (
          <ul className="mt-2 divide-y divide-line">
            {board.purchases.map((purchase, index) => (
              <li key={`${purchase.bought_on}-${index}`} className="flex justify-between gap-3 py-2">
                <div>
                  <p className="font-medium">{purchase.store || SOURCES[purchase.source] || purchase.source}</p>
                  <p className="text-sm text-hint">
                    {weekLabel(purchase.bought_on)} · {purchase.lines}{" "}
                    {purchase.lines === 1 ? "item" : "items"}
                  </p>
                </div>
                <p className="tabular-nums">{rupees(purchase.total_paise)}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
      </div>
    </div>
    </div>
  );
}

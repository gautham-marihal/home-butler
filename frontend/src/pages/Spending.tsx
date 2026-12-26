import { useEffect, useState } from "react";

import { AlertIcon, BagIcon } from "../components/Icons";
import SpendChart from "../components/SpendChart";
import { explain, getDashboard } from "../lib/api";
import { againstLastWeek, rupees } from "../lib/money";
import { budgetLine, byDaysLeft, RUNNING_LOW_DAYS, weekLabel } from "../lib/spending";
import type { Dashboard } from "../lib/types";

// The dashboard: this week's spending against last week and the budget, the weekly
// chart, what is left at home (with a meter each), and the latest purchases

const SOURCES: Record<string, string> = { swiggy: "Swiggy", bill: "Shop bill", manual: "Added by hand" };

const CARD = "rounded-3xl bg-card p-5 shadow-lift ring-1 ring-line sm:p-7";

function Arrow({ down }: { down: boolean }) {
  return (
    <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={down ? "M12 5v14M6 13l6 6 6-6" : "M12 19V5M6 11l6-6 6 6"} />
    </svg>
  );
}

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
      <p role="alert" className="m-6 rounded-2xl bg-card p-4 text-sm text-danger shadow-lift">
        {error}
      </p>
    );
  }
  if (!board) return <p className="p-6 text-center text-sm text-hint">Loading…</p>;

  const thisWeek = board.weeks[0];
  const lastWeek = board.weeks[1];
  const spent = thisWeek?.total_paise ?? 0;
  const budget = budgetLine(spent, board.budget_paise);
  const pantry = byDaysLeft(board.pantry);
  const longest = Math.max(0, ...pantry.map((row) => row.days_left ?? 0));

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex max-w-7xl flex-col gap-4 px-4 py-4 sm:gap-6 lg:px-8 lg:py-6">
        <h1 className="title text-3xl sm:text-[44px]">Spending</h1>

        <div className="grid gap-4 sm:gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
          <section className={`${CARD} flex flex-col gap-6`} aria-labelledby="week-title">
            <div>
              <h2 id="week-title" className="text-sm font-semibold text-hint">
                Spent this week
              </h2>
              <p className="title money mt-2 text-5xl sm:text-[64px]">{rupees(spent)}</p>
              {lastWeek && (
                <p
                  className={`mt-3 flex items-center gap-1.5 text-sm font-medium ${
                    spent <= lastWeek.total_paise ? "text-link" : "text-hint"
                  }`}
                >
                  {spent !== lastWeek.total_paise && <Arrow down={spent < lastWeek.total_paise} />}
                  {againstLastWeek(spent, lastWeek.total_paise)}
                </p>
              )}
            </div>
            {budget && (
              <div className="mt-auto">
                <div className="money flex justify-between gap-3 text-sm">
                  <span className="text-hint">Weekly budget {rupees(budget.budget)}</span>
                  <span className={`flex items-center gap-1 font-semibold ${budget.over ? "text-danger" : ""}`}>
                    {budget.over && <AlertIcon />}
                    {budget.over ? `${rupees(budget.gap)} over` : `${rupees(budget.gap)} left`}
                  </span>
                </div>
                <div aria-hidden="true" className="mt-2 h-2 overflow-hidden rounded-full bg-track">
                  <div
                    className={`h-full rounded-full ${budget.over ? "bg-danger" : "bg-accent"}`}
                    style={{ width: `${budget.share}%` }}
                  />
                </div>
              </div>
            )}
          </section>

          <SpendChart weeks={board.weeks} budget={board.budget_paise} className={CARD} />
        </div>

        <div className="grid gap-4 sm:gap-6 lg:grid-cols-2">
          <section className={CARD} aria-labelledby="pantry-title">
            <h2 id="pantry-title" className="font-semibold">
              What's left at home
            </h2>
            {board.pantry_note && <p className="mt-1 text-sm text-hint">{board.pantry_note}</p>}
            <ul className="mt-4">
              {pantry.map((row) => {
                const low = row.days_left !== null && row.days_left <= RUNNING_LOW_DAYS;
                const share = row.days_left !== null && longest > 0 ? Math.max(4, (row.days_left / longest) * 100) : 0;
                return (
                  <li
                    key={row.name}
                    className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2 border-t border-line py-3 sm:grid-cols-[minmax(0,1fr)_8rem_7rem]"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-[15px] font-medium">{row.name}</p>
                      <p className="truncate text-sm text-hint">
                        {row.category}
                        {row.stock && ` · ${row.stock}`}
                      </p>
                    </div>
                    <div aria-hidden="true" className="col-span-2 row-start-2 h-1.5 overflow-hidden rounded-full bg-track sm:col-span-1 sm:row-start-auto">
                      {share > 0 && (
                        <div
                          className={`h-full rounded-full ${low ? "bg-danger" : "bg-accent"}`}
                          style={{ width: `${share}%` }}
                        />
                      )}
                    </div>
                    <p
                      className={`money flex items-center justify-end gap-1 text-sm whitespace-nowrap ${
                        low ? "font-semibold text-danger" : "text-hint"
                      }`}
                    >
                      {low && <AlertIcon />}
                      {row.days_left !== null
                        ? `${row.days_left} ${row.days_left === 1 ? "day" : "days"} left`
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

          <section className={CARD} aria-labelledby="bought-title">
            <h2 id="bought-title" className="font-semibold">
              Recent purchases
            </h2>
            {board.purchases.length === 0 ? (
              <p className="mt-1 text-sm text-hint">Nothing in the last 30 days.</p>
            ) : (
              <ul className="mt-4">
                {board.purchases.map((purchase, index) => (
                  <li
                    key={`${purchase.bought_on}-${index}`}
                    className="grid grid-cols-[2.75rem_minmax(0,1fr)_auto] items-center gap-3.5 border-t border-line py-3"
                  >
                    <span aria-hidden="true" className="grid size-11 place-items-center rounded-xl bg-page text-hint">
                      <BagIcon />
                    </span>
                    <div className="min-w-0">
                      <p className="truncate text-[15px] font-medium">
                        {purchase.store || SOURCES[purchase.source] || purchase.source}
                      </p>
                      <p className="text-sm text-hint">
                        {weekLabel(purchase.bought_on)} · {purchase.lines}{" "}
                        {purchase.lines === 1 ? "item" : "items"}
                      </p>
                    </div>
                    <p className="money text-[15px] font-semibold">{rupees(purchase.total_paise)}</p>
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

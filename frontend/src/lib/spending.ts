import type { PantryRow, Week } from "./types";

// Shapes the dashboard's numbers for the chart and the pantry list

export type ChartPoint = {
  weekStart: string;
  label: string; // "15 Dec"
  rupees: number;
  over: boolean;
};

const DAY_MONTH = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short" });

export function weekLabel(isoDay: string) {
  const [year, month, day] = isoDay.split("-").map(Number);
  return DAY_MONTH.format(new Date(year, month - 1, day));
}

// The backend sends the newest week first; the chart reads left (oldest) to right
export function chartPoints(weeks: Week[]): ChartPoint[] {
  return [...weeks].reverse().map((week) => ({
    weekStart: week.week_start,
    label: weekLabel(week.week_start),
    rupees: week.total_paise / 100,
    over: week.over_budget,
  }));
}

// Soonest to run out first; items without a figure go last, in name order
export function byDaysLeft(rows: PantryRow[]) {
  return [...rows].sort((a, b) => {
    if (a.days_left === null && b.days_left === null) return a.name.localeCompare(b.name);
    if (a.days_left === null) return 1;
    if (b.days_left === null) return -1;
    return a.days_left - b.days_left;
  });
}

export const RUNNING_LOW_DAYS = 2;

// The budget bar under this week's total: how much is left (or over), and how full the
// bar is (0-100). Nothing when the household has no weekly budget.
export function budgetLine(spentPaise: number, budgetPaise: number | null) {
  if (budgetPaise === null || budgetPaise <= 0) return null;
  const over = spentPaise > budgetPaise;
  return {
    budget: budgetPaise,
    over,
    gap: Math.abs(budgetPaise - spentPaise),
    share: Math.min(100, Math.round((spentPaise / budgetPaise) * 100)),
  };
}

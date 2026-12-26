import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { rupees, shortRupees } from "../lib/money";
import { AlertIcon } from "./Icons";
import { chartPoints, type ChartPoint } from "../lib/spending";
import type { Week } from "../lib/types";

// Weekly spending as columns, with the budget as a dashed line. One series, so no legend;
// this week (the last column) is a shade darker; weeks over budget turn red and say so
// in the tooltip, the note and the table. Chart and Table switch with a small toggle.

function WeekTip({ point, budget }: { point: ChartPoint; budget: number | null }) {
  return (
    <div className="rounded-xl bg-card px-3 py-2 text-sm text-ink shadow-lift-high ring-1 ring-line">
      <p className="font-semibold">Week of {point.label}</p>
      <p className="money">Spent {rupees(point.rupees * 100)}</p>
      {budget !== null && <p className="money text-hint">Budget {rupees(budget)}</p>}
      {point.over && (
        <p className="flex items-center gap-1 font-medium text-danger">
          <AlertIcon />
          Over budget
        </p>
      )}
    </div>
  );
}

export default function SpendChart({
  weeks,
  budget,
  className = "",
}: {
  weeks: Week[];
  budget: number | null;
  className?: string;
}) {
  const [asTable, setAsTable] = useState(false);
  const points = chartPoints(weeks);
  const anyOver = points.some((point) => point.over);
  const tick = { fill: "var(--hint)", fontSize: 12 };

  return (
    <section className={className} aria-labelledby="spend-title">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 id="spend-title" className="font-semibold">
            Spending by week
          </h2>
          {budget !== null && (
            <p className="mt-0.5 flex items-center gap-2 text-xs text-hint">
              <span className="w-5 border-t-[1.5px] border-dashed border-hint" aria-hidden="true" />
              Budget {rupees(budget)}
            </p>
          )}
        </div>
        <div role="group" aria-label="Show as" className="flex shrink-0 gap-0.5 rounded-full bg-track p-1">
          {[false, true].map((table) => (
            <button
              key={String(table)}
              type="button"
              aria-pressed={asTable === table}
              onClick={() => setAsTable(table)}
              className={`rounded-full px-3 py-1 text-sm font-semibold transition ${
                asTable === table ? "bg-card text-ink shadow-lift" : "text-hint hover:text-ink"
              }`}
            >
              {table ? "Table" : "Chart"}
            </button>
          ))}
        </div>
      </div>

      {asTable ? (
        <table className="money mt-5 w-full text-sm">
          <thead className="text-left text-hint">
            <tr>
              <th className="py-1 font-medium">Week of</th>
              <th className="py-1 text-right font-medium">Spent</th>
              <th className="py-1 text-right font-medium">Budget</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {[...points].reverse().map((point) => (
              <tr key={point.weekStart}>
                <td className="py-2">{point.label}</td>
                <td className="py-2 text-right">{rupees(point.rupees * 100)}</td>
                <td className={`py-2 text-right ${point.over ? "font-medium text-danger" : "text-hint"}`}>
                  {budget === null ? (
                    "—"
                  ) : point.over ? (
                    <span className="inline-flex items-center gap-1">
                      <AlertIcon />
                      Over
                    </span>
                  ) : (
                    "Within"
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="mt-5 h-56" role="img" aria-label="Weekly spending chart; choose Table for the numbers">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={points} barCategoryGap="30%" margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--line)" />
              <XAxis dataKey="label" tickLine={false} axisLine={{ stroke: "var(--line)" }} tick={tick} />
              <YAxis width={52} tickLine={false} axisLine={false} tick={tick} tickFormatter={shortRupees} />
              <Tooltip
                cursor={{ fill: "var(--line)", stroke: "none" }}
                content={({ active, payload }) =>
                  active && payload?.length ? (
                    <WeekTip point={payload[0].payload as ChartPoint} budget={budget} />
                  ) : null
                }
              />
              {budget !== null && (
                <ReferenceLine
                  y={budget / 100}
                  ifOverflow="extendDomain"
                  stroke="var(--hint)"
                  strokeWidth={1.5}
                  strokeDasharray="6 4"
                />
              )}
              <Bar dataKey="rupees" maxBarSize={40} radius={[6, 6, 0, 0]} isAnimationActive={false}>
                {points.map((point, index) => (
                  <Cell
                    key={point.weekStart}
                    fill={
                      point.over
                        ? "var(--critical)"
                        : index === points.length - 1
                          ? "var(--series-now)"
                          : "var(--series-1)"
                    }
                  />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}

      {anyOver && !asTable && (
        <p className="mt-3 flex items-center gap-1.5 text-sm text-danger">
          <AlertIcon />
          Red weeks went over the budget.
        </p>
      )}
    </section>
  );
}

import type { FormEvent } from "react";

import { rupees } from "../lib/money";
import { budgetLine } from "../lib/spending";
import type { PantryRow } from "../lib/types";
import { AlertIcon, ArrowDownIcon, PlayIcon, PlusIcon, SendIcon } from "./Icons";
import Orb, { type OrbState } from "./Orb";

// The very first screen of the Shop page (nothing asked, nothing on the list): the
// "kitchen table". Today's date, a greeting for the time of day and one big question
// with the text box on the left; on the right the orb sits on a plate seen from above,
// with what is running low at home (each with Add) and this week's spending around its
// rim. On a phone it all stacks: the plate, the words, then the running-low list.
// Everything around the plate comes from the household's own pantry and spending.

const TODAY = new Intl.DateTimeFormat("en-IN", { weekday: "long", day: "numeric", month: "long" });

// Where the cards sit around the plate on a wide screen, as shares of the plate, so they
// follow it when a short screen makes it smaller (two running-low cards at most)
const SPOTS = ["xl:left-[58%] xl:top-[11%] float-1", "xl:-left-[8%] xl:top-[46%] float-2"];

function timeOfDay(hour: number) {
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}

function daysLeft(days: number) {
  return `${days} ${days === 1 ? "day" : "days"} left`;
}

export default function FirstScreen({
  name,
  orb,
  status,
  note,
  error,
  canReplay,
  onReplay,
  typed,
  onTyped,
  onSend,
  sendDisabled,
  low,
  week,
  onAsk,
}: {
  name: string;
  orb: OrbState;
  status: string; // listening or thinking
  note: string | null; // the list's note, e.g. why nothing is to buy
  error: string;
  canReplay: boolean;
  onReplay: () => void;
  typed: string;
  onTyped: (text: string) => void;
  onSend: (event: FormEvent) => void;
  sendDisabled: boolean;
  low: PantryRow[]; // running low at home, soonest first
  week: { spent: number; budget: number | null } | null; // null until the pantry has loaded
  onAsk: (text: string) => void;
}) {
  const now = new Date();
  const budget = week ? budgetLine(week.spent, week.budget) : null;

  return (
    <div className="mx-auto grid w-full max-w-[1240px] grid-cols-1 items-center gap-8 xl:grid-cols-2 xl:gap-12">
      {/* The plate and the orb: first on a phone, the right-hand column on a wide screen */}
      <div aria-hidden="true" className="relative mx-auto size-32 sm:size-40 xl:col-start-2 xl:row-start-1 xl:size-[min(540px,calc(100dvh-250px))]">
        <span className="absolute inset-0 rounded-full ring-1 ring-line" />
        <span className="plate-spin absolute inset-[11%] rounded-full border border-dashed border-ink/15" />
        <span className="absolute inset-[22%] rounded-full ring-1 ring-accent/25" />
        <span className="absolute inset-[15%] rounded-full bg-[radial-gradient(circle,color-mix(in_srgb,var(--accent)_24%,transparent)_0%,transparent_62%)]" />
        <div className="absolute inset-[25%] xl:inset-[31.5%]">
          <Orb state={orb} className="size-full" />
        </div>
      </div>

      <section aria-labelledby="hello" className="stagger mx-auto flex w-full max-w-xl flex-col gap-5 sm:gap-6 xl:col-start-1 xl:row-start-1 xl:mx-0 xl:max-w-[600px]">
        <p className="flex items-center gap-2.5 text-xs font-semibold tracking-[0.1em] text-hint uppercase sm:text-[13px]">
          <span aria-hidden="true" className="size-1.5 rounded-full bg-accent" />
          {TODAY.format(now)}
        </p>
        <h1 id="hello" className="title text-[40px] leading-[1.04] sm:text-6xl xl:text-[64px]">
          <span className="block">
            {timeOfDay(now.getHours())}, {name}.
          </span>{" "}
          What do we need <em className="font-normal whitespace-nowrap text-link italic">this week?</em>
        </h1>
        <div aria-live="polite">
          {status ? (
            <p className="text-lg font-medium text-hint">{status}</p>
          ) : (
            <p className="max-w-[470px] text-base text-pretty text-hint sm:text-lg">
              Name a dish or what ran out. I'll check what's already at home and come back with one finished list.
            </p>
          )}
        </div>

        <div className="flex flex-col gap-3.5">
          <form
            onSubmit={onSend}
            className="flex w-full items-center gap-2 rounded-full bg-card p-1.5 shadow-lift-high ring-1 ring-line focus-within:ring-2 focus-within:ring-accent sm:p-2"
          >
            <label htmlFor="typed" className="sr-only">
              Or type a message
            </label>
            <input
              id="typed"
              value={typed}
              onChange={(event) => onTyped(event.target.value)}
              placeholder="Or type: we are out of rice"
              maxLength={2000}
              autoComplete="off"
              className="h-11 min-w-0 flex-1 rounded-full bg-transparent px-4 text-base outline-none placeholder:text-hint sm:h-[52px] sm:px-5 sm:text-[17px]"
            />
            <button
              type="submit"
              disabled={sendDisabled || !typed.trim()}
              aria-label="Send"
              className="grid size-11 shrink-0 place-items-center rounded-full bg-ink text-card transition active:scale-95 disabled:opacity-30 sm:size-[52px]"
            >
              <SendIcon />
            </button>
          </form>
          <p className="ml-5 flex items-center gap-2 text-sm text-hint">
            <ArrowDownIcon />
            Rather talk? Tap the mic below.
          </p>
          {note && <p className="ml-5 text-sm text-hint">{note}</p>}
          {canReplay && (
            <button
              type="button"
              onClick={onReplay}
              className="inline-flex min-h-9 w-fit items-center gap-1.5 rounded-full bg-tint px-3 text-sm font-semibold text-link"
            >
              <PlayIcon />
              Hear it again
            </button>
          )}
          {error && (
            <p role="alert" className="text-sm text-danger">
              {error}
            </p>
          )}
        </div>
      </section>

      {/* Around the plate on a wide screen; a short list under the words on a phone */}
      {(low.length > 0 || week) && (
        <div className="mx-auto w-full max-w-xl xl:relative xl:col-start-2 xl:row-start-1 xl:max-w-none xl:size-[min(540px,calc(100dvh-250px))]">
          {low.length > 0 && (
            <section aria-labelledby="low-title">
              <h2 id="low-title" className="mb-2 text-xs font-semibold tracking-[0.08em] text-hint uppercase xl:sr-only">
                Running low at home
              </h2>
              <ul className="flex flex-col gap-2">
                {low.map((row, index) => (
                  <li
                    key={row.name}
                    className={`flex items-center gap-3 rounded-2xl bg-card py-2.5 pr-2.5 pl-4 shadow-lift ring-1 ring-line xl:absolute xl:w-[216px] xl:rounded-[18px] xl:shadow-lift-high ${SPOTS[index]}`}
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[15px] font-semibold">{row.name}</p>
                      <p className="flex items-center gap-1 text-[13px] font-semibold text-danger">
                        <AlertIcon />
                        {daysLeft(row.days_left ?? 0)}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => onAsk(`We're running low on ${row.name}. Add it to this week's list.`)}
                      disabled={sendDisabled}
                      aria-label={`Add ${row.name} to the list`}
                      className="inline-flex min-h-10 items-center gap-1.5 rounded-full bg-tint px-3.5 text-sm font-semibold text-link transition hover:brightness-95 active:scale-95 disabled:opacity-60 xl:min-h-9"
                    >
                      <PlusIcon />
                      Add
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {week && (
            <div className="float-3 hidden rounded-[18px] bg-card px-[18px] py-4 shadow-lift-high ring-1 ring-line xl:absolute xl:top-[73%] xl:left-[59%] xl:block xl:w-[204px]">
              <p className="text-xs font-semibold tracking-[0.08em] text-hint uppercase">This week</p>
              <p className="title money mt-1.5 text-[30px] leading-none">{rupees(week.spent)}</p>
              <p className={`money mt-1.5 text-[13px] ${budget?.over ? "font-semibold text-danger" : "text-hint"}`}>
                {budget === null
                  ? "spent so far"
                  : budget.over
                    ? `${rupees(budget.gap)} over the budget`
                    : `of ${rupees(budget.budget)} budget`}
              </p>
              {budget && (
                <div aria-hidden="true" className="mt-2.5 h-1 overflow-hidden rounded-full bg-track">
                  <div
                    className={`h-full rounded-full ${budget.over ? "bg-danger" : "bg-accent"}`}
                    style={{ width: `${budget.share}%` }}
                  />
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

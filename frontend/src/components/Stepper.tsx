import { MinusIcon, PlusIcon, TrashIcon } from "./Icons";

// How many packs: − count +. At one, − takes it off the list (a bin icon says so).
// The most is the backend's limit (MAX_PACKS in shopping/picks.py).

export const MAX_PACKS = 20;

export default function Stepper({
  name,
  count,
  busy,
  onChange,
  onRemove,
  size = "md",
}: {
  name: string; // for the buttons' names, e.g. "Butter"
  count: number;
  busy: boolean;
  onChange: (count: number) => void;
  onRemove: () => void;
  size?: "sm" | "md";
}) {
  const button = size === "sm" ? "size-8" : "size-9";
  const atOne = count <= 1;
  return (
    <div
      role="group"
      aria-label={`Packs of ${name}`}
      className="inline-flex shrink-0 items-center rounded-full bg-accent text-on-accent shadow-sm"
    >
      <button
        type="button"
        onClick={() => (atOne ? onRemove() : onChange(count - 1))}
        disabled={busy}
        aria-label={atOne ? `Remove ${name} from the list` : `One pack less of ${name}`}
        title={atOne ? "Remove" : "One less"}
        className={`grid ${button} place-items-center rounded-full transition hover:bg-black/10 active:scale-90 disabled:opacity-60`}
      >
        {atOne ? <TrashIcon /> : <MinusIcon />}
      </button>
      <span aria-live="polite" className="money min-w-6 text-center text-sm font-semibold">
        <span className="sr-only">{name}: </span>
        {count}
        <span className="sr-only"> {count === 1 ? "pack" : "packs"}</span>
      </span>
      <button
        type="button"
        onClick={() => onChange(count + 1)}
        disabled={busy || count >= MAX_PACKS}
        aria-label={`One pack more of ${name}`}
        title="One more"
        className={`grid ${button} place-items-center rounded-full transition hover:bg-black/10 active:scale-90 disabled:opacity-60`}
      >
        <PlusIcon />
      </button>
    </div>
  );
}

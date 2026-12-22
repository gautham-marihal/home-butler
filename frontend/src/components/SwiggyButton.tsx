import type { SwiggyStatus } from "../lib/types";

// The small Swiggy button in the header: what is still to do (connect, choose an address),
// or where orders go once it is all set. It opens the Swiggy sheet. On a phone it is just
// "Swiggy" with a dot: red while something is to do, green once it is set.

export default function SwiggyButton({ status, onOpen }: { status: SwiggyStatus; onOpen: () => void }) {
  const ready = status.connected && status.address_chosen;
  const todo = !status.connected ? "Connect Swiggy" : "Choose address";
  const where = status.address_label ?? "your address";

  if (!ready) {
    return (
      <button
        type="button"
        onClick={onOpen}
        aria-label={todo}
        className="flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-sm font-semibold text-link ring-1 ring-line transition hover:bg-card"
      >
        <span aria-hidden className="size-2 rounded-full bg-danger sm:hidden" />
        <span aria-hidden className="sm:hidden">Swiggy</span>
        <span aria-hidden className="hidden sm:inline">{todo}</span>
      </button>
    );
  }
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={`Swiggy: delivers to ${where}`}
      className="flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-sm font-medium ring-1 ring-line transition hover:bg-card"
    >
      <span aria-hidden className="size-2 rounded-full bg-accent" />
      <span aria-hidden>Swiggy</span>
      <span aria-hidden className="hidden max-w-32 truncate text-hint lg:inline">· {where}</span>
    </button>
  );
}

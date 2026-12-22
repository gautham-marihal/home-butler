// The round mic button in the middle of the bottom bar: tap to talk, tap again to send

export type MicState = "idle" | "listening" | "thinking";

export default function MicButton({ state, onClick }: { state: MicState; onClick: () => void }) {
  const listening = state === "listening";
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={state === "thinking"}
      aria-label={listening ? "Stop and send" : "Start talking"}
      aria-pressed={listening}
      className="grid size-16 place-items-center rounded-full bg-accent text-on-accent shadow-lg ring-4 ring-card transition hover:brightness-110 active:scale-95 disabled:opacity-70"
    >
      {state === "thinking" ? (
        <span className="size-6 animate-spin rounded-full border-[3px] border-on-accent border-t-transparent" />
      ) : listening ? (
        <span className="size-5 rounded-[5px] bg-on-accent" />
      ) : (
        <svg viewBox="0 0 24 24" className="size-7" fill="currentColor" aria-hidden="true">
          <path d="M12 15a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-2.08A7 7 0 0 0 19 12h-2Z" />
        </svg>
      )}
    </button>
  );
}

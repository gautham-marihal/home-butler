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
      className="mic-halo grid size-16 place-items-center rounded-full bg-accent text-on-accent transition hover:brightness-110 active:scale-95 disabled:opacity-70 sm:size-[72px]"
    >
      {state === "thinking" ? (
        <span className="size-6 animate-spin rounded-full border-[3px] border-on-accent border-t-transparent" />
      ) : listening ? (
        <span className="size-5 rounded-[5px] bg-on-accent" />
      ) : (
        <svg viewBox="0 0 24 24" className="size-7" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <rect x="9" y="3" width="6" height="12" rx="3" />
          <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
        </svg>
      )}
    </button>
  );
}

import type { FormEvent } from "react";

import Orb, { type OrbState } from "./Orb";
import ReplyText from "./ReplyText";

// The assistant's side of the page. `centered` is the very first screen (nothing asked,
// nothing on the list): the big orb, a greeting and a text box. After that it is a panel:
// what you said, the short answer (its own scroll), suggestions, and the text box, which
// always stays on screen.

export default function AssistantPanel({
  centered,
  orb,
  status,
  you,
  greeting,
  reply,
  names,
  lit,
  onPoint,
  followUps,
  onFollowUp,
  canReplay,
  onReplay,
  error,
  typed,
  onTyped,
  onSend,
  sendDisabled,
}: {
  centered: boolean;
  orb: OrbState;
  status: string; // listening or thinking
  you: string | null; // what was last said or typed
  greeting: string;
  reply: string | null;
  names: string[]; // item names to turn into pills
  lit: string | null;
  onPoint: (item: string | null) => void;
  followUps: string[];
  onFollowUp: (text: string) => void;
  canReplay: boolean;
  onReplay: () => void;
  error: string;
  typed: string;
  onTyped: (text: string) => void;
  onSend: (event: FormEvent) => void;
  sendDisabled: boolean;
}) {
  const form = (
    <form onSubmit={onSend} className="flex w-full items-center gap-2">
      <label htmlFor="typed" className="sr-only">
        Or type a message
      </label>
      <input
        id="typed"
        value={typed}
        onChange={(event) => onTyped(event.target.value)}
        placeholder={centered ? "Or type: we are out of rice" : "Ask Pantrio or tap the mic"}
        maxLength={2000}
        autoComplete="off"
        className={`min-w-0 flex-1 rounded-full px-4 py-2.5 outline-none focus:ring-2 focus:ring-accent ${
          centered ? "bg-card shadow-sm ring-1 ring-line" : "bg-page"
        }`}
      />
      <button
        type="submit"
        disabled={sendDisabled || !typed.trim()}
        aria-label="Send"
        className="grid size-11 shrink-0 place-items-center rounded-full bg-ink text-card transition disabled:opacity-40"
      >
        <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 19V5M5 12l7-7 7 7" />
        </svg>
      </button>
    </form>
  );

  const extras = (
    <>
      {canReplay && (
        <button type="button" onClick={onReplay} className="text-sm font-medium text-link">
          ▶ Hear it again
        </button>
      )}
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </>
  );

  if (centered) {
    return (
      <div className="flex w-full max-w-xl flex-col items-center gap-7 text-center">
        <Orb state={orb} className="size-32 lg:size-40" />
        <div className="space-y-3" aria-live="polite">
          {status && <p className="text-sm text-hint">{status}</p>}
          <p className="font-display text-3xl leading-snug lg:text-4xl">{greeting}</p>
        </div>
        {extras}
        {form}
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-2xl bg-card shadow-sm ring-1 ring-line">
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4 lg:p-5" aria-live="polite">
        {you && (
          <p className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-page px-3.5 py-2 text-sm leading-relaxed">
            <span className="sr-only">You said: </span>
            {you}
          </p>
        )}
        <div className="flex items-start gap-3">
          <Orb state={orb} className="mt-1 size-7" />
          <div className="min-w-0 flex-1 space-y-2">
            {status && <p className="text-sm text-hint italic">{status}</p>}
            {reply ? (
              <ReplyText text={reply} names={names} lit={lit} onPoint={onPoint} />
            ) : (
              !status && <p className="font-display text-lg leading-relaxed">{greeting}</p>
            )}
            {extras}
          </div>
        </div>
        {followUps.length > 0 && !status && (
          <div className="flex flex-wrap gap-2 pl-10">
            {followUps.map((text) => (
              <button
                key={text}
                type="button"
                onClick={() => onFollowUp(text)}
                disabled={sendDisabled}
                className="min-h-9 rounded-full bg-card px-3 text-sm ring-1 ring-line transition hover:bg-page disabled:opacity-50"
              >
                {text}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="shrink-0 border-t border-line p-3">{form}</div>
    </div>
  );
}

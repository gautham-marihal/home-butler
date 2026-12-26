import type { FormEvent } from "react";

import { ArrowUpRightIcon, PlayIcon, SendIcon } from "./Icons";
import Orb, { type OrbState } from "./Orb";
import ReplyText from "./ReplyText";

// The assistant's side of the page once something was asked or listed (the very first
// screen is FirstScreen): what you said, the short answer (its own scroll), suggestions,
// and the text box, which always stays on screen.

export default function AssistantPanel({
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
        placeholder="Ask Pantrio, or tap the mic"
        maxLength={2000}
        autoComplete="off"
        className="h-11 min-w-0 flex-1 rounded-full bg-page px-4 text-[15px] outline-none placeholder:text-hint focus:ring-2 focus:ring-accent"
      />
      <button
        type="submit"
        disabled={sendDisabled || !typed.trim()}
        aria-label="Send"
        className="grid size-11 shrink-0 place-items-center rounded-full bg-ink text-card transition active:scale-95 disabled:opacity-30"
      >
        <SendIcon />
      </button>
    </form>
  );

  const extras = (
    <>
      {canReplay && (
        <button
          type="button"
          onClick={onReplay}
          className="inline-flex min-h-9 items-center gap-1.5 rounded-full bg-tint px-3 text-sm font-semibold text-link"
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
    </>
  );

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-3xl bg-card shadow-lift ring-1 ring-line">
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 lg:p-6" aria-live="polite">
        {you && (
          <p className="ml-auto w-fit max-w-[85%] rounded-[18px] rounded-br-md bg-page px-4 py-2.5 text-sm leading-relaxed">
            <span className="sr-only">You said: </span>
            {you}
          </p>
        )}
        <div className="flex items-start gap-3">
          <Orb state={orb} className="mt-1.5 size-7" />
          <div className="min-w-0 flex-1 space-y-2">
            {status && <p className="text-sm text-hint italic">{status}</p>}
            {reply ? (
              <ReplyText text={reply} names={names} lit={lit} onPoint={onPoint} />
            ) : (
              !status && <p className="font-display text-lg leading-relaxed sm:text-xl">{greeting}</p>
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
                className="inline-flex min-h-9 items-center gap-1.5 rounded-full bg-card px-3.5 text-left text-sm font-medium ring-1 ring-line transition hover:bg-page hover:ring-accent disabled:opacity-50"
              >
                {text}
                <ArrowUpRightIcon className="size-3.5 shrink-0 text-hint" />
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="shrink-0 border-t border-line p-2.5">{form}</div>
    </div>
  );
}

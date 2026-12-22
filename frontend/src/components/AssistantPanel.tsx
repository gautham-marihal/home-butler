import type { FormEvent } from "react";

import type { Piece } from "../lib/listdiff";
import Orb, { type OrbState } from "./Orb";
import ReplyText from "./ReplyText";

// The assistant's side of the page: the orb, what you said, its answer, and a text box.
// `centered` is the first screen (nothing on the list yet): the orb and a greeting only.

export default function AssistantPanel({
  centered,
  orb,
  status,
  greeting,
  pieces,
  lit,
  onPoint,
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
  status: string;
  greeting: string;
  pieces: Piece[] | null;
  lit: string | null;
  onPoint: (item: string | null) => void;
  canReplay: boolean;
  onReplay: () => void;
  error: string;
  typed: string;
  onTyped: (text: string) => void;
  onSend: (event: FormEvent) => void;
  sendDisabled: boolean;
}) {
  const words = pieces ? (
    <ReplyText pieces={pieces} lit={lit} onPoint={onPoint} />
  ) : (
    <p className={`font-display leading-snug ${centered ? "text-3xl lg:text-4xl" : "text-xl"}`}>
      {greeting}
    </p>
  );

  const form = (
    <form onSubmit={onSend} className="flex w-full gap-2">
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
        className="min-w-0 flex-1 rounded-full bg-card px-4 py-2.5 shadow-sm ring-1 ring-line outline-none focus:ring-2 focus:ring-accent"
      />
      <button
        type="submit"
        disabled={sendDisabled || !typed.trim()}
        className="rounded-full bg-accent px-5 py-2.5 font-semibold text-on-accent disabled:opacity-50"
      >
        Send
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
          {words}
        </div>
        {extras}
        {form}
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 lg:items-center lg:gap-5 lg:border-l lg:border-line lg:pl-8 lg:text-center">
      <div className="flex min-h-0 gap-3 lg:flex-col lg:items-center lg:gap-5">
        <Orb state={orb} className="size-12 lg:size-28" />
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto lg:space-y-4" aria-live="polite">
          {status && <p className="text-sm text-hint italic">{status}</p>}
          {status && <hr className="hidden border-line lg:block" />}
          {words}
          {extras}
        </div>
      </div>
      <div className="mt-auto w-full">{form}</div>
    </div>
  );
}

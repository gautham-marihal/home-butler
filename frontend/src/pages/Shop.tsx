import { useCallback, useEffect, useEffectEvent, useMemo, useRef, useState, type FormEvent } from "react";

import AssistantPanel from "../components/AssistantPanel";
import DishBoard from "../components/DishBoard";
import Dock from "../components/Dock";
import FirstScreen from "../components/FirstScreen";
import ListBoard from "../components/ListBoard";
import type { MicState } from "../components/MicButton";
import type { OrbState } from "../components/Orb";
import PickBoard from "../components/PickBoard";
import RecipeSheet from "../components/RecipeSheet";
import ReviewSheet from "../components/ReviewSheet";
import {
  addAllPicks,
  addDishIngredients,
  addPick,
  checkPayment,
  closeBoard,
  closeDishIdeas,
  confirmProposal,
  declineProposal,
  explain,
  getDashboard,
  getList,
  planDish,
  removePick,
  sendText,
  setDishPeople,
  setPickPacks,
  sendVoice,
  unplanDish,
} from "../lib/api";
import { playReply, type Playback } from "../lib/audio";
import { changesBetween, listNames, markItems, spokenItem, type Change, type Piece } from "../lib/listdiff";
import { addedNote } from "../lib/meals";
import { canRecord, startRecording, type Recording } from "../lib/recorder";
import { byDaysLeft, RUNNING_LOW_DAYS } from "../lib/spending";
import type { Dish, MealsAnswer, OrderResult, PantryRow, Pick, Proposal, ShoppingList, Turn } from "../lib/types";

// The voice shopping page. You talk (or type); the assistant answers briefly on the right
// and the left shows what it is about: store products for what you asked (with photos,
// Add and Add all), dish ideas for a meal or a party (recipes, the plan, and the missing
// things into the cart), or the finished list. Nothing scrolls past: both change in place, and
// the items the answer names light up. Only the very first screen is a big greeting.

type View = "picks" | "dishes" | "list";

// Every name the answer may point at: list items, the things on the board and the dishes
function namesOf(list: ShoppingList | null) {
  return [
    ...listNames(list),
    ...(list?.board?.picks.map((pick) => pick.wanted) ?? []),
    ...(list?.dishes?.dishes.map((dish) => dish.name) ?? []),
  ];
}

const NO_MIC = "The microphone is not available here. Type instead, or send a voice note to the bot.";
export const ORDER_WORDS = "Order this list"; // what the order buttons say for you

export default function Shop({
  name,
  onSignedOut,
  onSwiggyNeeded,
  onZeptoNeeded,
  ask,
  onAsked,
}: {
  name: string;
  onSignedOut: () => void;
  onSwiggyNeeded?: () => void; // a reply found Swiggy not ready: open the Swiggy sheet
  onZeptoNeeded?: () => void; // the same for Zepto
  ask?: { id: number; text: string } | null; // words to send for the person (a button elsewhere)
  onAsked?: () => void; // the words were taken, so they are sent once
}) {
  const [list, setList] = useState<ShoppingList | null>(null);
  const [changes, setChanges] = useState<Record<string, Change>>({});
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [said, setSaid] = useState<{ you: string; reply: string } | null>(null);
  const [followUps, setFollowUps] = useState<string[]>([]);
  const [view, setView] = useState<View>("list");
  const [voiceReply, setVoiceReply] = useState<string | null>(null);
  const [mic, setMic] = useState<MicState>("idle");
  const [recording, setRecording] = useState<Recording | null>(null);
  const [playback, setPlayback] = useState<Playback | null>(null);
  const [speaking, setSpeaking] = useState(false);
  const [pointed, setPointed] = useState<string | null>(null);
  const [spoken, setSpoken] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const [order, setOrder] = useState<OrderResult | null>(null);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [recipeId, setRecipeId] = useState<number | null>(null);
  const [dishNote, setDishNote] = useState("");
  const [home, setHome] = useState<{ low: PantryRow[]; budget: number | null } | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const recordingRef = useRef<Recording | null>(null);
  const mounted = useRef(true);

  const fail = useCallback((e: unknown) => setError(explain(e, onSignedOut)), [onSignedOut]);

  const showList = useCallback((shown: ShoppingList) => {
    setList(shown);
    setProposals(shown.proposals);
  }, []);

  useEffect(() => {
    getList()
      .then((shown) => {
        showList(shown);
        // Products or dish ideas still on show from last time
        if (shown.board) setView("picks");
        else if (shown.dishes) setView("dishes");
      })
      .catch(fail);
  }, [fail, showList]);

  // For the first screen: what is running low at home (two at most) and the weekly budget.
  // Without them the first screen simply shows less, so a failure here says nothing.
  useEffect(() => {
    getDashboard()
      .then((found) =>
        setHome({
          low: byDaysLeft(found.pantry)
            .filter((row) => row.days_left !== null && row.days_left <= RUNNING_LOW_DAYS)
            .slice(0, 2),
          budget: found.budget_paise,
        }),
      )
      .catch((e) => explain(e, onSignedOut));
  }, [onSignedOut]);

  // Leaving the page (another tab): stop the reply and the microphone
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      audioRef.current?.pause();
      void recordingRef.current?.stop();
    };
  }, []);

  const names = useMemo(() => namesOf(list), [list]);
  const pieces = useMemo(() => (said ? markItems(said.reply, names) : null), [said, names]);

  function speak(base64: string, replyPieces: Piece[], text: string) {
    audioRef.current?.pause();
    const started = playReply(base64);
    const audio = started.audio;
    audioRef.current = audio;
    audio.onplay = () => setSpeaking(true);
    audio.onended = audio.onpause = () => {
      setSpeaking(false);
      setSpoken(null);
    };
    // The card of each item lights up about when its name is spoken
    audio.ontimeupdate = () => {
      if (audio.duration > 0) {
        setSpoken(spokenItem(replyPieces, text.length, audio.currentTime / audio.duration));
      }
    };
    setPlayback(started);
  }

  function heardBack(turn: Turn, you: string) {
    setChanges(changesBetween(list, turn.list));
    setList(turn.list);
    const fresh = turn.proposals.some((p) => !proposals.some((old) => old.id === p.id));
    setProposals(turn.proposals);
    if (fresh) {
      setOrder(null);
      setReviewOpen(true);
    }
    setSaid({ you, reply: turn.reply });
    setFollowUps(turn.follow_ups ?? []);
    if (turn.dishes_shown && turn.list.dishes) {
      setView("dishes");
      setDishNote("");
    } else if (turn.picks_shown && turn.list.board) setView("picks");
    setVoiceReply(turn.audio ?? null);
    if (turn.swiggy_setup_needed) onSwiggyNeeded?.();
    if (turn.zepto_setup_needed) onZeptoNeeded?.();
    // Not when the page was left while the answer was on its way
    if (turn.audio && mounted.current) {
      speak(turn.audio, markItems(turn.reply, namesOf(turn.list)), turn.reply);
    }
  }

  async function onMic() {
    setError("");
    if (recording) {
      recordingRef.current = null;
      setRecording(null);
      setMic("thinking");
      try {
        const turn = await sendVoice(await recording.stop());
        heardBack(turn, turn.heard ?? "");
      } catch (e) {
        fail(e);
      } finally {
        setMic("idle");
      }
      return;
    }
    if (!canRecord()) {
      setError(NO_MIC);
      return;
    }
    try {
      audioRef.current?.pause();
      const started = await startRecording();
      if (!mounted.current) {
        void started.stop(); // the page closed while the browser asked for the mic
        return;
      }
      recordingRef.current = started;
      setRecording(started);
      setMic("listening");
    } catch {
      setError(NO_MIC);
    }
  }

  async function say(text: string) {
    setError("");
    setMic("thinking");
    try {
      heardBack(await sendText(text), text);
      return true;
    } catch (e) {
      fail(e);
      return false;
    } finally {
      setMic("idle");
    }
  }

  // Words another part of the app asked to send: taken once, then sent
  const sendAsked = useEffectEvent((text: string) => {
    onAsked?.();
    void say(text);
  });
  useEffect(() => {
    if (!ask) return;
    let live = true;
    void Promise.resolve().then(() => live && sendAsked(ask.text));
    return () => {
      live = false;
    };
  }, [ask]);

  async function onSend(event: FormEvent) {
    event.preventDefault();
    const text = typed.trim();
    if (text && (await say(text))) setTyped("");
  }

  // Add, Add all, take off and close on the board: each answers with the whole list
  async function changeList(change: () => Promise<ShoppingList>) {
    setError("");
    setBusy(true);
    try {
      const shown = await change();
      setChanges(changesBetween(list, shown));
      showList(shown);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  const onAddPick = (pick: Pick) => changeList(() => addPick(pick.id));
  const onRemovePick = (pick: Pick) => changeList(() => removePick(pick.id));
  const onRemoveLine = (pickId: number) => changeList(() => removePick(pickId));
  const onPacks = (pick: Pick, packs: number) => changeList(() => setPickPacks(pick.id, packs));
  const onLinePacks = (pickId: number, packs: number) => changeList(() => setPickPacks(pickId, packs));
  const onAddAll = () => changeList(addAllPicks);
  const onCloseBoard = () => changeList(closeBoard);

  // The dish ideas: each change answers with the list (the ideas are in it) and the plan
  async function changeMeals<T extends MealsAnswer>(change: () => Promise<T>) {
    setError("");
    setBusy(true);
    try {
      const answer = await change();
      setChanges(changesBetween(list, answer.list));
      showList(answer.list);
      return answer;
    } catch (e) {
      fail(e);
      return null;
    } finally {
      setBusy(false);
    }
  }

  const onPlanDish = (dish: Dish, planned: boolean) =>
    void changeMeals(() => (planned ? planDish(dish.id) : unplanDish(dish.id)));
  const onDishPeople = (dish: Dish, people: number) => void changeMeals(() => setDishPeople(dish.id, people));
  const onCloseDishes = () => {
    setDishNote("");
    void changeMeals(closeDishIdeas);
  };
  async function onAddMissing(dishes: Dish[]) {
    setDishNote("");
    const answer = await changeMeals(() => addDishIngredients(dishes.map((dish) => dish.id)));
    if (answer) setDishNote(addedNote(answer, list?.store_name ?? "store"));
  }

  async function settle(proposal: Proposal, confirm: boolean) {
    setError("");
    setBusy(true);
    try {
      if (confirm) {
        setOrder(await confirmProposal(proposal.id));
        setReviewOpen(true); // show what Swiggy said, even if the review was closed
      } else {
        await declineProposal(proposal.id);
        if (proposals.length <= 1) setReviewOpen(false);
      }
      setProposals((waiting) => waiting.filter((p) => p.id !== proposal.id));
      showList(await getList());
      setChanges({});
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  async function onCheckPayment() {
    if (!order) return;
    setBusy(true);
    try {
      const paid = await checkPayment(order.checkout_id);
      setOrder({ ...order, status: paid.status, message: paid.message ?? order.message });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  const closeReview = useCallback(() => setReviewOpen(false), []);

  const hasItems = Boolean(list && list.groups.length > 0);
  const board = list?.board ?? null;
  const ideas = list?.dishes ?? null;
  const recipe = ideas?.dishes.find((dish) => dish.id === recipeId) ?? null;
  const itemCount = (list?.groups ?? []).reduce((sum, group) => sum + group.lines.length, 0);
  // The big greeting only until something is asked or there is something to show
  const firstScreen = !said && !hasItems && !board && !ideas;
  // The chosen view while it has something to show; else the list
  const showing: View = view === "dishes" && ideas ? "dishes" : view === "picks" && board ? "picks" : "list";
  const firstName = name.split(" ")[0] || "there";
  const orb: OrbState = mic !== "idle" ? mic : speaking ? "speaking" : "idle";
  const status =
    mic === "listening"
      ? "Listening… tap the mic again to send"
      : mic === "thinking"
        ? "Thinking…"
        : "";
  const greeting = hasItems
    ? `Hi ${firstName}. This week's list is ready. Tell me what to change, or say “order it”.`
    : `Hi ${firstName}. What do we need this week?`;

  const panel = (
    <AssistantPanel
      orb={orb}
      status={status}
      you={said?.you || null}
      greeting={greeting}
      reply={said?.reply ?? null}
      names={names}
      lit={pointed ?? spoken}
      onPoint={setPointed}
      followUps={followUps}
      onFollowUp={(text) => void say(text)}
      canReplay={Boolean(voiceReply) && !speaking}
      onReplay={() => voiceReply && pieces && said && speak(voiceReply, pieces, said.reply)}
      error={error}
      typed={typed}
      onTyped={setTyped}
      onSend={onSend}
      sendDisabled={mic !== "idle"}
    />
  );

  const lit = pointed ?? spoken;
  const left =
    list && ideas && showing === "dishes" ? (
      <DishBoard
        board={ideas}
        storeName={list.store_name}
        lit={lit}
        busy={busy}
        note={dishNote}
        onRecipe={(dish) => setRecipeId(dish.id)}
        onPlan={onPlanDish}
        onAddMissing={(dishes) => void onAddMissing(dishes)}
        onClose={onCloseDishes}
      />
    ) : list && board && showing === "picks" ? (
      <PickBoard
        board={board}
        lit={lit}
        busy={busy}
        onAdd={onAddPick}
        onRemove={onRemovePick}
        onPacks={onPacks}
        onAddAll={onAddAll}
        onClose={onCloseBoard}
      />
    ) : list && hasItems ? (
      <ListBoard
        list={list}
        changes={changes}
        lit={lit}
        busy={busy}
        onRemove={onRemoveLine}
        onPacks={onLinePacks}
      />
    ) : (
      <div className="grid min-h-40 flex-1 place-items-center rounded-3xl border border-dashed border-line p-6 text-center">
        <div className="space-y-1.5">
          <p className="title text-2xl">Nothing on your list yet</p>
          <p className="text-sm text-hint">{list?.note ?? "Ask for a dish, or tell me what ran out."}</p>
        </div>
      </div>
    );

  return (
    <div className="flex h-full min-h-0 flex-col">
      {list && !firstScreen ? (
        <div className="mx-auto grid min-h-0 w-full max-w-7xl flex-1 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,auto)_minmax(0,1fr)] gap-3 px-3 pt-3 sm:px-4 lg:grid-cols-[minmax(0,1fr)_400px] lg:grid-rows-1 lg:gap-8 lg:px-8 lg:pt-6">
          <aside className="max-h-[34dvh] min-h-0 lg:order-2 lg:max-h-none lg:pb-6">{panel}</aside>
          <div className="flex min-h-0 flex-col gap-3 lg:order-1">
            {(board || ideas) && (
              <div role="group" aria-label="Show" className="flex w-fit max-w-full shrink-0 gap-0.5 overflow-x-auto rounded-full bg-track p-1">
                {ideas && (
                  <ViewButton on={showing === "dishes"} onClick={() => setView("dishes")}>
                    {ideas.title}
                  </ViewButton>
                )}
                {board && (
                  <ViewButton on={showing === "picks"} onClick={() => setView("picks")}>
                    {board.title}
                  </ViewButton>
                )}
                <ViewButton on={showing === "list"} onClick={() => setView("list")} keep>
                  Your list · {itemCount}
                </ViewButton>
              </div>
            )}
            <div className="flex min-h-0 flex-1 flex-col">{left}</div>
          </div>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-5 py-6 sm:px-6 sm:py-8">
          {list || error ? (
            <div className="my-auto w-full">
              <FirstScreen
                name={firstName}
                orb={orb}
                status={status}
                note={said ? null : (list?.note ?? null)}
                error={error}
                canReplay={Boolean(voiceReply) && !speaking}
                onReplay={() => voiceReply && pieces && said && speak(voiceReply, pieces, said.reply)}
                typed={typed}
                onTyped={setTyped}
                onSend={onSend}
                sendDisabled={mic !== "idle"}
                low={home?.low ?? []}
                week={home && list ? { spent: list.this_week_paise, budget: home.budget } : null}
                onAsk={(text) => void say(text)}
              />
            </div>
          ) : (
            <p className="m-auto text-sm text-hint">Loading your list…</p>
          )}
        </div>
      )}

      <Dock
        list={list}
        mic={mic}
        analyser={recording?.analyser ?? (speaking ? playback?.analyser ?? null : null)}
        waveMoving={mic === "thinking" || speaking}
        onMic={onMic}
        next={proposals.length > 0 ? "review" : order?.status === "awaiting_payment" ? "payment" : "order"}
        onReview={() => setReviewOpen(true)}
        onOrder={() => say(ORDER_WORDS)}
      />

      {recipe && ideas && (
        <RecipeSheet
          dish={recipe}
          householdPeople={ideas.household_people}
          storeName={list?.store_name ?? "store"}
          busy={busy}
          error={error}
          onPeople={(people) => onDishPeople(recipe, people)}
          onPlan={(planned) => onPlanDish(recipe, planned)}
          onAddMissing={() => void onAddMissing([recipe])}
          onClose={() => setRecipeId(null)}
        />
      )}

      {reviewOpen && (proposals[0] || order) && (
        <ReviewSheet
          proposal={proposals[0] ?? null}
          order={order}
          busy={busy}
          error={error}
          onConfirm={() => settle(proposals[0], true)}
          onDecline={() => settle(proposals[0], false)}
          onCheckPayment={onCheckPayment}
          onClose={closeReview}
        />
      )}
    </div>
  );
}

// One choice of what the left side shows (dish ideas, products, or the list)
function ViewButton({
  on,
  onClick,
  keep = false,
  children,
}: {
  on: boolean;
  onClick: () => void;
  keep?: boolean; // never shortened ("Your list · 4")
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={`rounded-full px-3.5 py-1.5 text-sm font-semibold transition ${keep ? "shrink-0" : "min-w-0 truncate"} ${
        on ? "bg-card text-ink shadow-lift" : "text-hint hover:text-ink"
      }`}
    >
      {children}
    </button>
  );
}

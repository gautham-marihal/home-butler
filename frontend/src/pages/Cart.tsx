import { useCallback, useEffect, useState } from "react";

import { CartIcon } from "../components/Icons";
import ItemCard from "../components/ItemCard";
import ReviewSheet from "../components/ReviewSheet";
import {
  checkPayment,
  confirmProposal,
  declineProposal,
  explain,
  getList,
  removePick,
  setPickPacks,
} from "../lib/api";
import { rupees } from "../lib/money";
import type { OrderResult, Proposal, ShoppingList } from "../lib/types";

// What the next order holds, on one page: the plan's items (the packs it worked out) and the
// products the household added (− packs + and remove). An order waiting for the household's
// OK shows its cart, locked, with Review. Ordering itself is done by the assistant on the
// Shop page ("Order this list"), so the review and payment stay the same everywhere.

export default function Cart({
  onSignedOut,
  onOrder,
  onShop,
}: {
  onSignedOut: () => void;
  onOrder: () => void; // ask the assistant to order this list (on the Shop page)
  onShop: () => void; // go to the Shop page
}) {
  const [list, setList] = useState<ShoppingList | null>(null);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [order, setOrder] = useState<OrderResult | null>(null);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const fail = useCallback((e: unknown) => setError(explain(e, onSignedOut)), [onSignedOut]);

  const show = useCallback((shown: ShoppingList) => {
    setList(shown);
    setProposals(shown.proposals);
  }, []);

  useEffect(() => {
    getList().then(show).catch(fail);
  }, [fail, show]);

  async function change(call: () => Promise<ShoppingList>) {
    setError("");
    setBusy(true);
    try {
      show(await call());
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  async function settle(proposal: Proposal, confirm: boolean) {
    setError("");
    setBusy(true);
    try {
      if (confirm) {
        setOrder(await confirmProposal(proposal.id));
        setReviewOpen(true); // show what the store said
      } else {
        await declineProposal(proposal.id);
        if (proposals.length <= 1) setReviewOpen(false);
      }
      show(await getList());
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

  if (!list) {
    return (
      <p role={error ? "alert" : undefined} className={`p-6 text-center text-sm ${error ? "text-danger" : "text-hint"}`}>
        {error || "Loading your cart…"}
      </p>
    );
  }

  const waiting = list.source === "cart"; // an order waits for the OK: its cart is locked
  const storeName = waiting ? (list.cart_store_name ?? list.store_name) : list.store_name;
  const lines = list.groups.flatMap((group) => group.lines);
  const count = lines.length;
  const unpriced = lines.filter((line) => line.price_paise === null).length;
  const priced = lines.reduce((sum, line) => sum + (line.price_paise ?? 0), 0);
  const total = waiting ? list.total_paise : priced;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="mx-auto flex min-h-0 w-full max-w-3xl flex-1 flex-col px-3 pt-4 sm:px-4 lg:pt-6">
        <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-1 pb-3">
          <div className="min-w-0">
            <h1 className="title text-3xl sm:text-[44px]">Your cart</h1>
            <p className="mt-1 text-sm text-hint">
              {waiting ? `Waiting for your OK · ${storeName}` : `Your next order goes to ${storeName}`}
            </p>
          </div>
          <p className="money text-sm text-hint">
            {count} {count === 1 ? "item" : "items"}
          </p>
        </div>

        {waiting && (
          <p className="mb-3 rounded-2xl bg-tint p-3 text-sm">
            This cart is in an order waiting for your OK, so it can't change now. Review it to confirm
            or decline; after that you can change it again.
          </p>
        )}
        {list.note && <p className="pb-3 text-sm text-hint">{list.note}</p>}

        <div className="-mx-2 min-h-0 flex-1 space-y-6 overflow-y-auto px-2 pt-1 pb-6">
          {count === 0 ? (
            <div className="grid min-h-48 place-items-center rounded-3xl border border-dashed border-line p-6 text-center">
              <div className="space-y-3">
                <CartIcon className="mx-auto size-8 text-hint" />
                <p className="title text-2xl">Your cart is empty</p>
                <p className="text-sm text-hint">Ask for a dish or tell me what ran out, and add what you need.</p>
                <button
                  type="button"
                  onClick={onShop}
                  className="rounded-full bg-tint px-5 py-2.5 text-sm font-semibold text-link transition hover:brightness-95"
                >
                  Go to Shop
                </button>
              </div>
            </div>
          ) : (
            list.groups.map((group) => (
              <div key={group.category}>
                <h2 className="mb-2.5 text-[11px] font-semibold tracking-[0.08em] text-hint uppercase">
                  {group.category}
                </h2>
                <ul className="grid gap-2.5">
                  {group.lines.map((line, index) => (
                    <ItemCard
                      key={`${line.name}|${line.detail}|${index}`}
                      line={line}
                      category={group.category}
                      lit={false}
                      busy={busy}
                      onRemove={waiting ? undefined : (id) => change(() => removePick(id))}
                      onPacks={waiting ? undefined : (id, packs) => change(() => setPickPacks(id, packs))}
                    />
                  ))}
                </ul>
              </div>
            ))
          )}
        </div>

        {error && (
          <p role="alert" className="mb-3 rounded-xl bg-card p-3 text-sm text-danger ring-1 ring-line">
            {error}
          </p>
        )}
      </div>

      {count > 0 && (
        <footer className="shrink-0 border-t border-line bg-card/75 backdrop-blur-xl">
          <div className="mx-auto flex max-w-3xl flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3 sm:py-4">
            <div className="min-w-0">
              <p className="money font-display text-xl font-medium sm:text-2xl">
                {total !== null ? rupees(total) : "Price at checkout"}
                {waiting && list.fees_extra && <span className="text-sm text-hint"> + fees</span>}
              </p>
              <p className="text-xs text-hint sm:text-sm">
                {waiting
                  ? `${storeName}'s cart`
                  : unpriced > 0
                    ? `${unpriced} ${unpriced === 1 ? "item is" : "items are"} priced when the cart is built`
                    : `At ${storeName}'s prices now`}
              </p>
            </div>
            <button
              type="button"
              onClick={waiting ? () => setReviewOpen(true) : onOrder}
              disabled={busy}
              className="h-12 rounded-full bg-accent px-6 font-semibold text-on-accent shadow-lift-high transition hover:brightness-110 active:scale-95 disabled:opacity-60"
            >
              {waiting ? "Review order" : "Order this list"}
            </button>
          </div>
        </footer>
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

import { useEffect } from "react";

import type { OrderResult, Proposal } from "../lib/types";
import OrderStatus from "./OrderStatus";

// The review before anything is ordered: items, total, address and payment, then
// Confirm or Decline. After Confirm it shows what Swiggy said.

function splitSummary(summary: string) {
  // "7 x Milk (500 ml)" lines are items; "Total: Rs 210.00" style lines are details
  const items: string[] = [];
  const details: [string, string][] = [];
  for (const line of summary.split("\n").filter(Boolean)) {
    const detail = line.match(/^([A-Z][A-Za-z ]{1,20}):\s(.+)$/);
    if (detail) details.push([detail[1], detail[2]]);
    else items.push(line);
  }
  return { items, details };
}

export default function ReviewSheet({
  proposal,
  order,
  busy,
  error,
  onConfirm,
  onDecline,
  onCheckPayment,
  onClose,
}: {
  proposal: Proposal | null;
  order: OrderResult | null;
  busy: boolean;
  error: string;
  onConfirm: () => void;
  onDecline: () => void;
  onCheckPayment: () => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const summary = proposal ? splitSummary(proposal.summary) : null;
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 sm:items-center sm:p-6" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="review-title"
        onClick={(event) => event.stopPropagation()}
        className="rise-in w-full max-w-md rounded-t-3xl bg-card p-6 shadow-2xl sm:rounded-3xl"
      >
        <div className="flex items-start justify-between gap-3">
          <h2 id="review-title" className="font-display text-2xl">
            {summary ? "Review your order" : "Your order"}
          </h2>
          <button type="button" onClick={onClose} aria-label="Close" className="rounded-full px-2 text-2xl leading-none text-hint">
            ×
          </button>
        </div>

        {summary && (
          <>
            <ul className="mt-4 space-y-1.5">
              {summary.items.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
            <dl className="mt-4 space-y-1.5 border-t border-line pt-4 text-sm">
              {summary.details.map(([label, value]) => (
                <div key={label} className="flex justify-between gap-4">
                  <dt className="text-hint">{label}</dt>
                  <dd className={label === "Total" ? "text-base font-semibold" : ""}>{value}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-4 text-xs text-hint">Nothing is ordered until you tap Confirm order.</p>
            <div className="mt-4 flex gap-3">
              <button
                type="button"
                autoFocus
                onClick={onConfirm}
                disabled={busy}
                className="flex-1 rounded-xl bg-accent px-4 py-3 font-semibold text-on-accent disabled:opacity-60"
              >
                Confirm order
              </button>
              <button
                type="button"
                onClick={onDecline}
                disabled={busy}
                className="rounded-xl px-4 py-3 font-medium ring-1 ring-line disabled:opacity-60"
              >
                Decline
              </button>
            </div>
          </>
        )}

        {!summary && order && (
          <div className="mt-2">
            <OrderStatus order={order} busy={busy} onCheckPayment={onCheckPayment} />
          </div>
        )}

        {error && (
          <p role="alert" className="mt-4 rounded-xl bg-page p-3 text-sm text-danger">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}

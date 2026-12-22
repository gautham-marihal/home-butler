import type { OrderResult } from "../lib/types";

// What happened after Confirm: placed, waiting for a UPI payment, or a problem

const TITLES: Record<string, string> = {
  placed: "Order placed",
  awaiting_payment: "Waiting for your payment",
  placing: "Sent to Swiggy",
  failed: "Swiggy did not place the order",
  unknown: "Not sure it went through",
};

export default function OrderStatus({
  order,
  busy,
  onCheckPayment,
}: {
  order: OrderResult;
  busy: boolean;
  onCheckPayment: () => void;
}) {
  const waiting = order.status === "awaiting_payment";
  const problem = order.status === "failed" || order.status === "unknown";
  return (
    <div aria-live="polite">
      <p className={`font-semibold ${problem ? "text-danger" : "text-link"}`}>
        {problem ? "⚠ " : "✓ "}
        {TITLES[order.status] ?? order.status}
      </p>
      {order.message && <p className="mt-1 text-sm">{order.message}</p>}
      {order.status === "unknown" && (
        <p className="mt-1 text-sm text-hint">Check the Swiggy app before ordering again.</p>
      )}
      {waiting && (
        <div className="mt-4 flex flex-wrap gap-3">
          {order.payment_url?.startsWith("https://") && (
            <a
              href={order.payment_url}
              target="_blank"
              rel="noreferrer"
              className="rounded-xl bg-accent px-4 py-3 font-semibold text-on-accent"
            >
              Pay with UPI
            </a>
          )}
          <button
            type="button"
            onClick={onCheckPayment}
            disabled={busy}
            className="rounded-xl px-4 py-3 font-medium ring-1 ring-line disabled:opacity-60"
          >
            I've paid – check
          </button>
        </div>
      )}
    </div>
  );
}

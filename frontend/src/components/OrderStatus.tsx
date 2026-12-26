import type { OrderResult, StoreKey } from "../lib/types";
import { AlertIcon, CheckIcon } from "./Icons";

// What happened after Confirm: placed, waiting for a UPI payment (Swiggy), or a problem.
// The store's own words are shown as they came.

const STORE_NAMES: Record<StoreKey, string> = { swiggy: "Swiggy", zepto: "Zepto" };

function title(status: string, store: string) {
  const titles: Record<string, string> = {
    placed: "Order placed",
    awaiting_payment: "Waiting for your payment",
    placing: `Sent to ${store}`,
    failed: `${store} did not place the order`,
    unknown: "Not sure it went through",
  };
  return titles[status] ?? status;
}

export default function OrderStatus({
  order,
  busy,
  onCheckPayment,
}: {
  order: OrderResult;
  busy: boolean;
  onCheckPayment: () => void;
}) {
  const store = STORE_NAMES[order.store] ?? "the store";
  const waiting = order.status === "awaiting_payment";
  const problem = order.status === "failed" || order.status === "unknown";
  return (
    <div aria-live="polite">
      <p className={`flex items-center gap-1.5 font-semibold ${problem ? "text-danger" : "text-link"}`}>
        {problem ? <AlertIcon className="size-4" /> : <CheckIcon className="size-4" />}
        {title(order.status, store)}
      </p>
      {order.message && <p className="mt-1 text-sm">{order.message}</p>}
      {order.status === "unknown" && (
        <p className="mt-1 text-sm text-hint">Check the {store} app before ordering again.</p>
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

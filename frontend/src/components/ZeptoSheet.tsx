import { useState } from "react";

import {
  chooseZeptoAddress,
  explain,
  getZepto,
  getZeptoAddresses,
  importZeptoOrders,
  startZeptoLogin,
} from "../lib/api";
import type { ZeptoImport, ZeptoStatus } from "../lib/types";
import StoreSheet, { type Store } from "./StoreSheet";

// Connecting Zepto (the steps are in StoreSheet). Zepto asks apps to say that the
// assistant is AI and can make mistakes; tracking and support stay in the Zepto app.
// Once connected: bring delivered orders into Spending (read-only on Zepto).

export const ZEPTO_MATCH_WORDS = "Help me match the products from my Zepto orders to my pantry items.";

const ZEPTO: Store<ZeptoStatus> = {
  name: "Zepto",
  intro: (
    <>
      <p>
        Connect Zepto so Pantrio can find your usual products and get your cart ready. Nothing
        is ordered unless you confirm it. Log in once with your phone number and the OTP Zepto
        sends.
      </p>
      <p className="mt-2 text-sm">Pantrio is AI and can make mistakes. Check your cart before you confirm.</p>
    </>
  ),
  // Arrow functions, so the calls are looked up each time (tests replace them)
  get: () => getZepto(),
  startLogin: () => startZeptoLogin(),
  getAddresses: () => getZeptoAddresses(),
  chooseAddress: (addressId) => chooseZeptoAddress(addressId),
};

function plural(count: number, one: string, many: string) {
  return count === 1 ? `1 ${one}` : `${count} ${many}`;
}

function PastOrders({
  status,
  onStatus,
  onAsk,
  onSignedOut,
}: {
  status: ZeptoStatus;
  onStatus: (status: ZeptoStatus) => void;
  onAsk: (text: string) => void;
  onSignedOut: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ZeptoImport | null>(null);
  const [error, setError] = useState("");

  async function bringIn() {
    setBusy(true);
    setError("");
    try {
      setResult(await importZeptoOrders());
      onStatus(await getZepto());
    } catch (e) {
      setError(explain(e, onSignedOut));
    } finally {
      setBusy(false);
    }
  }

  const unmatched = result?.unlinked_names.length ?? 0;
  return (
    <div className="mt-4 rounded-2xl bg-page p-4">
      <p className="text-sm">
        {status.orders_imported > 0
          ? `${plural(status.orders_imported, "Zepto order is", "Zepto orders are")} in Spending.`
          : "Bring in your delivered Zepto orders. Pantrio adds them to Spending and learns how fast you use things."}
      </p>
      <button
        type="button"
        onClick={bringIn}
        disabled={busy}
        aria-busy={busy}
        className="mt-3 w-full rounded-xl px-4 py-2.5 font-semibold ring-1 ring-line disabled:opacity-60"
      >
        {busy ? "Reading your Zepto orders…" : "Bring in past orders"}
      </button>
      <div role="status" className="text-sm">
        {result && (
          <p className="mt-3">
            {result.imported > 0
              ? `Added ${plural(result.imported, "order", "orders")} to Spending.`
              : "No new delivered orders."}
            {result.more_waiting > 0 && ` ${result.more_waiting} more waiting. Tap again to bring them in.`}
            {result.unreadable > 0 && ` ${plural(result.unreadable, "order", "orders")} couldn't be read.`}
          </p>
        )}
      </div>
      {unmatched > 0 && (
        <>
          <p className="mt-2 text-sm">
            {unmatched === 1
              ? "1 product isn't matched to a pantry item yet."
              : `${unmatched} products aren't matched to pantry items yet.`}
          </p>
          <button
            type="button"
            onClick={() => onAsk(ZEPTO_MATCH_WORDS)}
            className="mt-3 w-full rounded-xl bg-accent px-4 py-2.5 font-semibold text-on-accent"
          >
            {unmatched === 1 ? "Match it with Pantrio" : "Match them with Pantrio"}
          </button>
        </>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  );
}

export default function ZeptoSheet({
  status,
  onStatus,
  onAsk,
  onClose,
  onSignedOut,
}: {
  status: ZeptoStatus | null;
  onStatus: (status: ZeptoStatus) => void;
  onAsk: (text: string) => void;
  onClose: () => void;
  onSignedOut: () => void;
}) {
  const extra = status?.connected && (
    <PastOrders status={status} onStatus={onStatus} onAsk={onAsk} onSignedOut={onSignedOut} />
  );
  return (
    <StoreSheet
      store={ZEPTO}
      status={status}
      extra={extra}
      onStatus={onStatus}
      onClose={onClose}
      onSignedOut={onSignedOut}
    />
  );
}

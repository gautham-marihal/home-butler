import { chooseSwiggyAddress, getSwiggy, getSwiggyAddresses, startSwiggyLogin } from "../lib/api";
import type { SwiggyStatus } from "../lib/types";
import StoreSheet, { type Store } from "./StoreSheet";

// Connecting Swiggy Instamart (the steps are in StoreSheet). Once connected, products from
// past Swiggy orders that are not matched to a pantry item yet can be matched with Pantrio.

export const MATCH_WORDS = "Help me match the products from my Swiggy orders to my pantry items.";

const SWIGGY: Store<SwiggyStatus> = {
  name: "Swiggy",
  intro: (
    <p>
      Pantrio fills your Swiggy Instamart cart and orders only after you confirm. Log in once
      with your phone number and the OTP Swiggy sends.
    </p>
  ),
  // Arrow functions, so the calls are looked up each time (tests replace them)
  get: () => getSwiggy(),
  startLogin: () => startSwiggyLogin(),
  getAddresses: () => getSwiggyAddresses(),
  chooseAddress: (addressId) => chooseSwiggyAddress(addressId),
};

export default function SwiggySheet({
  status,
  onStatus,
  onAsk,
  onClose,
  onSignedOut,
}: {
  status: SwiggyStatus | null;
  onStatus: (status: SwiggyStatus) => void;
  onAsk: (text: string) => void;
  onClose: () => void;
  onSignedOut: () => void;
}) {
  const toLink = status?.to_link ?? 0;
  const match = toLink > 0 && (
    <div className="mt-4 rounded-2xl bg-page p-4">
      <p className="text-sm">
        {toLink === 1
          ? "1 product from your Swiggy orders isn't matched to a pantry item yet."
          : `${toLink} products from your Swiggy orders aren't matched to pantry items yet.`}{" "}
        Matching helps Pantrio learn how fast you use things.
      </p>
      <button
        type="button"
        onClick={() => onAsk(MATCH_WORDS)}
        className="mt-3 w-full rounded-xl bg-accent px-4 py-2.5 font-semibold text-on-accent"
      >
        {toLink === 1 ? "Match it with Pantrio" : "Match them with Pantrio"}
      </button>
    </div>
  );

  return (
    <StoreSheet
      store={SWIGGY}
      status={status}
      extra={match}
      onStatus={onStatus}
      onClose={onClose}
      onSignedOut={onSignedOut}
    />
  );
}

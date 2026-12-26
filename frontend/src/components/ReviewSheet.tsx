import { useEffect, useRef, useState } from "react";

import { getOrderPreview, savePhone } from "../lib/api";
import { rupees } from "../lib/money";
import { cleanPhone, PHONE_RULE } from "../lib/phone";
import type { BillRow, OrderPreview, OrderResult, Proposal } from "../lib/types";
import { AlertIcon, CashIcon, ChevronLeftIcon } from "./Icons";
import OrderStatus from "./OrderStatus";
import Thumb from "./Thumb";

// The order preview page, before anything is ordered: the items with their prices, the
// store's bill (fees, discount, total), how it is paid, and the name, phone number and
// address it goes to; then Confirm or Decline. After Confirm it shows what the store said.
// Prices and fees are the store's; the name and full address are read from the store when
// the page opens; the phone number is saved once for the household (the stores do not
// share theirs), and Confirm waits until there is one.

const STORE_NAMES = { swiggy: "Swiggy", zepto: "Zepto" } as const;
const AI_NOTE = "Pantrio is AI and can make mistakes. Check the items before you confirm.";

function plural(count: number, word: string) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

function packsText(packs: number, eachPaise: number | null) {
  // "4 packs × ₹28.00", or just "1 pack" when the store gave no price
  const text = plural(packs, "pack");
  return eachPaise === null ? text : `${text} × ${rupees(eachPaise)}`;
}

function billValue(row: BillRow) {
  if (row.text !== null) return row.text; // Swiggy's own words
  if (row.kind === "discount") return `−${rupees(row.paise)}`;
  if (row.paise === 0) return "Free";
  return rupees(row.paise);
}

function summaryLines(summary: string) {
  // When the preview can't be read: the proposal's own lines, as before
  return summary.split("\n").filter((line) => line && !line.startsWith("Pantrio is AI"));
}

const card = "rounded-3xl bg-card p-5 shadow-lift sm:p-6";
const cardTitle = "title text-xl sm:text-[22px]";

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
  // What was read for which proposal: a newer proposal shows nothing old while it loads
  const [loaded, setLoaded] = useState<{ id: number; preview: OrderPreview | null; error: string } | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const proposalId = proposal?.id ?? null;
  const current = loaded !== null && loaded.id === proposalId ? loaded : null;
  const preview = current?.preview ?? null;
  const loadError = current?.error ?? "";

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    heading.current?.focus();
  }, [proposalId]);

  useEffect(() => {
    if (proposalId === null) return;
    let open = true;
    getOrderPreview(proposalId).then(
      (shown) => open && setLoaded({ id: proposalId, preview: shown, error: "" }),
      (e: unknown) => {
        const error = e instanceof Error && e.message ? e.message : "Couldn't load the preview";
        if (open) setLoaded({ id: proposalId, preview: null, error });
      },
    );
    return () => {
      open = false;
    };
  }, [proposalId]);

  const store = proposal ? STORE_NAMES[proposal.store] : order ? STORE_NAMES[order.store] : "the store";
  const total = preview?.total_paise ?? null;
  const needsPhone = preview !== null && !preview.contact.phone;
  const loading = proposal !== null && preview === null && !loadError;
  const canConfirm = !busy && !loading && !needsPhone;

  const setPhone = (phone: string) =>
    setLoaded((was) =>
      was?.preview ? { ...was, preview: { ...was.preview, contact: { ...was.preview.contact, phone } } } : was,
    );

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="review-title"
      className="fixed inset-0 z-50 overflow-y-auto bg-page text-ink"
    >
      <div className="mx-auto max-w-6xl px-4 pb-44 pt-3 sm:px-8 lg:pb-12 lg:pt-6">
        <div className="flex items-center justify-between gap-3">
          <button
            type="button"
            onClick={onClose}
            className="-ml-2 inline-flex min-h-11 items-center gap-1.5 rounded-xl px-2 font-medium text-link"
          >
            <ChevronLeftIcon />
            Back
          </button>
          <span className="inline-flex items-center gap-2 rounded-full bg-card px-3.5 py-1.5 text-sm font-medium shadow-lift">
            <span aria-hidden="true" className="size-2 rounded-full bg-accent" />
            Ordering from {store}
          </span>
        </div>

        <h1 id="review-title" ref={heading} tabIndex={-1} className="title mt-3 text-[32px] outline-none sm:text-[44px]">
          {proposal ? "Check your order" : "Your order"}
        </h1>
        {proposal && (
          <p className="mt-1 text-hint">
            Prices and fees are {store}'s, from when the cart was checked. Nothing is ordered until you tap
            Confirm order.
          </p>
        )}

        {!proposal && order && (
          <section className={`${card} mt-6 max-w-xl`}>
            <OrderStatus order={order} busy={busy} onCheckPayment={onCheckPayment} />
          </section>
        )}

        {proposal && (
          <div className="mt-6 grid grid-cols-[minmax(0,1fr)] items-start gap-5 lg:grid-cols-[minmax(0,1fr)_400px] lg:gap-7">
            <section aria-labelledby="items-title" className={`${card} pt-2 sm:pt-2`}>
              <div className="flex items-baseline justify-between gap-3 border-b border-line py-3.5">
                <h2 id="items-title" className={cardTitle}>
                  Items
                </h2>
                {preview && (
                  <span className="text-sm text-hint">
                    {plural(preview.items.length, "product")} · {plural(preview.packs, "pack")}
                  </span>
                )}
              </div>
              {loading && <p className="py-6 text-hint">Reading the latest from {store}…</p>}
              {loadError && (
                <ul className="space-y-1.5 py-4">
                  {summaryLines(proposal.summary).map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              )}
              {preview && (
                <ul>
                  {preview.items.map((item, index) => (
                    <li
                      key={`${item.name}-${index}`}
                      className="grid grid-cols-[48px_minmax(0,1fr)_auto] items-center gap-3 border-b border-line py-3 last:border-b-0 sm:grid-cols-[64px_minmax(0,1fr)_auto] sm:gap-4"
                    >
                      <Thumb src={null} name={item.name} className="size-12 rounded-xl text-xl sm:size-16 sm:rounded-2xl sm:text-2xl" />
                      <div className="min-w-0">
                        <p className="font-semibold break-words">{item.name}</p>
                        <p className="mt-0.5 text-sm text-hint">
                          {[item.size, packsText(item.packs, item.each_paise)]
                            .filter(Boolean)
                            .join(" · ")}
                        </p>
                      </div>
                      <p className="font-semibold">{rupees(item.total_paise)}</p>
                    </li>
                  ))}
                </ul>
              )}
              {preview && (
                <p className="mt-2 text-sm text-hint">
                  Want to change something? Go back, change it in the Cart tab, then order again.
                </p>
              )}
            </section>

            <div className="flex flex-col gap-5">
              <section aria-labelledby="bill-title" className={card}>
                <h2 id="bill-title" className={`${cardTitle} mb-3`}>
                  Bill
                </h2>
                {preview && (
                  <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-2.5">
                    {preview.bill.map((row, index) => (
                      <div key={`${index}-${row.label}`} className="contents">
                        <dt className="text-hint">{row.kind === "items" ? `Items (${plural(preview.packs, "pack")})` : row.label}</dt>
                        <dd className={row.kind === "discount" ? "text-link" : ""}>{billValue(row)}</dd>
                      </div>
                    ))}
                  </dl>
                )}
                {preview?.preview_words && (
                  <p className="mt-3 text-sm">
                    <span className="text-hint">{store}'s preview: </span>
                    {preview.preview_words}
                  </p>
                )}
                {loading && <p className="text-hint">Reading the bill…</p>}
                <div className="mt-3.5 flex items-baseline justify-between gap-4 border-t border-line pt-3.5">
                  <span className="font-semibold">Total to pay</span>
                  <span className="title text-[26px] sm:text-[30px]">{total !== null ? rupees(total) : "—"}</span>
                </div>
                {preview?.payment && (
                  <p className="mt-3.5 flex items-center gap-2.5 rounded-2xl bg-tint px-3.5 py-3">
                    <CashIcon className="size-5 shrink-0 text-link" />
                    <span>
                      Pay with <strong className="font-semibold">{preview.payment}</strong>
                    </span>
                  </p>
                )}
              </section>

              <section aria-labelledby="to-title" className={card}>
                <h2 id="to-title" className={`${cardTitle} mb-2`}>
                  Deliver to
                </h2>
                {preview && (
                  <Contact key={preview.proposal_id} preview={preview} store={store} onPhoneSaved={setPhone} />
                )}
                {loading && <p className="text-hint">Reading your address…</p>}
              </section>

              {loadError && (
                <p role="alert" className="flex items-start gap-2 rounded-2xl bg-card p-4 text-sm text-danger">
                  <AlertIcon className="mt-0.5 size-4 shrink-0" />
                  <span>
                    Couldn't load the full preview: {loadError}. The order above is still the one you would
                    confirm.
                  </span>
                </p>
              )}

              {error && (
                <p role="alert" className="rounded-2xl bg-card p-4 text-sm text-danger">
                  {error}
                </p>
              )}

              <p className="text-sm text-hint">
                {AI_NOTE} Tracking and cancelling are in the {store} app.
              </p>

              {/* One action area: a bar along the bottom on phones, in the column on desktop */}
              <div className="fixed inset-x-0 bottom-0 z-10 border-t border-line bg-card px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3 shadow-lift-high lg:static lg:border-0 lg:bg-transparent lg:p-0 lg:shadow-none">
                <div className="mx-auto max-w-xl lg:max-w-none">
                  <p className="mb-2 flex items-baseline justify-between gap-3 lg:hidden">
                    <span className="text-sm text-hint">Total{preview?.payment ? ` · ${preview.payment}` : ""}</span>
                    <span className="title text-[22px]">{total !== null ? rupees(total) : "—"}</span>
                  </p>
                  <div className="flex gap-3">
                    <button
                      type="button"
                      onClick={onConfirm}
                      disabled={!canConfirm}
                      className="min-h-13 flex-1 rounded-2xl bg-accent px-4 font-semibold text-on-accent disabled:opacity-45"
                    >
                      Confirm order
                    </button>
                    <button
                      type="button"
                      onClick={onDecline}
                      disabled={busy}
                      className="min-h-13 rounded-2xl px-5 font-medium ring-1 ring-line disabled:opacity-60"
                    >
                      Decline
                    </button>
                  </div>
                  {needsPhone && <p className="mt-1.5 text-center text-sm text-hint lg:text-left">Save a phone number first.</p>}
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// Name, phone number and address. The phone row turns into a field when none is saved
// yet, or while it is being changed.
function Contact({
  preview,
  store,
  onPhoneSaved,
}: {
  preview: OrderPreview;
  store: string;
  onPhoneSaved: (phone: string) => void;
}) {
  const { contact } = preview;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const asking = editing || !contact.phone;
  const clean = cleanPhone(draft);
  const showRule = draft.trim() !== "" && clean === null;

  async function save() {
    if (!clean) return;
    setSaving(true);
    setSaveError("");
    try {
      const saved = await savePhone(clean);
      onPhoneSaved(saved.phone);
      setEditing(false);
      setDraft("");
    } catch (e) {
      setSaveError(e instanceof Error && e.message ? e.message : "Couldn't save the number; please try again");
    } finally {
      setSaving(false);
    }
  }

  const row = "border-b border-line py-2.5";
  return (
    <div>
      {contact.name && (
        <div className={row}>
          <p className="text-sm text-hint">Name</p>
          <p className="mt-0.5 break-words">{contact.name}</p>
        </div>
      )}

      {!asking && (
        <div className={`${row} flex items-center justify-between gap-3`}>
          <div>
            <p className="text-sm text-hint">Phone</p>
            <p className="mt-0.5">{contact.phone}</p>
          </div>
          <button
            type="button"
            onClick={() => setEditing(true)}
            className="min-h-11 rounded-xl px-3 font-semibold text-link"
            aria-label="Edit phone number"
          >
            Edit
          </button>
        </div>
      )}

      {asking && (
        <form
          className={`${row} py-3`}
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <label htmlFor="order-phone" className="block font-semibold">
            Phone number for the delivery
          </label>
          <p id="order-phone-help" className="mt-1 text-sm text-hint">
            {contact.phone
              ? "The new number shows on every order preview from now on."
              : "Asked once. Pantrio saves it for your household and shows it on every order preview."}
          </p>
          <div className="mt-2.5 flex gap-2">
            <span className="inline-flex min-h-12 items-center rounded-xl bg-page px-3 text-hint">+91</span>
            <input
              id="order-phone"
              type="tel"
              inputMode="tel"
              autoComplete="tel-national"
              placeholder="Mobile number"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              aria-describedby={showRule ? "order-phone-help order-phone-rule" : "order-phone-help"}
              aria-invalid={showRule || undefined}
              className="min-h-12 min-w-0 flex-1 rounded-xl bg-card px-3 ring-1 ring-line outline-none focus:ring-2 focus:ring-accent"
            />
          </div>
          {showRule && (
            <p id="order-phone-rule" className="mt-1.5 text-sm text-danger">
              {PHONE_RULE}
            </p>
          )}
          {saveError && (
            <p role="alert" className="mt-1.5 text-sm text-danger">
              {saveError}
            </p>
          )}
          <div className="mt-2.5 flex gap-2">
            <button
              type="submit"
              disabled={!clean || saving}
              className="min-h-12 flex-1 rounded-xl bg-tint font-semibold text-link disabled:opacity-50"
            >
              {saving ? "Saving…" : "Save number"}
            </button>
            {contact.phone && (
              <button
                type="button"
                onClick={() => {
                  setEditing(false);
                  setDraft("");
                  setSaveError("");
                }}
                className="min-h-12 rounded-xl px-4 font-medium ring-1 ring-line"
              >
                Cancel
              </button>
            )}
          </div>
        </form>
      )}

      <div className="pt-2.5">
        <p className="text-sm text-hint">Address{contact.address_label ? ` · ${contact.address_label}` : ""}</p>
        {contact.address_line && <p className="mt-0.5 leading-relaxed break-words">{contact.address_line}</p>}
      </div>
      <p className="mt-3 text-[13px] text-hint">
        {contact.read_failed
          ? `Couldn't read ${preview.store === "zepto" ? "the name and full address" : "the full address"} from ${store} just now. The order still goes to your saved address${contact.address_label ? ` (${contact.address_label})` : ""}.`
          : `${contact.name ? "Name and address are" : "The address is"} from your ${store} account. To deliver somewhere else, change the address in the store menu.`}
      </p>
    </div>
  );
}

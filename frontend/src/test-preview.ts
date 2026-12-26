import type { DeliveryContact, OrderPreview, StoreKey } from "./lib/types";

// Order previews for the tests: every name, number, price and address is a test input

export function contact(extra: Partial<DeliveryContact> = {}): DeliveryContact {
  return {
    name: "Test Person",
    phone: "+91 90000 00001",
    address_label: "Home",
    address_line: "1 Test Street, Test Town, 560000",
    read_failed: false,
    ...extra,
  };
}

export function swiggyPreview(id: number, extra: Partial<OrderPreview> = {}): OrderPreview {
  return {
    proposal_id: id,
    proposal_status: "pending",
    store: "swiggy",
    store_name: "Swiggy",
    items: [{ name: "Test Toned Milk", size: "500 ml", packs: 7, each_paise: 3000, total_paise: 21000 }],
    packs: 7,
    bill: [{ label: "Item total", paise: null, text: "₹210.00", kind: "fee" }],
    total_paise: 21000,
    preview_words: null,
    payment: "Cash on delivery",
    contact: contact({ name: null }),
    ...extra,
  };
}

export function zeptoPreview(id: number, extra: Partial<OrderPreview> = {}): OrderPreview {
  return {
    proposal_id: id,
    proposal_status: "pending",
    store: "zepto",
    store_name: "Zepto",
    items: [{ name: "Test Penne", size: "500 g", packs: 2, each_paise: 9900, total_paise: 19800 }],
    packs: 2,
    bill: [
      { label: "Items", paise: 19800, text: null, kind: "items" },
      { label: "Discount", paise: 500, text: null, kind: "discount" },
      { label: "Delivery fee", paise: 0, text: null, kind: "fee" },
      { label: "Test Handling Fee", paise: 1500, text: null, kind: "fee" },
    ],
    total_paise: 20800,
    preview_words: null,
    payment: "Cash on Delivery",
    contact: contact(),
    ...extra,
  };
}

export function previewFor(store: StoreKey) {
  return async (id: number) => (store === "zepto" ? zeptoPreview(id) : swiggyPreview(id));
}

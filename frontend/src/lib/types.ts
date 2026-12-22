// What the backend's /web/... routes send back. Money is in paise (whole numbers).

export type Line = {
  name: string;
  detail: string | null;
  quantity: number | null; // packs; unknown when the pack size is not known yet
  price_paise: number | null;
};

export type Group = { category: string; lines: Line[] };

export type ShoppingList = {
  source: "cart" | "plan";
  checkout_id: number | null;
  groups: Group[];
  total_paise: number | null;
  this_week_paise: number;
  last_week_paise: number;
  note: string | null;
  proposals: Proposal[]; // orders waiting for the household's OK
};

export type Proposal = { id: number; summary: string };

export type Turn = {
  reply: string;
  cut_short: boolean;
  proposals: Proposal[];
  list: ShoppingList;
  heard?: string; // voice only: what was heard
  audio?: string | null; // voice only: the spoken reply as base64 MP3
  swiggy_setup_needed?: boolean; // a tool found Swiggy logged out or without an address
};

export type OrderResult = {
  proposal_status: string;
  checkout_id: number;
  status: string;
  message: string | null;
  payment_url: string | null;
};

export type PaymentResult = { status: string; message: string | null };

export type SwiggyStatus = {
  connected: boolean;
  login_expires_at: string | null; // changes with every new login
  address_label: string | null;
  address_chosen: boolean;
  works_only_here: boolean; // the login finishes only on the computer that runs Pantrio
  to_link: number; // products from past orders not matched to a pantry item yet
};

export type SwiggyAddress = { id: string; label: string | null; line: string };

export type SwiggyAddresses = {
  addresses: SwiggyAddress[];
  suggested_id: string | null;
  chosen_id: string | null;
};

export type Me = { name: string; household: string; bot_username: string | null };

export type SignedIn = { token: string; name: string };

export type LoginStart = { code: string; link: string; expires_at: string };

export type LoginCheck =
  | { status: "waiting" }
  | { status: "expired" }
  | { status: "done"; token: string; name: string };

export type Week = {
  week_start: string;
  total_paise: number;
  by_category: Record<string, number>;
  over_budget: boolean;
};

export type PantryRow = {
  name: string;
  category: string;
  stock: string | null;
  days_left: number | null;
  needs_info: boolean;
};

export type Purchase = {
  bought_on: string;
  source: string;
  store: string | null;
  total_paise: number;
  lines: number;
};

export type Dashboard = {
  household: string;
  budget_paise: number | null;
  weeks: Week[];
  pantry: PantryRow[];
  pantry_note: string | null;
  purchases: Purchase[];
};

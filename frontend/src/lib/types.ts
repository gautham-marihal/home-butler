// What the backend's /web/... routes send back. Money is in paise (whole numbers).

export type Line = {
  name: string;
  detail: string | null;
  quantity: number | null; // packs; unknown when the pack size is not known yet
  price_paise: number | null;
  pick_id?: number | null; // a store pick the household added: packs can change, or it can go
  image_url?: string | null; // the product's photo, for added picks
};

// One store product on the board, for one thing the household asked about
export type Pick = {
  id: number;
  store: StoreKey; // the store it comes from
  wanted: string; // the thing asked for, e.g. "Butter"
  state: "to_buy" | "at_home" | "on_list" | "not_found";
  note: string | null; // e.g. "About 1 l at home"
  name: string | null; // the store's product name
  brand: string | null;
  size: string | null;
  price_paise: number | null;
  mrp_paise: number | null;
  image_url: string | null;
  in_stock: boolean;
  quantity: number;
  status: "suggested" | "added" | "ordered";
};

// store_name: "Swiggy" or "Zepto", as the app shows it
// range: a brand's choices ("magnum"), chosen one by one, so no Add all
export type Board = { title: string; store: StoreKey; store_name: string; range: boolean; picks: Pick[] };

export type Group = { category: string; lines: Line[] };

export type ShoppingList = {
  source: "cart" | "plan";
  store: StoreKey; // where orders go now
  store_name: string;
  checkout_id: number | null;
  cart_store: StoreKey | null; // the store of the cart waiting for an OK
  cart_store_name: string | null;
  fees_extra: boolean; // Zepto: the total is the items; Zepto's fees come on top
  groups: Group[];
  total_paise: number | null;
  this_week_paise: number;
  last_week_paise: number;
  note: string | null;
  proposals: Proposal[]; // orders waiting for the household's OK
  board: Board | null; // store picks on show for what the household asked about
  dishes: DishBoard | null; // dish ideas on show (a party or a meal)
};

// --------------------------------------------------
// Meals: dish ideas, recipes and the food plan
// --------------------------------------------------

// One ingredient, scaled to the people eating. state: at home, to buy, or a staple
// (salt, oil, spices: assumed at home). take_off: what "Cooked" takes off the pantry.
export type DishIngredient = {
  name: string;
  text: string; // "900 g", "3", "2.5 tbsp" or "to taste"
  state: "at_home" | "buy" | "staple";
  note: string | null; // e.g. "About 500 g at home"
  take_off: { amount: number; unit: string; text: string } | null;
};

// Unsplash photos credit the photographer; AI pictures say so
export type DishPhoto = {
  url: string;
  source: "unsplash" | "ai";
  alt: string | null;
  photographer: string | null;
  photographer_url: string | null;
};

export type Dish = {
  id: number;
  title: string; // the occasion, e.g. "Party snacks"
  day: string | null; // YYYY-MM-DD
  meal: string | null;
  people: number;
  name: string;
  kind: string | null; // e.g. "Starter"
  minutes: number | null;
  time_note: string | null; // e.g. "1 hour to marinate"
  tags: string[];
  status: "suggested" | "planned" | "cooked";
  ingredients: DishIngredient[];
  steps: string[];
  at_home: number; // ingredients at home (staples count)
  total: number;
  to_buy: number;
  photo: DishPhoto | null; // null until asked for (GET /dishes/{id}/photo)
  used: { name: string; text: string }[] | null; // taken off when cooked
  cooked_at: string | null;
};

export type DishBoard = {
  title: string;
  day: string | null;
  meal: string | null;
  people: number;
  household_people: number; // people who live there: the rest are guests
  dishes: Dish[];
};

export type FoodPlan = { planned: Dish[]; cooked: Dish[]; household_people: number };

// What each meal change answers: the list (with the ideas) and the food plan
export type MealsAnswer = { list: ShoppingList; meals: FoodPlan };

export type AddMissing = MealsAnswer & {
  added: { for: string; product: string; packs: number }[];
  not_added: { for: string; why: string }[];
};

export type Proposal = { id: number; summary: string; store: StoreKey };

export type Turn = {
  reply: string;
  cut_short: boolean;
  proposals: Proposal[];
  list: ShoppingList;
  heard?: string; // voice only: what was heard
  audio?: string | null; // voice only: the spoken reply as base64 MP3
  swiggy_setup_needed?: boolean; // a tool found Swiggy logged out or without an address
  zepto_setup_needed?: boolean; // the same for Zepto
  picks_shown?: boolean; // this answer put a new board of picks up
  dishes_shown?: boolean; // this answer put new dish ideas up
  follow_ups?: string[]; // what the household might say next, from the assistant
};

// The order preview page: what a proposal holds, laid out for checking before Confirm
export type PreviewItem = {
  name: string;
  size: string | null;
  packs: number;
  each_paise: number | null;
  total_paise: number | null;
};

// One line of the store's bill: Zepto's in paise, Swiggy's as Swiggy wrote it (text)
export type BillRow = {
  label: string;
  paise: number | null;
  text: string | null;
  kind: "items" | "discount" | "fee";
};

// Name and full address are read from the store when the preview opens (never stored);
// the phone is the household's own, saved in Pantrio
export type DeliveryContact = {
  name: string | null;
  phone: string | null;
  address_label: string | null;
  address_line: string | null;
  read_failed: boolean;
};

export type OrderPreview = {
  proposal_id: number;
  proposal_status: string;
  store: StoreKey;
  store_name: string;
  items: PreviewItem[];
  packs: number;
  bill: BillRow[];
  total_paise: number | null;
  preview_words: string | null; // Zepto's preview in words, for an older review
  payment: string | null;
  contact: DeliveryContact;
};

export type OrderResult = {
  proposal_status: string;
  store: StoreKey;
  checkout_id: number;
  status: string;
  message: string | null;
  payment_url: string | null;
};

export type PaymentResult = { status: string; message: string | null };

// The stores Pantrio can order from
export type StoreKey = "swiggy" | "zepto";

// A store's connection (Swiggy or Zepto)
export type StoreStatus = {
  connected: boolean;
  login_expires_at: string | null; // changes with every new login
  address_label: string | null;
  address_chosen: boolean;
  works_only_here: boolean; // the login finishes only on the computer that runs Pantrio
};

export type SwiggyStatus = StoreStatus & {
  to_link: number; // products from past orders not matched to a pantry item yet
};

export type ZeptoStatus = StoreStatus & {
  orders_imported: number; // delivered Zepto orders already in spending
};

// What one "Bring in past orders" did (each run reads up to 20 new orders)
export type ZeptoImport = {
  imported: number;
  already_recorded: number;
  not_delivered: number; // cancelled or still on the way
  refunded: number;
  unreadable: number;
  more_waiting: number; // new orders left for the next run
  unlinked_names: string[]; // products not matched to a pantry item yet
};

export type StoreAddress = { id: string; label: string | null; line: string };

export type StoreAddresses = {
  addresses: StoreAddress[];
  suggested_id?: string | null; // Swiggy suggests one
  chosen_id: string | null;
};

export type SwiggyAddresses = StoreAddresses & { suggested_id: string | null };

export type Me = {
  name: string;
  household: string;
  bot_username: string | null;
  store: StoreKey; // the store orders go to
};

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

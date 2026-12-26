import type {
  AddMissing,
  Dashboard,
  DishPhoto,
  LoginCheck,
  LoginStart,
  Me,
  MealsAnswer,
  OrderPreview,
  OrderResult,
  PaymentResult,
  ShoppingList,
  SignedIn,
  StoreAddresses,
  StoreKey,
  SwiggyAddresses,
  SwiggyStatus,
  Turn,
  ZeptoImport,
  ZeptoStatus,
} from "./types";

// Talks to the backend's /web/... routes. The session token is kept in localStorage
// and sent as "Authorization: Bearer <token>".

const TOKEN_KEY = "pantrio.session";

// The session is missing, expired or no longer valid: show the sign-in page
export class SignInNeeded extends Error {}

// Any other refusal; the message is the backend's own explanation
export class ApiError extends Error {}

export function savedToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function saveToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token);
}

export function forgetToken() {
  localStorage.removeItem(TOKEN_KEY);
}

function errorText(body: unknown) {
  const detail = (body as { detail?: unknown } | null)?.detail;
  return typeof detail === "string" ? detail : "Something went wrong; please try again";
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = savedToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");

  const response = await fetch(`/web${path}`, { ...init, headers });
  const body: unknown = await response.json().catch(() => null);
  if (response.status === 401) {
    forgetToken();
    throw new SignInNeeded(errorText(body));
  }
  if (!response.ok) throw new ApiError(errorText(body));
  return body as T;
}

function post<T>(path: string, json?: object) {
  return call<T>(path, { method: "POST", body: json ? JSON.stringify(json) : undefined });
}

function put<T>(path: string, json: object) {
  return call<T>(path, { method: "PUT", body: JSON.stringify(json) });
}

// --------------------------------------------------
// 1. SIGNING IN
// --------------------------------------------------

export const loginInTelegram = (initData: string) =>
  post<SignedIn>("/login/telegram", { init_data: initData });
export const startLogin = () => post<LoginStart>("/login/start");
export const checkLogin = (code: string) => post<LoginCheck>("/login/check", { code });
export const getMe = () => call<Me>("/me");

// --------------------------------------------------
// 2. SHOPPING
// --------------------------------------------------

export const getList = () => call<ShoppingList>("/list");
export const sendText = (text: string) => post<Turn>("/messages", { text });

export function sendVoice(recording: Blob) {
  // The body is the recording itself; its type tells the backend the format
  return call<Turn>("/voice", {
    method: "POST",
    body: recording,
    headers: { "Content-Type": recording.type || "audio/webm" },
  });
}

export const getOrderPreview = (id: number) => call<OrderPreview>(`/proposals/${id}/preview`);
export const savePhone = (phone: string) => put<{ phone: string }>("/phone", { phone });
export const confirmProposal = (id: number) => post<OrderResult>(`/proposals/${id}/confirm`);
export const declineProposal = (id: number) =>
  post<{ proposal_status: string }>(`/proposals/${id}/decline`);
export const checkPayment = (checkoutId: number) =>
  post<PaymentResult>(`/checkouts/${checkoutId}/payment`);

// The board of Swiggy picks: each answers with the whole list again
export const addPick = (id: number) => post<ShoppingList>(`/picks/${id}/add`);
export const addAllPicks = () => post<ShoppingList>("/picks/add-all");
export const setPickPacks = (id: number, packs: number) =>
  put<ShoppingList>(`/picks/${id}/packs`, { packs });
export const removePick = (id: number) => call<ShoppingList>(`/picks/${id}`, { method: "DELETE" });
export const closeBoard = () => post<ShoppingList>("/board/close");

// --------------------------------------------------
// 3. CONNECTING SWIGGY
// --------------------------------------------------

export const getSwiggy = () => call<SwiggyStatus>("/swiggy");
export const startSwiggyLogin = () => post<{ login_url: string }>("/swiggy/login");
export const getSwiggyAddresses = () => call<SwiggyAddresses>("/swiggy/addresses");
export const chooseSwiggyAddress = (addressId: string) =>
  put<SwiggyStatus>("/swiggy/address", { address_id: addressId });

// The store orders go to (Swiggy or Zepto)
export const chooseStore = (store: StoreKey) => put<{ store: StoreKey }>("/store", { store });

// --------------------------------------------------
// 3b. CONNECTING ZEPTO
// --------------------------------------------------

export const getZepto = () => call<ZeptoStatus>("/zepto");
export const startZeptoLogin = () => post<{ login_url: string }>("/zepto/login");
export const getZeptoAddresses = () => call<StoreAddresses>("/zepto/addresses");
export const chooseZeptoAddress = (addressId: string) =>
  put<ZeptoStatus>("/zepto/address", { address_id: addressId });
// Read-only on Zepto: delivered orders into spending (and stock, for matched products)
export const importZeptoOrders = () => post<ZeptoImport>("/zepto/import-orders");

// --------------------------------------------------
// 4. MEALS: DISH IDEAS AND THE FOOD PLAN
// --------------------------------------------------
// Each change answers with the list (the ideas are in it) and the food plan

export const getMeals = () => call<MealsAnswer>("/meals");
export const planDish = (id: number) => post<MealsAnswer>(`/dishes/${id}/plan`);
export const unplanDish = (id: number) => call<MealsAnswer>(`/dishes/${id}/plan`, { method: "DELETE" });
export const setDishPeople = (id: number, people: number) =>
  put<MealsAnswer>(`/dishes/${id}/people`, { people });
// What the dishes need and is not at home onto the list (it plans them too); nothing is ordered
export const addDishIngredients = (ids: number[]) =>
  post<AddMissing>("/dishes/add-missing", { dish_ids: ids });
export const markCooked = (id: number, used: { name: string; amount: number; unit: string }[] = []) =>
  post<MealsAnswer>(`/dishes/${id}/cooked`, { used });
export const undoCooked = (id: number) => post<MealsAnswer>(`/dishes/${id}/uncook`);
export const closeDishIdeas = () => post<MealsAnswer>("/dishes/close");
// Asked by each card on its own, so replies never wait for photos
export const getDishPhoto = (id: number) => call<{ photo: DishPhoto | null }>(`/dishes/${id}/photo`);

// --------------------------------------------------
// 5. DASHBOARD
// --------------------------------------------------

export const getDashboard = () => call<Dashboard>("/dashboard");

// A message to show for a failed call; a lost session sends the person to sign in
export function explain(error: unknown, onSignedOut: () => void) {
  if (error instanceof SignInNeeded) {
    onSignedOut();
    return "";
  }
  return error instanceof Error ? error.message : "Something went wrong; please try again";
}

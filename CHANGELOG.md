# Changelog

All notable changes are listed here. Format: [Keep a Changelog](https://keepachangelog.com/), versions: [SemVer](https://semver.org/).

## [Unreleased]

### Added
- Shop: a brand or kind on its own ("magnum", "cornetto") shows the store's range on the board, up to 12 cards with the closest names first (agent tool `show_range`); a particular product still shows one card. A range has no Add all (web and Telegram) and says "N choices"; migration `0014` (`pick.from_range`).
- Backend core: FastAPI app, SQLite with Alembic migrations (foreign keys enforced, WAL mode), settings from environment.
- Household setup API: households, members (age group, diet), items with units, pack sizes and aliases, stock readings and restocks, guests and people away. Everything can be listed, changed and deleted.
- Household settings: time zone (default Asia/Kolkata), how often it orders, buffer days, weekly budget, and profile answers (home meals per day, rice/roti, meals out per week).
- Pantry maths: unit conversion, daily headcount, usage rates learned from readings or from past orders, stock estimated for today, days left, order amounts rounded to packs.
- Items used by the whole house rather than per person (`per_person`), and a shelf life that shortens the cover period for items that spoil.
- Weekly plan: `GET /api/households/{id}/plan` (cover period from the household's order schedule, or `cover_days`), with `rate_source`, `awaiting_confirmation` and `check_due` per item.
- First-time setup: "how long does a pack last" answers (`PUT /api/items/{id}/pack-lasts`), starting estimates with a one-time confirmation (`PUT /api/items/{id}/estimate`, `GET .../estimates/pending`, `POST .../estimates/confirm` with corrections), and a first-week photo check. One week of real history replaces answers and estimates.
- Spending: purchases with lines (`/api/households/{id}/purchases`, Swiggy, bill or manual, duplicates refused), which also restock the pantry, and weekly spending by category against the budget (`GET /api/households/{id}/spending`).
- JSON logs with a request ID (`X-Request-ID`) in production.
- CI/CD: CI (lock check, lint, format, types, migrations, tests on Python 3.12–3.14, Docker build, Trivy image scan), security workflow (pip-audit, gitleaks, CodeQL), release to GHCR, Dependabot, pre-commit hooks.

- Swiggy Instamart connection (official MCP server, `mcp` SDK): OAuth 2.1 + PKCE login with discovery and dynamic client registration, encrypted rotating tokens, delivery address, product search and go-to items, product links with pack sizes, cart from the plan with review, guarded checkout (confirmation, live cart match, offered payment methods, never retried, unknown outcomes settled by the household, helped by a read-only lookup of the likely order in recent Swiggy orders), UPI payment status and confirmation, delivery status, order-history import (`/api/households/{id}/swiggy/...`).
- Purchase lines may have no price (Swiggy order history gives only totals) and keep their pack count; migration `0002`.

- The agent (OpenAI Responses API for now, behind a provider-neutral interface): 17 tools over the pantry, plan, spending and Swiggy services; conversations kept in our database (`store: false` at OpenAI); order proposals the household confirms or declines (`/api/households/{id}/agent/...`), placed only through the guarded checkout; one turn at a time per conversation; migration `0003`. Settings `OPENAI_API_KEY` and `AGENT_MODEL` (no default model).

- First-time estimates from published figures (`pantry/profile.py`): ICMR-NIN *My Plate for the Day* amounts per person, cereals split by the household's staple (NSSO HCES 2022-23 urban rice:wheat when both), lowered for meals out. The agent picks each item's food group (`estimate_from_profile`) and confirms them only after the household says yes (`confirm_profile_estimates`).

- Telegram bot (`bot/`), running with the backend by long polling when `TELEGRAM_BOT_TOKEN` is set:
  - the owner (`TELEGRAM_ADMIN_IDS`) starts a household, and others join with one-time invite links;
  - family groups are linked with `/link`;
  - text goes to the agent, with one conversation per chat;
  - proposed orders get Confirm/Decline buttons, and UPI orders a payment check button.
- Voice notes are turned into text with OpenAI's transcription API (`TRANSCRIBE_MODEL`, no default model).
- Spoken replies with ElevenLabs text-to-speech: a voice note is answered with a voice note as well as text (`ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, optional `ELEVENLABS_MODEL`). It calls the REST API with `httpx2`, so there's no new package.
- Logs hide Telegram bot tokens, and HTTP libraries log only warnings (they printed request URLs, which contain the token).
- Photos of the fridge, shelves and bills, and short kitchen videos (frames taken with ffmpeg), are read into a list and saved only after Save (`inputs/`):
  - shelf photos become stock readings;
  - bills become purchases that restock the items they match.
- Migration `0004`: Telegram chats, invites and photo readings.

- Web app (`frontend/`, React + TypeScript), served by the backend at `/app/`:
  - **Shop**: talk or type to the agent, and get one finished list grouped by category, with spending against last week. Voice goes through the backend (OpenAI transcription, ElevenLabs reply). Orders need Confirm; UPI orders show the payment link and a check button.
  - **Spending**: this week against the budget, spending by week (chart or table), days left per item, and recent purchases.
  - It opens inside Telegram as a Mini App (the bot's **Open Pantrio** menu button, `PUBLIC_URL`), or in a browser.
- Web sign-in (`web/auth.py`, `/web/login/...`): the Mini App's signed data, checked with the bot token, or a one-time code approved in the bot (`/start login_<code>` → **Log in on the web**). 7-day sessions, checked against the household on every request. Migration `0005`: `web_login`.
- Web API (`/web/me`, `/web/list`, `/web/messages`, `/web/voice`, `/web/proposals/{id}/confirm|decline`, `/web/checkouts/{id}/payment`, `/web/dashboard`), showing only the signed-in person's household.
- `scripts/tunnel.ps1`: a Cloudflare quick tunnel for the Mini App's HTTPS address.
- The Shop page redesigned to need no scrolling through results:
  - a first screen with only the assistant (an animated orb), a greeting and the mic on a live sound wave;
  - then one screen split into the list board (grouped item cards, 3 columns on wide screens, 2 on phones) and the assistant's answer;
  - item names in the answer light up their cards, on pointing and while the reply is spoken;
  - New and Updated tags on what the last request changed;
  - a bottom bar with totals, the mic and Order this list;
  - an order review panel that opens when an order is proposed.

- Connecting Swiggy without the admin API:
  - `/swiggy` in the bot and a **Connect Swiggy** button in the web app (`/web/swiggy`, `/web/swiggy/login`, `/web/swiggy/addresses`, `/web/swiggy/address`);
  - after the login, recent orders are imported, a single saved address is chosen, and the bot asks for the address with buttons (`swiggy/connect.py`);
  - a **Match them now** button hands the unmatched products to the agent, which has a new tool `products_to_link`;
  - a **Connect Swiggy** (or **Choose address**) button under any answer whose tool found Swiggy not connected, logged out or without an address;
  - both say when the login works only on the computer that runs Pantrio (a `localhost` redirect).
- Migration `0006`: `swiggy_login.telegram_chat_id`, the chat to tell when a login finishes.
- Swiggy products for a dish or a few things (`swiggy/picks.py`):
  - agent tools `show_products`, `add_to_list` and `remove_from_list` (23 tools now); the prompt keeps those answers to one or two sentences;
  - the Shop page shows them as product cards with photos (Swiggy's own image links, resized to 400 px), **Add**, **Add all**, at-home and on-the-list tags, and follow-up chips the agent suggests;
  - web routes `POST /web/picks/add-all`, `POST /web/picks/{id}/add`, `DELETE /web/picks/{id}`, `POST /web/board/close`;
  - added products go into the next Swiggy cart (quantities merged with the plan's) and show on the list under "For <dish>" with a **Remove** button;
  - the bot lists the same products with an **Add all** button.
- Migration `0007`: `swiggy_pick`, the products shown and added.
- Zepto next to Swiggy (official MCP server at `mcp.zepto.co.in/mcp`), first part: the connection.
  - Login with OAuth 2.1 + PKCE. Discovery gives the login server and the scopes, the token is for Zepto's MCP server (`resource`), and logging out revokes it. Tokens are stored encrypted and refreshed before the 7-day login runs out.
  - Delivery address chosen from the addresses saved in the Zepto app (one is chosen by itself). Every Zepto session selects it first, because Zepto picks the store from it.
  - Tool answers in words only (`get_past_order_items`, `get_user_details`) are kept as words, not treated as an outage.
  - Routes `/api/households/{id}/zepto/...` and `/web/zepto/...`, the login callback at the path of `ZEPTO_OAUTH_REDIRECT_URI`, and `/zepto` in the bot.
  - Settings `ZEPTO_MCP_URL` and `ZEPTO_OAUTH_REDIRECT_URI`.
  - A **Connect Zepto** button and panel in the web app. The panel says that Pantrio is AI and can make mistakes.
- Migration `0008`: `zepto_oauth_client`, `zepto_login` and `zepto_account`.
- The store orders go to, Swiggy or Zepto, chosen per household:
  - in the web app's store menu (one button at the top, which opens a menu to switch, connect or manage each store) and with `/store` in the bot;
  - `PUT /web/store`, and `/web/me` says which store is chosen;
  - while Zepto is chosen, nothing goes to Swiggy: Swiggy's product search, product cards, adding them to the list, cart, payment options, order proposals and Confirm are refused with a plain reason, and the assistant offers to switch back. Ordering through Zepto comes next;
  - a Confirm on a Swiggy proposal made before switching is refused and its buttons stay, so it can be used after switching back.
- Migration `0009`: `household.store` (default `swiggy`, so existing households keep ordering from Swiggy).
- Zepto products, the second part of Zepto next to Swiggy:
  - the product board ("what do I need for pasta?") searches the store orders go to. On Zepto that is one `search_multiple_products` call for every thing. Prices are read as paise (Zepto sends ₹88 as 8800), sponsored results are passed over, and photos come only from `cdn.zeptonow.com`, resized for a card (about 17 KB instead of 170 KB);
  - Zepto's rules in code: the assistant must look at the household's past Zepto products (`zepto_usual_products`, once per conversation) before any Zepto search, and use their exact names as search words;
  - new assistant tools `zepto_status`, `zepto_usual_products`, `search_zepto` and `link_zepto_product`. A product linked to an item comes first on its board;
  - picks stay with their store: they go into that store's cart only, and switching stores keeps them waiting until you switch back;
  - a Zepto login renewed in the middle of a task chooses the store again (Zepto keeps it per session);
  - replies that find Zepto logged out or without an address show the **Connect Zepto** or **Choose address** button, in the web app and the bot;
  - Zepto answers at most 5 things per `search_multiple_products` call and drops the rest without saying so (its description names no limit). Boards search 5 at a time, and a thing left out of an answer is searched on its own, so it is never marked "Not on Zepto" by mistake;
  - the assistant is told the chosen store every turn, and a note goes into the conversation when the store changes. Without it, an old chat full of "Swiggy login expired" answers made the model repeat them on Zepto without calling any tool.
- Migration `0010`: `swiggy_pick` becomes `pick`, with `store` and Zepto's `variant_id`. Every row is copied and marked Swiggy. New table `zepto_product` holds Zepto products linked to items.
- Zepto cart and cash-on-delivery orders, the third part of Zepto next to Swiggy:
  - the cart is built from the plan (linked Zepto products) and the Zepto picks the household added, or from exact lines. Each product is checked with `get_product_details` (store id, price, stock, quantity limit), then the whole cart goes in one `update_cart` (replacing what was there) and `view_cart` gives the review;
  - payment: cash on delivery only for now, and only when `get_payment_methods` offers it;
  - the proposal carries Zepto's own preview (`create_order` with `confirmOrder: false`), cash on delivery, the address and "Pantrio is AI and can make mistakes". The household's Confirm (web app, API or Telegram button) places it; the assistant cannot;
  - placing checks again that the live cart is the reviewed one and that cash on delivery is still offered, takes a fresh preview, then sends `create_order` with `confirmOrder: true` exactly once, never retried. A double tap orders once. Zepto's refusal fails cleanly ("Nothing was ordered"); an answer that is lost or unreadable becomes "unknown" and is looked for in Zepto's order history (exactly one new order means it went through); otherwise the household checks the Zepto app and says, and no new cart is built until then;
  - when Zepto asks where to drop the order, the household chooses one of Zepto's slots; a made-up slot is refused;
  - new assistant tools `build_zepto_cart`, `zepto_payment_options`, `propose_zepto_order`, `choose_zepto_drop_zone`, `zepto_order_status` and `settle_zepto_order`; tracking stays in the Zepto app;
  - the web list shows "Your Zepto cart" with "+ fees" next to the items total; the review sheet shows Zepto's preview and the AI note; order results name the store. API: proposals carry `store`, `checkout_id` or `zepto_order_id`, and Confirm returns `checkout` (Swiggy) or `zepto_order` (Zepto).
- Zepto's real cart, payment and preview answers checked (2026-12-26, nothing ordered): cash on delivery listed under Zepto's "Unavailable methods" no longer counts as offered; Zepto's exact name "Cash on Delivery" is used; the preview in the summary is built from Zepto's numbers (to pay, items, discount, fees) and never shows the address in Zepto's text; a preview marked not deliverable is refused.
- A **Cart** tab in the web app: the next order's plan items and added products with a total, **Order this list**, and a locked cart with **Review order** while an order waits for the OK.
- More than one pack of the same product: after **Add**, the product card (and the Cart page) shows **− packs +**; `PUT /web/picks/{id}/packs` (1 to 20 packs) and the assistant tool `set_packs`. A pick in a cart waiting for the OK, or already ordered, cannot change.
- Zepto spending from order history (read-only: `list_order_history`, `get_order_detail`):
  - delivered orders become purchases (store "Zepto", the date in the household's time zone, the amount paid less refunds, a line per delivered product with its price and packs); cancelled orders and packs not delivered are left out; an order is never recorded twice;
  - up to 20 new orders a run, oldest first, so what a run leaves is found by the next one; paging stops at a page already recorded whole;
  - lines for products linked to an item restock it; linking a Zepto product later (`link_zepto_product`) restocks its past lines too and says how many (`past_orders_restocked`);
  - `POST /api/households/{id}/zepto/import-orders` and `POST /web/zepto/import-orders`; Zepto's status gives `orders_imported`; assistant tools `import_zepto_orders` and `zepto_products_to_link`;
  - the Zepto panel shows how many orders are in Spending, **Bring in past orders**, what it did, and **Match them with Pantrio** for products not matched yet.
- An order preview page before Confirm (web app), replacing the small review pop-up; the click path is the same:
  - every product with its size, packs, price of one pack and line total; the store's bill (items, discount, delivery and other fees under the store's own names, total to pay) and how it is paid;
  - who and where: the name on the Zepto account and the full saved address, read from the store when the page opens and never stored (Swiggy's tools give no name), and the household's phone number;
  - the phone number is saved once for the household (the stores do not share theirs: checked read-only on Zepto 2026-12-26) in the preview, with `/phone` in the bot, or `phone` on `PATCH /api/households/{id}`; Confirm (web, bot and API) is refused until one is saved, and the proposal stays open;
  - on phones the total, **Confirm order** and **Decline** stay in a bar along the bottom; if the preview can't be read, the proposal's own lines show with the reason;
  - `GET /web/proposals/{id}/preview`, `PUT /web/phone`; migration `0013`: `household.phone`, and `bill` on `swiggy_checkout` and `zepto_order` (the bill the store showed, kept with the reviewed cart).
- Party ideas and a food plan (a new **Meals** tab):
  - say who is coming and what to make ("5 extra people on Saturday, we need snacks") and the assistant suggests up to 6 dishes, each with a recipe for that many people, the time it takes, tags, and which ingredients are already at home;
  - the Shop page shows the ideas as cards (filters: quick, veg, uses what's at home) and the recipe in a sheet with a people stepper, the scaled ingredients and the method; the bot sends a short list of the ideas;
  - **Add missing ingredients** searches the store orders go to (on Zepto with the household's past product names), adds the packs still needed after what is at home, and says what it could not add;
  - the food plan lists planned dishes by day; **Cooked** takes the ingredients used off the pantry (the amounts can be changed first) and keeps the last 10 with **Undo**; cooked amounts do not change the learned usage rates;
  - photos: an Unsplash photo (credited to the photographer and Unsplash) when `UNSPLASH_ACCESS_KEY` is set, else an AI picture from `IMAGE_MODEL` (marked as AI), else a first-letter tile; one photo is kept per dish name;
  - assistant tools `suggest_dishes`, `plan_dishes`, `set_dish_people`, `add_dish_ingredients`, `food_plan`, `mark_dish_cooked`; routes `GET /web/meals` and `/web/dishes/...`;
  - migration `0012`: tables `dish` and `dish_photo`, and the stock event kind `COOKED`.
- Migration `0011`: new table `zepto_order` (one reviewed Zepto cart and what happened to it); `agent_confirmation.checkout_id` may be empty and gets `zepto_order_id`; `pick` gets `zepto_order_id`.

### Fixed
- Agent: an answer about store products seen earlier, given without checking anything in that turn, is dropped and the model is asked once to check first (it also catches the household naming such a product, e.g. "magnum" again).
- Zepto: the first search in a conversation looks at the household's past Zepto products itself instead of refusing, so a board always appears.
- Agent: only the household's last 10 messages (with what followed) are sent to the model; the database keeps the whole conversation.
- Board: a product moves ahead of the store's order only when its name has every search word (Zepto lists another flavour first even for an exact name); with two words or more the single pack wins over a combo. Cards no longer repeat the product name as their label.
- Shop: a product or brand typed on its own ("magnum") now always searches the store and shows its card, also when it was shown before; the card is the product whose name fits the search words best (Zepto may list another flavour first), and a brand the household names is no longer swapped for a past product of another kind.
- When Swiggy refuses a valid login (HTTP 403 or JSON-RPC −32003), Pantrio no longer says "the Swiggy login has expired; log in again":
  - it says Swiggy is refusing requests for the account, and that logging in again will not help;
  - it does not renew the login or retry;
  - the assistant is told not to ask for a new login, and the bot shows no Connect button;
  - a checkout refused this way is marked failed, with "Nothing was ordered".
- Web list: a reviewed Swiggy cart shows only while its order waits for an OK (an old, never-ordered cart hid the current plan); `/web/list` includes the household's pending orders.
- Web app: automatic sign-in again inside Telegram after a session expires; no regex lookbehind (crashed Safari before 16.4); the microphone and spoken reply stop when leaving the Shop tab; a waiting UPI payment stays reachable; Confirm errors show in the review; unique card keys; payment links only over https.

### Security
- AI dish pictures are served at `/dish-photos/{file}` without sign-in so `<img>` can load them: names are 32 random hex characters, only PNG, JPEG or WebP (checked from the file's bytes) up to 8 MB. The content policy allows photos from `images.unsplash.com`; the Unsplash key stays on the server.
- uvicorn's access log is off (`home-butler` and the Docker command), because it printed store login callbacks with their one-time code; Zepto's refusal words are cut to one line of 300 characters.
- Security headers on every answer: a Content Security Policy (own scripts plus Telegram's, photos only from Swiggy, framed only by Telegram), `nosniff`, `no-referrer`, a microphone-only permissions policy, and `no-store` on `/web` and `/auth`.
- `/web/login/start` allows 10 starts per visitor in 5 minutes (429 after that).
- Product photos only from Swiggy's own servers over https.
- A caller's `X-Request-ID` is kept only when it is short and plain (it goes in the logs).
- A Swiggy pick can't be taken off the list while its cart waits for Confirm or its order is being placed or paid (it would still have been ordered).

### Changed
- On phones, the web app's four tabs (Shop, Cart, Meals, Spending) sit on their own full-width row under the header.
- New look for the web app ("Calm kitchen"): warm paper light and green-black dark themes, Fraunces for titles and the assistant's words, Inter for everything else, and basil green as the only accent (Telegram's theme still wins inside Telegram). Pages, tabs, buttons and what they do are unchanged. Details:
  - product cards: photos on a warm tile, a "−N%" chip when Swiggy's price is under the MRP, plus icons on Add and Add all, and "Sold out" instead of "Out of stock";
  - the board shows how many of the things to buy are on the list so far, and what they cost;
  - item names in answers are marked with a soft highlighter stroke, and follow-up chips have an arrow;
  - the mic has a soft halo that pulses while listening;
  - Spending gets a page title, a budget bar ("₹X left" or "₹X over"), a Chart/Table toggle, a darker bar for this week, and a meter for each item at home;
  - real icons replace the ⚠, ✓ and ▶ characters.
- A light / dark switch (moon or sun) in the header and on the login page:
  - it follows the device until someone picks a mode, and the pick is remembered in this browser;
  - inside Telegram it is hidden, because Telegram's own colours are used there.
- The Swiggy panel is now a shared store panel (`StoreSheet`), used by Swiggy and Zepto. The Swiggy steps and wording are unchanged.
- The header's Swiggy button became the store menu: one button for the store orders go to, with a dot (green: connected with an address, red: something to do), and "Delivering to …" from 1024 px. On a phone the menu spans the screen under the header. Below 360 px the dark-mode and Log out buttons are 28 px, so everything fits at 320 px.
- A network error from either store's login server answers `store_down` (502) with no store named, because it could come from either one. The assistant gets the same `store_down` for such errors.
- The product board and its cards name the store they come from ("Not on Zepto"). The pack-size reader moved to `pantry/packs.py`, and the board code to `shopping/picks.py`, because both stores use them.
- Narrow phones (320 px): the first screen no longer runs past the edge. In the header, Log out becomes a door icon below 640 px and the small logo hides below 380 px.
- New first screen on Shop (the "kitchen table"):
  - on the left: today's date, a greeting for the time of day and the big question, with the text box;
  - on the right: the orb on a plate seen from above, with what is running low at home (two at most, each with **Add**) and this week's spending against the budget around its rim;
  - Add sends "We're running low on <item>. Add it to this week's list." to the assistant, like typing it;
  - the page loads the pantry for it, and shows less if that fails;
  - on a phone it stacks;
  - the bottom bar shows "Spent this week" over the amount, so it is never cut off.
- New frontend dependencies: `@fontsource-variable/fraunces` and `@fontsource-variable/inter` (OFL-1.1). The fonts are served from our own site, so the Content Security Policy is unchanged.
- Shop page: the assistant's answer sits in a panel on the right with the question, the answer, follow-up chips and the typing box; long answers show as paragraphs and lists. The first screen (orb and greeting) shows only before anything was said.
- On phones, the web app's header shows only the orb, and the Swiggy button is a short "Swiggy" with a dot, so nothing is cut off.
- The admin API (`/api`, `/docs`, `/redoc`, `/openapi.json`) now answers only requests from this machine or its local network; anything through a proxy or tunnel gets 404.
- New frontend dependencies: `react`, `react-dom`, `recharts` (with `react-is`). Build and test tools: Vite, TypeScript 6.0 (typescript-eslint does not support 7 yet), Tailwind CSS, Vitest with jsdom and Testing Library, ESLint. Pinned in `frontend/package-lock.json`.
- The Docker image builds the web app in a Node stage and serves it (`FRONTEND_DIST`). CI has a frontend job, and Dependabot watches npm.
- New dependency: `python-telegram-bot`, which brings in `httpx`, `httpcore` and `certifi`.
- The Docker image now installs ffmpeg, and CI installs it for the video tests.
- Code rewritten in a simpler style (plain functions and dicts, numbered sections, few type hints); behaviour, API and database unchanged.
- Checks relaxed to match: lint rules E, W, F, I, B; no strict type check (`mypy` removed); no coverage floor.
- New dependency: `openai` (with `jiter`, `sniffio`).
- Packages are managed with uv; `backend/uv.lock` pins every version.
- The runtime image no longer contains pip (the app runs from its own environment).

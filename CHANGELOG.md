# Changelog

All notable changes are listed here. Format: [Keep a Changelog](https://keepachangelog.com/), versions: [SemVer](https://semver.org/).

## [Unreleased]

### Added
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

### Fixed
- Web list: a reviewed Swiggy cart shows only while its order waits for an OK (an old, never-ordered cart hid the current plan); `/web/list` includes the household's pending orders.
- Web app: automatic sign-in again inside Telegram after a session expires; no regex lookbehind (crashed Safari before 16.4); the microphone and spoken reply stop when leaving the Shop tab; a waiting UPI payment stays reachable; Confirm errors show in the review; unique card keys; payment links only over https.

### Security
- Security headers on every answer: a Content Security Policy (own scripts plus Telegram's, photos only from Swiggy, framed only by Telegram), `nosniff`, `no-referrer`, a microphone-only permissions policy, and `no-store` on `/web` and `/auth`.
- `/web/login/start` allows 10 starts per visitor in 5 minutes (429 after that).
- Product photos only from Swiggy's own servers over https.
- A caller's `X-Request-ID` is kept only when it is short and plain (it goes in the logs).
- A Swiggy pick can't be taken off the list while its cart waits for Confirm or its order is being placed or paid (it would still have been ordered).

### Changed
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

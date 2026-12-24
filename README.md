# Home Butler

A private household butler. Tell it what you have at home — by message, photo, bill, voice note or a short kitchen video — and it keeps the pantry, works out what to buy for the people in the house, builds the order on **Swiggy Instamart**, places it only after you confirm, and tracks weekly spending and what you can cook from what's left.

You use it through a **Telegram bot** and a **voice shopping web page** (talk, and get one finished list back — no scrolling). Both run on one Python backend.

> Status: phases 1–5 of 7 — backend core, pantry maths, the Swiggy Instamart connection, the agent with first-time estimates from published Indian figures, the Telegram bot (text, voice notes, photos, bills and kitchen videos), and the web app (voice shopping page and spending dashboard, also inside Telegram as a Mini App). See [Roadmap](#roadmap), and [BUILD_LOG.md](BUILD_LOG.md) for how each phase was built: decisions, bugs found and fixed, and what was verified.

## How it works

```
Telegram bot ─┐                   ┌─ Voice web page + dashboard
              └── Python backend ─┘
                   • Agent (OpenAI for now) with pantry and shopping tools
                   • Pantry, usage and quantity maths (plain, tested code)
                   • SQLite
                   └── Swiggy Instamart MCP (official)
```

**Quantity maths** lives in plain code, not in the language model:

- **Usage rate** per person per day, from the best source available, every plan:
  1. **Readings** covering at least a week: how stock went down between photos, bills or messages (restocks counted, impossible readings skipped).
  2. **Orders** covering at least a week: repeat purchases alone. People re-buy when running low, so what was bought before the latest order was used up since the first one.
  3. **The household's own answer**: "a 5 kg bag lasts us 3 weeks", asked once per item with no history. No OK needed: it is their data.
  4. **Confirmed estimate**: from published figures and the household profile (see [First-time estimates](#first-time-estimates)). The household confirms or corrects all estimates once; unconfirmed estimates are never ordered.
- **First-week check**: a week after setup, items still running on an answer or estimate are flagged `check_due`; one photo then gives a week of real readings, which take over.
- **Stock today** = last reading (or last purchase) + purchases since − what the household has eaten since.
- **Days left** = stock ÷ (rate × people at home). Items used by the whole house (oil, salt) can be set as not per person.
- **Cover period** = how often the household orders + its buffer days, cut short for items that spoil sooner (`shelf_life_days`).
- **Order amount** = what the household eats over the cover period (guests and people away included) − stock, rounded up to whole packs.
- "Today" is the household's own date (its time zone, Asia/Kolkata by default).
- Every plan line says where its rate came from (`rate_source`); items with nothing known are marked `needs_info`.

**Spending**: purchases (Swiggy orders, bills, manual entries) are stored with their lines in paise. A purchase with amounts also restocks the pantry. `GET /api/households/{id}/spending` gives weekly totals (Monday to Sunday) by category, against the weekly budget when one is set.

## First-time estimates

For items with no history and no "a pack lasts us…" answer, the butler can start from published Indian figures. The agent only says which food group an item is (rice, wheat, pulses, milk, oil, or none); the amounts are worked out in `pantry/profile.py`.

| Food group | Per person per day | Source |
|---|---|---|
| Cereals | 250 g | ICMR-NIN, *My Plate for the Day* (2,000 kcal), policy brief by R. Hemalatha, 2023, p. 2 |
| Pulses (eggs, fish or meat can replace part) | 85 g | same |
| Milk or curd | 300 ml | same |
| Fats and oils | 27 g | same |

- **Rice or roti:** cereals go to the household's staple. When they eat both, cereals are split the way urban India does: rice 4.281 kg and wheat 3.583 kg per person a month (NSSO *Household Consumption Expenditure Survey 2022-23*, NSS Report 591, Statement 5U, p. S29).
- **Meals out** lower the amounts, using the household's own answers (meals at home a day, meals out a week).
- **Several items in one group** (two dals) share its amount equally.
- **Not guessed:** an item measured differently from the figure (oil in litres, since the figure is in grams), items used by the house as a whole, and anything outside these groups. The butler asks how long a pack lasts instead.
- **Everyone counts as one adult portion.** The sources give adult amounts; the household corrects any item when it confirms.
- Every estimate shows its basis, waits for the household's one-time OK, and gives way to a week of real use.

## Swiggy Instamart

The butler talks to Swiggy's official Instamart MCP server (`mcp.swiggy.com/im`) through the official `mcp` Python SDK, following [Swiggy's Builders docs](https://mcp.swiggy.com/builders/docs/).

- **Login**: OAuth 2.1 with PKCE. Endpoints are discovered (RFC 9728 → RFC 8414), the client registers itself (RFC 7591), and the household logs in with phone + OTP on Swiggy's own page. Tokens are stored encrypted (`TOKEN_ENCRYPTION_KEY`) and refreshed before they expire; the refresh token rotates.
- **Products**: search or "go-to items", with pack sizes read from Swiggy's size text ("500 ml", "2 x 200 g"). A product is linked to a pantry item once; linking also restocks past orders of it.
- **Cart**: built from the plan (the shortfall, rounded once to Swiggy's pack) or from given lines, then read back for review: items, bill, amount to pay, address and every warning Swiggy gives.
- **Ordering, guarded in code**:
  - only a reviewed cart, only with `confirmed: true`, only with a payment method Swiggy offers for that cart now;
  - the live cart must still match what was reviewed (items, quantities, total, address), or the household reviews again;
  - `checkout` is sent once and never retried; the attempt is saved before it goes out, so a lost answer becomes "unknown" and nothing new is ordered until the household settles it. `GET .../checkouts/{id}/possible-orders` lists the recent Swiggy orders made around that moment and marks the likely one (same order id, or the same items and total); settling with that order's id puts it into spending and the pantry. The lookup only reads and never decides;
  - UPI: Swiggy's payment link is passed on; the payment is checked and the order confirmed only when Swiggy has not already done so;
  - Swiggy's own messages are shown as given; cancelling is by phone only (Swiggy's rule).
- **Order history**: `get_orders` (last 15 days) goes into spending; lines of linked products restock the pantry, which is what usage learns from.
- **Retries**: reads and cart updates back off (at most 30 s), 429 waits for `Retry-After`, a refused login is refreshed once.
- **Data kept**: ids, items, amounts and totals. No phone numbers or address text; the Swiggy user id only as a hash; tool arguments and answers are never logged.

Connecting:
1. Put `SWIGGY_OAUTH_REDIRECT_URI` and `TOKEN_ENCRYPTION_KEY` in `.env` (see `.env.example`), and restart.
2. Send `/swiggy` to the bot, or tap **Connect Swiggy** at the top of the web app, then **Log in to Swiggy**. Log in on Swiggy's own page with your phone number and the OTP.
3. Pantrio then does the rest:
   - it brings in your recent orders (the last 15 days);
   - it chooses your delivery address if you have one saved, and otherwise asks with a button per address;
   - it offers to match past products to pantry items, with the agent going through them one at a time.

The admin route `POST /api/households/{id}/swiggy/login` still works too. Swiggy allows `http://localhost` only for development, so until Swiggy approves the app the login finishes only in a browser on the computer that runs Pantrio (the bot and the page say so). Real users need Swiggy's approval (HTTPS redirect, and a data agreement because the agent's model provider processes data outside India).

## The agent

The household talks to the agent in plain words ("we have 1 litre of milk left", "my parents are here this weekend", "order for the week, cash"). It runs in this backend on OpenAI's Responses API for now, behind a small provider-neutral interface (`agent/model.py`), so another provider is one more adapter.

- **Tools, not guesses**: 23 tools over the services above: the plan, stock readings and restocks, "a pack lasts us…", starting estimates, guests and people away, settings, spending and purchases, and Swiggy (status, search, product links, products still to match, products for a dish or a few things, adding them to the list or taking them off, cart, payment options, order status, order history). When a tool finds Swiggy not connected, logged out or without a delivery address, the bot adds a **Connect Swiggy** or **Choose address** button under the answer, and the page opens its Swiggy panel. Quantities, prices and totals always come from these tools.
- **It cannot order**: `propose_order` only records a proposal (items, total, address, payment). The app shows it with Confirm and Decline; the household's tap calls `POST /api/households/{id}/agent/proposals/{pid}/confirm`, which places the order through the guarded checkout. A proposal is decided once (a double tap orders once); a newer cart withdraws it; the agent is told the outcome at the start of its next turn.
- **Each tool call is its own change**: committed when it works, rolled back and returned to the model as an error when it doesn't. A turn stops after 12 model calls; one turn at a time per conversation.
- **Nothing is kept at OpenAI**: requests use `store: false`; the conversation lives in our database and is sent each turn (reasoning comes back encrypted so it can be sent back too).
- **Model**: set `OPENAI_API_KEY` and `AGENT_MODEL` in `.env`. There is no default model; until both are set the agent answers 409 with what is missing.

API: `POST /api/households/{id}/agent/messages` `{text, conversation_id?}` → `{conversation_id, reply, proposals}`; `GET .../agent/conversations/{cid}`; `POST .../agent/proposals/{pid}/confirm` and `/decline`.

## Telegram bot

The bot runs inside the backend whenever `TELEGRAM_BOT_TOKEN` is set. It uses long polling, so it needs no public URL.

- **Who it answers**: only people in a household.
  - The owner, whose Telegram id is in `TELEGRAM_ADMIN_IDS`, starts a household with `/newhousehold <name>`.
  - Everyone else joins with a one-time link from `/invite`, which expires after 2 days.
  - Strangers get only their own Telegram id back, and the model is never called for them.
- **Family group**: add the bot to the group and send `/link`.
  - In a group, it answers only when mentioned or replied to, and only to members of the linked household.
  - For @mentions to reach it, turn off the bot's privacy mode in @BotFather (`/setprivacy` → Disable). Replies to the bot work either way.
- **Text**: goes to the agent. Each chat keeps its own conversation; `/new` starts a fresh one.
- **Swiggy**: `/swiggy` (in a private chat) gives a **Log in to Swiggy** button. After the login the bot says what it brought in and asks for the delivery address with one button per address. Later, `/swiggy` shows where orders go, with **Change address** and **Log in again**.
- **Orders**: a proposed order comes with **Confirm order** and **Decline** buttons.
  - Only a tap places the order, through the same guarded checkout as the API.
  - UPI orders get the payment link and an "I've paid - check" button.
- **Voice notes**: turned into text with OpenAI's transcription API (`TRANSCRIBE_MODEL`). The bot shows what it heard ("Heard: …"), then answers it like text.
  - With ElevenLabs set up (`ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`), the answer to a voice note also comes back as a voice note. Typed messages get text only.
  - Answers over 1,000 characters, and the order buttons, stay text only.
- **Photos and bills**: the agent's model reads them into a fixed JSON shape, and the bot shows the result with **Save** and **Cancel**.
  - Nothing is saved before Save.
  - A shelf photo becomes stock readings for the items in the pantry list.
  - A bill becomes a purchase in spending, and restocks the items it matches.
  - Anything that can't be matched is listed, not guessed.
- **Kitchen videos** (up to 20 MB): ffmpeg takes up to 8 frames spread over the video and drops near-duplicates. The frames are then read like one photo.
  - The Docker image includes ffmpeg. To run locally, install ffmpeg.

Setup:
1. Create a bot with @BotFather and put its token in `.env`.
2. Send `/start` to the bot to see your Telegram id, and add it to `TELEGRAM_ADMIN_IDS`.
3. Restart, then send `/newhousehold <name>`.

## Web app

A React + TypeScript page served by the backend at `/app/`, with two tabs. It is built to replace scrolling through search results: you say what you need and get one finished list on one screen.
- **Shop**: tap the mic and say what you need, or type it.
  - Before there is a list, the screen holds only the assistant (an animated orb), a greeting and the mic on a sound wave.
  - With a list, the screen splits: the list on the left as item cards grouped by category (one pick per item, quantities filled in), and the assistant's answer on the right.
  - Ask for a dish or a few things ("What do I need for white sauce pasta?") and the left side shows **Swiggy products** for it: one card per thing, with the photo, size, price (MRP struck through when lower) and an **Add** button, plus **Add all**. Things already at home or on this week's list are greyed and tagged, with **Add anyway**; sold-out and not-found things say so. The answer stays one or two sentences, with up to three follow-up suggestions from the agent. Added products join the list under "For <dish>" and go into the next Swiggy cart; a toggle switches between the products and the list. The bot shows the same products as a short list with an **Add all** button.
  - Item names in the answer are linked to their cards. Pointing at a name lights up its card, and so does hearing it in the spoken reply. Items the last request added or changed are tagged **New** or **Updated**.
  - The bar along the bottom holds the totals (this week against last week), the mic and **Order this list**. The sound wave follows your voice while you speak and the reply while it plays.
  - The recording goes to the backend, which turns it into text (OpenAI, `TRANSCRIBE_MODEL`) and speaks the answer (ElevenLabs), like voice notes in the bot.
  - A proposed order opens a review (items, total, address, payment) with **Confirm order** and **Decline**. Only Confirm places it, through the same guarded checkout. UPI orders show the payment link and an "I've paid – check" button.
  - The page shares the conversation of your private chat with the bot.
- **Spending**: this week against the weekly budget, spending by week (chart or table), what is left at home with days left, and recent purchases.
- **Swiggy button** (top right): **Connect Swiggy**, **Choose address**, or where orders go once set. It opens a panel that logs in on Swiggy's page, notices by itself when the login is done, lets you pick the address, and offers to match past products. On a phone it shows "Swiggy" with a dot.

Signing in goes through Telegram, with no passwords:
- **Inside Telegram** (Mini App): open it with the bot's **Open Pantrio** menu button. The page sends the data Telegram signed for it, and the backend checks the signature with the bot token.
- **In a browser**: tap **Log in with Telegram**. The bot asks "Log in to Pantrio on the web?", and tapping **Log in on the web** signs the page in.
  - The one-time code lasts 5 minutes and works once.
  - Only household members can approve it.
- Sessions last 7 days. Someone removed from the household loses access at once, and a new bot token signs everyone out.

Telegram needs an HTTPS address for the Mini App. On a home PC that comes from a Cloudflare quick tunnel. Step-by-step guide, with fixes for common problems: [docs/tunnel.md](docs/tunnel.md).
1. Install cloudflared (`winget install --id Cloudflare.cloudflared`).
2. Start the backend, then run `.\scripts\tunnel.ps1`.
3. Put the `https://….trycloudflare.com` address it prints in `PUBLIC_URL` in `.env`, then restart the backend. The bot sets its menu button to `PUBLIC_URL/app/`.

The address changes each time the tunnel starts. The admin API (`/api`, `/docs`, `/redoc`, `/openapi.json`) answers only requests from this machine or its local network, never through the tunnel. Through the tunnel only `/web` (signed-in) and `/app` are open.

Every answer carries security headers:
- a Content Security Policy: the page runs only its own scripts and Telegram's Mini App script, shows photos only from Swiggy, and can be framed only by Telegram;
- `nosniff`, `Referrer-Policy: no-referrer`, and a permissions policy that allows only the microphone;
- `Cache-Control: no-store` on `/web` and `/auth`.

A visitor can start at most 10 web logins in 5 minutes. Product photos are kept only when they come over https from Swiggy's servers.

## Project layout

```
backend/
  src/home_butler/
    agent/        the agent: model interface + OpenAI adapter, tools, order proposals, turn loop
    api/          FastAPI app, routes, request/response schemas
    bot/          Telegram bot: who may use it, chats and invites, messages and buttons
    core/         settings, errors, clock and time zones, money, logging
    db/           SQLAlchemy models and sessions (SQLite: foreign keys on, WAL)
    households/   households, members, guests and people away
    inputs/       voice notes to text, photos and video frames read into lists, Save/Cancel
    pantry/       units, headcount, usage, planner (pure maths); items, estimates, plan
    spending/     purchases and weekly spending
    swiggy/       login, MCP tools and retries, products, cart, guarded checkout, order history
    web/          the web app's sign-in (Mini App data, codes via the bot, sessions) and views
  migrations/     Alembic migrations
  tests/          unit/, integration/, api/
  uv.lock         exact package versions for every platform
frontend/         the web app: React + TypeScript (Vite, Tailwind, Recharts), tests with Vitest
  src/lib/        API calls, money, recording, Telegram
  src/components/ orb, sound wave, item cards and list board, assistant panel, bottom bar, order review, spending chart
  src/pages/      Login, Shop, Spending
scripts/          tunnel.ps1 (public HTTPS address for the Mini App)
.github/          CI, security, release, Dependabot, PR template
Dockerfile, docker-compose.yml
```

## Run it locally

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
cd backend
uv sync --extra dev           # creates .venv with the locked versions
cp ../.env.example ../.env    # then fill in values as phases need them
uv run alembic upgrade head
uv run home-butler            # http://127.0.0.1:8000/docs
```

After changing dependencies in `pyproject.toml`, run `uv lock` and commit `uv.lock`.

The web app needs Node 24:

```bash
cd frontend
npm ci
npm run build                 # the backend serves it at http://127.0.0.1:8000/app/
npm run dev                   # or: live reload on http://localhost:5173/app/ (backend on 8000)
```

Or with Docker:

```bash
docker compose up --build
```

## Checks (same as CI)

```bash
cd backend
uv lock --check
uv run ruff check .
uv run ruff format --check .
uv run alembic upgrade head && uv run alembic check
uv run pytest

cd ../frontend
npm run lint && npm run typecheck && npm test && npm run build
```

Install the git hooks once with `uv run pre-commit install` (from `backend/`).

## CI/CD

- **CI** (`.github/workflows/ci.yml`), on every push and pull request: lock file check, lint, format, migrations up/check/down, and tests with a coverage report on Python 3.12–3.14. The frontend job runs lint, type check, tests and the build. Then a Docker image build (the web app is built inside it) and a Trivy scan that fails on fixable high or critical issues.
- **Security** (`.github/workflows/security.yml`), on push, pull request and every Monday: pip-audit on the locked packages, gitleaks for committed secrets, CodeQL code scanning.
- **Release** (`.github/workflows/release.yml`), on a `vX.Y.Z` tag: builds and publishes the image to GitHub Container Registry.
- **Dependabot** keeps Python packages (uv), npm packages, Actions and the Docker base images up to date.

The image runs as a non-root user, applies migrations on start, has a health check, and logs JSON lines with a request ID (`X-Request-ID`) when `APP_ENV=production`.

## Roadmap

1. ✅ Backend core: database, pantry maths, household setup API
2. ✅ Swiggy Instamart: login, search, cart, guarded checkout, payment, tracking, order history
3. ✅ Agent with pantry and shopping tools; first-time estimates from published Indian figures
4. ✅ Telegram bot: text, voice notes, photos, bills, kitchen videos; invites and family groups
5. ✅ Voice shopping page + dashboard (React + TypeScript), Telegram Mini App
6. Scheduler: weekly list, low-stock alerts, spend summary
7. Deployment on AWS

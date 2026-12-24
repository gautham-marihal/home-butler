# Build log

How Home Butler was built, phase by phase: the decisions, the problems found along the way and how they were fixed, and what was verified. [CHANGELOG.md](CHANGELOG.md) lists *what* changed; this log records *why* and *how*.

New entries go at the end, one per phase or notable piece of work.

---

## 2026-12-15 · Planning

**Goal:** a private grocery butler that keeps the pantry, works out what to buy for the people at home, orders it after an explicit confirmation, and tracks spending.

| Decision | Choice | Why |
|---|---|---|
| Store | Swiggy Instamart | It has an official MCP server with OAuth; Zepto has no official one. |
| Backend | Python, FastAPI, SQLAlchemy, SQLite | Simple to run on one machine first; Docker-ready for AWS later. |
| Frontends | Telegram bot + voice shopping web page (React + TypeScript), one backend | Telegram for daily use; the voice page turns talking into one finished list instead of scrolling. |
| Quantity maths | Plain, tested code, not the language model | Amounts must be exact and explainable. |
| Usage rates | Learned, never hard-coded | Learned from readings and past orders; a starting estimate is confirmed by the household once. |
| Payment | Asked every time, from the methods Swiggy offers | No stored payment preference. |

**First estimate:** setup combines three sources:
- the household's own "a pack lasts us…" answers;
- a profile estimate (ages, diet, home meals), confirmed once;
- a photo check after the first week.

A week of real history replaces all three.

---

## 2026-12-15 · Phase 1: Backend core

**Built**
- FastAPI app with SQLite and Alembic migrations, foreign keys enforced, WAL mode.
- Households, members, items (units, pack sizes, aliases), stock readings and restocks, guests and people away. Everything can be listed, changed and deleted.
- Pantry maths:
  - unit conversion and daily headcount;
  - usage rate from readings or past orders, with a fallback order: readings → orders → the household's answer → confirmed estimate;
  - stock today, days left, and order amounts rounded to packs.
- Weekly plan. Each line says where its rate came from (`rate_source`), and flags items needing confirmation or a first-week check.
- Purchases, which also restock the pantry, and weekly spending by category against a budget.
- CI/CD:
  - **ci.yml:** lock check, lint, format, types, migrations, and tests on Python 3.12–3.14, then a Docker build and Trivy scan;
  - **security.yml:** pip-audit, gitleaks, CodeQL;
  - **release:** image published to GHCR;
  - Dependabot and pre-commit hooks.

**Gap review before closing the phase:** four groups were added after checking for missing pieces:
- planning correctness: whole-house items, shelf life, household time zone, order schedule and buffer;
- spending and budget;
- data care: edit and delete everywhere, enforced links, JSON logs with request IDs;
- CI/CD hardening: uv lock file, image scan, security workflow.

**Problems found and fixed**
- **Trivy flagged setuptools 70.3.0 (CVE-2025-47273)** in the image. The app never uses it. Trivy found it through pip's bundled SBOM (`bom.cdx.json`). Fix: pip and ensurepip are removed from the runtime image, because the app runs from its own environment.
- **A module named `db/types.py` shadowed Python's standard `types` module.** Renamed to `db/columns.py`.

---

## 2026-12-15 · Phase 2: Swiggy Instamart connection

**Built** (all from [Swiggy's Builders docs](https://mcp.swiggy.com/builders/docs/)):
- **Login:**
  - OAuth 2.1 with PKCE, endpoint discovery (RFC 9728 → RFC 8414) and dynamic client registration (RFC 7591);
  - the household logs in with phone + OTP on Swiggy's own page;
  - tokens are encrypted at rest (Fernet), refreshed before they expire, and rotated;
  - the Swiggy user id is stored only as a hash.
- **Tool calls:**
  - through the official `mcp` SDK over streamable HTTP;
  - Swiggy's result and error envelopes are read;
  - reads and cart updates are retried with backoff, 429 waits for `Retry-After`, and a refused login is refreshed once;
  - `checkout` is never retried.
- **Products and cart:**
  - search and go-to items, with pack sizes parsed from Swiggy's size text;
  - product ↔ pantry item links;
  - cart built from the plan's shortfall, then read back for review with a fingerprint of items, quantities, total and address.
- **Guarded checkout:**
  - orders only a reviewed cart, only after explicit confirmation, only with a payment method Swiggy currently offers, and only while the live cart still matches the reviewed one;
  - the attempt is saved before it goes out, so a lost answer becomes "unknown" and is never re-sent;
  - UPI payment is checked and confirmed within Swiggy's polling limits.
- **Delivery tracking and order history:** Swiggy's last 15 days of orders go into spending, and linked products restock the pantry.
- **Database:** migration `0002`. Purchase lines may have no price, because Swiggy's history gives only totals, and they keep a pack count.

**Problems found and fixed during the build**

| Problem | Cause | Fix |
|---|---|---|
| Cart ordered 8 × 500 ml for 3.5 l of milk (should be 7) | The plan's amount was already rounded to the item's own packs, then rounded again to Swiggy's pack | The cart starts from the exact shortfall and rounds once |
| Linking a product didn't restock past orders whose names had extra spaces | An SQL `lower()` pre-filter didn't normalise spaces | Names are compared with the same normaliser used everywhere |
| Multi-store orders lost the "some stores failed" note | The reply returned Swiggy's message instead of the stored one | The stored message, with the note, is returned |
| Errors from the MCP client arrived wrapped in `ExceptionGroup` | The SDK runs calls inside an anyio task group | Wrapped errors are unpacked before classifying |
| HTTP status codes (401, 429, `Retry-After`) weren't visible | The SDK hides the HTTP layer | A response hook on the HTTP client records them |
| The autogenerated migration imported an app class | Alembic rendered the custom UTC column type | It was replaced with `sa.DateTime()` in the migration |

**Verified**
- 199 tests, 95.5% coverage; lint, types and migrations (up, check, down) clean.
- Docker image built; Trivy, pip-audit clean.
- Against Swiggy's real server without logging in: discovery, client registration, and the login link reaching Swiggy's OTP page with a `localhost` callback.

---

## 2026-12-15 · Recent-order check for unclear orders

Swiggy's docs say to check `get_orders` after an unclear checkout instead of sending it again. Before this change, the household had to search the Swiggy app on its own.

- `GET .../checkouts/{id}/possible-orders` lists orders made within 15 minutes of the attempt.
- It shows how each one compares: same order id, same total, same items and pack counts. Likely matches come first.
- It only reads and never decides.
- Settling with the matched order id records it in spending and the pantry. If the order-history import got there first, the existing purchase is linked instead of being counted twice.
- Also fixed: settling a UPI order whose payment check timed out now records the order id Swiggy had already given.

Tests: 209.

---

## 2026-12-15 · Bug sweep

The Swiggy code was reviewed again with fresh eyes. Each bug got a test that failed before the fix.

| Bug | Cause | Fix |
|---|---|---|
| **A double tap on "order" sent two real orders** | Status was checked, then Swiggy was called, then the cart was marked as being ordered. Two requests could both pass the check. | The cart is claimed in one atomic `UPDATE` (reviewed → placing, and only if no other attempt is open) before any Swiggy call. If nothing reached Swiggy, it goes back to reviewed. |
| A renewed Swiggy login could be lost | New tokens were saved only when the whole request succeeded. Swiggy's refresh tokens work once, so a later failure left a used-up token. | New tokens are committed right after renewal. |
| Two renewals at once clashed | Both used the same one-time refresh token, and the second was refused | One renewal at a time per household; a waiting request uses the token just saved. |
| An order placed after its pantry item was deleted returned an error | Recording the order looked the item up strictly | The order is recorded; that line is kept without an item. |
| An unreadable checkout answer caused a server error | The answer was parsed without a guard after the order went out | It is marked "unknown", which the recent-order check handles. |
| A connection drop while closing turned a placed order into an error | Close errors replaced the result | Close errors are logged instead. |
| An address with no text line showed "None" | Missing text wasn't defaulted | It shows empty text. |

Tests: 217, 95.8% coverage.

---

## 2026-12-17 · First CI run on GitHub

The backend jobs (Python 3.12–3.14) and the Security workflow passed on the first push. The Docker job failed twice:

| Failure | Cause | Fix |
|---|---|---|
| `Unable to resolve action aquasecurity/trivy-action@0.33.1` | The action's tags now start with `v` | Pinned to the commit of `v0.36.0`, not a tag, because this action's tags were once moved to malicious code |
| Trivy: 2 HIGH in `passwd` / `login.defs` (CVE-2026-150246, shadow-utils) | Debian had released the fix, but `python:3.14-slim` didn't have it yet | The runtime image installs Debian's pending security updates, so the next fix that lands before the base image does won't break CI |

## 2026-12-17 · Phase 3 (part A): the agent

**Decisions (from the household):** OpenAI API for now, not Claude; the loop runs in our own backend.

| Decision | Why |
|---|---|
| A small provider-neutral interface (`agent/model.py`: one `step` = one model call), with an OpenAI adapter | Switching to Claude later is one more adapter; tests use a scripted fake |
| `store: false` at OpenAI, the conversation kept in our database and sent each turn; reasoning asked for encrypted | OpenAI keeps no chat state; reasoning models still get their reasoning back between tool calls |
| No default model: `AGENT_MODEL` must be set | Model names are the household's choice, never hard-coded |
| 17 tools over the existing services, strict schemas (every field required, `null` = not given) | Numbers come from tested code, not the model |
| The model can only *propose* an order; the household's Confirm tap places it through the guarded checkout | The model can never order by itself, whatever it is told |
| A proposal is decided by one `UPDATE … WHERE status = pending` | A double tap orders once |
| Each tool call committed alone, or rolled back and returned to the model as an error | A refused call never leaves half a change |
| One turn at a time per conversation; at most 12 model calls a turn | No crossed turns, no endless loops |

**Bug found while testing:** after a new cart was built, the old proposal was still listed as waiting for Confirm. Confirming it was already refused safely, but it should not have been offered. Proposals are now listed only while their cart can still be ordered.

**Verified:** ruff, format, mypy (strict), migration `0003` up / check / down / up, `uv lock --check`, 250 tests (33 new) at 96.09% coverage. Agent tests use a scripted model and the Swiggy fakes; the OpenAI adapter is tested against a stand-in HTTP transport. Nothing was sent to OpenAI or Swiggy.

**New dependency:** `openai` (with `jiter`, `sniffio`).

## 2026-12-22 · Rewrite in a simpler style

**Asked for:** the code written the way a student would write it, like the owner's RAG PDF reader project, with dead files and code removed. The folders, features and checks stay.

- **Style:** plain functions and dicts instead of dataclasses, Protocols and typed wrappers. Each file groups its functions under numbered section headers. Type hints are kept only where FastAPI, Pydantic or SQLAlchemy need them. Comments are short and plain. Tests are plain functions.
- **Unchanged:** behaviour, every API URL and JSON shape, and the database schema (`alembic check` is clean). The order-safety rules stay as they were: the one-step claim, the live cart check, the commit before checkout, no retries, the release when nothing was sent, the refresh lock, and propose-only for the agent. The tool schemas sent to OpenAI are byte-identical, and so is the agent's instruction text.
- **Removed as dead:** generated caches, unit arithmetic only tests used (2 tests), parameters no caller passed, one-use helpers, type aliases, Protocols, and the strict type-check setup.
- **Checks relaxed to match:** lint rules E, W, F, I, B; `mypy` removed from dev dependencies, CI and pre-commit; no coverage floor (coverage is still reported, at 96%).
- **Verified:** ruff, format, 248 tests, migrations up / check / down, `uv lock --check`.

## 2026-12-22 · Phase 3 (part B): first-time estimates from published figures

**Sources, read from the documents themselves** (text extracted locally with `pdftotext`):
- ICMR-NIN *My Plate for the Day* (2,000 kcal), policy brief by R. Hemalatha, 2023, page 2: per person per day, cereals 250 g, pulses 85 g, milk/curd 300 ml, fats and oils 27 g (also vegetables 400 g, fruit 100 g, nuts 35 g, and a sugar limit of 25–30 g, which aren't used).
- NSSO *Household Consumption Expenditure Survey 2022-23*, NSS Report 591, Statements 5R/5U (pages S27–S29): per person per month, rural rice 5.321 kg, wheat 3.935 kg; urban rice 4.281 kg, wheat 3.583 kg.

**Not available:**
- NSSO's per-person amounts for pulses, milk and oil are in appendix table A10S, which isn't in the report PDF and couldn't be found online.
- ICMR-NIN's 2024 guideline (amounts by age group): its link returns "not found", and the booklet version is mostly images.

**Decisions (from the household):**

| Decision | Why |
|---|---|
| My Plate amounts per person, with cereals split by NSSO's urban rice:wheat ratio when the household eats both | All groups are covered by a verified figure; the split reflects real eating |
| Everyone counts as one adult portion | The verified figures are adult amounts; the household corrects at the one-time OK |
| The model only picks each item's food group; code does the numbers | Numbers stay checkable and cited |
| Items measured differently from the figure (oil in litres) are not guessed | A conversion factor would be a number from memory |

**Verified:** ruff, format, 258 tests (10 new), migrations clean (no schema change).

---

## 2026-12-22 · Phase 4: the Telegram bot

**Decisions (from the household):**

| Decision | Why |
|---|---|
| Joining both ways: invite links in private chats, and the bot inside a family group | Each person can talk privately, and the family can talk together |
| Voice notes with OpenAI's transcription API; the model is set in `.env` | Handles Hindi-English mixes well; no model name in the code |
| All inputs in order: text, then voice, photos, videos, each tested before the next | Each part stands on the one before |
| Long polling, started with the backend | Runs on a home PC with no public URL |

**Built:**
- `bot/members.py`:
  - who may use the bot: members only;
  - starting a household (owner ids only);
  - one-time invites, claimed by a single UPDATE so a link works once and expires after 2 days;
  - linking a group, and the chat → household → conversation link.
- `bot/chat.py`:
  - commands, text to the agent, and voice notes;
  - photos and videos, and the buttons.
  - It contains no Telegram code, so it is tested with plain dicts.
- `bot/telegram_app.py`:
  - turns Telegram updates into those dicts and sends the replies;
  - in groups, answers only mentions and replies to the bot;
  - starts and stops with the app (`create_app(with_bot=True)` in `main.py`). Tests leave the bot off.
- `inputs/voice.py`: transcription, with errors mapped like the agent's (key, model, busy, down).
- `inputs/photos.py`: the photo is read with a strict JSON schema (`store: false`), and the result is checked in code. Bad values become empty; bad lines are dropped.
- `inputs/readings.py`: Save or Cancel. Save claims the reading with a single UPDATE in the same transaction as the writes, so a double tap saves once and a failed save stays pending.
  - Shelf photos: stock readings for matched items only.
  - Bills: one purchase, restocking matched items. When no total is printed, the total is the sum of the line prices; a date in the future becomes today.
- `inputs/video.py`: ffmpeg samples frames spread over the video, drops near-duplicates (`mpdecimate`), caps them at 8 and scales them to 1024 px wide.
- Migration `0004`: `telegram_chat`, `telegram_invite`, `photo_reading`.

**Spoken replies (added the same day, the household's choice):**
- ElevenLabs text-to-speech: a voice note in gets a voice note and the text out; typed messages get text only.
- The REST API is called with `httpx2`. Facts were read from ElevenLabs' API reference:
  - `POST /v1/text-to-speech/{voice_id}`, header `xi-api-key`;
  - `output_format` is a query parameter, default MP3;
  - `model_id` is optional, and ElevenLabs uses its own default when it's left out.
- Telegram plays MP3 as a voice note (per the `sendVoice` docs), so no conversion is needed.
- Voice id and model come from `.env`. Answers over 1,000 characters stay text only, to limit cost. If ElevenLabs fails, the text is still sent.

**Bug found in the first live run:** the HTTP library behind the bot logged each request URL, and Telegram puts the bot token in that URL.
- Fix: a log filter hides `bot<id>:<token>`, and the `httpx`/`httpx2`/`httpcore` loggers now log only warnings.
- A test now covers this.
- The exposed token was revoked and replaced.

**Safety:**
- Strangers never reach the model or the transcription.
- Invite links can't be posted in groups.
- Only the household can tap order or Save buttons.
- Photos never go into the agent's conversation: they are read once and not stored.

**Verified:**
- ruff and format pass; 334 tests pass, 54 of them new.
- Migrations upgrade, check and downgrade cleanly.
- Not run here, because ffmpeg isn't installed on this PC and Docker wasn't running:
  - the 2 tests that run the real ffmpeg (they skip without it, and CI now installs ffmpeg);
  - the image build with ffmpeg.

## 2026-12-22 · Phase 5: the web app and the Telegram Mini App

**Decisions (from the household):**

| Decision | Why |
|---|---|
| Both: a Mini App inside Telegram and the same page in a browser | One page, two ways in |
| Voice through our backend (OpenAI transcription + ElevenLabs) | Same voice and same models as the bot; the browser's own speech services differ by phone |
| Voice page and dashboard built together | Both need the same sign-in and data |
| Cloudflare quick tunnel for HTTPS | Free, no account, works from a home PC |
| Browser sign-in with a code approved in the bot | Telegram's Login Widget now needs a registered domain, and the tunnel's address changes |

**Built:**
- `web/auth.py`:
  - **Mini App data**: checked as Telegram documents it. The key is HMAC-SHA256 of the bot token with `WebAppData`; the hash covers the sorted `key=value` lines; data older than a day is refused.
  - **Browser codes**: stored only as SHA-256 hashes; 5 minutes; approved and used each by a single UPDATE, so a code signs in once.
  - **Sessions**: Fernet tokens with a key derived from the bot token. The member is looked up on every request.
- `web/service.py`:
  - the list: the reviewed Swiggy cart when there is one, otherwise the plan;
  - the dashboard;
  - a chat turn that shares the private chat's conversation.
- `api/routes/web.py`: the `/web` API. Every page shows only the signed-in person's household.
- `api/app.py`:
  - the admin API is closed to requests that carry proxy headers (`Cf-Connecting-Ip`, `X-Forwarded-For`, …) or come from a public address;
  - sign-in errors are 401 with `"error": "sign_in"`;
  - the built page is served at `/app`.
- The bot:
  - `/start login_<code>` asks "Log in to Pantrio on the web?" before approving;
  - the menu button opens `PUBLIC_URL/app/`, and goes back to the normal menu without it.
- `frontend/`:
  - Login, Shop (mic, typed fallback, Confirm/Decline, UPI step) and Spending (chart with budget line and table view, pantry, purchases);
  - Telegram's theme colours inside Telegram, light and dark outside;
  - the dashboard loads separately, so the first page is 234 kB instead of 658 kB.
- Migration `0005`: `web_login`.
- Ops: `scripts/tunnel.ps1`, a Node build stage in the Dockerfile, a CI frontend job, and Dependabot for npm.

**Redesign of the Shop page (same day, from the household's reference screenshots):** the first version stacked cards you had to scroll through. It now follows the reference's two states, in our own look (a green orb instead of a person's photo):
- **First screen:** the orb, a greeting in a serif and the mic on a sound wave.
- **After you talk:** the list board on the left and the assistant on the right.
  - Item names in the answer are pills linked to their cards. The cards also light up in time with the spoken reply, estimated from where each name falls in the text.
  - Changes are tagged New or Updated.
  - An order review opens when the agent proposes an order.
- On a 1440×900 screen, a 12-item list fits with no scrolling. On a phone the list scrolls inside its board, two cards to a row.
- Swiggy gives no product photos, so cards show an icon picked from the item's name, then its category.
- The sound wave uses the Web Audio API (the mic's level, and the reply's while it plays). No new packages.

**Bug check (same day):** nine problems found by reading the phase 5 code; each has a test now.
- **Backend:**
  - The list showed the newest reviewed Swiggy cart even if it was never ordered, so after "add eggs" the page could keep showing an old cart. A cart now shows only while an order waits for the household's OK.
  - Pending orders were only sent with a reply, so reopening the page lost the Review button. `/web/list` now carries them, for the whole household (from any chat).
- **Frontend:**
  - Inside Telegram, an expired session left the page spinning on "Signing in…", because the automatic sign-in ran only once. It now runs again when signed out (at most twice).
  - Item names in replies were matched with a regex lookbehind. Safari before 16.4 can't run that, so older iPhones' Telegram would crash on the first reply. Rewritten without it.
  - Leaving the Shop tab while recording left the microphone on. Leaving it while an answer was on the way still played the reply.
  - Closing the review while a UPI payment waited hid the "I've paid – check" button. The bottom bar now offers **Finish payment**.
  - A refused Confirm showed its reason behind the review panel; it now shows inside it.
  - Two cart lines with the same name gave the same React key.
  - A payment link becomes a button only when it is `https`.
- Verified: backend 363 passed, 2 skipped (ffmpeg); frontend 27 tests, lint, type check and build pass.

**Safety:**
- A login link someone else sends can't sign in quietly: the bot asks first and says to tap only after pressing Log in yourself.
- Approving takes a household member; strangers get no button.
- The tunnel reaches only the sign-in and the signed-in `/web` routes. Nothing reaches the admin API, which has no sign-in.
- No new secrets: sessions and the Mini App check use the bot token already in `.env`.

**Verified:**
- Backend:
  - ruff and format pass;
  - 362 tests pass (28 new);
  - migration `0005` upgrades, checks and downgrades cleanly.
- Frontend:
  - lint, type check, 23 tests and the build pass (after the redesign);
  - the pages were rendered in Edge with fake test data, light and dark, and checked by eye. One label overlap was fixed.
- Not yet tried live:
  - the tunnel;
  - the Mini App inside Telegram;
  - the microphone inside Telegram's in-app browser.

---

## 2026-12-22 · Phase 5.1: connecting Swiggy the easy way

Connecting Swiggy used to need an admin API call and an address id. Now it takes one button and a few taps, from the bot or the web app.

**How it works:**
- `/swiggy` (private chat only) or the web app's **Connect Swiggy** starts the same OAuth login as before. The bot's login remembers its chat (migration `0006`).
- When Swiggy sends the browser back, the callback:
  1. finishes the login;
  2. imports recent orders;
  3. reads the saved addresses, choosing the address when there is only one;
  4. sends the chat a summary with one button per address.
  If Swiggy fails during steps 2 or 3, the login is kept and the message says what to do.
- Address buttons carry a short hash of the address id (Telegram allows 64 bytes of button data). The id is checked against Swiggy's list again on the tap.
- The web panel notices the login on its own, by polling `/web/swiggy` every 3 seconds until `login_expires_at` changes. It stops after 10 minutes, when the login link runs out.
- The login link is fetched when the panel opens and shown as a plain link, so a popup blocker can't stop it. Inside Telegram it opens through `openLink`.
- **Match them now** hands over to the agent with a new tool, `products_to_link`. Telegram answers the button first, because the agent can take longer than a button may wait.
- When a tool finds Swiggy not connected or logged out (`SwiggyNotConnectedError`, `SwiggyAuthError`), the turn says so and the bot and the page add a Connect Swiggy button.

**Bug check (same day):** five problems found by reading the change; each has a test now.
- An answer from Swiggy in a shape we did not expect, while importing orders right after the login, crashed the callback with an error page even though the login had worked. The steps after login are extras now: any failure there is logged and the login stays.
- When the address was not chosen yet, the agent's tools failed with no button to fix it. Now the bot adds **Choose address** (and the page opens its Swiggy panel); the web reply field is now `swiggy_setup_needed`.
- Matching past products could leave them unmatched forever: past order lines are matched by name, and the agent linked under the search result's name, which may differ. It now links under the name as the orders give it, with the ids and pack size from search.
- Web panel: a login link left open for 10 minutes had run out; it is now swapped a minute before. With one saved address (chosen by itself) the panel still showed the address list; it now moves on.
- Verified: backend 377 passed, 2 skipped (ffmpeg); frontend lint, type check, 36 tests and the build pass.

**Limit:** Swiggy accepts `http://localhost` as the return address only during development. Until Swiggy approves the app, the login finishes only in a browser on the computer that runs Pantrio. Both the bot and the panel say this.

**Verified:**
- Backend: ruff and format pass; 375 passed, 2 skipped (ffmpeg); migration `0006` upgrades, checks and downgrades cleanly.
- Frontend: lint, type check, 34 tests and the build pass.
- Pages rendered in Edge with fake test data (desktop and phone, light and dark), checked by eye. The phone header was cut off and is now compact.

---

## 2026-12-22 · Phase 5.2: Swiggy products on the Shop page

Asking "What do I need for white sauce pasta?" gave a long essay and no products. The page now answers like a shop assistant: the products on the left, a short answer on the right. The design was agreed on a canvas first.

**How it works:**
- The agent calls `show_products` with a title and the things needed (name, search words, packs). `find_picks` searches Swiggy for each one inside one session and keeps the best product: the household's usual product if it shows up, else the first in stock.
- Each thing gets a state from the pantry, not from the model: on this week's list (the plan orders some), at home (stock above zero), not found, or to buy.
- Picks are stored (migration `0007`, `swiggy_pick`) so the page, the bot and the cart all see the same ones. A new request replaces the products not yet added; added ones stay until they are ordered or removed.
- Added picks join the next `build_cart` with the plan. The same product in both is one cart line with the quantities added. After checkout each pick remembers its checkout, so it counts as ordered once that order is placed.
- Photos are Swiggy's own image links (https only), resized through Swiggy's image service to 400 px: a test photo went from 781 KB to 34 KB. A product without a photo shows its category icon.
- Follow-up chips come from the agent (`follow_ups`, at most 3, 40 characters each), not from fixed text.

**Checked before building:** one read-only Swiggy search for "milk" with the household's permission. 20 products, and all 46 sizes had a photo link on `media-assets.swiggy.com`. Only field names and counts were printed.

**Bugs found while building:** `packs=0` was taken as "not given" and became 1; it is now refused. A list card cut long product names to "Test Br..."; names now wrap and **Remove** sits under the size. After the first live try: the backend had not been restarted, so the agent had no show_products and used add_item instead (add_item now says it is only for tracking); and the board did not scroll, because its box had no set height, so rows ran behind the bottom bar.

**Bug check (same day):** a product could be taken off the list while its cart waited for Confirm, or while its order was being placed or paid. That only took it off Pantrio's list, not out of the Swiggy cart, so it would still be ordered. Removing is now refused then, with a message to decline or settle that order first (the agent's remove_from_list reports it per name); a test covers each case.

**Verified:**
- Backend: ruff and format pass; 397 passed, 2 skipped (ffmpeg); coverage 94% (`picks.py` 98%). Migration `0007` upgrades, checks and downgrades cleanly on a scratch database.
- Frontend: lint, type check, 46 tests and the build pass.
- Pages rendered in Edge with fake test data (desktop and phone, light and dark, products, list, a long answer), checked by eye.

**Security review (same day):** checked the whole app, not only this phase.
- **Found nothing leaking:**
  - no secrets in the repository or its history;
  - `.env` and the databases are ignored by git;
  - no bot token, Swiggy tokens or login codes in the logs.
- **Checked and safe:**
  - Through the tunnel, the admin API and docs answer 404, including tricks like `/%61pi`, `//api` and `/app/../api`.
  - The web API needs a valid session; forged sessions are refused.
  - Telegram's sign-in data is checked with HMAC and an age limit.
  - Browser login codes are random, stored hashed, last 5 minutes and work once.
  - The Swiggy callback escapes what it shows.
  - In groups, only household members can confirm orders.
  - No raw HTML on the page; payment links must be https.
  - npm audit and pip-audit found no known issues.
- **Gaps closed:**
  - Added security headers (Content Security Policy, `nosniff`, `no-referrer`, microphone-only permissions, `no-store` on household data). The policy was checked in Edge on the real login page and on the signed-in pages with real Swiggy photos: nothing the app uses is blocked.
  - At most 10 web-login starts per visitor in 5 minutes (each start saves a code).
  - Product photos only from Swiggy's servers, so no other site learns who views them.
  - Request ids from callers kept only when short and plain, because they go into the logs.
- **Left as is, on purpose:**
  - The session is in the browser's localStorage, as is usual for a Telegram Mini App; the new policy limits what an injected script could do.
  - Logging out clears only this browser. Sessions end after 7 days, when the person leaves the household, or when the bot token changes.
- Verified: backend 400 passed, 2 skipped (ffmpeg).

---

## Open items

- **Live check on a real account** (needs a phone + OTP login), with read-only calls first:
  - the token exchange;
  - whether prices are in rupees and whether item prices are per pack (order lines stay unpriced until then);
  - order status words and date format;
  - whether order history uses the same item names as the cart.
- **One small real order,** only with an explicit go-ahead.
- **Unconfirmed:** whether the MCP client can retry on a connection that dropped mid-call, or needs to reconnect first.
- **Later, if found:** NSSO table A10S (pulses, milk, oil per person) and ICMR-NIN amounts by age group, to refine the estimates.
- **Live check of the agent** (needs `OPENAI_API_KEY` and `AGENT_MODEL` in `.env`): that the chosen model accepts strict tools, `store: false` and encrypted reasoning, and a real conversation end to end.
- **Live check of the bot**:
  - a real bot token;
  - voice notes with the chosen `TRANSCRIBE_MODEL`;
  - whether `AGENT_MODEL` reads photos;
  - a group with privacy mode off.
- **Live check of the easy Swiggy connect**: `/swiggy` → login → the bot's address question, on the real account.
- **Live check of the web app**:
  - the tunnel and `PUBLIC_URL`;
  - the **Open Pantrio** button and the Mini App sign-in;
  - the browser sign-in through the bot;
  - recording in Telegram's in-app browser on Android and iPhone. If the mic is blocked there, the page says so and typing still works.
- **Live check of Swiggy products on the Shop page**: `show_products` with the real agent and a real search, then adding them and reviewing the cart (changing the real cart only with a go-ahead).
- **Before real users:** app login and access control, Swiggy's production approval, and a data agreement (DPA), because the agent's model provider (OpenAI for now) processes household data outside India.

## Next

Phase 6: the scheduler (weekly list, low-stock alerts, weekly spend summary).

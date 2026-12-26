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

## 2026-12-25 · The "Calm kitchen" redesign

The design was agreed on a canvas first, then built into the app without changing any page, tab, button or click path.
- **Type and colour:** Fraunces (titles, the assistant's words, money on Spending) and Inter (everything else), both self-hosted from `@fontsource-variable`, so the CSP needs no change. New tokens in `index.css`: paper and green-black palettes, `--tile` behind product photos (Swiggy's white photos blend into it with `mix-blend-mode: multiply`), `--marker` for item names in answers, `--save-bg`/`--save-ink` for the saving chip, and two shadow levels. Soft tints are mixed from the accent, so Telegram themes still match.
- **Shop:** larger serif titles, a quiet segmented toggle, cards with a "−N%" chip, plus/check icons, hover lift and a staggered rise-in, a progress line under the board title, a 72px mic with a halo, and an ink "Order this list". The first screen has a glow and a ring around the orb, plus one line saying what to do.
- **Spending:** page title, a 64px total, the change against last week, a budget bar, a Chart/Table toggle, this week's bar darker, a meter for each item at home (scaled to the longest-lasting item), and bag icons on purchases. New helper `budgetLine` with a test.
- **Icons:** `components/Icons.tsx` replaces the ⚠, ✓ and ▶ characters.
- **Checks:** tsc, eslint, 47 tests and the build pass. Screenshots in light and dark, desktop (1440×900) and phone (390×844), all with test data, show:
  - both fonts load;
  - no text is cut off, and nothing goes past the screen edge;
  - the last product card scrolls clear of the dock.
- **Fixed after the screenshots:**
  - on the phone, "Log out" ran past the header edge;
  - with an MRP, the Add button dropped to its own line;
  - greyed photos looked muddy in dark mode;
  - past-week bars were too faint. They now have at least 3:1 contrast against the card.

## 2026-12-25 · New first screen: the kitchen table

The user asked for a first screen that looks completely different. It was drawn on the canvas first (desktop dark and light, phone) and built after a go-ahead.
- `components/FirstScreen.tsx` replaces the centred greeting (AssistantPanel no longer has a centred mode). Same jobs as before: the text box, the mic in the bottom bar, header and tabs.
- Running low = pantry items with 2 days or fewer (`RUNNING_LOW_DAYS`), soonest first, two at most, from `/web/dashboard`. Add sends words to the assistant, so items go on the list the same way as typing.
- On a wide screen (xl), the plate's size follows the screen height. The cards are placed by percentage, so they stay on the rim.
- Checks: tsc, eslint, 49 tests (2 new) and the build pass. Screenshots, light and dark, at 1440×900, 1366×768, 1024×768 and 390×844: nothing cut off and nothing past the edge.
- Fixed after the first screenshots:
  - the name wrapped onto its own line;
  - the hint fell under the bottom bar on the laptop;
  - "this week?" split on the tablet;
  - the spend was cut off on the phone.

## 2026-12-25 · Light / dark switch

The user asked for a dark and light mode switch.
- The colours for both modes were already there (`data-theme` on `<html>`). New pieces:
  - `lib/theme.ts`: the pick is saved as `pantrio.theme` in localStorage, otherwise the device's setting is used;
  - `components/ThemeSwitch.tsx`: `role="switch"` named "Dark mode", with a moon or sun icon;
  - `main.tsx` sets the saved pick before the first paint.
- Hidden inside Telegram: Telegram's `--tg-theme-*` colours win there, so the switch would do nothing.
- The 320 px check found the first screen too wide: the text box's natural width stretched the grid column. Fixed with `grid-cols-1`. The header was tightened for narrow phones (Log out as an icon below `sm`).
- Checks: tsc, eslint, 52 tests (3 new) and the build pass. Light and dark at four sizes: nothing cut off. A browser run (follow, flip, reload, login page) at 320, 390 and 1440 px shows no overflow, and the pick is kept after a reload.

## 2026-12-26 · Swiggy refuses the account (403)

The user reported a problem connecting Swiggy Instamart: an error after the OTP. Checks, read-only and with the user's OK:
- **The logins work.** Two fresh logins (one asking for `mcp:tools mcp:resources mcp:prompts`) and one refresh were saved.
- **Swiggy accepts the token.** A made-up token gets 401 "Invalid JWT signature"; no token gets a normal 401 with WWW-Authenticate.
- **Every call with the real token is refused.** It gets 403 at the MCP `initialize` handshake, on /im, /food and /dineout. CloudFront (`x-cache: Error from cloudfront`) replaces the answer with Swiggy's website error page.
- **Not the scope.** Swiggy's docs list 403 as "scope too narrow", but the wider scope changed nothing, and the refresh answer has no scope field.
- **So the block is on Swiggy's side, for this account or client.** The docs say access is invite-based, controlled per Swiggy account, and can be revoked without notice. The same setup worked on 22 Dec (the address was chosen then). The user can write to builders@swiggy.in.
- **Pantrio's part:** 403 / −32003 was handled as an expired login, so the app kept asking for a new one. Now it raises `SwiggyForbiddenError`, with its own message and API error `swiggy_forbidden` (409). It is handled in the agent tools, the bot's address replies and checkout. 7 new tests; 407 backend tests pass.

## 2026-12-26 · Zepto next to Swiggy: the connection (phase 5.3, slice A)

Swiggy kept refusing the account with a 403, so a second store was added. The first plan was to replace Swiggy; the household then chose to keep both.

- **Learned from read-only calls** (with the household's OK; only shapes were printed, never personal values):
  - `list_saved_addresses` sends `{"summary", "addresses": [{"id", "label", "addressLine", "postalCode", ...}], "count"}`;
  - `search_products`, `search_multiple_products`, `view_cart` and `list_order_history` send structured data; prices are in paise (`price`, `mrp`);
  - `get_past_order_items` and `get_user_details` answer **in words only**. The first version of the result reader treated that as an outage. It now keeps the words (`data: None`, `message: text`). Past items are a numbered list with "(ordered in N orders)" plus a list of product variant ids; slice B parses it;
  - `get_payment_methods` refuses an empty cart.
- **Bugs found and fixed:**
  - the first address parser guessed at field names; it now reads Zepto's real fields;
  - `.title()` would turn the label "mom's place" into "Mom'S Place". Now only the first letter is capitalised;
  - with two store buttons the header ran past the edge at 320–390 px and at 768 px ("Connect Swiggy" + "Connect Zepto"), and "Delivering to Davangere" was cut off at 1024 px. Fixed by giving the buttons their own row on phones, the short form below 1024 px, and "Delivering to" only from 1280 px. Checked at 320, 360, 390, 768, 1024, 1280 and 1440 px for overflow and cut-off text, both when connected and when not.
- **Decisions:**
  - Zepto has its own tables (migration `0008`), with a random `device_id` per household, which Zepto's `update_cart` needs as the cart key;
  - every Zepto session selects the saved address first, because Zepto keeps the store per session;
  - one shared panel for both stores, so the two can't drift apart;
  - a bare network error from a store's login server answers `store_down`, because it could come from either store.
- **Verified:**
  - the real login through the bot (`/zepto`) and the real address list;
  - 464 backend tests (new: unit, accounts, API, bot, web and the MCP SDK path), ruff;
  - 55 frontend tests, tsc, eslint and the build.

## 2026-12-26 · One store menu instead of two buttons

Asked for: a dropdown to choose which store to order from, instead of a Swiggy button and a Zepto button side by side.

- **The choice is saved on the household** (migration `0009`, `household.store`, default `swiggy`), not in the browser, because the bot and the assistant place orders too. The web app has the store menu, and the bot has `/store`.
- **No gaps:** while Zepto is chosen, every step that would buy from Swiggy is refused with the reason: the assistant's search, product cards, adding them to the list, cart, payment options and order proposals; the cart and place-order services (so the admin API too); and Confirm. A Confirm made before switching keeps its buttons and works again after switching back. The assistant is told to say Zepto ordering comes next and to offer switching back.
- **Layout bugs found and fixed:**
  - at 320 px the button with its arrow pushed Log out past the edge. Fixed with tighter padding below 360 px and 28 px switch and Log out buttons there;
  - on phones the open menu hung off the left edge. It now spans the screen under the header.
  Checked at 320, 360, 390, 768, 1024, 1280 and 1440 px, light and dark, closed and open, for overflow and cut-off text.
- **Verified:** 469 backend tests, ruff, migration up/down/check on a temporary database, then the real database migrated after a backup (`data/home_butler.backup-before-0009.db`); 60 frontend tests, tsc, eslint and the build.

## 2026-12-26 · Zepto products

Asked for: slice B of Zepto next to Swiggy, the products.

- **One board, two stores:** the product board now searches the store the household orders from. Its table became `pick`, with the store and Zepto's product id (migration `0010`: rows copied and marked Swiggy, and a downgrade keeps the Swiggy ones). The board code moved to `shopping/picks.py`, and the pack-size reader to `pantry/packs.py`, because both stores use them. Zepto searches every thing in one `search_multiple_products` call.
- **Zepto's rules in code:** before any Zepto search, the assistant must call `zepto_usual_products` (Zepto's past-order products, read from its words-only answer) once per conversation. Until it has, the search is refused with that reason. The tool descriptions and instructions tell it to use the exact past names as search words, and to turn a dish into its ingredients.
- **Facts checked with read-only calls (with permission):** prices in paise; `availableQuantity` is a small count, so above 0 means in stock; `isAd` marks sponsored results; "10 x 10 g" packs read as 100 g; Zepto's photos are about 170 KB, and resizing the `tr:` part to 400 px makes them about 17 KB. A real board on a copy of the database gave products, prices, sizes and card photos for every thing. All 50 past products came back with their ids.
- **Bug found and fixed:** a Zepto login renewed in the middle of a task opened a new session without the store chosen (Zepto keeps it per session). Every session the connection opens now chooses it again.
- **Bug found live and fixed:** after switching to Zepto, the assistant answered "your Swiggy login is expired" without calling any tool. Its chat (from Dec 22) ended in five such answers and it copied them. A line in the per-turn instructions was not enough when replayed on a copy of the database. A note in the conversation when the store changes ("the household orders from Zepto now…") fixed it: the replay called `zepto_usual_products`, then `show_products`, and showed Zepto's ice creams.
- **Bug found live and fixed:** a 9-item board showed 4 items as "Not on Zepto". Zepto had answered only 5 of the 9 queries. Boards now search 5 at a time, and a query missing from an answer is searched alone. The same 9 queries, checked read-only: 10 products each.
- **Picks stay with their store:** a Swiggy cart takes only Swiggy picks. After a switch, the other store's picks wait, and its board refuses Add with the reason.
- **Verified:** 487 backend tests, ruff, migration up/check/down/up on a copy of the real database with labelled test rows, then the real database migrated after a backup (`data/home_butler.backup-before-0010.db`); 62 frontend tests, tsc, eslint and the build.

## 2026-12-26 · Zepto cart and cash-on-delivery orders

Asked for: slice C, "and make sure you do not order anything".

- **Nothing real was ordered or changed:** `update_cart` and `create_order` (not even the preview) were never called on the real account. Everything was built and tested against the fake Zepto. Only the argument names were checked, against Zepto's published tool schemas.
- **Shapes not seen yet are read loosely and refused rather than guessed:** the answers of `update_cart`, `view_cart` with items, `get_payment_methods` and the `create_order` preview have not been seen from the real Zepto. Cash on delivery counts as offered only when an answer names it and does not mark it off; a cart line without a product id or a quantity stops the order; Zepto's preview and order words are kept as given.
- **Same guards as Swiggy's checkout:** one `UPDATE` claims the order (a double tap orders once, and no order starts while another is unclear); the live cart must match the reviewed fingerprint; cash on delivery is checked again; a fresh preview just before placing (a drop zone asked for then stops it); `create_order(confirmOrder: true)` goes through `call_once`. The order ids in Zepto's history are noted just before sending, so a lost answer can be matched to exactly one new order afterwards.
- **One Confirm flow for both stores:** proposals point at a Swiggy checkout or a Zepto order (`AgentConfirmation.store`). Confirm picks the store's checkout, and the store switch still stops a proposal for the other store.
- **Noticed:** in a Zepto conversation the store note is added once on the second turn even without a switch (the first turn keeps no note). Harmless; left as is.
- **Verified:** 531 backend tests (93% coverage), ruff, migration `0011` up/check/down/up on a copy of the real database, then the real database migrated after a backup (`data/home_butler.backup-before-0011.db`); 63 frontend tests, tsc, eslint and the build.

## 2026-12-26 · Cart page and more than one pack

Asked for: "a cart page and an option to add more than one of the same item".

- **Cart tab:** the list from `/web/list`, on its own page with a total. Plan items keep the packs the plan works out; added products get − / + (at one pack, − removes it). Ordering still goes through the assistant ("Order this list" on the Shop page), so there is one review and confirm flow. A cart in an order waiting for the OK is locked and shows Review order.
- **Packs:** `picks.set_packs` (1 to 20, a guard against slips; the store's own limit is applied when the cart is built, with a warning). It refuses while the pick's order waits for the OK or after it was placed. The assistant can do it too (`set_packs`).
- **Bug found and fixed:** carts saved the order's id on each pick but not the order itself. In the same database session (`expire_on_commit=False`), the pick still looked unordered, so a pick in a waiting cart could be changed. The Swiggy and Zepto carts now link the order object.
- **Verified:** 532 backend tests, ruff; 68 frontend tests, tsc, eslint and the build.

## 2026-12-26 · Zepto cart and preview checked on the real account

Asked for: "yes go ahead with the zepto check" (one item into the cart, a preview with `confirmOrder: false`, the cart emptied). `confirmOrder: true` was never sent. The cart was empty before and empty after each step. Only shapes were printed (keys, types, booleans and amounts; no address, names or ids).

- **`update_cart` and `view_cart`:** `{"items": [{"productVariantId", "storeProductId", "quantity", "name", "price", "mrp", ...}], "isEmpty", "totalItems"}`. The cart reader read it as written.
- **`get_payment_methods`:** words only. It is refused while the cart is empty. Methods sit under "Available Payment Methods" and "Unavailable methods:", and Zepto asks that its exact names be used. **Fixed:** cash on delivery counted as offered even if listed under "Unavailable methods"; the reader now follows the two parts, and the label is Zepto's "Cash on Delivery".
- **`create_order` preview:** structured: `isPreview`, `items`, `paymentMethod`, `toPayAmount`, `subTotal`, `deliveryFee`, `packagingFee`, `taxes`, `discount`, `otherFees [{title, amount}]`, `deliverable`, `requiresConfirmation`, `offers`, `freeDelivery`, and `deliveryAddress` with the full address line. Its text (about 1,400 characters) also has the address. **Fixed:** the summary showed Zepto's whole text; it now shows Zepto's numbers ("To pay Rs 81.00: items …, delivery …, packaging …") and never the address. Order answers keep only a short message or their first line. A preview marked not deliverable is refused.
- **Still unseen:** the answer to a real order (`confirmOrder: true`), and the order history after one. Those readers stay loose: an unreadable answer becomes "unknown" and is checked in the order history, never sent again.
- **Verified:** 536 backend tests, ruff.

## 2026-12-26 · Zepto spending from order history (slice D)

Asked for: "go ahead with slice D". Only read-only Zepto calls: `list_order_history` and `get_order_detail`.

- **How:** the history gives 8 orders a page with no dates; each new delivered order's detail gives the date, the lines (packs delivered, Zepto's final price per line, refunds) and the total. Delivered orders become purchases from "Zepto". Lines of products linked to an item restock it, and linking a product later restocks its past lines (shared `restock_past_lines` for both stores). No import at login: the **Bring in past orders** button in the Zepto panel, or the assistant (`import_zepto_orders`). No migration: `PurchaseSource.ZEPTO` is stored as text.
- **Bug found while testing and fixed:** with 20 orders a run taken newest first, the next run saw page 1 as already recorded and stopped, so the older ones would never come in. Orders are now taken oldest first.
- **Checked on the real account, on a copy of the database** (counts only printed; the copy deleted; the real database not changed): 42 orders came in over 3 runs (20, 20, 2; at most 11 seconds a run), every date and line price read. **Bug found and fixed:** when a pack was not delivered, Zepto put the refund on the line and left the order's refund at 0, so the total counted money that was refunded; the larger of the two now comes off, never both. After the fix, every order's lines are at or below what was paid, and the difference is Zepto's fees (₹0.02 to ₹74.38), shown in Spending as "Fees and discounts".
- **Verified:** 543 backend tests (94% coverage), ruff; 70 frontend tests, tsc, eslint and the build.

## 2026-12-26 · Security check of the Zepto work

Asked for: "go ahead with the security check". Covered everything changed since the last check (2026-12-25): the Zepto package, migrations 0008–0011, the store menu, the Cart page, packs and the order-history import.

- **Fixed: login codes in the server log.** Uvicorn's own access log printed whole URLs, so the store login callback's one-time `code` and `state` were written to the console (seen once, for the real Zepto login; that code was already used and is useless without the PKCE verifier). The access log is now off in `home-butler` and in the Docker command; the app's own request log keeps the path only. A test keeps it off.
- **Fixed: Zepto's refusal words had no length limit** on their way to the household and the assistant. They are now one line of at most 300 characters (the real preview text carries the full address, so a long refusal could too).
- **Checked, no change needed:**
  - every `/web` route but sign-in needs a member; ids (proposals, checkouts, picks, Zepto orders) are checked against the household;
  - `/api` and `/docs` answer only on this PC;
  - the login state is random (32 bytes), single-use and expires after 10 minutes, with PKCE S256; the verifier and the tokens are stored encrypted; the callback page escapes what it shows;
  - Zepto photos are https from `cdn.zeptonow.com` only (checked in code and by the page's content policy);
  - orders keep Zepto's numbers, not its preview text, and messages are capped at 500 characters; the order-history import keeps no address or invoice link;
  - two imports at once cannot count an order twice (unique purchase id per household and store; the clash is a 409);
  - the assistant can only propose orders: Zepto's product names reach the model, but only the household's Confirm tap orders.
- **Accepted for now:** a household member could send someone a login link that connects that person's Zepto account to the member's household. Only invited members can make login links, so this stays until there are outside users.
- **Housekeeping:** 42 old layout screenshots and a TypeScript build cache in `frontend/` were untracked and not ignored, so `git add .` would have committed them. The screenshots were moved out of the repo; the cache file was deleted.
- **Dependencies:** none added since the redesign's self-hosted fonts; `npm audit` finds 0 vulnerabilities; the Python lock file is unchanged (CI runs pip-audit).
- **Verified:** 545 backend tests (94% coverage), ruff; the restarted server logs the callback by path only.

## 2026-12-26 · Party ideas and the food plan

Asked for: "I tell there is a party at home and 5 extra ppl are coming over ... it gives the different foods I can make along with the recipe and also ask if it can add the ingredients to the cart and to the food plan where the food I cook will be stored". Chosen with the household: recipes from Pantrio's assistant; photos from a photo service, else AI-made; cooked dishes take their ingredients off the pantry. Built as the approved design canvas shows.

- **How:** the assistant writes the recipes (`suggest_dishes`, strict schema); code checks them (at most 6 dishes, 25 ingredients, 15 steps, 50 people) and does all the maths: scaling to the people coming (pieces rounded up), what is at home from the same plan as the weekly list, packs to buy. A new set of ideas replaces the old ones; planned dishes stay. Migration `0012` adds `dish` and `dish_photo` and a `COOKED` stock event, which lowers the estimated stock but is left out of learned usage (a party is not normal use).
- **Photos:** Unsplash search, used only when the photo's description names the dish; Unsplash's rules followed (hotlinked, credit with `utm_source`, the download reported once when a dish is planned, key on the server). Else an AI picture, saved under `data/dish_photos` with a random name. One photo per dish name is kept; "no photo" is tried again after a day, and a failed call is not kept.
- **Missing ingredients:** shared needs are merged across dishes, stock is taken off, then the store orders go to is searched in groups of 12 (on Zepto with past product names, as Zepto asks). Each group is added before the next search, because a search replaces picks not added yet.
- **Bugs found while testing and fixed:**
  - bulk deletes left old objects in the session, so Undo showed the stock from before; deletes now go through the session;
  - cooking from the web app failed once because the pantry item was dropped from memory before its event was saved; the item is now held while events are added;
  - ingredients that Pantrio does not track always got one pack; they now use the recipe's own amount;
  - on phones the header overflowed with four tabs; the tabs now have their own row. The Shop page on phones was wider than the screen; its grid column can now shrink.
- **Verified:** 575 backend tests (93% coverage), ruff; 83 frontend tests, typecheck, eslint, the build, `npm audit` (0). Migration `0012` up, down and up again on a scratch copy, `alembic check` clean; then applied to the real database after a backup (`data/home_butler.backup-before-0012.db`). Screens checked at 1280, 390 and 320 pixels wide with test data: nothing cut off. No new packages.
- **Needs from the household:** `UNSPLASH_ACCESS_KEY` and `IMAGE_MODEL` in `.env` for photos (without them, cards show letter tiles).

## 2026-12-26 · Order preview page

Asked for: "during checkout, add a preview page with the order items, prices of those items, the total cost, delivery and handling fee, the total price and then the name, phone number, address to confirm". Drawn on a canvas first (desktop, phone, first time with no phone number) and approved.

- **Where the phone number comes from:** checked read-only on the real Zepto account (field names only printed): the account details, saved addresses, order history, order details, the cart and the login token carry no phone number. Zepto gives the name (in words) and the full address. Chosen with the household: the number is saved once in Pantrio. Not checked: whether Zepto's order preview text holds it (that needs an item in the real cart; not done without a clear go-ahead).
- **How:** the bill each store showed is now kept with the reviewed cart (Zepto: the preview's numbers; Swiggy: its own bill rows). The preview page reads the name and full address from the store each time it opens and never stores them; if the store can't be read, it says so and still shows the items, bill and saved address label. Fees keep the store's own names (Zepto's `packagingFee` shows as "Packaging fee"; a handling fee shows under the title Zepto gives it). Confirm is refused in one place (`confirmations.confirm`) when no phone number is saved, so the web app, the bot and the API agree; the proposal stays open.
- **Bugs found while testing and fixed:** the desktop and phone layouts each had their own Confirm button (two in the page for screen readers and tests), now one action area that is a bottom bar on phones; at 320 px the phone number form made the page wider than the screen; the placeholder was cut off.
- **Verified:** 589 backend tests (94% coverage), ruff; 88 frontend tests, typecheck, eslint, the build. Migration `0013` up, down and up again on a scratch database, `alembic check` clean; then applied to the real database after a backup (`data/home_butler.backup-before-0013.db`). Screens checked at 1280, 390 and 320 pixels, light and dark, with test data: nothing cut off. No new packages.

## 2026-12-26 · Product names on the Shop board

Reported: typing "magnum" got an answer that the ice cream is available, but no card on the board.

- **Cause:** for a single product name the agent answered from an earlier search in the conversation instead of searching again, so no board was made (closing a board deletes its picks). Also found while testing: Zepto lists Kwality Wall's Magnum *Brownie* before the exact *Chocolate Truffle* stick even when searched by its full name, and the board took the store's first product; and after the past-products lookup the agent swapped "cornito ice cream" for a past Cornitos Nachos product.
- **Fix:** the prompt and the `show_products` description say a product or brand on its own means a search in that turn, keep the brand in the query, and say so when the pick is another product; the past-products answer says to use a past name only for the same brand and kind. `best_choice` now takes the product whose name fits the search words best (the whole name, then how many words), ties keeping the store's order.
- **Then, in the real app, "magnum" again got no card:** the model (gpt-4.1-mini) follows the new rule only some of the time. Added a check in the turn loop (`named_old_product`): an answer that names a product from an earlier tool output, with no tool called in that turn, is dropped and the model is told once to call `show_products` first.
- **Verified:** live on a copy of the database with the real model and Zepto read-only (no cart or order tools, no login renewal): "magnum" made a board 4 times of 4; no more nachos. Not fully fixed: a follow-up like "chocolate truffle" kept the brand in 1 run of 2, and Zepto's search does not turn "Cornito" into Cornetto. 591 backend tests, ruff.

## 2026-12-26 · The range for a brand

Reported: "magnum" showed one card "when there are so many". Not the model: the board was made for one product per thing (right for a dish).

- **How:** a new agent tool `show_range` searches once and puts every product whose name has the most of the search words on the board (ads left out unless nothing else; in stock first; at most 12), each as its own card with the usual Add button. A particular product ("magnum chocolate truffle") still uses `show_products`. Same rules as the board: Zepto's past products first, the board replaced.
- **Verified:** live on a copy of the database with the real model and Zepto read-only: "magnum" showed 6 Magnum products, "cornetto" 9 Cornetto products, "magnum chocolate truffle" one card. 595 backend tests, ruff. The board's "Add all" button now adds every card of a range too.

## 2026-12-26 · Model comparison and the fixes it showed

Asked for: compare models, then "fix all of them". The live comparisons ran on copies of the database with the real model and Zepto read-only (no cart or order tools, no login renewal); `.env` was not changed by me.

- **Comparison** (same 6 messages, 2 runs each): gpt-4.1-mini (the model then set) showed the Magnum range every time but searched "cornito" as typed; gpt-4.1 understood Cornetto but twice answered "magnum" from memory, with no cards; `gpt-5-mini` is not offered to this key, so `gpt-5.4-mini` (the nearest small GPT-5 model it lists) ran instead and followed the board rules best. The household set `AGENT_MODEL=gpt-5.4-mini`; the app reads it at start.
- **Fixes:** the search-first check also fires when the household's words name a product seen earlier and nothing was checked ("magnum" again got "six Magnum options" with no cards); Zepto's past products are looked at by the first search itself (the refusal made models fall back to `search_zepto`, which shows no cards; its description now says so); only the last 10 messages go to the model; a range board has no Add all and no progress bar (migration `0014`, `pick.from_range`; backup `data/home_butler.backup-before-0014.db`); the closest-name rule only moves a product ahead when it has every search word (counting words put a Dairy Day cone ahead of Zepto's own Cornetto for "Cornetto ice cream").
- **Verified:** 599 backend tests (94%), ruff, migration up/down/up on a scratch database and `alembic check`, then on the real database after the backup; 90 frontend tests, typecheck, eslint, build, npm audit 0. Live with gpt-5.4-mini, 2 runs of 7 messages: "magnum" showed 6 cards 8 times of 8 (also repeated in the existing chat), "magnum chocolate truffle" the single stick 2 of 2, the pasta board and "add the butter" right. "cornito ice cream": once the Cornetto card, once a search for "Cornito" that found only Cornitos nachos, said so plainly.
- **Input size:** about 18,000–21,000 tokens a message; most of it is the rules and the tool list sent with every model call, so the 10-message limit stops growth more than it cuts today's size.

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
- **Live check of Zepto products with the real agent**: `zepto_usual_products`, then `show_products` from a real conversation.
- **Zepto's answer to a real order** (`confirmOrder: true`): unseen until the first real order, which needs the household's own Confirm.
- **Dish photos:** an Unsplash key and an image model in `.env`, then a real party request to see the photos and the credit.
- **Zepto spending in the real database:** the household taps **Bring in past orders** (3 taps for 42 orders), then matches products to items.
- **Live check of Swiggy products on the Shop page**: `show_products` with the real agent and a real search, then adding them and reviewing the cart (changing the real cart only with a go-ahead).
- **Before real users:** app login and access control, Swiggy's production approval, and a data agreement (DPA), because the agent's model provider (OpenAI for now) processes household data outside India.

## Next

Phase 6: the scheduler (weekly list, low-stock alerts, weekly spend summary).

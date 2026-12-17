# Home Butler

A private household butler. Tell it what you have at home — by message, photo, bill, voice note or a short kitchen video — and it keeps the pantry, works out what to buy for the people in the house, builds the order on **Swiggy Instamart**, places it only after you confirm, and tracks weekly spending and what you can cook from what's left.

You use it through a **Telegram bot** and a **voice shopping web page** (talk, and get one finished list back — no scrolling). Both run on one Python backend.

> Status: phases 1–2 of 7 — backend core, pantry maths and the Swiggy Instamart connection. See [Roadmap](#roadmap).

## How it works

```
Telegram bot ─┐                   ┌─ Voice web page + dashboard
              └── Python backend ─┘
                   • Claude agent
                   • Pantry, usage and quantity maths (plain, tested code)
                   • SQLite
                   └── Swiggy Instamart MCP (official)
```

**Quantity maths** lives in plain code, not in the language model:

- **Usage rate** per person per day, from the best source available, every plan:
  1. **Readings** covering at least a week: how stock went down between photos, bills or messages (restocks counted, impossible readings skipped).
  2. **Orders** covering at least a week: repeat purchases alone. People re-buy when running low, so what was bought before the latest order was used up since the first one.
  3. **The household's own answer**: "a 5 kg bag lasts us 3 weeks", asked once per item with no history. No OK needed: it is their data.
  4. **Confirmed estimate**: Claude's estimate from the household profile (ages, diet, home meals, rice/roti, eating out). The household confirms or corrects all estimates once; unconfirmed estimates are never ordered.
- **First-week check**: a week after setup, items still running on an answer or estimate are flagged `check_due`; one photo then gives a week of real readings, which take over.
- **Stock today** = last reading (or last purchase) + purchases since − what the household has eaten since.
- **Days left** = stock ÷ (rate × people at home). Items used by the whole house (oil, salt) can be set as not per person.
- **Cover period** = how often the household orders + its buffer days, cut short for items that spoil sooner (`shelf_life_days`).
- **Order amount** = what the household eats over the cover period (guests and people away included) − stock, rounded up to whole packs.
- "Today" is the household's own date (its time zone, Asia/Kolkata by default).
- Every plan line says where its rate came from (`rate_source`); items with nothing known are marked `needs_info`.

**Spending**: purchases (Swiggy orders, bills, manual entries) are stored with their lines in paise. A purchase with amounts also restocks the pantry. `GET /api/households/{id}/spending` gives weekly totals (Monday to Sunday) by category, against the weekly budget when one is set.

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

Setup: put `SWIGGY_OAUTH_REDIRECT_URI` and `TOKEN_ENCRYPTION_KEY` in `.env` (see `.env.example`), then `POST /api/households/{id}/swiggy/login` and open the returned URL. Swiggy allows `http://localhost` only for development; real users need Swiggy's approval (HTTPS redirect, and a data agreement because Claude processes data outside India).

## Project layout

```
backend/
  src/home_butler/
    api/          FastAPI app, routes, request/response schemas
    core/         settings, errors, clock and time zones, money, logging
    db/           SQLAlchemy models and sessions (SQLite: foreign keys on, WAL)
    households/   households, members, guests and people away
    pantry/       units, headcount, usage, planner (pure maths); items, estimates, plan
    spending/     purchases and weekly spending
    swiggy/       login, MCP tools and retries, products, cart, guarded checkout, order history
  migrations/     Alembic migrations
  tests/          unit/, integration/, api/
  uv.lock         exact package versions for every platform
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
uv run mypy
uv run alembic upgrade head && uv run alembic check
uv run pytest
```

Install the git hooks once with `uv run pre-commit install` (from `backend/`).

## CI/CD

- **CI** (`.github/workflows/ci.yml`), on every push and pull request: lock file check, lint, format, type check, migrations up/check/down, tests with an 85% coverage floor on Python 3.12–3.14. Then a Docker image build and a Trivy scan that fails on fixable high or critical issues.
- **Security** (`.github/workflows/security.yml`), on push, pull request and every Monday: pip-audit on the locked packages, gitleaks for committed secrets, CodeQL code scanning.
- **Release** (`.github/workflows/release.yml`), on a `vX.Y.Z` tag: builds and publishes the image to GitHub Container Registry.
- **Dependabot** keeps Python packages (uv), Actions and the Docker base image up to date.

The image runs as a non-root user, applies migrations on start, has a health check, and logs JSON lines with a request ID (`X-Request-ID`) when `APP_ENV=production`.

## Roadmap

1. ✅ Backend core: database, pantry maths, household setup API
2. ✅ Swiggy Instamart: login, search, cart, guarded checkout, payment, tracking, order history
3. Claude agent with pantry and shopping tools
4. Telegram bot: text, photo, bill, voice note, video
5. Voice shopping page + dashboard (React + TypeScript), Telegram Mini App
6. Scheduler: weekly list, low-stock alerts, spend summary
7. Deployment on AWS

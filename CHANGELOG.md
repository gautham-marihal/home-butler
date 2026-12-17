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

### Changed
- Packages are managed with uv; `backend/uv.lock` pins every version.
- The runtime image no longer contains pip (the app runs from its own environment).

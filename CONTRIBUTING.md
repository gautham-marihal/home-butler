# Contributing

## Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```bash
cd backend
uv sync --extra dev
uv run pre-commit install
```

Add or upgrade a package in `pyproject.toml`, run `uv lock`, and commit both files. CI refuses a lock file that is out of date.

## Workflow

1. Branch from `main`: `feat/<short-name>`, `fix/<short-name>` or `chore/<short-name>`.
2. Keep each pull request to one change. CI must pass before merging.
3. Merge with squash; the squash title follows the commit style below.
4. Release by tagging `main` with `vX.Y.Z` (semantic versioning) and adding the notes to `CHANGELOG.md`.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`, `ci:`.

## Code rules

- Business maths stays in plain, tested functions (`pantry/`), never inside prompts.
- Routes stay thin: validate input, call a service, return a schema.
- Every model change ships with an Alembic migration (`uv run alembic revision --autogenerate -m "..."`), checked with `uv run alembic check`.
- No secrets in code, tests or images. Settings come from environment variables (`.env.example` lists them).
- Money is stored as whole paise, amounts in base units (g, ml, pc), dates in the household's time zone.
- No invented values: when the household has not told us something, ask.

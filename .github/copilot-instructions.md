# Copilot instructions

## Project overview

- This repository is a Python 3.13 FastAPI service for review analysis.
- The currently supported live review source is iFood Review v2. The synthetic
  reviews in `data/reviews_mock.json` are demo data, not iFood data.
- Reviews and integration state are persisted in MongoDB. AI analysis uses the
  provider abstraction in `app/providers/` and is configured through
  `app/core/config.py`.

## Architecture and conventions

- Keep HTTP route handling in `app/controllers/`, request/response schemas in
  `app/models/`, business logic in `app/services/`, persistence in
  `app/repositories/`, and external-platform clients in `app/clients/`.
- Reuse `ReviewPlatform`, `NormalizedReview`, and `PlatformCapabilities` when
  adding a review source. Do not claim a capability that the provider does not
  support.
- Preserve tenant, platform, merchant/store, and external review identity when
  importing or analyzing reviews. Keep imported source reviews separate from
  persisted AI analysis.
- Public review routes are registered through `app/controllers/__init__.py`.
  Confirm route registration and OpenAPI behavior when changing endpoints.
- Follow existing Pydantic model validation and FastAPI dependency-injection
  patterns. Keep provider and database access out of route handlers where
  service/repository layers already exist.

## iFood and data safety

- Treat iFood OAuth, token refresh, merchant authorization, pagination, and
  timezone-to-UTC conversion as correctness-sensitive behavior.
- Never log, return, or commit client secrets, authorization codes, access or
  refresh tokens, encryption keys, or real customer review data.
- iFood tokens must remain encrypted at rest using the configured Fernet key.
  Do not weaken encryption or silently fall back to plaintext.
- Publishing a reply is an external side effect. Only publish the final text
  explicitly supplied for the review after human approval; never automatically
  publish an AI suggestion.
- Verify the remote review is still `NOT_REPLIED` before publishing. Respect
  the 10-300 character text limit and do not automatically retry an ambiguous
  publish timeout.
- Do not use real iFood credentials or make live external requests in tests.
  Mock HTTP and external services.

## Validation

- Add focused tests for behavior changes, preferably alongside the existing
  tests in `tests/`.
- Run the automated suite with `python -m pytest -q tests`.
- Keep README setup, environment variables, API routes, and documented
  integration behavior consistent with the implementation.

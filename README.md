# AI Review Manager

**AI-powered customer review analysis, processing reliability, and business intelligence**

AI Review Manager is a Python/FastAPI learning and portfolio project that turns customer feedback into structured, actionable insights using Google Gemini or OpenAI. Its primary review source is the **iFood Review v2 API**: authorized merchants can import real reviews, analyze them, and publish replies only after human approval. A separate synthetic dataset is available for demonstrations. AI results and imported reviews are stored in MongoDB.

**Status: iFood Review v2 integration implemented and covered by mocked HTTP
tests.** Live authorization and publishing still require valid iFood distributed
application credentials and authorization by the merchant in Portal do Parceiro.
The synthetic dataset remains available and is identified by store `MOCK`.

## Highlights

- **iFood Review v2 integration:** distributed OAuth, merchant authorization,
  token refresh, encrypted token storage, paginated imports, timezone-aware
  date ranges, AI analysis, and explicitly approved reply publishing.
- **Separate demo dataset:** 100 synthetic reviews in `data/reviews_mock.json`;
  it is not the source used by the iFood integration.
- **LLM abstraction:** provider interface, factory, Gemini and OpenAI adapters, external Markdown prompt, and validated analysis schema.
- **Structured insights:** sentiment (`POSITIVE`, `NEGATIVE`, `NEUTRAL`, `MIXED`), satisfaction score, reasons, keywords, praises, criticisms, categories, severity, human-attention flag, and suggested reply.
- **End-to-end analysis:** `POST /reviews/analyze` imports source reviews and
  processes them through the configured AI service.
- **MongoDB persistence:** original review comment, analysis, processing state, model/provider metadata, token usage, and timestamps.
- **Idempotent coordination:** compound unique identity index, atomic processing leases, token-checked completion, failure recording, and cached completed results.
- **Reporting services:** paginated/filterable analyses, aggregate statistics,
  and token usage with optional cost estimates, available to application
  integrations and Metabase through MongoDB.
- **Metabase compatibility:** connect directly to MongoDB to build operational and sentiment dashboards.
- **Automated tests:** pytest suite with mocked external dependencies.

## Tech Stack

| Layer | Technology |
|---|---|
| API | Python 3.13, FastAPI, Uvicorn |
| Validation and configuration | Pydantic, Pydantic Settings |
| AI | Google Gen AI SDK (Gemini), OpenAI SDK |
| Persistence | MongoDB, PyMongo |
| Analytics | MongoDB aggregation pipelines, Metabase (optional, separate installation) |
| Tests | pytest |
| Local tooling | Git, PowerShell, optional Docker |

## Architecture

![AI Review Manager MVP architecture](docs/images/architecture.svg)

```mermaid
flowchart TD
    Client[Swagger / HTTP client] --> API[FastAPI controllers]
    API --> Ifood[IfoodReviewService]
    Ifood --> OAuth[iFood distributed OAuth]
    Ifood --> Merchant[iFood Review v2 API]
    Ifood --> Sources[ReviewSourceRepository]
    Sources --> MongoSources[(MongoDB: reviews and iFood integration)]
    API --> Processing[ReviewProcessingService]
    Processing --> Repo[ReviewAnalysisRepository]
    Processing --> AI[AIAnalysisService]
    AI --> Prompt[Markdown prompt]
    AI --> Factory[AIProviderFactory]
    Factory --> Gemini[Gemini]
    Factory --> OpenAI[OpenAI]
    Repo --> Mongo[(MongoDB: review_analyses)]
    Metabase[Metabase dashboards] --> Mongo
```

The iFood flow stores imported reviews separately from AI analyses and uses the
merchant UUID as `external_store_id`. The synthetic dataset is kept separate
from real merchant data. Metabase is a separate tool connected to MongoDB, not
a frontend embedded in FastAPI.

### Processing and failure behavior

1. The batch service loads mock reviews and excludes already-completed items.
2. `try_acquire()` atomically reserves each review with a UUID token and time-limited lease.
3. The selected AI provider analyzes the comment; the result is validated with `AIAnalysisResult`.
4. `complete()` saves the result only while the processing token still owns a valid lease.
5. Errors are registered through `fail()` when the worker still owns the reservation. Failed reviews can be retried.
6. Previously completed reviews can be returned from persistence instead of calling the model again.

The unique MongoDB analysis index on
`(tenant_id, platform, external_store_id, external_review_id)` prevents
duplicates between multiple stores. Existing analyses are automatically assigned
store `MOCK` before the old three-field unique index is replaced. Imported
reviews have a separate four-field unique index in the `reviews` collection.
**This is not exactly-once external AI execution:** a crash after the provider
call or an expired lease can cause another provider call, although a stale
worker cannot overwrite a newer completed result. A SHA-256 content hash reuses
the completed result when the imported comment is unchanged.

## Project Layout

```text
app/
  controllers/     # Platform review endpoints
  clients/         # iFood API client and review-platform abstraction
  core/            # Settings, database, dependencies, model rates
  models/          # Review, structured AI output, stored analysis, API schemas
  prompts/         # Brand-specific review analysis instructions
  providers/       # Provider interface, factory, Gemini, OpenAI
  repositories/    # MongoDB persistence and queries
  services/        # AI analysis, processing, batch, query and statistics
  main.py          # FastAPI application
data/
  reviews_mock.json
tests/             # Automated tests, including mocked iFood integration tests
test_repository.py # Repository tests
.env.example
requirements.txt
README.md
```

## Run Locally

### Requirements

- Python 3.13 and Git
- A reachable MongoDB server (installed locally or containerized)
- A Gemini API key or an OpenAI API key
- Optional: Docker Desktop and Metabase for dashboards

### 1. Clone and install

```powershell
git clone https://github.com/osnjunior91/ai-review-manager.git
cd ai-review-manager
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

On macOS/Linux: `source .venv/bin/activate`.

### 2. Configure environment

```powershell
Copy-Item .env.example .env
```

Edit `.env` to match your local database and provider:

```dotenv
APP_NAME="AI Review Manager"
API_VERSION="1.0.0"
APP_DESCRIPTION="AI-powered customer review management API"

MONGODB_URI=mongodb://127.0.0.1:27017
MONGODB_DATABASE=ai_review_manager

AI_PROVIDER=gemini
AI_MODEL=gemini-2.5-flash-lite
AI_PROMPT_PATH=app/prompts/review_analysis_prompt.md
GEMINI_API_KEY=your_key_here

DEMO_ENABLED=true
DEMO_TENANT_ID=nuvem-roxa-001
API_DEFAULT_TENANT_ID=loja-teste

IFOOD_ENABLED=true
IFOOD_BASE_URL=https://merchant-api.ifood.com.br
IFOOD_CLIENT_ID=your_distributed_app_client_id
IFOOD_CLIENT_SECRET=your_distributed_app_client_secret
IFOOD_REQUEST_TIMEOUT_SECONDS=15
IFOOD_TOKEN_REFRESH_MARGIN_SECONDS=300
IFOOD_DEFAULT_MERCHANT_ID=16252627-2e04-4696-babb-23179a25b222
IFOOD_DEFAULT_TIMEZONE=America/Sao_Paulo
IFOOD_TOKEN_ENCRYPTION_KEY=your_generated_fernet_key
```

Choose an AI model available to your account; names and quotas change. To use OpenAI, set `AI_PROVIDER=openai`, choose an available `AI_MODEL`, and configure `OPENAI_API_KEY`.

Generate the required token encryption key once and keep it stable:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Changing this key later prevents existing OAuth tokens from being decrypted.
The local `.env` is ignored by Git. OAuth access and refresh tokens are encrypted
before persistence and are never returned by the API or written to logs.

**Never commit your `.env` file, API keys, or real customer information.**

### 3. Start MongoDB

If MongoDB is installed on Windows, verify it is running:

```powershell
Get-Service MongoDB
Test-NetConnection 127.0.0.1 -Port 27017
```

Alternatively, for an isolated Docker-based MongoDB:

```powershell
docker run -d --name ai-review-mongodb -p 127.0.0.1:27017:27017 -v ai-review-mongo-data:/data/db mongo:8
```

Use **one** MongoDB instance on port 27017; do not start the Docker container if a Windows service already occupies that port.

### 4. Start the API

```powershell
python -m uvicorn app.main:app --reload
```

- Swagger/OpenAPI: http://127.0.0.1:8000/docs
- API: http://127.0.0.1:8000

## Review API

The public API intentionally exposes only:

| Method | Path | Description |
|---|---|---|
| GET | `/reviews` | Fetch/import reviews from a source |
| POST | `/reviews/analyze` | Fetch, analyze and return AI reply suggestions |
| POST | `/reviews/{review_id}/reply` | Publish an explicitly approved reply |

These are the three public review routes currently registered in the FastAPI
application. Every operation uses `source=IFOOD` (the default), and responses
include the normalized `source` property. Other review platforms are not
implemented yet.

### Automatic iFood authorization

Call `GET /reviews` normally. If the store is not linked, this operation starts
the distributed OAuth flow automatically and returns HTTP 409 with:

- `action: AUTHORIZE_STORE`
- `attempt_id`
- `user_code`
- `verification_url_complete`

Open the returned URL and authorize the merchant. Then repeat the **same
operation**, adding the headers `X-Authorization-Attempt-Id` and
`X-Authorization-Code`. The operation completes authorization, persists the
encrypted tokens, links the merchant and fetches the reviews in that same call.
The headers keep the one-time authorization code out of the URL.

`/reviews/analyze` and the reply operation accept the same optional values as
body fields `authorization_attempt_id` and `authorization_code`.

### Fetch the 23 November 2026 reviews

Use `GET /reviews` with:

```text
source=IFOOD
date_from=2026-11-23T03:00:00Z
date_to=2026-11-24T02:59:59Z
```

`tenant_id` defaults to `API_DEFAULT_TENANT_ID`; `merchant_id` defaults to
`IFOOD_DEFAULT_MERCHANT_ID`. Omit them for the configured test store, or provide
them explicitly.

### Fetch and generate suggestions

```json
POST /reviews/analyze

{
  "source": "IFOOD",
  "date_from": "2026-11-23T03:00:00Z",
  "date_to": "2026-11-24T02:59:59Z",
  "quantity": 10
}
```

Each completed item contains `suggested_reply`, full structured analysis and
the normalized review. Repeating the same content reuses the completed analysis.
Reviews without comments are marked `SKIPPED/NO_COMMENT`.

### Publish an approved reply

```json
POST /reviews/{review_id}/reply

{
  "source": "IFOOD",
  "text": "Obrigado pela avaliação. Vamos cuidar disso."
}
```

This does not publish an AI suggestion automatically. It validates and publishes
only the final text supplied after human approval. The current remote status
must be `NOT_REPLIED`; the known `PUBLISHED` test reviews are intentionally
blocked.

### Adding another review source

Implement `ReviewPlatform` from `app/clients/review_platform.py`, return
`NormalizedReview`, declare `PlatformCapabilities`, register construction in a
source-specific service/dependency, and reuse `ReviewSourceRepository` plus
`ReviewProcessingService`. Authentication, cursors/page numbers, date conversion,
and provider response rules stay in that adapter.

Google Business Profile should use the verified-location review operations with
OAuth and list/read/write capabilities supported by the granted Google Business
Profile scopes. Cliente Fiel should only receive an adapter after official
documentation and test access confirm its available operations; an unsupported
source must advertise `publish_reply=False` rather than emulate it.

### AI analysis schema

```json
{
  "sentiment": "MIXED",
  "satisfaction_score": 6,
  "score_reason": "The customer liked the product but reported slow delivery.",
  "keywords": ["product", "delivery"],
  "praises": ["product quality"],
  "criticisms": ["delivery delay"],
  "categories": ["PRODUCT", "DELIVERY"],
  "severity": "MEDIUM",
  "requires_attention": false,
  "suggested_reply": "Thank you for your feedback. We're glad you enjoyed the product and sorry about the delay."
}
```

This is an illustrative example, not a live response. The project prompt targets **Nuvem Roxa**, a fictional Brazilian açaí/ice cream business. Generated replies should be reviewed by a human before publishing.

## Analytics with Metabase

Metabase can read the `review_analyses` MongoDB collection and visualize:

- Total analyses and processing status (`COMPLETED`, `FAILED`, `PROCESSING`)
- Sentiment distribution and satisfaction
- Negative reviews, severity, and items requiring attention
- Frequent categories, criticisms, and keywords
- Provider/model usage and token consumption

**Local setup:** Run Metabase separately (for example, in Docker), add a MongoDB data source, and select the actual database containing `review_analyses`. If Metabase is in Docker and MongoDB runs on the Windows host, a typical connection URI is:

```text
mongodb://host.docker.internal:27017/ai_review_manager?directConnection=true
```

Replace `ai_review_manager` with the real database name. The host must be reachable from the container; firewall, MongoDB bind addresses, and authentication can affect connectivity. Do not expose MongoDB publicly just to connect a local dashboard.

To create a chart in Metabase, select `Review Analyses`, filter `Status = COMPLETED`, summarize `Count`, group by `Analysis: Sentiment`, and choose a pie/donut visualization. Save the question and add it to a dashboard. For a total-reviews KPI, summarize `Count` without a status filter and use the Number visualization.

**Dashboard configuration is stored in the separate Metabase instance**, not automatically included in this repository.

## Usage and Cost Notes

The provider response tracks input, output, and total tokens when available; MongoDB reporting aggregates persisted usage. Estimated USD cost requires verified provider rates in `app/core/model_rates.py`, which is intentionally empty by default. Missing rates or usage values produce incomplete or unavailable cost estimates rather than fabricated amounts. Failed external calls may consume tokens without a persisted usage record.

A one-review prompt optimization experiment reduced observed total tokens from 1,625 to 594 (63.4%). This is a single local comparison, **not a statistically validated average**.

## Tests

```powershell
python -m pytest -q tests
```

Tests use mocks for external iFood, AI-provider, service/repository, and endpoint
behavior. They do not require live iFood credentials or publish real replies.
Review the tests before enabling any manual checks against a live provider.

## Scope and Future Improvements

**Completed MVP:** REST API, iFood Review v2 OAuth/import/analysis/approved
publishing, structured AI insights, MongoDB storage, reservation/idempotency
safeguards, retryable failures, and local Metabase visualization. The synthetic
review data remains available for demos.

**Not included / future work:** authentication and authorization for the internal
multi-tenant HTTP API, Google Business Profile and Cliente Fiel adapters,
production observability, lease heartbeat for long-running jobs, and deployment
hardening. OpenAI and Gemini may differ in their schema-enforcement details;
verify provider behavior independently.

## Security

Use synthetic data for development. Keep provider keys out of Git, restrict MongoDB network access, and review privacy/provider policies before processing real customer feedback. Treat AI-generated sentiment and replies as suggestions, not guaranteed facts.

## License

MIT License; see `LICENSE`.

---

**AI Review Manager** — *Turning customer feedback into actionable insights.*

# Metro Mobiles

The web app wraps the existing LangGraph agent and tools in a separate backend
and frontend. Catalog extraction, discounts, company files, memory, online
comparisons, demo payments and English/Hinglish visit forms run through the
web backend and browser interface.

## Run the web app

```sh
python -m pip install -r requirements.txt
python -m backend
```

Open **http://127.0.0.1:8000**. No frontend build or Node.js installation is needed.
FastAPI serves the static frontend and the API on the same origin. Host and port
are configurable with `WEB_HOST` and `WEB_PORT` in `config.py`.

The browser chat supports remembered conversations, all filtered phone options,
live retailer comparisons and an inline visit form. **New chat** clears that browser's conversation without deleting customer
forms. Visit scheduling is confirmed in text.

API keys and Google credentials stay on the backend. Browsers receive only chat
text and visit-form events. A random HTTP-only session
cookie separates customers and restores the same conversation on page refresh.
The app does not
serve `.env`, raw catalog files, customer records or the state file publicly.

Project layout:

| Location | Purpose |
| --- | --- |
| `backend/app.py` | FastAPI session, REST chat and visit-form exchange |
| `frontend/` | Responsive HTML, CSS and browser chat client |
| `agent_io.py` | Request-local browser interaction adapter |
| `llm.py` | LangGraph ReAct agent used by the web backend |
| `agent_tools.py` | Shared catalog, internet, visit and demo-payment tools |
| `agent_state.py` | Local JSON or cloud Firestore memory persistence |

API endpoints:

| Endpoint | Purpose |
| --- | --- |
| `GET /api/session` | Restore session token, chat history and pending form |
| `POST /api/chat` | Submit a message; return answer and optional visit form |
| `POST /api/visits` | Submit or decline a visit form (safe to retry) |
| `POST /api/session/reset` | Clear the session's conversation |
| `GET /api/health` | Process health |
| `GET /api/ready` | Verify Firestore access and catalog availability |

Forms are persisted between requests, with no worker waiting for user input.
Name and address go directly to the backend; the address does not enter model context.
`WEB_FORM_TIMEOUT` controls form expiry. Refreshing restores a pending form.
Cloud Run uses Firestore sessions and per-session transaction leases to support
multiple instances. Local development uses the JSON store and one process.

The agent is web-only. Catalog updates remain a separate maintenance command:
`python 01-catalog_update.py`.

Run all checks without paid API calls:

```sh
python -m unittest test_agent_memory test_visit_forms test_web_app -v
```

## Step 1: Mobile catalog to CSV

This script sends `catalog.txt` to Gemini through Vertex AI, validates structured
rows and writes a CSV.

## Setup

Install Python 3.10+ and the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install).
The catalog update needs no third-party Python packages. For chatbot internet
tools, install the `.env` loader:

```sh
python -m pip install -r requirements.txt
```

Golden Sparrow is already signed in locally. On another machine, sign in with:

```sh
gcloud auth login sparrowthatisgolden@gmail.com
```

Edit `config.py` to change the model, account, project, location or file paths:

```python
GCP_ACCOUNT = "sparrowthatisgolden@gmail.com"
GCP_PROJECT = "inspired-answer-453914-e8"
GCP_LOCATION = "global"
MODEL = "gemini-3.5-flash-lite"
```

The script captures a short-lived token from `gcloud auth print-access-token`
for that explicit account, without printing or saving it. It does not change
your active gcloud configuration. No API key, `.env`, service account key file
or Application Default Credentials setup is required. If `gcloud` is not on PATH,
set `GCLOUD_COMMAND` to its full executable path.

## Run

```sh
python 01-catalog_update.py
```

The project needs billing and the Vertex AI API enabled, and the account needs
model inference permission. Usage is charged to the selected project.

Creates `output/catalog.csv`, replacing the existing CSV on subsequent runs.
After saving the full CSV, the script also creates one CSV per company under
`output/companies/`, such as `tecno_mobile.csv` and `samsung_mobile.csv`. Each
company file retains all columns, including discounted price and category.
After all current company files are written successfully, old CSVs for companies
no longer in the catalog are removed. Keep `COMPANY_OUTPUT_DIR` dedicated to
generated company CSVs; other file types, customer forms and agent memory are
not removed by this cleanup.
Change `COMPANY_OUTPUT_DIR` in `config.py` to choose another folder. Company names
are kept unchanged in the data; filenames are sanitized and made unique. Rows
without a company are saved to `unknown_company.csv`.
Paths default to this project directory regardless of the launch directory.

Columns: **company, model name, ram, storage, price, accessories if included, discounted price, category**.
RAM/storage are GB; price units remain as supplied. Unknown values stay blank.
Multiple prices become separate rows with source labels in the model name.
Network/SIM variants and accessory inclusions/exclusions are retained.

`discounted price` is calculated in Python from the original `price`, rounded to
two decimal places (half up). Edit `DISCOUNT_BANDS` in `config.py` to change the
inclusive upper limits and percentages: 1–10,000 gets 2%, above 10,000 through
20,000 gets 3%, increasing through 190,000–200,000 at 21%. Exactly 190,000
belongs to the preceding 20% band. Missing prices stay blank. Prices outside
the bands use `DEFAULT_DISCOUNT_PERCENT`, which defaults to 0%.

`category` is calculated from the original price using `PRICE_CATEGORY_BANDS`
in `config.py`: 1–20,000 is Budget Friendly, above 20,000 through 40,000 is
Mid Range, and above 40,000 through 80,000 is Premium. Higher prices use
`DEFAULT_PRICE_CATEGORY` (Luxury). Missing or zero prices have a blank category.
Category names and upper limits are editable; keep the limits in ascending order.

The model returns JSON constrained to the six columns. Python's CSV writer
handles quoting when writing the CSV. The default output
limit is 16,384 tokens. Rate-limit responses (429) are retried up to three times.
HTTP errors include the provider's explanation with the access token redacted.

Review ambiguous source entries, missing prices and accessory continuation lines;
structural validation cannot guarantee extraction accuracy or completeness.

References: [Vertex AI text generation](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/multimodal/send-chat-prompts-gemini),
[structured output](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/multimodal/control-generated-output).

## Chat with Metro Mobiles

```sh
python -m backend
```

Ask questions such as "Show me Samsung phones under 20,000" or "What is the
discounted price of TECNO G03 4/64?" Follow-ups such as "Compare that phone online"
use the remembered model and requirements. Type `/exit` to quit.

The chatbot starts a new session with instructions and a small company-name
index, without product rows. The model calls `get_catalog_context` in
`agent_tools.py` based on intent: one company for brand-specific questions,
several named companies for comparisons, or the full catalog for store-wide
questions and recommendations without a brand restriction. Greetings need no
catalog fetch. Company requests read the CSVs in `COMPANY_OUTPUT_DIR`; full
requests read `CHAT_CATALOG_FILE`. Missing company files are reported rather
than silently replaced with the full catalog.

Only customer-facing fields are returned by the catalog tool. Original prices
are excluded; discounted prices appear as selling prices, with no original-price
fallback. Responses show all matching options in conversational paragraphs,
grouped by company for broad searches, and respect the requested budget.
Only an explicit shortlist or top-N request limits the results. Unchanged catalog results can be
reused from session tool memory; editing catalog CSVs invalidates that cache.
Conversation messages and tool results persist in a local JSON state file.
Configure `CHAT_MODEL`, `CHAT_CATALOG_FILE` and `CHAT_MAX_OUTPUT_TOKENS`
in `config.py`. Each question uses the selected GCP project's
inference quota/billing. Model-generated answers should still be checked for
accuracy; a catalog listing does not establish live stock availability.
`CHAT_MAX_CATALOG_CALLS` limits catalog fetches separately from online searches.
`CHAT_COMPANY_ALIASES` maps common brand names to catalog company names.

## Compare Amazon and Flipkart prices

Add the following to `.env` (the file is excluded from Git):

```dotenv
TAVILY_API_KEY=your_tavily_api_key_here
```

No Amazon or Flipkart API key is required. Vertex AI still uses your signed-in
Google account; Tavily is used only for internet searches and page extraction.
An environment variable named `TAVILY_API_KEY` takes precedence over `.env`.

Run `python -m backend` and ask, for example: "Compare Samsung F70e 4GB RAM 128GB
with Amazon and Flipkart prices." Include the exact variant in the message;
or refer to a phone already selected in the conversation. It calls
`compare_online_prices()` from `agent_tools.py`
and returns a comparison in paragraphs with retailer links. Ordinary catalog
questions do not require a search.

Each tool call searches both Indian retailers, requests live page fetching
(`max_age_hours=0`), then tries to extract matching listing pages if needed. Live
fetching may be unavailable on a provider plan or during heavy load.
Exact variant and current unconditional selling price must be
supported by page evidence. Search snippets can be stale, and retailers may
block extraction, so a current price cannot always be verified. Missing prices,
other variants, MRP, EMI and bank/exchange offers must not be used as substitutes.
Only Metro Mobiles' selling prices are sent to the chatbot from the catalog.

Settings in `config.py` limit search results, pages, page text, timeout and tool
calls. Searches/extractions use Tavily credits; tool-result processing also uses
Vertex AI inference. Tool results and conversation messages are saved in
the session state file. Earlier online evidence is historical; a fresh live-price
request performs new searches, even if the same variant was searched before.

## Store visits, customer forms and dummy payments

The assistant's main goal is to encourage store visits. When a customer shows
buying interest in a particular phone, it offers a visit after 90 minutes and
calls `collect_visit_form()`. The browser displays a form for their name and
address. **Not now** declines the form. Declining
the form does not prevent a store visit.

Completed forms are stored as individual JSON files in `output/new_customers/`,
with name, address, submission timestamp, scheduled visit timestamp, language and any
known interested phone. Unique filenames prevent overwriting repeat submissions.
These forms are saved customer records, separate from conversation memory.
The address stays in customer storage and is not returned to the model. Only a successfully
saved form confirms a locally scheduled store visit; it is not a stock reservation
or a payment. No external staff calendar is updated. Store hours, address and
extra offers are not invented.

Configure `STORE_VISIT_DELAY_MINUTES`, `STORE_TIMEZONE` and `NEW_CUSTOMERS_DIR`
in `config.py`. The default timezone is Asia/Kolkata. The invitation should guide
customers to explore in-store offers without promising unspecified deals.

`simulate_payment(amount)` returns a clearly labelled demo success and a `DEMO-`
reference. It never contacts a payment provider, charges money, requests payment
credentials, places an order or reserves stock. A payment is not required to fill
the visit form. The chatbot uses this tool only for an explicitly requested or
agreed simulation and always tells the customer no money was charged.

## Persistent LangGraph agent

The ReAct graph follows `agent → tools → agent` until the model returns an
answer. `agent_state.py` defines the typed state: conversation messages,
tool-memory entries, per-turn call counts and tool rounds. `agent_tools.py`
provides LangChain `StructuredTool` definitions with Pydantic input schemas,
descriptions, required fields, defaults and validation. Inputs are validated
before any tool runs; interactive form tools run sequentially.

State is loaded from `output/agent_state.json` before each question and saved
atomically after a successful answer, including model tool calls and responses.
The LangGraph graph runs without a checkpointer. No SQLite dependency is needed.
Credentials are kept outside graph state. The customer address remains only
in the submitted lead file; it is not returned by the form tool.

The browser's HTTP-only session cookie resumes the same customer conversation
after a refresh or backend restart. The backend always supplies that session ID
to `reply(question, session_id="customer-id")`, keeping conversations separate.
`CHAT_HISTORY_TURNS` controls how many recent complete turns are sent to the
model. Full history remains on disk, and a compact summary of saved tool outcomes
is supplied separately. Old bulk catalog/page evidence is omitted from model
history; the catalog tool reloads requested rows from validated cache or CSV.

The browser's **New chat** button clears that session's conversation and tool
memory. Submitted customer forms remain in `output/new_customers/`.

Configure `AGENT_STATE_FILE`, `CHAT_HISTORY_TURNS` and
`CHAT_RECURSION_LIMIT` in `config.py`. Per-turn tool limits remain enforced.
Failed turns leave previous conversation memory unchanged; interrupted runs
are not resumed. A form already written to disk remains saved even if a later
model response fails.
Demo payments never become real payments, and previous form submissions or
declines should be recalled instead of automatically asking the customer again.

Run offline regression checks with:

```sh
python -m unittest test_agent_memory -v
```


## GCP production backend

Project: `inspired-answer-453914-e8`; region: `asia-south1`.
Backend URL: https://metro-mobile-api-915050457198.asia-south1.run.app

`frontend/config.js` is already configured for this backend.
The `Deploy backend to Cloud Run` GitHub Actions workflow tests, builds and deploys
on every push to `main`. It uses GitHub OIDC / Workload Identity Federation, with
no service account key stored in GitHub. Federation is restricted to this repository
and main branch. The Docker image contains only backend code.

- Cloud Run service: `metro-mobile-api`, minimum 0, maximum 3 instances.
- Firestore named database: `metro-mobile`. `customers` contains submitted visits;
  `sessions` contains conversation/tool memory and pending forms; `session_leases`
  coordinates simultaneous requests. Data survives redeploys and scaling.
- Private bucket: `gs://inspired-answer-453914-e8-metro-mobile-catalog`.
  Only catalog CSVs are published, in versioned directories. Updating the manifest
  switches the complete catalog, including removal of obsolete company files.
- Secret Manager: `metro-mobile-tavily-key`, injected as `TAVILY_API_KEY`.
  Vertex AI authenticates with the runtime service account via ADC.
- Runtime settings and allowed frontend origins: `deploy/runtime.env.yaml`.
  Local origins `http://localhost:8000` and `http://127.0.0.1:8000` are allowed.

To update the production catalog (deployment does not overwrite it):

```sh
python 01-catalog_update.py
python scripts/publish_catalog.py
```

The publisher authenticates with the configured gcloud account. It uploads only
`output/catalog.csv` and `output/companies/*.csv`, then publishes the manifest.
Cloud instances refresh within 30 seconds. It never uploads local customer files.
No existing customer data was migrated.

The customer frontend is also deployed independently. For local development,
`frontend/config.js` already points to the backend; run:

```sh
python -m http.server 8000 --directory frontend
```

For this static server, open `http://localhost:8000`; frontend asset paths must be
relative. The browser stores an opaque session token for cross-origin requests;
API credentials remain on the server. To run everything locally, set the frontend
API base URL to an empty string and use `python -m backend` instead.
Local JSON storage descriptions above apply only when `METRO_DATA_STORE=local`.
Cloud Run uses Firestore and the private catalog bucket; its filesystem is temporary.

## Independent owner frontend

The owner interface is a separate application, not a page in the customer chat.
Its files live in `admin_frontend/`, and its API/server lives in `admin_backend/`.
It stays usable if the customer web frontend is removed or replaced by WhatsApp.
The agent and owner service share catalog and business-setting storage, not browser
sessions or UI code. Admin APIs are not exposed by the customer API service.

Start the owner application from the repository root:

```sh
python scripts/setup_admin.py   # Once; generates a random owner password.
python -m admin_backend
```

Open **http://127.0.0.1:8010/showmemore**. The initial ID and password are in
`output/admin_credentials.txt` (private file permissions; excluded from Git).
The `.env` file contains `ADMIN_USERNAME` and a salted scrypt `ADMIN_PASSWORD_HASH`,
not the plaintext password. No credentials are included in the frontend bundle.
The existing gcloud account authenticates local cloud administration. The owner
server uses the shared Firestore database and private catalog bucket by default.
For an isolated local-data version, use `METRO_DATA_STORE=local python -m admin_backend`.
Never serve `admin_frontend/` with a plain static server: its same-origin API and
secure owner session are supplied by the separate owner server.

Owner features:

- Upload CSV (including existing generated CSVs) or TXT up to 2 MB.
  TXT extraction uses Vertex AI and may take a minute. Keep the page open;
  extraction is currently a synchronous request, not a durable background job.
- Review every extracted row, search and browse the preview, then explicitly
  publish. Previewing never replaces the active catalog. Invalid/stale drafts
  cannot be published. Drafts expire after 24 hours.
- Edit discount bands, category bands and visit delay. Preview recalculated
  selling prices before publishing. Technical/provider settings remain in code.
- View the latest 1,000 visits, search, export CSV and mark visited/cancelled/scheduled.
- View activity and restore retained catalog versions together with their settings.

`config.py` in the workspace and GitHub remains the source of defaults. Each
owner publication saves a business-settings version in Firestore and uploads the
full/company CSVs into a new private bucket version. A conditional manifest update
switches the catalog and settings version together. Customer instances refresh
within 30 seconds. Old company files are absent from the active version; old
versions are retained for rollback. Customer records and conversations are not
modified by catalog publication. Local-only mode stores equivalent versions under
`output/admin/` rather than changing `config.py`.

Authentication uses revocable server-side sessions and an HTTP-only SameSite cookie,
CSRF checks, sign-in rate limits and an eight-hour session expiry. Password changes
invalidate old sessions. To change the owner ID/password, set `ADMIN_USERNAME` and
`ADMIN_PASSWORD_HASH` in the server environment; use the `password_hash()` helper in
`admin_backend/auth.py` to generate a new salted hash. Keep the credential file private.

`Dockerfile.admin` is a separate deployment image for the owner application. The
existing customer deployment continues using `Dockerfile`; it does not serve the
owner frontend. The admin service is deployed separately to Cloud Run. Its username and password
hash are injected from Secret Manager. Its dedicated service account has write
access to this database and catalog bucket plus Vertex AI inference access. Customer runtime credentials need only their existing
read permissions for catalogs and Firestore access for session/visit persistence.

The store address/hours editor and background extraction job are not part of this
first release. Run `python -m unittest discover -v` for the owner and agent checks.

## Hosted frontends

- Customer chat: https://metro-mobile-web-915050457198.asia-south1.run.app
- Owner login: https://metro-mobile-admin-915050457198.asia-south1.run.app/showmemore
- Shared agent API: https://metro-mobile-api-915050457198.asia-south1.run.app

The main-branch GitHub workflow now tests, builds and deploys all three services.
`Dockerfile.frontend` contains only the customer web assets and a small static server.
The customer frontend identity has no project data permissions. `Dockerfile.admin`
contains the separate owner application. `Dockerfile` remains the agent API image.

Owner login values are supplied through Secret Manager secrets
`metro-mobile-admin-id` and `metro-mobile-admin-password-hash`. The raw password
is not stored in GCP or GitHub. To rotate the login, update those secret versions
and redeploy the owner service so every instance loads the new values. Updating
only the local credential note does not change a deployed login.

The backend CORS configuration allows both hosted customer frontend addresses and
the existing localhost origins. The owner frontend uses same-origin protected APIs,
so its login cookie does not depend on third-party cookie support. It continues to
work independently if the customer frontend is replaced with a WhatsApp adapter.

# Twiggy Genie

A six-city food ordering demo built with FastAPI, SQLite or PostgreSQL, the official MCP Python SDK and a dependency-free browser UI. The supplied v1 JSON files are included unchanged. The app reads 120 restaurants and 3,000 dishes at startup. All transactions are simulated.

## Live demo

[Open Genie](https://twiggy-genie-5wze.onrender.com) · [Health and configuration](https://twiggy-genie-5wze.onrender.com/health) · [API docs](https://twiggy-genie-5wze.onrender.com/docs) · [GitHub Actions](https://github.com/123saianu/Twiggy-Genie/actions)

Use `POST https://twiggy-genie-5wze.onrender.com/api/eval/token` to mint a fresh token and connect to `https://twiggy-genie-5wze.onrender.com/mcp` over Streamable HTTP. Open the health page first to wake the free service. Use fictitious profiles and addresses. The health response identifies the active database and whether the server has a Gemini key. A configured key alone does not establish a successful model call.

## Test access

Open the [live app](https://twiggy-genie-5wze.onrender.com) in a fresh browser session. The app creates an isolated guest with a Bengaluru vegetarian profile, ₹500 budget and empty cart. No shared login is required. Select the city to edit delivery preferences.

To test returning users, choose **Sign in → Create account**. Use a unique fictitious email such as `reviewer-<unique-number>@example.com` with the placeholder replaced, a new private password of 10–128 characters and a fictional address. Save the account, sign out and sign back in with the same credentials. Guest carts stay separate. For API tests, [mint a separate bearer token](#get-an-mcp-bearer-token) for each profile.

## Feature status

| Area | Status | What reviewers can check |
| --- | --- | --- |
| M1 · Accounts | Implemented | Guest access, signup, login, profile updates and per-user cart and order ownership |
| M2 · Commerce | Simulated | Six cities, filters, travel and prep estimates, closed-store checks and five delivery stages |
| M3 · MCP | Live | Eight typed tools on Streamable HTTP with bearer authentication and single-use approvals |
| M4 · Genie | Live | Search, quantity edits, swaps and preview before checkout. One dish per turn works best. |
| M5 · Guardrails | Implemented | Saved dietary rules, listed allergens, excluded restaurant prose and second approval above budget or ₹2,000 |
| M6 · Evaluation | 35/40 | [Recorded results](#reproduce-the-results) include five unavailable requests and zero recorded constraint violations |
| G1–G3 | Implemented | Streaming replies, tool trace, usual dish and live order events |
| Voice and Hinglish | Limited | Speech depends on the browser. Review the transcript before sending. Hinglish covers common phrases. |
| Group orders | Implemented | Guests add eligible dishes by invitation. The host reviews and approves. |
| Time and weather | Implemented | Suggestions use the time in India when forecasts are unavailable. |

See the [architecture diagram and data model](ARCHITECTURE.md) for checkout rules, storage and limitations.

## AI Usage Log

| Tool | Usage |
| --- | --- |
| ChatGPT / Codex | Improving the architecture, generating and refining backend and frontend code, integrating MCP, implementing the database and debugging issues such as allergen parsing and repeated cart additions. |
| ChatGPT / Codex | Drafting and editing this README, uploading project files and updates to GitHub, and configuring GitHub Actions to run tests and evaluations automatically on pushes and pull requests. |
| Google Gemini 3.5 Flash Lite | Interpreting natural-language food requests at runtime and proposing search tool calls. |

### Validation

- All 29 automated tests passed.
- The evaluation covered 40 sample requests. Genie completed 35 tasks with zero detected constraint violations across all 40 cases.
- Manual checks covered voice ordering, Hinglish, preference memory and live order tracking.

## Run locally

Use Python 3.12 from the project root. Windows PowerShell commands follow.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

On macOS/Linux use `python3.12 -m venv .venv` and `source .venv/bin/activate` for the first two steps. No paid model or API key is required.

### Optional configuration

The default command uses SQLite and local search. To load a local file, install the optional loader, copy [`.env.example`](.env.example) once, edit the private copy, then launch the server with the following commands. Skip the copy if you already have a `.env`.

```powershell
python -m pip install python-dotenv
if (!(Test-Path .env)) { Copy-Item .env.example .env }
# Edit .env before starting the server.
python -m uvicorn app:app --env-file .env --host 127.0.0.1 --port 8000
```

On macOS/Linux use `cp -n .env.example .env` for the copy step. Keep secrets out of Git. Uvicorn loads the file for the server process only. Set evaluator and test variables separately in their own shell.

### First order

Open [Genie](http://127.0.0.1:8000). Each new tab without a session gets a demo profile. Choose the city button to set preferences, or Sign in → Create account for persistent access. Login starts a separate cart. Coordinates override the city centre. Changing your profile clears the cart and pending approval.

- Try “Spicy veg under ₹300 in 30 minutes” in Bengaluru. Review the item, price and ETA. Reply “yes” or “no”.
- Clear the cart, then try “spicy paneer”, “make it two”, “swap the paneer for something less spicy”. Review the updated preview. Try “order 10 paneer” with an empty cart to see two approvals.
- After placement try “track order”, “cancel my order” within 30 seconds, or “my usual” to repeat the most frequent eligible dish and portion count among your last 20 uncancelled orders.
- Basic Hinglish includes “kuch teekha 300 ke andar”, “haan” and “nahi”. On supported browsers the microphone fills the input for review. Read aloud is opt-in. Voice support depends on browser permissions, HTTPS or localhost, and browser speech services.

## Try the new features

- Choose **Suggest now** for India-time picks. **Weather picks** uses city-centre coordinates with [Open-Meteo](https://open-meteo.com/), with a backup forecast adapted from [MET Norway](https://api.met.no/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). Genie caches results for at least 15 minutes, converts precipitation to a rainy/dry flag and labels time-only suggestions when both providers fail. Select a numbered suggestion, then approve its preview.
- Try “kuch teekha teen sau ke andar bina moongfali ke”, “kuch aur”, “do kar do”, “haan ji” or “mera usual”. The local parser handles a limited vocabulary. One dish per turn works best.
- Select **Start group order**, copy the link and open it in another browser. Guests verify their own profile, find a dish and add it. The host sees updates every five seconds and approves the final cart. The link closes after 30 minutes, revocation, replacement, profile changes or checkout.
- To test a physical mic, open the HTTPS demo on a supported device, enable Read aloud, select a language and tap the mic. Say “spicy paneer”, verify the recognised words and press Send. Listen for the preview, then say “no” and send it to decline. Browser speech services may process audio remotely. Speech is never auto-submitted.

## Get an MCP bearer token

```powershell
$base = 'https://twiggy-genie-5wze.onrender.com'
$body = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$token = (Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType 'application/json' -Body $body).token
$token
```

```bash
curl -sS https://twiggy-genie-5wze.onrender.com/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Each call creates a fresh isolated user and returns `{"token":"..."}`. Diet accepts veg, jain, eggetarian or nonveg. Optional address, lat and lng specify the destination. Budget defaults to ₹500. Sessions expire in 24 hours.

In MCP Inspector select **Streamable HTTP**, URL `https://twiggy-genie-5wze.onrender.com/mcp` and header `Authorization: Bearer <token>`. Use the Inspector proxy for cross-origin browser connections. Connect, list tools and try these arguments. The official Python SDK smoke client is also included.

| Tool | Example JSON |
|---|---|
| search_restaurants | `{"cuisine":"South Indian","veg":true,"max_price":350,"min_rating":4,"max_eta_minutes":50}` |
| get_menu | `{"restaurant_id":"R001"}` |
| add_to_cart | `{"dish_id":"D0001","quantity":1}` |
| view_cart | `{}` |
| preview_order | `{}` |
| place_order | `{"confirmation_id":"<only after user approval>"}` |
| track_order | `{"order_id":"<order.order_id>"}` |
| cancel_order | `{"order_id":"<order.order_id>"}` |

Use mode set to change an absolute quantity, zero to delete, or replace_dish_id to swap a line. Search also supports query, diet, min_spice, max_spice and exclude_allergens. Restaurant rating is distinct from dish rating. Search price applies per portion. Genie applies an explicit spending limit to the entire cart. The default budget is a warning threshold.

**Always read the preview and wait for approval.** If place_order returns a new confirmation_id with a null order, ask the user again before calling it with the new ID. IDs expire five minutes after preview. Any cart edit invalidates them. A remote assistant is responsible for obtaining consent. A token proves access to a preview, not that a human saw it.

## Commerce and chat HTTP API

Open [Swagger UI](http://127.0.0.1:8000/docs). Use the same bearer header on protected routes.

- POST /api/signup accepts email, password (10–128 characters) and nested profile. POST /api/login accepts email and password. POST /api/logout revokes the session.
- GET and PUT /api/profile read or replace the profile.
- POST /api/tools/{name} accepts the same argument object as each MCP tool and returns its structured result. Rejected tool calls return HTTP 400.
- POST /api/chat accepts `{"text":"paneer for two"}`. SSE frames contain tool names, redacted arguments, cart or preview snapshots, reply deltas and the final outcome.
- GET /api/orders/{order_id}/events streams status changes. GET /health checks process readiness.

## Reproduce the results

Run in a second activated terminal. The last two commands use the running service. Set BASE_URL to evaluate a deployment.

```bash
python -m unittest
python smoke.py
python evaluate.py
```

The suite contains 29 tests. GitHub Actions runs them on SQLite and PostgreSQL. The Gemini unit test uses controlled provider responses. The live run below uses the deployed provider. Browser tests used simulated speech and exercised a host and guest in separate browser contexts. The remote SDK test passed for all eight tools with two users, including replay, stale cart, high-value checkout and ownership checks. Browser checks covered the paneer swap, approval, order status and profile editing at desktop and phone widths. A manual desktop session confirmed microphone input and spoken playback. Recognition can mishear words. Third-party assistant UIs remain unverified.

### Historical live Gemini evaluation · 21 December 2026

[Per-case live results](results-live.json) · [Deployed revision](https://github.com/123saianu/Twiggy-Genie/commit/30d9a279ca447a7a4dba732ee746f5d4c62704e4) · [CI checks](https://github.com/123saianu/Twiggy-Genie/actions/runs/50769236403)

| Render, PostgreSQL and Gemini 3.5 Flash-Lite | Result |
|---|---:|
| Successful tasks | 35/40 (87.5%) |
| Cases with detected constraint violations | 0 |
| Mean tool calls per case | 3.50 |
| Mean elapsed time per case, including confirmation turns | 2.46 s |
| Gemini responses / validated search calls | 35 / 33 |
| Cases with a provider fallback | 0 |
| Estimated model cost at standard list prices | $0.006406 |

Five context-free quantity changes prompted local clarification. Two other cases prompted clarification after a model response. The five unavailable requests are described below. Four received specific alternatives and one asked for another dish or budget. This is a single run of the supplied examples. Hidden tasks remain untested.

The live runner used the same HTTP scorer through the execution environment’s HTTPS proxy, saving each result and spacing model requests by at least 6.2 seconds outside the timed turns. The estimate applies [standard Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) to 12,045 input and 1,117 output tokens at $0.30 and $2.50 per million respectively. Actual billing depends on the account tier. The estimate excludes earlier debugging calls and hosting.

To repeat against the live demo in PowerShell, use the following commands in a fresh checkout. The evaluator creates simulated orders and writes results.json.

```powershell
$env:BASE_URL = 'https://twiggy-genie-5wze.onrender.com'
$env:INPUT_USD_PER_MILLION = '0.30'
$env:OUTPUT_USD_PER_MILLION = '2.50'
python evaluate.py
```

### Local benchmark · revised recommendations

| Local HTTP run, all 40 v1 cases | Result |
|---|---:|
| Task successes | 35/40 (87.5%) |
| Cases with detected constraint violations | 0 |
| Mean tool calls per case | 3.40 |
| Mean response time per case | 14.50 ms |
| 95th percentile, nearest rank | 20.03 ms |
| Unavailable requests handled correctly (separate audit) | 5/5 |
| Model spend | $0 |

See [results.json](results.json) for every reply and timing. The harness creates a fresh user, streams the request over loopback and follows previews with yes, including a second yes when requested. Time includes those turns and excludes user creation, human think time and delivery. Tool counts use the trace. Cost excludes hosting. The script checks catalogue attributes, totals, ETA and spice where requested, premature placement, approval outcomes and matching order lines. It uses structured response kinds and simple text checks. It cannot establish general language accuracy or real-world food safety.

#### Unavailable requests

The extra audit in [evaluate.py](evaluate.py) identifies unavailable biryani and dessert requests from the v1 catalogue. It checks open restaurants in the requested city, the applicable vegetarian restriction, listed allergens and explicit total limits. Each reply must explain the unavailable item and ask one question. The audit checks the trace for premature actions and reads the cart independently. This verification call is outside the task timer and tool count.

| Cases | Requested | Observed response |
| --- | --- | --- |
| 5 | Ten paneer biryanis in Pune | Offered ten portions of each paneer alternative. Checkout still requires approval. |
| 15, 29 | Chicken biryani for two in Delhi and Pune | Offered chicken dishes for two with the combined price. |
| 20, 34 | Vegetarian dessert within ₹150 without tree nuts in Mumbai and Hyderabad | Asked which other dish to try. No savoury substitution. |

For each offer, the audit checks ingredient, dish ID, name, restaurant, quantity, total and listed allergens against the catalogue. The five audit passes do not increase the task success count. The historical Gemini run predates the new audit and cards.

Five cases count as misses because the original requests are unavailable. No substitute is added until a user chooses it. Pune lacks paneer biryani (5) and chicken biryani (29), Delhi lacks chicken biryani (15), and Mumbai and Hyderabad lack matching desserts within ₹150 (20, 34). Case 6 asks for Spice House 7, while R007 is Dosa Junction 7. The clarification counts as a success. A separate test targets the actual injected restaurant. Automated tests separately exercise a simulated cart above ₹2,000 and the default-budget reconfirmation on a selected alternative.

The local benchmark uses the local planner without a Gemini key. For a model-enabled run, provide INPUT_USD_PER_MILLION and OUTPUT_USD_PER_MILLION to the evaluator for the chosen model. Rates apply to input and output including reported thought tokens. Unpriced model use or provider failure yields null cost.

## Render and secrets

Deploy the main branch as one Python 3.12 web service with build command `pip install -r requirements.txt`, start command `uvicorn app:app --host 0.0.0.0 --port $PORT` and health path `/health`. The app accepts Render’s external hostname automatically. Configure these privately on the service and redeploy.

- DATABASE_URL selects a dedicated empty PostgreSQL database. Use the provider’s TLS connection string and a role allowed to create tables. Without this value, local SQLite on free Render is temporary. Switching stores starts a separate dataset of users and orders. Existing sessions need to sign in again.
- GEMINI_API_KEY enables Gemini function calling for meal searches. GEMINI_MODEL defaults to gemini-3.5-flash-lite. When enabled, the provider receives the search message and cart names and quantities. Avoid sensitive text. The planner limits requests to 100 per process per hour by default via GEMINI_HOURLY_LIMIT. Set provider-side limits as well.
- After configuring secrets, check /health, run smoke.py with BASE_URL set to the public origin, and verify a search produces a Gemini trace. For local tests use an isolated disposable TWIGGY_TEST_DATABASE_URL only. Tests modify data.

## Docker deployment

Run a single Docker web service with an HTTPS reverse proxy. Set PUBLIC_HOST to the external hostname without scheme, preserve the Host header, disable SSE buffering, allow streaming requests longer than 60 seconds and mount a writable persistent volume at /state. PORT defaults to 8000. The container runs as the twiggy user. For non-container hosts set TWIGGY_DB to a writable persistent file and launch one Uvicorn worker. Run smoke.py against the public URL after deployment.

```bash
docker build -t twiggy .
docker run --rm -p 8000:8000 -v twiggy-data:/state twiggy
```

This is a challenge service. Keep it isolated from real ordering and payment systems. Add rate limits, cleanup of expired demo users, monitoring and a shared session store before scaling. See [ARCHITECTURE.md](ARCHITECTURE.md) for boundaries and limitations.

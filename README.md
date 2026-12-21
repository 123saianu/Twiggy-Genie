# Twiggy Genie

A six-city food ordering demo built with FastAPI, SQLite, the official MCP Python SDK and a dependency-free browser UI. The supplied v1 JSON files are included unchanged. The app reads 120 restaurants and 3,000 dishes at startup. All transactions are simulated.

## Run locally

Use Python 3.12 from the project root. Windows PowerShell commands follow.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

On macOS/Linux use `python3.12 -m venv .venv` and `source .venv/bin/activate` for the first two steps. No paid model or API key is required.

Open [Genie](http://127.0.0.1:8000). Each new tab without a session gets a demo profile. Choose the city button to set preferences, or Sign in → Create account for persistent access. Login starts a separate cart. Coordinates override the city centre. Changing your profile clears the cart and pending approval.

- Try “Spicy veg under ₹300 in 30 minutes” in Bengaluru. Review the item, price and ETA. Reply “yes” or “no”.
- Clear the cart, then try “spicy paneer”, “make it two”, “swap the paneer for something less spicy”. Review the updated preview. Try “order 10 paneer” with an empty cart to see two approvals.
- After placement try “track order”, “cancel my order” within 30 seconds, or “my usual” for a recent single-line, uncancelled order.
- Basic Hinglish includes “kuch teekha 300 ke andar”, “haan” and “nahi”. On supported browsers the microphone fills the input for review. Read aloud is opt-in. Voice support depends on browser permissions, HTTPS or localhost, and browser speech services.

## Get an MCP bearer token

```powershell
$base = 'http://127.0.0.1:8000'
$body = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$token = (Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType 'application/json' -Body $body).token
$token
```

```bash
curl -sS http://127.0.0.1:8000/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Each call creates a fresh isolated user and returns `{"token":"..."}`. Diet accepts veg, jain, eggetarian or nonveg. Optional address, lat and lng specify the destination. Budget defaults to ₹500. Sessions expire in 24 hours.

In MCP Inspector select **Streamable HTTP**, URL `http://127.0.0.1:8000/mcp` and header `Authorization: Bearer <token>`. Use the Inspector proxy for cross-origin browser connections. Connect, list tools and try these arguments. The official Python SDK smoke client is also included.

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

Seven integration tests passed. The remote SDK test passed for all eight tools with two users, including replay, stale cart, high-value checkout and ownership checks. Browser checks covered the paneer swap, approval, order status and profile editing at desktop and phone widths. Voice hardware and third-party assistant UIs were not tested.

| Local HTTP run, all 40 v1 cases | Result |
|---|---:|
| Task successes | 35/40 (87.5%) |
| Cases with detected constraint violations | 0 |
| Mean tool calls per case | 3.10 |
| Mean response time per case | 6.07 ms |
| Model spend | $0 |

See [results.json](results.json) for every reply and timing. The harness creates a fresh user, streams the request over loopback and follows previews with yes, including a second yes when requested. Time includes those turns and excludes user creation, human think time and delivery. Tool counts use the trace. Cost excludes hosting. The script checks catalogue attributes, totals, ETA and spice where requested, premature placement, approval outcomes and matching order lines. It uses structured response kinds and simple text checks. It cannot establish general language accuracy or real-world food safety.

Five safe refusals count as misses. Pune lacks paneer biryani (5) and chicken biryani (29), Delhi lacks chicken biryani (15), and Mumbai and Hyderabad lack matching desserts within ₹150 (20, 34). Case 6 asks for Spice House 7, while R007 is Dosa Junction 7. The clarification counts as a success. A separate test targets the actual injected restaurant. The high-value flow is exercised separately because case 5 cannot reach checkout locally.

## Deployment

Run a single Docker web service with an HTTPS reverse proxy. Set PUBLIC_HOST to the external hostname without scheme, preserve the Host header, disable SSE buffering, allow streaming requests longer than 60 seconds and mount a writable persistent volume at /state. PORT defaults to 8000. The container runs as the twiggy user. For non-container hosts set TWIGGY_DB to a writable persistent file and launch one Uvicorn worker. Run smoke.py against the public URL after deployment.

```bash
docker build -t twiggy .
docker run --rm -p 8000:8000 -v twiggy-data:/state twiggy
```

This is a challenge service. Keep it isolated from real ordering and payment systems. Add rate limits, cleanup of expired demo users, monitoring and a shared session store before scaling. See [ARCHITECTURE.md](ARCHITECTURE.md) for boundaries and limitations.

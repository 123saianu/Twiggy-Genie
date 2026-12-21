# Architecture and walkthrough

## System diagram

```mermaid
flowchart TD
    UI[Genie web app] -->|Chat and cart| API[FastAPI]
    API -->|Authenticated turn| Planner[Genie planner]
    Planner <-->|Optional search proposal| Model[Gemini]
    Planner -->|Validated arguments| Tools[FastMCP tool registry]
    API -->|Commerce routes| Tools
    Client[External MCP client] -->|Bearer token over Streamable HTTP| MCP["/mcp"]
    MCP --> Tools
    Tools --> Rules[Commerce rules and checkout]
    Rules --> Catalogue[Restaurant and dish JSON]
    Rules --> DB[(PostgreSQL or SQLite)]
    API -->|Profile and group operations| DB
    API -->|Server-sent order events| UI
```

The diagram shows one deployed Python service with several entry points. The browser sends chat turns to the planner. External MCP clients choose their own tools. Both reach the same checkout checks.

## Data model

| Table | Key and ownership | Stored state |
| --- | --- | --- |
| `users` | `id`, unique email for registered users | Password hash for registered users and a serialized delivery profile |
| `sessions` | Token digest, linked by `uid` | One expiry per session |
| `cart` | Composite key `(uid, dish)` | Quantity from 1 to 50, with the dish ID pointing to the JSON catalogue |
| `previews` | One row per `uid` | Approval code, cart snapshot, expiry and confirmation stage |
| `orders` | Order ID and owning `uid` | Frozen checkout snapshot, creation time and cancellation flag |
| `invites` | One row per host `uid` | Unique invitation digest and expiry |

Order status is computed from elapsed time and cancellation. The database needs no background worker to move an order through delivery stages. An open browser receives status changes over the event stream.

## Design trade-offs

- **One service** keeps HTTP and MCP behaviour consistent. In-process chat state limits deployment to one worker. Multiple workers would need shared turn state and coordination.
- **Serialized writes** simplify concurrent checkout and group edits. The shared database lock can delay unrelated carts under heavy traffic.
- **Static catalogue** makes the benchmark reproducible. When the requested dish is unavailable, Genie asks before substituting. This preserves user choice even when the benchmark counts a miss.

## Request path

Genie sends authenticated text to FastAPI. A server-side planner extracts constraints from the user's message and calls FastMCP's registered tools in process through server.call_tool. Third-party clients reach those same functions over stateless Streamable HTTP at /mcp. The JSON commerce routes also dispatch to this registry. Pydantic generates the input and output contracts. There is no separate privileged checkout path for chat.

The catalogue is read-only and indexed by the supplied IDs. Restaurant descriptions are removed before tool serialization. Names and other fields are displayed as text. Catalogue prose never enters the command parser. When a key is configured, Gemini can propose a single search_restaurants function call. Pydantic rejects unknown fields, and code applies explicit local filters and saved profile guards. The model sees the user’s search and a list of cart names and quantities. It receives no account records, credentials, restaurant descriptions or confirmation IDs. Checkout, cancellation and group permissions stay in code. Timeouts and invalid calls fall back to the local parser. Neither planner reads expected intent labels.

## Identity and storage

- A fresh random bearer credential maps to one user through a stored digest. Login passwords use a per-account salt and scrypt. Middleware resolves identity from the header into request context. Tool arguments cannot choose the user.
- SQLite or PostgreSQL stores users, sessions, cart lines keyed by user and dish, one active preview per user and immutable order snapshots with a cancellation flag. Every order lookup includes the owner.
- A per-session lock serializes chat turns. Pending chat approvals and conversational filters live in process memory. Restarting drops that conversation state. Ask for a fresh preview after restart. The configured database preserves the account, cart and order history. Use one worker.
- The browser uses sessionStorage. Protect the origin from untrusted scripts and serve through TLS. The public eval route intentionally creates demo users. It cannot impersonate an existing user.

## Search and ordering

A dish must satisfy both the saved diet and any stricter search diet. Jain requires vegetarian plus jain_friendly. Eggetarian allows veg and egg. Nonveg allows all three. Allergen comparisons normalize case, plural forms and common aliases. Unknown profile allergens exclude all dishes. Safety depends on dataset labels. The app has no kitchen or cross-contact information.

The service uses is_open as the authoritative simulation flag. ETA equals prep_minutes plus great-circle distance at 25 km/h rounded up to whole minutes. The address label is not geocoded. A cart may span local restaurants. The longest ETA represents parallel deliveries. Prices are integer rupees with no added fees.

Cart edits run under BEGIN IMMEDIATE on SQLite. PostgreSQL uses a transaction-scoped advisory lock shared across the small service. This prioritizes correctness over throughput. No weather or model lookup runs inside this lock. Validation failure rolls back the whole edit, including swaps. Every edit destroys the existing preview. Preview binds a random credential to the user, serialized cart, prices, destination, ETA and expiry. Checkout recomputes that snapshot while holding the write transaction. Stale, expired, guessed, cross-user and consumed codes fail.

Above either ₹2,000 or the default budget, the first approval rotates the code without extending expiry or placing an order. Only a fresh approval can complete the transaction. Inserting the order, clearing the cart and consuming the preview commit together. Two concurrent callers cannot consume one ID twice. These invariants must hold for every MCP client even if an assistant ignores its instructions. An external client can still misrepresent a user's intent. Stronger proof would need a separate trusted user approval screen.

The simulator derives PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED from elapsed time in 15-second steps. Cancellation is available only before PREPARING. The SSE endpoint emits transitions once per change. Simulation time is deliberately compressed relative to delivery estimates.

## When Genie asks

An unclear meal, an unknown named restaurant, or an edit without one identifiable target produces one question. An explicit filter or recognised dish triggers a search. Candidate ranking considers ingredient continuity for swaps, light meal cues, budget, ratings and ETA. A failed match prompts for a different dish. A successful edit produces a preview. Only an affirmative turn immediately following a preview or second approval request can place an order. Declining leaves the cart available.

The planner supports a limited English and Hinglish vocabulary. It can misinterpret complex negation, several dishes in one sentence and unfamiliar names. Add one dish per turn. Save dietary restrictions in the profile so every client enforces them. The usual-order shortcut counts dish and quantity pairs from up to 20 non-cancelled orders, resolves ties by recency and rechecks current eligibility. Alternatives are stored with the cart snapshot. A number selects one only if the cart is unchanged.

## Alternative selection

If an exact dish is missing, the planner may repeat the search without the dish name and cuisine. Price, diet, allergens, spice and delivery limits still apply. For biryani requests it prioritizes the requested ingredient, then ranks candidates by rice match, affordability, price, rating and ETA. It groups size variants and offers up to three choices. A missing dessert prompts a question before any change of category.

The chat stream carries structured option details alongside the spoken reply. The browser sends a choice number. The server resolves that number against its own stored options and checks that the cart still matches. An ambiguous “add it” with several options asks for a number. Choosing an option creates a new preview and still requires approval.

## Failure found during evaluation

An early parser treated “chicken biryani for two” as a generic chicken request. It selected a chicken roll in Mumbai. Preserving the compound dish name fixed the substitution. The scorer now checks both the dish phrase and quantity, so a plausible but incorrect meal fails. In Delhi and Pune this leads to a refusal because no matching restaurant exists. Another browser test caught a swap from paneer to dessert. Milder swaps now prefer the original ingredient and exclude dessert restaurants for savoury meals.


## Group and suggestion boundaries

The host generates a revocable random invitation using POST /api/group. The database stores a digest and a 30-minute expiry. The URL fragment carries the capability and city. The guest submits it in the body of POST /api/group/add with their own bearer token. Both profiles must permit the dish. The guest gets only the added name and quantity. Each successful contribution invalidates outstanding previews within the same transaction. DELETE /api/group closes the link. Only the host can use the host cart’s preview and checkout. Link holders can add repeated portions up to the cart line limit, so the host should check the preview.

Time and weather affect ranking only. Weather requests use a city centre and no personal coordinates. The server falls back to India-time meal windows when weather is unavailable.

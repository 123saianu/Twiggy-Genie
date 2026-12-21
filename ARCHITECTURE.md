# Architecture and walkthrough

## Request path

Genie sends authenticated text to FastAPI. A deterministic planner extracts constraints from the user's message and calls FastMCP's registered tools in process through server.call_tool. Third-party clients reach those same functions over stateless Streamable HTTP at /mcp. The JSON commerce routes also dispatch to this registry. Pydantic generates the input and output contracts. There is no separate privileged checkout path for chat.

The catalogue is read-only and indexed by the supplied IDs. Restaurant descriptions are removed before tool serialization. Names and other fields are displayed as text. Catalogue prose never enters the command parser. The planner has no model, prompt, provider key or access to expected intent labels.

## Identity and storage

- A fresh random bearer credential maps to one user through a stored digest. Login passwords use a per-account salt and scrypt. Middleware resolves identity from the header into request context. Tool arguments cannot choose the user.
- SQLite stores users, sessions, cart lines keyed by user and dish, one active preview per user and immutable order snapshots with a cancellation flag. Every order lookup includes the owner.
- A per-session lock serializes chat turns. Pending chat approvals and conversational filters live in process memory. Restarting drops that conversation state. Ask for a fresh preview after restart. SQLite preserves the account, cart and order history. Use one worker.
- The browser uses sessionStorage. Protect the origin from untrusted scripts and serve through TLS. The public eval route intentionally creates demo users. It cannot impersonate an existing user.

## Search and ordering

A dish must satisfy both the saved diet and any stricter search diet. Jain requires vegetarian plus jain_friendly. Eggetarian allows veg and egg. Nonveg allows all three. Allergen comparisons normalize case, plural forms and common aliases. Unknown profile allergens exclude all dishes. Safety depends on dataset labels. The app has no kitchen or cross-contact information.

The service uses is_open as the authoritative simulation flag. ETA equals prep_minutes plus great-circle distance at 25 km/h rounded up to whole minutes. The address label is not geocoded. A cart may span local restaurants. The longest ETA represents parallel deliveries. Prices are integer rupees with no added fees.

Cart edits run under BEGIN IMMEDIATE. Validation failure rolls back the whole edit, including swaps. Every edit destroys the existing preview. Preview binds a random credential to the user, serialized cart, prices, destination, ETA and expiry. Checkout recomputes that snapshot while holding the write transaction. Stale, expired, guessed, cross-user and consumed codes fail.

Above either ₹2,000 or the default budget, the first approval rotates the code without extending expiry or placing an order. Only a fresh approval can complete the transaction. Inserting the order, clearing the cart and consuming the preview commit together. Two concurrent callers cannot consume one ID twice. These invariants must hold for every MCP client even if an assistant ignores its instructions. An external client can still misrepresent a user's intent. Stronger proof would need a separate trusted user approval screen.

The simulator derives PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED from elapsed time in 15-second steps. Cancellation is available only before PREPARING. The SSE endpoint emits transitions once per change. Simulation time is deliberately compressed relative to delivery estimates.

## When Genie asks

An unclear meal, an unknown named restaurant, or an edit without one identifiable target produces one question. An explicit filter or recognised dish triggers a search. Candidate ranking considers ingredient continuity for swaps, light meal cues, budget, ratings and ETA. A failed match prompts for a different dish. A successful edit produces a preview. Only an affirmative turn immediately following a preview or second approval request can place an order. Declining leaves the cart available.

The planner supports a limited English and Hinglish vocabulary. It can misinterpret complex negation, several dishes in one sentence and unfamiliar names. Add one dish per turn. Save dietary restrictions in the profile so every client enforces them. The usual-order shortcut replays only the most recent uncancelled single-line order if it is the latest order, revalidating it against the current catalogue.

## Failure found during evaluation

An early parser treated “chicken biryani for two” as a generic chicken request. It selected a chicken roll in Mumbai. Preserving the compound dish name fixed the substitution. The scorer now checks both the dish phrase and quantity, so a plausible but incorrect meal fails. In Delhi and Pune this leads to a refusal because no matching restaurant exists. Another browser test caught a swap from paneer to dessert. Milder swaps now prefer the original ingredient and exclude dessert restaurants for savoury meals.

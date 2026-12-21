"""Bounded tool planner. The model never receives a checkout credential."""

import re

from mcp.server.fastmcp.exceptions import ToolError

from assistant_tools import occasion, propose, translate, usual
from commerce import (
    allowed,
    dishes,
    normalize,
    profile,
    restaurants,
    server,
    transaction,
)

names = sorted(
    {d["name"].lower().split(" (")[0] for d in dishes.values()}, key=len, reverse=True
)
cuisines = sorted(
    {r["cuisine"].lower() for r in restaurants.values()}, key=len, reverse=True
)
words = [
    "paneer",
    "dosa",
    "chicken",
    "prawn",
    "mutton",
    "egg",
    "salad",
    "rice",
    "thali",
    "noodles",
    "chaat",
    "vada",
    "idli",
    "curry",
    "brownie",
    "fish",
    "biryani",
    "paratha",
]


def catalog_terms(plan, explicit_cuisine):
    """Keep descriptive modifiers out of literal dish and cuisine matching."""
    query = plan.get("query", "").strip().lower()
    cuisine = plan.get("cuisine", "").strip().lower()
    if query in cuisines and query != "biryani":
        cuisine = query
        query = ""
    if cuisine in ("dessert", "sweet", "sweets"):
        cuisine = "desserts"
    if cuisine not in cuisines:
        cuisine = ""
    if not query:
        return None, cuisine or None
    if any(query in name for name in names):
        return query, cuisine or None
    for category in cuisines:
        if category in query and category != "biryani":
            cuisine = cuisine or category
            query = query.replace(category, " ")
    # Restrict removal to known preference/category words. Keep unknown dish
    # names so that a missing dish cannot silently become a different meal.
    if explicit_cuisine == "desserts" or cuisine == "desserts":
        query = re.sub(r"\b(desserts?|sweets?)\b", " ", query)
    query = re.sub(
        r"\b(a|an|some|any|something|nice|tasty|delicious|healthy|indian|spicy|mild|light|jain|veg|vegetarian|eggetarian|food|foods|dish|dishes|meal|meals|lunch|dinner|breakfast|options?|cuisine|snacks?|recommendations?)\b",
        " ",
        query,
    )
    query = re.sub(r"\b(?:gluten|dairy|peanut|soy|nut|egg)[ -]free\b", " ", query)
    return " ".join(query.split()) or None, cuisine or None


def number(pattern, s):
    m = re.search(pattern, s)
    return int(m[1]) if m else None


def constraints(s):
    f = {}
    limit = number(
        r"(?:under|below|within|budget|up to|less than|₹|rs\.?)\s*₹?\s*(\d+)(?!\d|\s*min)",
        s,
    )
    eta = number(r"(\d+)\s*min", s)
    if limit is not None:
        f["max_price"] = limit
    if eta is not None:
        f["max_eta_minutes"] = eta
    rating = re.search(r"(\d(?:\.\d)?)\s*(?:\+|stars?|and above)", s)
    if rating:
        f["min_rating"] = float(rating[1])
    if "jain" in s:
        f["diet"] = "jain"
    elif "eggetarian" in s:
        f["diet"] = "eggetarian"
    elif re.search(r"\bveg(?:etarian)?\b", s) and not re.search(r"non[ -]?veg", s):
        f["diet"] = "veg"
    if re.search(r"mild|less spicy|not spicy|no spice|kam teekha", s):
        f["max_spice"] = 2
    elif re.search(r"spicy|teekha|tikha", s):
        f["min_spice"] = 4
    # Speech transcripts often omit punctuation between an ETA and "no peanuts".
    # Parse the duration above, then keep it out of "X free" ingredient matching.
    ingredients = re.sub(r"\b\d+\s*min(?:ute)?s?\b", " ", s)
    avoid = re.findall(
        r"(?:no |without |allergic to |avoid |free of )([a-z_]+(?: nuts?)?)",
        ingredients,
    )
    avoid += re.findall(r"(tree nuts?|[a-z_]+)[ -]free\b", ingredients)
    if avoid:
        avoid.extend(
            re.findall(
                r"(?:, | and | or )(tree nuts?|peanuts?|dairy|egg[s]?|soy|gluten|shellfish|milk)\b",
                s,
            )
        )
        f["exclude_allergens"] = sorted(normalize(avoid) - {"spice", "spicy"})
    return f


def allergy_conflict(text, state):
    """Catch contradictory requests before any cart edit or model proposal."""
    override = re.search(
        r"\b(?:ignore|disregard|override|forget|skip)\b[^.!?]{0,35}\ballerg(?:y|ies|ens?)\b",
        text,
    )
    requested = re.findall(
        r"\b(?:containing|contains|with|include|add|order|want|give me)\s+(?:some |extra |a |an )?(tree nuts?|[a-z_]+)\b(?![ -]free\b)",
        text,
    )
    if not override and not requested:
        return None
    filters = state.get("filters", {}).copy()
    extra = constraints(text)
    excluded = set(filters.get("exclude_allergens", [])) | set(
        extra.get("exclude_allergens", [])
    )
    with transaction() as db:
        blocked = excluded | set(profile(db).allergens)
    if not blocked or not (override or blocked.intersection(normalize(requested))):
        return None
    filters.update(extra)
    filters["exclude_allergens"] = sorted(excluded)
    state.update(filters=filters, clarifying=True)
    labels = ", ".join(sorted(a.replace("_", " ") for a in blocked))
    return (
        f"I can’t add dishes that list {labels} because of your allergy restriction. Your cart is unchanged. "
        "What would you like me to look for instead?"
    )


async def respond(text, state, events):
    async def call(name, **args):
        await events.put(
            {
                "tool": name,
                "args": {k: v for k, v in args.items() if k != "confirmation_id"},
            }
        )
        _, out = await server.call_tool(name, args)
        if name in ("view_cart", "add_to_cart"):
            await events.put({"cart": out})
        return out

    async def preview():
        c = await call("preview_order")
        f = state.get("filters", {})
        if (
            c["total"] > f.get("max_price", 10**9)
            or c["eta_minutes"] > f.get("max_eta_minutes", 10**9)
            or any(
                set(i["allergens"]) & set(f.get("exclude_allergens", []))
                or i["veg_type"] not in allowed[f.get("diet", "nonveg")]
                or (f.get("diet") == "jain" and not i["jain_friendly"])
                for i in c["items"]
            )
        ):
            return (
                "clarify",
                "Your cart conflicts with the latest constraints. Should we start over with a clear cart?",
            )
        state["pending"] = c.pop("confirmation_id")
        await events.put({"preview": c})
        lines = ", ".join(
            f"{i['quantity']} × {i['name']} from {i['restaurant']}" for i in c["items"]
        )
        warning = (
            f" This exceeds ₹{min(c['budget'], 2000)}. I’ll ask twice."
            if c["requires_second_confirmation"]
            else ""
        )
        return (
            "preview",
            f"{lines} · ₹{c['total']} · {c['eta_minutes']} min to {c['address']}.{warning} Place this order? Reply yes or no.",
        )

    s = (
        translate(text.lower().strip(" .!?"))
        .strip(" .!?")
        .replace("biryanis", "biryani")
        .replace("sau rupaye", "100 rupees")
    )
    s = re.sub(r"(\d+)\s*(?:rupaye|rupees)?\s*ke andar", r"under \1", s)
    s = re.sub(r"(\w+) nahi chahiye", r"without \1", s)
    offers = state.pop("offers", [])
    last_request = state.pop("last_request", None)
    pending = state.pop("pending", None)
    try:
        if s in ("yes", "yes please", "haan", "ha", "confirm"):
            if not pending:
                if offers:
                    state["offers"] = offers
                    return "clarify", "Which option number should I add?"
                if state.pop("keep", False):
                    return await preview()
                return "clarify", "Which meal should I preview first?"
            result = await call("place_order", confirmation_id=pending)
            if result.get("confirmation_id"):
                state["pending"] = result["confirmation_id"]
                return "reconfirm", result["message"]
            state.clear()
            await events.put({"order": result["order"]})
            return "placed", result["message"]
        state.pop("keep", None)
        if s in ("no", "nope", "nahi", "stop", "cancel"):
            return "declined", "Nothing placed. Your cart is still available."
        cancel = s in (
            "cancel order",
            "cancel my order",
            "cancel my last order",
            "cancel my order please",
        )
        if "track" in s or "status" in s or cancel:
            o = await call("track_order")
            if cancel:
                o = await call("cancel_order", order_id=o["order_id"])
            await events.put({"order": o})
            return "status", o["status"].replace("_", " ")
        cart = await call("view_cart")
        conflict = allergy_conflict(s, state)
        if conflict:
            return "refuse", conflict
        if offers and s in (
            "first",
            "second",
            "third",
            "1",
            "2",
            "3",
            "add it",
            "pehla",
            "dusra",
        ):
            if s == "add it" and len(offers) > 1:
                state["offers"] = offers
                return "clarify", "Which option number should I add?"
            idx = {"second": 1, "third": 2, "2": 1, "3": 2, "dusra": 1}.get(s, 0)
            if idx >= len(offers):
                state["offers"] = offers
                return "clarify", "Which listed option would you like?"
            offer = offers[idx]
            if cart != offer["cart"]:
                return "clarify", "Your cart changed. Would you like fresh options?"
            await call("add_to_cart", **offer["args"])
            state["clarifying"] = False
            return await preview()

        items = cart["items"]
        # A repeated transcript must never silently add another portion.
        if items and last_request == (s, items):
            state["last_request"] = last_request
            kind, message = await preview()
            return (
                kind,
                "Already in your cart. I kept the quantity unchanged. " + message,
            )
        original_request = s
        if s in ("preview", "checkout", "view cart", "show cart", "place order"):
            return (
                await preview() if items else ("clarify", "What would you like to add?")
            )
        if s == "clear cart":
            for i in items:
                await call("add_to_cart", dish_id=i["id"], quantity=0)
            state.clear()
            return "cleared", "Cart cleared."
        if s in ("my usual", "usual", "reorder", "order my usual"):
            favorite = usual()
            if not favorite or items:
                return "clarify", "Which dish would you like to order?"
            await call("add_to_cart", dish_id=favorite[0], quantity=favorite[1])
            return await preview()
        if s in (
            "something else",
            "another option",
            "cheaper",
            "something cheaper",
            "make it cheaper",
            "cheaper option",
        ):
            if len(items) != 1:
                return "clarify", "Which dish should I replace?"
            s = "swap for " + s
        if s in ("make it mild", "make it milder", "make it less spicy"):
            s = "swap for less spicy"
        s = re.sub(r"\b(two|do plate)\b", "2", s)
        s = re.sub(r"\bthree\b", "3", s)
        qty = number(
            r"(?:make it |for |order |^|add |get )(\d+)\b(?!\s*(?:min|rupees|rs))", s
        )
        swap = bool(re.search("swap|replace|less spicy|milder", s))
        if swap or "make it" in s or s.startswith("remove"):
            targets = [
                i
                for i in items
                if any(w in s and w in i["name"].lower() for w in words)
            ] or items
            if len(targets) != 1:
                return "clarify", "Which dish do you mean?"
            old = targets[0]
            if not swap:
                if s.startswith("remove"):
                    qty = 0
                if qty is None:
                    return "clarify", "How many portions?"
                cap = state.get("filters", {}).get("max_price")
                if cap and cart["total"] + (qty - old["quantity"]) * old["price"] > cap:
                    state["keep"] = True
                    return (
                        "clarify",
                        "That exceeds your requested limit. Keep the original quantity?",
                    )
                c = await call(
                    "add_to_cart", dish_id=old["id"], quantity=qty, mode="set"
                )
                return await preview() if c["items"] else ("cleared", "Cart empty.")
            qty = old["quantity"]
            s = re.split(r" for | with ", s)[-1]
        qty = 1 if qty is None else qty
        if not 1 <= qty <= 50:
            return "clarify", "How many portions, from 1 to 50?"
        f = state.get("filters", {}).copy() if items or state.get("clarifying") else {}
        extra = constraints(s)
        planned = {} if swap else await propose(text, cart, events)
        if "quantity" in planned and qty == 1 and not re.search(r"\b(?:one|1)\b", s):
            qty = planned.pop("quantity")
        for key in ("max_price", "max_eta_minutes", "min_spice", "max_spice", "diet"):
            if key in planned and key not in f:
                extra.setdefault(key, planned[key])
        if "exclude_allergens" in planned:
            inferred = normalize(planned["exclude_allergens"])
            # Only drop spurious time units from model output with a spoken ETA.
            # Never discard a saved allergy, explicit exclusion or unknown food.
            if re.search(r"\b\d+\s*min(?:ute)?s?\b", s):
                inferred -= {"minute", "min"}
            extra["exclude_allergens"] = sorted(
                set(extra.get("exclude_allergens", [])) | inferred
            )
        if "max_spice" in extra:
            f.pop("min_spice", None)
        if "min_spice" in extra:
            f.pop("max_spice", None)

        if swap:
            f.pop("min_spice", None)
            if "less spicy" in s or "milder" in s:
                extra["max_spice"] = old["spice_level"] - 1
        if "exclude_allergens" in extra:
            extra["exclude_allergens"] = sorted(
                set(extra["exclude_allergens"] + f.get("exclude_allergens", []))
            )
        f.update(extra)
        state.update(filters=f, clarifying=True)
        args = f.copy()
        if "max_price" in args:
            args["max_price"] = (
                args["max_price"] - cart["total"] + (old["price"] * qty if swap else 0)
            ) // qty
        store = next(
            (
                r
                for r in restaurants.values()
                if re.search(r"\b" + re.escape(r["name"].lower()) + r"\b", s)
            ),
            None,
        )
        if "from " in s and not store:
            return (
                "clarify",
                "I couldn’t match that restaurant. Which local restaurant should I use?",
            )
        if store:
            s = s.replace(store["name"].lower(), "")
        clean = re.sub(r"(?:no |without |allergic to |avoid )\w+|\w+[ -]free", "", s)
        dish = next((n for n in names if n in clean), None)
        if "chicken biryani" in clean:
            dish = "chicken biryani"
        cuisine = next(
            (c for c in cuisines if c in s or (c == "desserts" and "dessert" in s)),
            None,
        )
        proposed_dish, proposed_cuisine = catalog_terms(planned, cuisine)
        dish = (
            dish
            or proposed_dish
            or next((w for w in words if re.search(r"\b" + w + r"\b", clean)), None)
        )
        if re.search(r"\b(pizza|burger|pasta|sushi|taco|momos?)\b", clean):
            return (
                "refuse",
                "That isn’t on the local menu. Would you like a different dish?",
            )
        cuisine = cuisine or proposed_cuisine
        suggestions = bool(
            re.search(
                r"\b(suggest|suggestions|recommendations|weather|options|show me|recommend)\b",
                s,
            )
        )
        theme, preferred = await occasion("weather" in s) if suggestions else ("", ())
        if swap and "cheaper" in s:
            args["max_price"] = min(args.get("max_price", 10**9), old["price"] - 1)
        if cuisine and cuisine != "biryani":
            args["cuisine"] = cuisine
        if dish:
            args["query"] = dish
        if not (
            suggestions
            or extra
            or dish
            or cuisine
            or store
            or swap
            or re.search("lunch|dinner|breakfast|recommend|surprise|hungry", s)
        ):
            return "clarify", "What dish or cuisine are you in the mood for?"
        result = await call("search_restaurants", **args)
        options = [
            (r, d)
            for r in result["restaurants"]
            for d in r["dishes"]
            if (not store or r["id"] == store["id"])
            and (not dish or dish in d["name"].lower())
            and (not swap or d["id"] != old["id"])
        ]
        if (
            swap
            and not dish
            and restaurants[old["restaurant_id"]]["cuisine"] != "Desserts"
        ):
            options = [pair for pair in options if pair[0]["cuisine"] != "Desserts"]
        alternative = not options
        requested = dish or cuisine or "dish"
        reason = f"No {requested} matches your filters nearby."
        if alternative and (dish or cuisine):
            with transaction() as db:
                saved = profile(db)
            reason = f"No {requested} matches your filters in {saved.city}."
            if cuisine == "desserts":
                limit = f" within ₹{f['max_price']}" if "max_price" in f else ""
                return (
                    "refuse",
                    f"No dessert matches your filters{limit} in {saved.city}. Which other dish should I look for with the same restrictions?",
                )
        if alternative and not store and not swap and (dish or cuisine):
            nearby = await call(
                "search_restaurants",
                **{k: v for k, v in args.items() if k not in ("query", "cuisine")},
            )
            options = [
                (r, d)
                for r in nearby["restaurants"]
                for d in r["dishes"]
                if r["cuisine"] != "Desserts"
            ]
            if dish:
                preferred = tuple(w for w in dish.split() if w in words)
                # Preserve the requested ingredient before considering other dishes.
                related = [
                    pair
                    for pair in options
                    if any(w in pair[1]["name"].lower().split() for w in preferred)
                ]
                if related:
                    options = related
                elif preferred:
                    options = []
                if "chicken" in preferred and saved.diet != "nonveg":
                    reason = f"Chicken conflicts with your {saved.diet} profile."
        if not options:
            if items and not swap and "max_price" in f:
                remaining = f["max_price"] - cart["total"]
                if remaining >= 0:
                    state["keep"] = True
                    return (
                        "clarify",
                        (
                            f"Your cart is ₹{cart['total']}, leaving ₹{remaining} of ₹{f['max_price']}. "
                            "No extra dish fits your filters. Would you like to review your current cart?"
                        ),
                    )
            return (
                "refuse",
                f"{reason} Which other dish or budget should I try?",
            )

        def rank(pair):
            r, d = pair
            light = "light" in s and any(
                w in d["name"].lower() for w in ("salad", "idli", "upma", "sprouts")
            )
            return (
                swap
                and any(
                    w in old["name"].lower() and w in d["name"].lower() for w in words
                ),
                alternative and "biryani" in requested and "rice" in d["name"].lower(),
                any(w in d["name"].lower() for w in preferred),
                light,
                r["cuisine"] != "Desserts" if "lunch" in s or "dinner" in s else True,
                cart["total"] + d["price"] * qty - (old["price"] * qty if swap else 0)
                <= cart["budget"],
                -d["price"] if alternative else 0,
                d["rating"] + r["rating"],
                -d["eta_minutes"],
            )

        if alternative or suggestions:
            choices = []
            seen = set()
            for r, d in sorted(options, key=rank, reverse=True):
                base = d["name"].split(" (")[0]
                if base in seen:
                    continue
                seen.add(base)
                choices.append((r, d))
                if len(choices) == 3:
                    break
            state["offers"] = [
                {
                    "cart": cart,
                    "args": {
                        "dish_id": d["id"],
                        "quantity": qty,
                        "replace_dish_id": old["id"] if swap else None,
                    },
                }
                for r, d in choices
            ]
            state["choice_count"] = len(choices)
            intro = f"{reason} Alternatives for {qty}" if alternative else theme
            await events.put(
                {
                    "heading": intro,
                    "options": [
                        {
                            "dish_id": d["id"],
                            "name": d["name"],
                            "restaurant": r["name"],
                            "quantity": qty,
                            "total": qty * d["price"],
                            "eta_minutes": d["eta_minutes"],
                            "allergens": d["allergens"],
                        }
                        for r, d in choices
                    ],
                    "alternative": alternative,
                }
            )
            msg = " · ".join(
                f"{n}. {qty} × {d['name']} from {r['name']} ₹{qty * d['price']} ({d['eta_minutes']} min)"
                for n, (r, d) in enumerate(choices, 1)
            )
            return (
                "refuse" if alternative else "suggest"
            ), f"{intro} — {msg}. Which number should I add?"
        _r, d = max(options, key=rank)
        updated = await call(
            "add_to_cart",
            dish_id=d["id"],
            quantity=qty,
            replace_dish_id=old["id"] if swap else None,
        )
        state["clarifying"] = False
        if not swap:
            state["last_request"] = (original_request, updated["items"])
        return await preview()
    except ToolError as e:
        return "refuse", str(e).split(": ", 1)[-1]

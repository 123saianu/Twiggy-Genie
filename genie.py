"""Deterministic multi-turn planner. Only user text is parsed."""

import re

from mcp.server.fastmcp.exceptions import ToolError

from commerce import allowed, dishes, normalize, restaurants, server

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
    avoid = re.findall(
        r"(?:no |without |allergic to |avoid |free of )([a-z_]+(?: nuts?)?)", s
    )
    avoid += re.findall(r"(tree nuts?|[a-z_]+)[ -]free\b", s)
    if avoid:
        avoid.extend(
            re.findall(
                r"(?:, | and | or )(tree nuts?|peanuts?|dairy|egg[s]?|soy|gluten|shellfish|milk)\b",
                s,
            )
        )
        f["exclude_allergens"] = sorted(normalize(avoid) - {"spice", "spicy"})
    return f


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
            " Above your budget or ₹2,000. I’ll ask twice."
            if c["requires_second_confirmation"]
            else ""
        )
        return (
            "preview",
            f"{lines} · ₹{c['total']} · {c['eta_minutes']} min to {c['address']}.{warning} Place this order? Reply yes or no.",
        )

    s = (
        text.lower()
        .strip(" .!?")
        .replace("biryanis", "biryani")
        .replace("sau rupaye", "100 rupees")
    )
    s = re.sub(r"(\d+)\s*(?:rupaye|rupees)?\s*ke andar", r"under \1", s)
    s = re.sub(r"(\w+) nahi chahiye", r"without \1", s)
    pending = state.pop("pending", None)
    try:
        if s in ("yes", "yes please", "haan", "ha", "confirm"):
            if not pending:
                return "clarify", "Which meal should I preview first?"
            result = await call("place_order", confirmation_id=pending)
            if result.get("confirmation_id"):
                state["pending"] = result["confirmation_id"]
                return "reconfirm", result["message"]
            state.clear()
            await events.put({"order": result["order"]})
            return "placed", result["message"]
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
        items = cart["items"]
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
            o = await call("track_order")
            if items or o["status"] == "CANCELLED" or len(o["items"]) != 1:
                return "clarify", "Which dish should I repeat?"
            i = o["items"][0]
            await call("add_to_cart", dish_id=i["id"], quantity=i["quantity"])
            return await preview()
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
        dish = dish or next(
            (w for w in words if re.search(r"\b" + w + r"\b", clean)), None
        )
        if re.search(r"\b(pizza|burger|pasta|sushi|taco|momos?)\b", clean):
            return (
                "refuse",
                "That isn’t on the local menu. Would you like a different dish?",
            )
        if cuisine and cuisine != "biryani":
            args["cuisine"] = cuisine
        if dish:
            args["query"] = dish
        if not (
            extra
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
        if not options and dish:
            return (
                "refuse",
                f"I couldn’t find {dish} matching your profile and filters nearby. Would you like a different dish?",
            )
        if not options:
            return (
                "refuse",
                "I couldn’t match that safely with your diet, allergens and delivery filters. Would you like a different dish?",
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
                light,
                r["cuisine"] != "Desserts" if "lunch" in s or "dinner" in s else True,
                d["price"] * qty <= cart["budget"],
                d["rating"] + r["rating"],
                -d["eta_minutes"],
            )

        _r, d = max(options, key=rank)
        await call(
            "add_to_cart",
            dish_id=d["id"],
            quantity=qty,
            replace_dish_id=old["id"] if swap else None,
        )
        state["clarifying"] = False
        return await preview()
    except ToolError as e:
        return "refuse", str(e).split(": ", 1)[-1]

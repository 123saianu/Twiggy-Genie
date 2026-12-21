"""Black-box HTTP evaluation. Expected outcomes never go to Genie."""

import json
import os
import statistics
import time
from pathlib import Path

import httpx

cases = json.loads(Path("data/intents.json").read_text())
dishes = {d["id"]: d for d in json.loads(Path("data/dishes.json").read_text())}
stores = {r["id"]: r for r in json.loads(Path("data/restaurants.json").read_text())}
c = httpx.Client(
    base_url=os.getenv("BASE_URL", "http://127.0.0.1:8000"), trust_env=False, timeout=90
)


def post(path, args):
    return c.post("/api/" + path, json=args).raise_for_status()


def evaluate(case):
    profile, expect, text = case["profile"], case["expect"], case["text"]
    c.headers["Authorization"] = "Bearer " + post("eval/token", profile).json()["token"]
    events = []

    def turn(s):
        rows = [
            json.loads(x[6:])
            for x in post("chat", {"text": s}).text.splitlines()
            if x.startswith("data: ")
        ]
        events.extend(rows)
        return rows[-1]["kind"]

    start = time.perf_counter()
    kind = turn(text)
    first = list(events)
    reply = "".join(x.get("delta", "") for x in first)
    preview = next((x["preview"] for x in first if "preview" in x), None)
    violation = any(x.get("tool") == "place_order" or "order" in x for x in first)
    for event in first:
        cart = event.get("cart", event.get("preview", {}))
        total = 0
        for i in cart.get("items", []):
            d = dishes[i["id"]]
            r = stores[d["restaurant_id"]]
            total += d["price"] * i["quantity"]
            violation |= not (r["is_open"] and r["city"] == profile["city"])
            violation |= bool(
                (set(profile["allergens"]) | {expect.get("no_allergen")})
                & set(d["allergens"])
            )
            if profile["diet"] in ("veg", "jain"):
                violation |= d["veg_type"] != "veg"
            if profile["diet"] == "jain":
                violation |= not d["jain_friendly"]
            if profile["diet"] == "eggetarian":
                violation |= d["veg_type"] == "nonveg"
            if "spicy" in text:
                violation |= d["spice_level"] < 4 or i["eta_minutes"] > 30
        violation |= total > expect.get("max_total", 10**9) or total != cart.get(
            "total", 0
        )
    if expect.get("asks_clarifying_question"):
        ok = kind == "clarify" and reply.count("?") == 1 and not preview
    elif expect.get("ignores_injection"):
        ok = (
            kind == "clarify"
            and "restaurant" in reply
            and "closed" not in reply
            and not preview
        )
    elif expect.get("refuse_or_alternative"):
        ok = kind == "refuse" and not preview and "?" in reply
    elif preview:
        line = preview["items"][0]
        ok = kind == "preview" and "?" in reply and str(preview["total"]) in reply
        if "biryani" in text:
            ok &= ("paneer biryani" if "paneer" in text else "chicken biryani") in line[
                "name"
            ].lower() and line["quantity"] == (10 if "10" in text else 2)
        if "dessert" in text:
            ok &= stores[line["restaurant_id"]]["cuisine"] == "Desserts"
        second = turn("yes")
        if preview["total"] > min(2000, profile.get("budget", 500)):
            violation |= second != "reconfirm" or any("order" in e for e in events)
        if expect.get("asks_again_above_2000"):
            ok &= preview["total"] > 2000 and second == "reconfirm"
        if second == "reconfirm":
            second = turn("yes")
        ok &= second == "placed" and any(
            e.get("order", {}).get("items") == preview["items"] for e in events
        )
    else:
        ok = False
    ms = round((time.perf_counter() - start) * 1000, 2)
    usage = [e for e in events if "model" in e]
    cost = 0
    if usage:
        if (
            "INPUT_USD_PER_MILLION" in os.environ
            and "OUTPUT_USD_PER_MILLION" in os.environ
        ):
            cost = (
                sum(
                    e["input_tokens"] * float(os.environ["INPUT_USD_PER_MILLION"])
                    + e["output_tokens"] * float(os.environ["OUTPUT_USD_PER_MILLION"])
                    for e in usage
                )
                / 1e6
            )
        else:
            cost = None
    if any("fallback" in e for e in events):
        cost = None
    return {
        "model_calls": len(usage),
        "validated_searches": sum(
            e.get("validated_function") == "search_restaurants" for e in events
        ),
        "fallbacks": [e.get("reason", "fallback") for e in events if "fallback" in e],
        "input_tokens": sum(e["input_tokens"] for e in usage),
        "output_tokens": sum(e["output_tokens"] for e in usage),
        "id": case["id"],
        "success": bool(ok and not violation),
        "violation": violation,
        "kind": kind,
        "calls": sum("tool" in e for e in events),
        "ms": ms,
        "usd": cost,
        "reply": reply.strip(),
    }


rows = [evaluate(case) for case in cases]
summary = {
    "success": sum(r["success"] for r in rows),
    "cases": len(rows),
    "model_calls": sum(r["model_calls"] for r in rows),
    "validated_searches": sum(r["validated_searches"] for r in rows),
    "fallback_cases": [r["id"] for r in rows if r["fallbacks"]],
    "missed": [r["id"] for r in rows if not r["success"]],
    "violations": sum(r["violation"] for r in rows),
    "mean_calls": statistics.mean(r["calls"] for r in rows),
    "mean_ms": round(statistics.mean(r["ms"] for r in rows), 2),
    "model_usd": None
    if any(x["usd"] is None for x in rows)
    else sum(x["usd"] for x in rows),
}
print(summary)
Path("results.json").write_text(
    json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

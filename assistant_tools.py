"""Gemini can propose one search. It never receives a checkout capability."""

import asyncio
import json
import os
import re
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from commerce import cities, dishes, principal, profile, restaurants, safe, transaction


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=70)
    cuisine: str = Field(default="", max_length=35)
    diet: Literal["veg", "nonveg", "jain", "eggetarian"] | None = None
    quantity: int = Field(default=1, ge=1, le=50)
    max_price: int | None = Field(None, ge=1, le=100000)
    max_eta_minutes: int | None = Field(None, ge=1, le=500)
    min_spice: int | None = Field(None, ge=1, le=5)
    max_spice: int | None = Field(None, ge=1, le=5)
    exclude_allergens: list[str] = Field(default_factory=list, max_length=12)


calls_in_hour = deque()


async def propose(text, cart, events):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return {}
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    if not re.fullmatch(r"gemini-[a-z0-9.-]+", model):
        return {}
    now = time.monotonic()
    while calls_in_hour and now - calls_in_hour[0] >= 3600:
        calls_in_hour.popleft()
    if len(calls_in_hour) >= int(os.getenv("GEMINI_HOURLY_LIMIT", "100")):
        await events.put({"fallback": "Gemini request limit · using local search"})
        return {}
    calls_in_hour.append(now)
    schema = Search.model_json_schema()
    for name, entry in schema["properties"].items():
        if "anyOf" in entry:
            entry = next(v for v in entry["anyOf"] if v["type"] != "null")
            schema["properties"][name] = entry
        entry.pop("default", None)
        entry.pop("title", None)
    declaration = {
        "name": "search_restaurants",
        "description": "Find local dishes. Use query only for a named dish in English, never for generic meal descriptions, dietary filters, spice or cuisines. Omit query when no dish is named. Use max_price for whole order rupees including all portions.",
        "parametersJsonSchema": schema,
    }
    payload = {
        "systemInstruction": {
            "parts": [
                {
                    "text": "Interpret English or Hinglish food requests. Call search_restaurants only for a clear search or food order. Keep all exclusions. Map dessert to cuisine Desserts. Do not guess a cuisine for a diet or a specific dish. Never infer permission to pay, change or cancel an order. Respond without a call if unclear."
                }
            ]
        },
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": json.dumps(
                            {
                                "request": text,
                                "cart": [
                                    [i["name"], i["quantity"]] for i in cart["items"]
                                ],
                            }
                        )
                    }
                ],
            }
        ],
        "tools": [{"functionDeclarations": [declaration]}],
        "generationConfig": {"temperature": 0},
    }
    try:
        async with httpx.AsyncClient(timeout=18, trust_env=False) as client:
            response = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        usage = data.get("usageMetadata", {})
        await events.put(
            {
                "model": model,
                "input_tokens": usage.get("promptTokenCount", 0),
                "output_tokens": usage.get("candidatesTokenCount", 0)
                + usage.get("thoughtsTokenCount", 0),
            }
        )
        calls = [
            p["functionCall"]
            for p in data["candidates"][0]["content"]["parts"]
            if "functionCall" in p
        ]
        if len(calls) != 1 or calls[0]["name"] != "search_restaurants":
            await events.put({"local_reason": "no_search_call"})
            return {}
        plan = Search.model_validate(calls[0]["args"]).model_dump(
            exclude_none=True, exclude_defaults=True
        )
        await events.put({"validated_function": "search_restaurants"})
        return plan
    except (
        httpx.HTTPError,
        ValidationError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        AttributeError,
    ) as error:
        # Never log API headers, raw provider messages, or user input.
        reason = type(error).__name__
        if isinstance(error, httpx.HTTPStatusError):
            reason = f"HTTP {error.response.status_code}"
            try:
                detail = error.response.json()["error"].get("details", [])
                allowed = {
                    "API_KEY_INVALID",
                    "API_KEY_SERVICE_BLOCKED",
                    "API_KEY_HTTP_REFERRER_BLOCKED",
                    "SERVICE_DISABLED",
                    "BILLING_DISABLED",
                    "API_KEY_IP_ADDRESS_BLOCKED",
                    "API_KEY_EXPIRED",
                }
                for item in detail:
                    if item.get("reason") in allowed:
                        reason += " " + item["reason"]
            except (ValueError, TypeError, KeyError, AttributeError):
                pass
        await events.put(
            {"fallback": "Gemini unavailable · using local search", "reason": reason}
        )
        return {}


def usual():
    with transaction() as db:
        p = profile(db)
        rows = db.execute(
            "select snapshot from orders where uid=? and cancelled=0 order by created desc limit 20",
            (principal.get(),),
        ).fetchall()
    counts = {}
    for row in rows:
        for item in json.loads(row[0])["items"]:
            d = dishes.get(item["id"])
            if not d or not safe(d, p):
                continue
            r = restaurants[d["restaurant_id"]]
            if r["city"] != p.city or not r["is_open"]:
                continue
            pair = (item["id"], item["quantity"])
            counts[pair] = counts.get(pair, 0) + 1
    return max(counts, key=counts.get) if counts else None


weather_cache = {}


weather_locks = {}


async def conditions(city):
    async with weather_locks.setdefault(city, asyncio.Lock()):
        return await fetch_conditions(city)


async def fetch_conditions(city):
    cache = weather_cache.get(city)
    if cache and cache[0] > time.monotonic():
        return cache[1]
    lat, lng = cities[city]
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
            r = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lng,
                    "current": "temperature_2m,weather_code",
                },
            )
            r.raise_for_status()
            current = r.json()["current"]
        value = (float(current["temperature_2m"]), int(current["weather_code"]))
        weather_cache[city] = (time.monotonic() + 900, value)
        return value
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        pass
    ttl = 900
    try:
        async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
            r = await client.get(
                "https://api.met.no/weatherapi/locationforecast/2.0/compact",
                params={"lat": round(lat, 4), "lon": round(lng, 4)},
                headers={
                    "User-Agent": "TwiggyGenie/1.0 https://github.com/123saianu/Twiggy-Genie"
                },
            )
        if "expires" in r.headers:
            ttl = max(
                ttl,
                parsedate_to_datetime(r.headers["expires"]).timestamp() - time.time(),
            )
        r.raise_for_status()
        times = r.json()["properties"]["timeseries"]
        offset = lambda entry: abs(
            datetime.fromisoformat(entry["time"]).timestamp() - time.time()
        )
        nearest = min(times, key=offset)
        if offset(nearest) > 7200:
            raise ValueError("Forecast too old")
        data = nearest["data"]
        wet = data["next_1_hours"]["details"]["precipitation_amount"] > 0
        value = (float(data["instant"]["details"]["air_temperature"]), 61 if wet else 0)
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        value = None
    weather_cache[city] = (time.monotonic() + ttl, value)
    return value


async def occasion(weather):
    hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    if weather:
        with transaction() as db:
            city = profile(db).city
        value = await conditions(city)
        if value:
            temp, code = value
            if code >= 51 or temp < 20:
                return f"{city} · {temp:g}°C · warm comfort food", (
                    "khichdi",
                    "sambar",
                    "biryani",
                    "dal",
                    "masala",
                )
            if temp >= 30:
                return f"{city} · {temp:g}°C · lighter picks", (
                    "salad",
                    "fruit",
                    "sprouts",
                    "lemon",
                )
    prefix = (
        ("Weather unavailable. " if not value else f"{city} · {temp:g}°C · ")
        if weather
        else ""
    )
    if 5 <= hour < 11:
        return prefix + "Breakfast in India", ("idli", "dosa", "upma", "paratha")
    if 16 <= hour < 19:
        return prefix + "Evening snack in India", ("chaat", "puri", "vada", "roll")
    return prefix + ("Lunch" if 11 <= hour < 16 else "Dinner") + " in India", (
        "thali",
        "biryani",
        "rice",
        "dal",
        "khichdi",
    )


def translate(s):
    for pattern, repl in [
        (r"\b(?:haan ji|hanji|haan karo)\b", "haan"),
        (r"\b(?:mera usual|wahi phir se|pehle wala)\b", "my usual"),
        (r"\b(?:moongfali|mungfali)\b", "peanut"),
        (r"\bdoodh\b", "dairy"),
        (r"\banda\b", "egg"),
        (r"\b(?:teekhi|tikhi|teekhe|chatpata)\b", "teekha"),
        (r"\b(?:shakahari|shaakahari)\b", "vegetarian"),
        (r"\b(?:bina|bagair) (\w+)(?: ke)?", r"without \1"),
        (r"(\w+) ke bina", r"without \1"),
        (r"\b(?:do|2) (?:kar do|kardo|kar dena)\b", "make it 2"),
        (r"\bdo (?:plate|log|portion)", "for 2"),
        (r"\b(?:teen|three) plate", "3"),
        (r"\b(?:ek|one) plate", "1"),
        (r"\b(?:kuch aur|aur dikhao)\b", "something else"),
        (
            r"\b(?:do|teen|chaar|paanch) sau\b",
            lambda m: str(
                {"do": 200, "teen": 300, "chaar": 400, "paanch": 500}[m[0].split()[0]]
            ),
        ),
        (
            r"(\d+)\s*(?:rupaye|rupees|rs|rupay)?\s*(?:se kam|ke andar|tak)\b",
            r"under \1",
        ),
        (r"\b(?:mausam|baarish)\b", "weather"),
        (r"\b(?:abhi kya khau|kya khana chahiye)\b", "suggest now"),
    ]:
        s = re.sub(pattern, repl, s)
    return s

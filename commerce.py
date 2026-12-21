import hashlib
import json
import math
import os
import secrets
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field, field_validator, model_validator

from storage import connect

server = FastMCP(
    "Twiggy",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=["localhost:*", "127.0.0.1:*", "[::1]:*", "testserver"]
        + (os.getenv("PUBLIC_HOST") or os.getenv("RENDER_EXTERNAL_HOSTNAME", "")).split(
            ","
        ),
        allowed_origins=["http://localhost:*", "http://127.0.0.1:*"]
        + [
            "https://" + h
            for h in (
                os.getenv("PUBLIC_HOST") or os.getenv("RENDER_EXTERNAL_HOSTNAME", "")
            ).split(",")
            if h
        ],
    ),
)
principal = ContextVar("principal")
DB = os.getenv("DATABASE_URL") or os.getenv("TWIGGY_DB", "twiggy.db")
cities = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.209),
    "Hyderabad": (17.385, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
allowed = {
    "veg": {"veg"},
    "jain": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}


def load(name):
    return {r["id"]: r for r in json.loads(Path(f"data/{name}.json").read_text())}


restaurants = load("restaurants")
for r in restaurants.values():
    del r["description"]
dishes = load("dishes")
menus = {
    k: [d for d in dishes.values() if d["restaurant_id"] == k] for k in restaurants
}


def normalize(names):
    result = set()
    for name in names:
        n = name.strip().lower().replace(" ", "_").replace("-", "_").rstrip("s")
        if n in {
            "milk",
            "milk_product",
            "dairy_product",
            "milk_powder",
            "milk_solid",
            "milk_protein",
            "butter",
            "cheese",
            "cream",
            "curd",
            "ghee",
            "paneer",
            "yogurt",
            "yoghurt",
            "whey",
            "casein",
            "lactose",
            "buttermilk",
            "dahi",
            "khoya",
            "malai",
            "ice_cream",
            "dairy",
        }:
            result.add("dairy")
        elif n == "nut":
            result.update(["peanut", "tree_nut"])
        else:
            result.add(
                {
                    "groundnut": "peanut",
                    "soya": "soy",
                    "treenut": "tree_nut",
                    "prawn": "shellfish",
                    "shrimp": "shellfish",
                    "wheat": "gluten",
                }.get(n, n)
            )
    return result


class Profile(BaseModel):
    city: str
    diet: Diet
    allergens: list[str] = []
    budget: int = Field(500, gt=0, le=100000)
    address: str = Field("City centre", min_length=1, max_length=200)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def city_name(cls, v):
        v = v.strip().title()
        if v == "Bangalore":
            v = "Bengaluru"
        if v not in cities:
            raise ValueError("Unknown city")
        return v

    @model_validator(mode="after")
    def check(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Provide both coordinates")
        self.allergens = sorted(normalize(self.allergens))
        return self


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    price: int
    rating: float
    spice_level: int
    prep_minutes: int
    eta_minutes: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]


class Restaurant(BaseModel):
    id: str
    name: str
    cuisine: str
    city: str
    rating: float
    is_open: bool
    open_hours: str
    price_band: int
    dishes: list[Dish]


class Results(BaseModel):
    restaurants: list[Restaurant]


class Line(Dish):
    quantity: int
    restaurant: str


class Cart(BaseModel):
    items: list[Line]
    total: int
    budget: int
    eta_minutes: int
    address: str
    requires_second_confirmation: bool


class Preview(Cart):
    confirmation_id: str
    expires_at: float


class Order(Cart):
    order_id: str
    status: str
    created: float


class Decision(BaseModel):
    order: Order | None = None
    confirmation_id: str | None = None
    message: str


def transaction():
    return connect(DB)


def setup():
    with transaction() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,email TEXT UNIQUE,password TEXT,profile TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,uid INTEGER REFERENCES users,expires REAL);
        CREATE TABLE IF NOT EXISTS cart(uid INTEGER REFERENCES users,dish TEXT,qty INTEGER CHECK(qty BETWEEN 1 AND 50),PRIMARY KEY(uid,dish));
        CREATE TABLE IF NOT EXISTS previews(uid INTEGER PRIMARY KEY REFERENCES users,code TEXT,snapshot TEXT,expires REAL,stage INTEGER);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,uid INTEGER REFERENCES users,snapshot TEXT,created REAL,cancelled INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS invites(uid INTEGER PRIMARY KEY REFERENCES users, code TEXT UNIQUE NOT NULL, expires REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS history ON orders(uid,created);
        """)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def profile(db):
    return Profile.model_validate_json(
        db.execute(
            "select profile from users where id=?", (principal.get(),)
        ).fetchone()[0]
    )


def safe(d, p, diet=None, avoid=()):
    if (set(p.allergens) | normalize(avoid)) - {
        "peanut",
        "tree_nut",
        "dairy",
        "egg",
        "soy",
        "shellfish",
        "gluten",
    }:
        return False
    if set(d["allergens"]) & (set(p.allergens) | normalize(avoid)):
        return False
    for choice in (p.diet, diet or p.diet):
        if d["veg_type"] not in allowed[choice] or (
            choice == "jain" and not d["jain_friendly"]
        ):
            return False
    return True


def eta(d, p):
    r = restaurants[d["restaurant_id"]]
    x, y = cities[p.city] if p.lat is None else (p.lat, p.lng)
    a, b, c, e = map(math.radians, [x, y, r["lat"], r["lng"]])
    h = (
        math.sin((a - c) / 2) ** 2
        + math.cos(a) * math.cos(c) * math.sin((b - e) / 2) ** 2
    )
    return d["prep_minutes"] + math.ceil(
        2 * 6371 * math.asin(math.sqrt(min(1, h))) * 60 / 25
    )


def menu(r, p, diet=None, avoid=()):
    return Restaurant(
        **r,
        dishes=[
            Dish(**d, eta_minutes=eta(d, p))
            for d in menus[r["id"]]
            if safe(d, p, diet, avoid)
        ],
    )


@server.tool()
def search_restaurants(
    query: str = "",
    cuisine: str = "",
    veg: bool = False,
    diet: Diet | None = None,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta_minutes: int | None = None,
    min_spice: int = 1,
    max_spice: int = 5,
    exclude_allergens: list[str] | None = None,
) -> Results:
    """Open local restaurants with matching dishes. Rating filters restaurants. Price is per portion. Diet can only narrow the profile."""
    with transaction() as db:
        p = profile(db)
    out = []
    for r in restaurants.values():
        if (
            r["city"] != p.city
            or not r["is_open"]
            or r["rating"] < min_rating
            or cuisine.lower() not in r["cuisine"].lower()
        ):
            continue
        m = menu(r, p, diet, exclude_allergens or [])
        m.dishes = [
            d
            for d in m.dishes
            if (not veg or d.veg_type == "veg")
            and min_spice <= d.spice_level <= max_spice
            and (max_price is None or d.price <= max_price)
            and (max_eta_minutes is None or d.eta_minutes <= max_eta_minutes)
            and query.lower() in (d.name + " " + m.name + " " + m.cuisine).lower()
        ]
        if m.dishes:
            out.append(m)
    return Results(restaurants=sorted(out, key=lambda r: -r.rating))


@server.tool()
def get_menu(restaurant_id: str) -> Restaurant:
    """Local menu filtered by the authenticated profile. Check is_open."""
    with transaction() as db:
        p = profile(db)
    r = restaurants.get(restaurant_id)
    if not r or r["city"] != p.city:
        raise ValueError("Restaurant unavailable here")
    return menu(r, p)


def cart(db):
    p = profile(db)
    items = []
    for row in db.execute(
        "select dish,qty from cart where uid=? order by dish", (principal.get(),)
    ):
        d = dishes[row["dish"]]
        r = restaurants[d["restaurant_id"]]
        if not r["is_open"] or r["city"] != p.city:
            raise ValueError("Restaurant closed or outside delivery area")
        if not safe(d, p):
            raise ValueError("Blocked by diet or allergen settings")
        items.append(
            Line(**d, quantity=row["qty"], restaurant=r["name"], eta_minutes=eta(d, p))
        )
    total = sum(i.quantity * i.price for i in items)
    return Cart(
        items=items,
        total=total,
        budget=p.budget,
        address=f"{p.address}, {p.city}",
        eta_minutes=max((i.eta_minutes for i in items), default=0),
        requires_second_confirmation=total > min(2000, p.budget),
    )


@server.tool()
def view_cart() -> Cart:
    """Current user's cart and total in INR."""
    with transaction() as db:
        return cart(db)


@server.tool()
def add_to_cart(
    dish_id: str,
    quantity: int = 1,
    mode: Literal["add", "set"] = "add",
    replace_dish_id: str | None = None,
    restaurant_id: str | None = None,
) -> Cart:
    """Add portions. Use set for absolute quantity, zero to remove. replace_dish_id swaps a line atomically."""
    uid = principal.get()
    if dish_id not in dishes or not 0 <= quantity <= 50:
        raise ValueError("Invalid dish or quantity")
    if restaurant_id and restaurant_id != dishes[dish_id]["restaurant_id"]:
        raise ValueError("Restaurant mismatch")
    with transaction() as db:
        if (
            replace_dish_id
            and not db.execute(
                "delete from cart where uid=? and dish=?", (uid, replace_dish_id)
            ).rowcount
        ):
            raise ValueError("Missing original line")
        if quantity == 0:
            db.execute("delete from cart where uid=? and dish=?", (uid, dish_id))
        else:
            row = db.execute(
                "select qty from cart where uid=? and dish=?", (uid, dish_id)
            ).fetchone()
            if row and mode == "add":
                quantity += row[0]
            if quantity > 50:
                raise ValueError("Limit 50 per dish")
            db.execute(
                "insert into cart values(?,?,?) on conflict(uid,dish) do update set qty=excluded.qty",
                (uid, dish_id, quantity),
            )
        db.execute("delete from previews where uid=?", (uid,))
        return cart(db)


@server.tool()
def preview_order() -> Preview:
    """Show full preview to user. Wait for explicit yes before place_order. Expires in 5 minutes."""
    with transaction() as db:
        c = cart(db)
        if not c.items:
            raise ValueError("Cart is empty")
        code = secrets.token_urlsafe(32)
        expiry = time.time() + 300
        db.execute(
            "insert into previews values(?,?,?,?,0) on conflict(uid) do update set code=excluded.code,snapshot=excluded.snapshot,expires=excluded.expires,stage=0",
            (principal.get(), digest(code), c.model_dump_json(), expiry),
        )
        return Preview(**c.model_dump(), confirmation_id=code, expires_at=expiry)


@server.tool()
def place_order(confirmation_id: str) -> Decision:
    """Only after explicit approval. If a new confirmation_id is returned ask again and wait for a separate yes."""
    uid = principal.get()
    with transaction() as db:
        row = db.execute(
            "select * from previews where uid=? and code=? and expires>?",
            (uid, digest(confirmation_id), time.time()),
        ).fetchone()
        c = cart(db)
        if not row or row["snapshot"] != c.model_dump_json():
            raise ValueError("Invalid or expired confirmation. Preview again.")
        if c.requires_second_confirmation and not row["stage"]:
            code = secrets.token_urlsafe(32)
            db.execute(
                "update previews set code=?,stage=1 where uid=?", (digest(code), uid)
            )
            return Decision(
                confirmation_id=code,
                message=f"₹{c.total} exceeds ₹{min(c.budget, 2000)}. Confirm this amount again?",
            )
        oid = secrets.token_hex(8)
        now = time.time()
        db.execute(
            "insert into orders values(?,?,?,?,0)", (oid, uid, row["snapshot"], now)
        )
        db.execute("delete from previews where uid=?", (uid,))
        db.execute("delete from invites where uid=?", (uid,))
        db.execute("delete from cart where uid=?", (uid,))
        return Decision(
            order=Order(**c.model_dump(), order_id=oid, status="PLACED", created=now),
            message=f"Order {oid} placed for ₹{c.total}.",
        )


stages = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def lookup(db, oid):
    row = db.execute(
        "select * from orders where uid=? and (cast(? as text) is null or id=?) order by created desc limit 1",
        (principal.get(), oid, oid),
    ).fetchone()
    if not row:
        raise ValueError("No matching order")
    phase = max(0, min(4, int((time.time() - row["created"]) / 15)))
    return Order(
        **json.loads(row["snapshot"]),
        order_id=row["id"],
        created=row["created"],
        status="CANCELLED" if row["cancelled"] else stages[phase],
    )


@server.tool()
def track_order(order_id: str | None = None) -> Order:
    """Track your order, latest by default."""
    with transaction() as db:
        return lookup(db, order_id)


@server.tool()
def cancel_order(order_id: str) -> Order:
    """Cancel before preparation begins."""
    with transaction() as db:
        o = lookup(db, order_id)
        if o.status not in stages[:2]:
            raise ValueError("Cancellation window closed")
        db.execute(
            "update orders set cancelled=1 where uid=? and id=?",
            (principal.get(), order_id),
        )
        return lookup(db, order_id)

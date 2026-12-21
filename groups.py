"""A group capability only permits appending to a host cart."""

import secrets
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from commerce import (
    cart,
    digest,
    dishes,
    principal,
    profile,
    restaurants,
    safe,
    transaction,
)

router = APIRouter(prefix="/api/group")


@router.post("")
def invite():
    code = secrets.token_urlsafe(32)
    with transaction() as db:
        db.execute("delete from invites where uid=?", (principal.get(),))
        db.execute(
            "insert into invites values(?,?,?)",
            (principal.get(), digest(code), time.time() + 1800),
        )
        return {"code": code, "city": profile(db).city}


@router.delete("")
def revoke():
    with transaction() as db:
        db.execute("delete from invites where uid=?", (principal.get(),))
    return {"ok": True}


class Contribution(BaseModel):
    code: str = Field(min_length=32, max_length=80)
    dish_id: str
    quantity: int = Field(ge=1, le=5, strict=True)


@router.post("/add")
def contribute(item: Contribution):
    with transaction() as db:
        row = db.execute(
            "select uid from invites where code=? and expires>?",
            (digest(item.code), time.time()),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Link expired or closed")
        guest = profile(db)
        d = dishes.get(item.dish_id)
        if (
            not d
            or not safe(d, guest)
            or restaurants[d["restaurant_id"]]["city"] != guest.city
        ):
            raise HTTPException(400, "Check your profile and delivery city")
        host = row["uid"]
        ctx = principal.set(host)
        try:
            prior = db.execute(
                "select qty from cart where uid=? and dish=?", (host, item.dish_id)
            ).fetchone()
            qty = item.quantity + (prior[0] if prior else 0)
            if qty > 50:
                raise HTTPException(400, "Portion limit reached")
            db.execute(
                "insert into cart values(?,?,?) on conflict(uid,dish) do update set qty=excluded.qty",
                (host, item.dish_id, qty),
            )
            try:
                cart(db)
            except ValueError:
                raise HTTPException(400, "This dish is unavailable for this group")
            db.execute("delete from previews where uid=?", (host,))
        finally:
            principal.reset(ctx)
    return {"added": item.quantity, "dish": d["name"]}

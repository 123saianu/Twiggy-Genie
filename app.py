import asyncio
import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

from commerce import (
    Profile,
    digest,
    principal,
    profile,
    server,
    setup,
    track_order,
    transaction,
)
from genie import respond
from groups import router

transport = server.streamable_http_app()


@asynccontextmanager
async def lifespan(app):
    setup()
    async with server.session_manager.run():
        yield


app = FastAPI(title="Twiggy", lifespan=lifespan)
app.include_router(router)
app.mount("/static", StaticFiles(directory="static"))


@app.get("/")
def home():
    return FileResponse("static/index.html")


@app.get("/health")
def health():
    with transaction() as db:
        db.execute("select 1")
    return {
        "ok": True,
        "storage": "postgres" if os.getenv("DATABASE_URL") else "sqlite",
        "gemini_configured": bool(os.getenv("GEMINI_API_KEY")),
    }


def session(db, uid):
    token = secrets.token_urlsafe(32)
    db.execute(
        "insert into sessions values(?,?,?)", (digest(token), uid, time.time() + 86400)
    )
    return {"token": token}


@app.post("/api/eval/token")
def evaluate(p: Profile):
    with transaction() as db:
        return session(
            db,
            db.execute(
                "insert into users(profile) values(?) returning id",
                (p.model_dump_json(),),
            ).fetchone()[0],
        )


class Login(BaseModel):
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$", max_length=200)
    password: str = Field(min_length=10, max_length=128)


class Signup(Login):
    profile: Profile


def password(value, salt):
    return (
        salt
        + ":"
        + hashlib.scrypt(
            value.encode(), salt=salt.encode(), n=2**15, r=8, p=2, maxmem=67108864
        ).hex()
    )


@app.post("/api/signup")
def signup(u: Signup):
    pw = password(u.password, secrets.token_hex(16))
    with transaction() as db:
        try:
            uid = db.execute(
                "insert into users(email,password,profile) values(?,?,?) returning id",
                (u.email.lower(), pw, u.profile.model_dump_json()),
            ).fetchone()[0]
        except (sqlite3.IntegrityError, psycopg.errors.UniqueViolation):
            raise HTTPException(409, "Email already registered")
        return session(db, uid)


@app.post("/api/login")
def login(u: Login):
    with transaction() as db:
        row = db.execute(
            "select * from users where email=?", (u.email.lower(),)
        ).fetchone()
    pw = password(u.password, row["password"].split(":")[0] if row else "dummy")
    if not row or not secrets.compare_digest(row["password"], pw):
        raise HTTPException(401, "Incorrect credentials")
    with transaction() as db:
        return session(db, row["id"])


chats = {}


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    if (path.startswith(("/mcp", "/api/"))) and path not in (
        "/api/login",
        "/api/signup",
        "/api/eval/token",
    ):
        header = request.headers.get("authorization", "")
        key = digest(header[7:] if header.lower().startswith("bearer ") else "")
        with transaction() as db:
            row = db.execute(
                "select uid from sessions where token=? and expires>?",
                (key, time.time()),
            ).fetchone()
        if not row:
            return JSONResponse(
                {"detail": "Bearer token required"},
                401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        principal.set(row[0])
        request.state.key = key
    return await call_next(request)


@app.post("/api/logout")
def logout(request: Request):
    with transaction() as db:
        db.execute("delete from sessions where token=?", (request.state.key,))
    chats.pop(request.state.key, None)
    return {"ok": True}


@app.get("/api/profile")
def me():
    with transaction() as db:
        return profile(db)


@app.put("/api/profile")
def update(p: Profile, request: Request):
    with transaction() as db:
        uid = principal.get()
        db.execute("update users set profile=? where id=?", (p.model_dump_json(), uid))
        db.execute("delete from invites where uid=?", (uid,))
        db.execute("delete from cart where uid=?", (uid,))
        db.execute("delete from previews where uid=?", (uid,))
    chats.pop(request.state.key, None)
    return p


@app.post("/api/tools/{name}")
async def api(name: str, args: dict):
    try:
        return (await server.call_tool(name, args))[1]
    except ToolError as e:
        raise HTTPException(400, str(e))


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=500)


@app.post("/api/chat")
async def chat(m: Message, request: Request):
    lock, state = chats.setdefault(request.state.key, (asyncio.Lock(), {}))

    async def stream():
        async with lock:
            q = asyncio.Queue()

            async def run():
                try:
                    kind, reply = await respond(m.text, state, q)
                    for word in reply.split():
                        await q.put({"delta": word + " "})
                    if "choice_count" in state:
                        await q.put({"choices": state.pop("choice_count")})
                    await q.put({"kind": kind})
                finally:
                    await q.put(None)

            job = asyncio.create_task(run())
            try:
                while (event := await q.get()) is not None:
                    yield "data: " + json.dumps(event) + "\n\n"
                    await asyncio.sleep(0)
                await job
            finally:
                job.cancel()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@app.get("/api/orders/{oid}/events")
async def status(oid: str):
    try:
        track_order(oid)
    except ValueError:
        raise HTTPException(404, "Order missing")

    async def updates():
        last = None
        while True:
            o = track_order(oid)
            if o.status != last:
                yield "data: " + o.model_dump_json() + "\n\n"
                last = o.status
            if last in ("DELIVERED", "CANCELLED"):
                break
            await asyncio.sleep(1)

    return StreamingResponse(
        updates(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


app.mount("/", transport)

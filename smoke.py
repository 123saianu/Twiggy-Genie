"""Run against a running server. Uses two isolated SDK clients."""

import asyncio
import os
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = os.getenv("BASE_URL", "http://127.0.0.1:8000")


@asynccontextmanager
async def client():
    async with httpx.AsyncClient(trust_env=False, timeout=90) as http:
        token = (
            await http.post(
                URL + "/api/eval/token",
                json={
                    "city": "Bengaluru",
                    "diet": "veg",
                    "allergens": ["peanuts"],
                    "budget": 3000,
                },
            )
        ).json()["token"]
        http.headers["Authorization"] = "Bearer " + token
        async with (
            streamable_http_client(URL + "/mcp", http_client=http) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as c,
        ):
            await c.initialize()
            tools = (await c.list_tools()).tools
            assert len(tools) == 8 and all(
                t.outputSchema and t.inputSchema for t in tools
            )

            async def call(name, fail=False, **args):
                res = await c.call_tool(name, args)
                assert res.isError == fail, (name, res.content[0].text[:200])
                return res.structuredContent

            yield call


async def main():
    async with client() as a, client() as b:
        r = await a(
            "search_restaurants", max_price=300, min_spice=4, max_eta_minutes=30
        )
        assert r["restaurants"]
        m = await a("get_menu", restaurant_id="R007")
        assert "description" not in m
        await a("add_to_cart", True, dish_id="D0002")
        await a("place_order", True, confirmation_id="invalid")
        await a("add_to_cart", dish_id="D0001")
        assert not (await b("view_cart"))["items"]
        old = (await a("preview_order"))["confirmation_id"]
        await b("place_order", True, confirmation_id=old)
        await a("add_to_cart", dish_id="D0001", quantity=6, mode="set")
        await a("place_order", True, confirmation_id=old)
        first = (await a("preview_order"))["confirmation_id"]
        second = await a("place_order", confirmation_id=first)
        assert not second["order"]
        await a("place_order", True, confirmation_id=first)
        code = second["confirmation_id"]
        oid = (await a("place_order", confirmation_id=code))["order"]["order_id"]
        await a("place_order", True, confirmation_id=code)
        await b("track_order", True, order_id=oid)
        await b("cancel_order", True, order_id=oid)
        assert (await a("cancel_order", order_id=oid))["status"] == "CANCELLED"
    print("SDK smoke passed • 8 tools, 2 users")


if __name__ == "__main__":
    asyncio.run(main())

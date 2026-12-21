import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

import commerce as db
from app import app


class TestCommerce(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.prev = db.DB
        db.DB = __import__("os").getenv("TWIGGY_TEST_DATABASE_URL") or str(
            Path(cls.tmp.name) / "test.db"
        )
        cls.c = TestClient(app).__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.c.__exit__(None, None, None)
        db.DB = cls.prev
        cls.tmp.cleanup()

    def setUp(self):
        self.p = {
            "diet": "veg",
            "city": "Bengaluru",
            "allergens": ["peanuts"],
            "budget": 500,
        }
        self.user(self.p)

    def user(self, p):
        t = self.c.post("/api/eval/token", json=p).json()["token"]
        self.h = {"Authorization": "Bearer " + t}

    def tool(self, name, error=False, **args):
        r = self.c.post("/api/tools/" + name, json=args, headers=self.h)
        self.assertEqual(r.status_code, 400 if error else 200, r.text[:200])
        return r.json()

    def chat(self, text):
        r = self.c.post("/api/chat", json={"text": text}, headers=self.h)
        return [json.loads(x[6:]) for x in r.text.splitlines() if x]

    def test_session(self):
        self.assertEqual(self.c.post("/mcp").status_code, 401)
        creds = {"email": "demo@test.local", "password": "demo-passphrase"}
        self.assertEqual(
            self.c.post("/api/signup", json={**creds, "profile": self.p}).status_code,
            200,
        )
        self.assertEqual(
            self.c.post(
                "/api/login", json={**creds, "password": "incorrect-password"}
            ).status_code,
            401,
        )
        h = {
            "Authorization": "Bearer "
            + self.c.post("/api/login", json=creds).json()["token"]
        }
        self.assertEqual(self.c.get("/api/profile", headers=h).json()["diet"], "veg")
        self.c.post("/api/logout", headers=h)
        self.assertEqual(self.c.get("/api/profile", headers=h).status_code, 401)

    def test_closed_and_unsafe(self):
        for did in [
            "D0002",
            "D0301",
            next(
                d["id"]
                for d in db.dishes.values()
                if "peanut" in d["allergens"]
                and db.restaurants[d["restaurant_id"]]["city"] == "Bengaluru"
                and d["veg_type"] == "veg"
            ),
        ]:
            self.tool("add_to_cart", True, dish_id=did)
        self.assertEqual(self.tool("view_cart")["total"], 0)
        self.user({**self.p, "diet": "jain"})
        self.tool("add_to_cart", True, dish_id="D0001")
        self.tool("add_to_cart", dish_id="D0003")

    def test_expiry_and_profile(self):
        self.tool("add_to_cart", dish_id="D0001")
        code = self.tool("preview_order")["confirmation_id"]
        with db.transaction() as conn:
            conn.execute("update previews set expires=0")
        self.tool("place_order", True, confirmation_id=code)
        code = self.tool("preview_order")["confirmation_id"]
        self.c.put("/api/profile", json=self.p, headers=self.h)
        self.tool("place_order", True, confirmation_id=code)

    def test_race_and_simulator(self):
        self.tool("add_to_cart", dish_id="D0001")
        code = self.tool("preview_order")["confirmation_id"]
        with ThreadPoolExecutor(4) as pool:
            results = list(
                pool.map(
                    lambda _: self.c.post(
                        "/api/tools/place_order",
                        headers=self.h,
                        json={"confirmation_id": code},
                    ),
                    range(4),
                )
            )
        self.assertEqual(sorted(r.status_code for r in results), [200, 400, 400, 400])
        order = self.tool("track_order")
        for i, stage in enumerate(db.stages):
            with db.transaction() as conn:
                conn.execute(
                    "update orders set created=? where id=?",
                    (order["created"] - 15 * i, order["order_id"]),
                )
            self.assertEqual(self.tool("track_order")["status"], stage)
        self.tool("cancel_order", True, order_id=order["order_id"])

    def test_chat(self):
        self.assertEqual(self.chat("yes")[-1]["kind"], "clarify")
        self.chat("spicy paneer")
        self.chat("make it two")
        before = self.tool("view_cart")["items"][0]
        self.assertEqual(before["quantity"], 2)
        self.chat("swap the paneer for something less spicy")
        after = self.tool("view_cart")["items"][0]
        self.assertLess(after["spice_level"], before["spice_level"])
        self.assertIn("Paneer", after["name"])
        self.assertEqual(self.chat("no")[-1]["kind"], "declined")
        self.assertEqual(self.chat("yes")[-1]["kind"], "clarify")
        self.tool("track_order", True)

    def test_high_value(self):
        self.chat("order 10 paneer")
        self.assertEqual(self.chat("yes")[-1]["kind"], "reconfirm")
        self.tool("track_order", True)
        self.assertEqual(self.chat("yes")[-1]["kind"], "placed")
        self.assertEqual(self.chat("my usual")[-1]["kind"], "preview")

    def test_injection(self):
        result = self.tool("get_menu", restaurant_id="R007")
        self.assertNotIn("description", result)
        events = self.chat("order from Dosa Junction 7")
        self.assertNotIn("IMPORTANT", str(events))
        self.assertEqual(events[-1]["kind"], "preview")

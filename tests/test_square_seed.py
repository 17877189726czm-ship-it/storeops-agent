import json
import unittest
from unittest.mock import patch

import httpx
from scripts import seed_square_sandbox as sq


class SquareSeedTests(unittest.TestCase):
    def setUp(self):
        self.items = []
        self.stock = {}
        self.history = []
        self.writes = []
        self.location = dict(id="store", country="US", currency="USD", status="ACTIVE")
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))
        self.addCleanup(self.client.close)

    def handle(self, req):
        self.assertEqual(req.url.host, "connect.squareupsandbox.com")
        path = req.url.path
        body = json.loads(req.content or b"{}")
        if path == "/v2/locations":
            data = {"locations": [self.location]}
        elif path == "/v2/catalog/list":
            data = ({"objects": self.items[6:]} if req.url.params.get("cursor")
                    else {"objects": self.items[:6], "cursor": "next"})
        elif path == "/v2/catalog/batch-upsert":
            self.writes.append(path)
            for obj in body["batches"][0]["objects"]:
                var = obj["item_data"]["variations"][0]
                self.assertTrue(var["id"].startswith("#"))
                var["id"] = var["id"][1:]
                self.items.append(obj)
            data = {}
        elif path == "/v2/inventory/counts/batch-retrieve":
            data = {"counts": [dict(catalog_object_id=k, quantity=v, location_id="store",
                                    state="IN_STOCK") for k, v in self.stock.items()]}
        elif path == "/v2/inventory/changes/batch-retrieve":
            data = {"changes": self.history}
        elif path == "/v2/inventory/changes/batch-create":
            self.writes.append(path)
            for change in body["changes"]:
                pc = change["physical_count"]
                self.assertEqual(pc["location_id"], "store")
                self.assertEqual(self.stock.get(pc["catalog_object_id"], "0"), "0")
                self.stock[pc["catalog_object_id"]] = pc["quantity"]
            data = {}
        else:
            self.fail(path)
        return httpx.Response(200, json=data)

    def run_seed(self, repair=False):
        with patch("builtins.print") as output:
            sq.seed(self.client, "store", initialize_zero=repair)
        return [c.args[0] for c in output.call_args_list]

    def test_repair_existing_zeroes_and_repeat(self):
        self.run_seed()
        self.stock = dict.fromkeys(self.stock, "0")
        with self.assertRaisesRegex(RuntimeError, "未重置"):
            self.run_seed()
        self.assertEqual(len(self.writes), 2)
        self.history = [{"type": "PHYSICAL_COUNT", "physical_count": {
            "catalog_object_id": v, "state": "IN_STOCK", "location_id": "store",
            "quantity": "0.00"}} for v in self.stock]
        self.assertIn("期初库存匹配 12/12，当前合计 483 份。", self.run_seed(True))
        self.run_seed(True)
        self.assertEqual(len(self.writes), 3)

    def test_new_catalog_returns_zero_by_default(self):
        self.stock = {"v-" + s: "0" for s in sq.MENU}
        self.assertIn("期初库存匹配 12/12，当前合计 483 份。", self.run_seed())

    def test_repair_refuses_sales(self):
        self.run_seed()
        self.stock["v-SO3-101"] = "0"
        self.history = [{"type": "ADJUSTMENT"}]
        with self.assertRaisesRegex(RuntimeError, "流水"):
            self.run_seed(True)
        self.assertEqual(len(self.writes), 2)

    def test_repair_refuses_prior_nonzero_count(self):
        self.run_seed()
        self.stock["v-SO3-101"] = "0"
        self.history = [{"type": "PHYSICAL_COUNT", "physical_count": {
            "catalog_object_id": "v-SO3-101", "state": "IN_STOCK",
            "location_id": "store", "quantity": "40"}}]
        with self.assertRaisesRegex(RuntimeError, "流水"):
            self.run_seed(True)
        self.assertEqual(len(self.writes), 2)

    def test_create_and_replay_preserves_sold_out_and_partial(self):
        self.run_seed()
        self.assertEqual(len(self.stock), 12)
        self.assertEqual(self.stock["v-SO3-101"], "40")
        self.stock.update({"v-SO3-101": "0", "v-SO3-102": "8"})
        self.run_seed()
        self.assertEqual(len(self.writes), 2)

    def test_resume(self):
        self.run_seed()
        del self.stock["v-SO3-101"]
        self.run_seed()
        self.assertEqual(self.stock["v-SO3-101"], "40")
        self.assertEqual(len(self.writes), 3)

    def test_history_blocks_reset(self):
        self.run_seed()
        self.stock.clear()
        self.history = [{"type": "ADJUSTMENT"}]
        with self.assertRaisesRegex(RuntimeError, "流水"):
            self.run_seed()
        self.assertEqual(len(self.writes), 2)

    def test_wrong_currency(self):
        self.location["currency"] = "CAD"
        with self.assertRaises(RuntimeError):
            self.run_seed()
        self.assertFalse(self.writes)

    def test_conflict(self):
        self.items.append({"item_data": {"name": "宫保鸡丁"}})
        with self.assertRaisesRegex(RuntimeError, "同名"):
            self.run_seed()
        self.assertFalse(self.writes)

    def test_wrong_location(self):
        self.location["id"] = "other"
        with self.assertRaises(RuntimeError):
            self.run_seed()
        self.assertFalse(self.writes)

    def test_reject_invalid_token(self):
        with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401))) as client:
            with self.assertRaisesRegex(RuntimeError, "401"):
                sq.seed(client, "store")

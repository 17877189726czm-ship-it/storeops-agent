import json
import tempfile
import httpx
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import square_sales as sq


class SalesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "batch.json"
        self.stock = {s: v[2] for s, v in sq.MENU.items()}
        self.data = {}
        self.posts = []
        self.pending = False
        self.wrong_total = False
        self.delay_stock = False
        for mock in [patch.object(sq, "catalog", return_value={s: s for s in sq.MENU}),
                     patch.object(sq, "counts", return_value=self.stock),
                     patch.object(sq, "request", side_effect=self.api),
                     patch("builtins.print"), patch.object(sq.time, "sleep")]:
            mock.start()
            self.addCleanup(mock.stop)

    def api(self, client, path, body=None):
        if path == "/locations":
            return {"locations": [dict(id="us", status="ACTIVE", country="US", currency="USD")]}
        if body is None:
            return self.data[path]
        self.posts.append(path)
        kind = path[1:-1]
        rid = body["idempotency_key"]
        self.assertNotIn(path + "/" + rid, self.data)
        row = dict(body.get("order", body), id=rid)
        if kind == "order":
            cents = sum(sq.MENU[x["catalog_object_id"]][1] * int(x["quantity"]) for x in row["line_items"])
            row.update(state="OPEN", total_money=sq.money(cents + int(self.wrong_total)))
        elif kind == "payment":
            self.assertEqual(row["source_id"], "cnon:card-nonce-ok")
            order = self.data["/orders/" + row["order_id"]]["order"]
            order["state"] = "COMPLETED"
            row["status"] = "COMPLETED"
            if not self.delay_stock:
                for item in order["line_items"]:
                    self.stock[item["catalog_object_id"]] -= int(item["quantity"])
        elif kind == "refund":
            row["status"] = "PENDING" if self.pending else "COMPLETED"
            if not self.pending:
                self.data["/payments/" + row["payment_id"]]["payment"]["refunded_money"] = row["amount_money"]
        self.data[path + "/" + rid] = {kind: row}
        return {kind: row}

    def batch(self, check=False):
        return sq.run(None, "us", self.path, check)

    def test_replay_and_read_only(self):
        result = self.batch()
        self.assertEqual(result["gross_cents"], 14479)
        self.assertEqual(result["refunded_cents"], 1997)
        self.assertEqual(result["net_cents"], 12482)
        self.assertEqual(result["sold"], 21)
        self.assertEqual(sum(self.stock.values()), 462)
        self.assertFalse(result["issues"])
        self.assertEqual(result, self.batch(True))
        self.assertEqual(result, self.batch())
        self.assertEqual(len(self.posts), 14)

    def test_pending_is_not_completed(self):
        self.pending = True
        self.assertEqual(self.batch()["net_cents"], 14479)
        self.assertEqual(self.batch()["pending_cents"], 1997)
        self.assertEqual(len(self.posts), 14)

    def test_partial_refund_settles_without_new_writes(self):
        self.pending = True
        self.batch()
        def settle(cents):
            for data in self.data.values():
                refund = data.get("refund")
                if refund and refund["amount_money"]["amount"] == cents:
                    refund["status"] = "COMPLETED"
                    payment = self.data["/payments/" + refund["payment_id"]]["payment"]
                    payment["refunded_money"] = refund["amount_money"]
        settle(1598)
        self.assertEqual(self.batch(True)["net_cents"], 12881)
        with patch.object(sq.time, "sleep", side_effect=lambda _: settle(399)):
            result = sq.check_refunds(None, "us", self.path, 60)
        self.assertEqual(result["net_cents"], 12482)
        self.assertFalse(result["issues"])
        self.assertEqual(len(self.posts), 14)

    def test_timeout_does_not_count_pending_as_refunded(self):
        self.pending = True
        self.batch()
        with patch.object(sq.time, "monotonic", side_effect=[0, 0, 15]):
            result = sq.check_refunds(None, "us", self.path, 15)
        self.assertEqual(result["pending_cents"], 1997)
        self.assertTrue(result["issues"])
        self.assertEqual(len(self.posts), 14)

    def test_inventory_lag(self):
        self.delay_stock = True
        self.assertEqual(len(self.batch()["issues"]), 12)
        self.assertEqual(sum(self.stock.values()), 483)

    def test_mismatch_stops_before_payment(self):
        self.wrong_total = True
        with self.assertRaises(RuntimeError):
            self.batch()
        self.assertEqual(self.posts, ["/orders"])

    def test_invalid_opening_stock(self):
        self.stock["SO3-101"] = 0
        with self.assertRaises(RuntimeError):
            self.batch()
        self.assertFalse(self.posts)

    def test_read_only_no_batch(self):
        with self.assertRaises(RuntimeError):
            self.batch(True)
        self.assertFalse(self.posts)

    def test_resume_after_first_order(self):
        def stop(client, path, body=None):
            if path == "/payments":
                raise RuntimeError("interrupt")
            return self.api(client, path, body)
        with patch.object(sq, "request", side_effect=stop), self.assertRaises(RuntimeError):
            self.batch()
        self.assertFalse(self.batch()["issues"])
        self.assertEqual(len(self.posts), 14)


class RetryTests(unittest.TestCase):
    @patch.object(sq.time, "sleep")
    def test_timeout_after_server_accepted_request(self, sleep):
        attempts = []
        def handler(req):
            self.assertEqual(req.url.host, "connect.squareupsandbox.com")
            attempts.append(json.loads(req.content))
            if len(attempts) == 1:
                raise httpx.ReadTimeout("response lost", request=req)
            return httpx.Response(200, json={"payment": {"id": "ok"}})
        payload = {"idempotency_key": sq.key(["us", "order1/payment"]),
                   "source_id": "cnon:card-nonce-ok", "amount_money": sq.money(2096)}
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            self.assertEqual(sq.request(client, "/payments", payload)["payment"]["id"], "ok")
        self.assertEqual(attempts, [payload, payload])

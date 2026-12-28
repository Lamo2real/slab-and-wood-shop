"""Money: one plank is sold once, a code is used once, and every krona at Stripe has an order. Pretend Stripe, pretend table."""
import contextlib
import hashlib
import hmac
import io
import json
import re
import secrets
import shutil
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from fnmatch import fnmatchcase
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qsl

from botocore.exceptions import ClientError

from dev.boot import boot, fresh
from slab import jobs, js, mail, market, orders, shop, stripe
from slab.check import Bad
from slab.orders import CANCELLED, WAITING
from slab.store import Busy, delete, job, key, put, update
from slab.wire import Query

LIVE, LIVE2, TEST = "rk_live_" + "pretend01", "rk_live_" + "pretend02", "rk_test_" + "pretend03"
S = ("SETTING", "stripe")


class FakeStripe(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.guard = threading.Lock()
        self.clear()
        threading.Thread(target=self.serve_forever, args=(.05,), daemon=True).start()

    def clear(self):
        self.pages, self.idem, self.hooks, self.calls, self.fail, self.before = {}, {}, {}, [], {}, None
        self.revoked, self.refunds, self.refund_status, self.lose = set(), {}, "succeeded", 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do(self):
        f, body = self.server, self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
        b, path = dict(parse_qsl(body, keep_blank_values=True)), self.path.removeprefix("/v1/")
        name = f"{self.command} {path}"
        if f.before:
            f.before(name)
        with f.guard:
            f.calls.append((name, b, dict(self.headers)))
            code, out = self.answer(f, name, path.split("/"), b)
        if code == 0:  # the line goes dead
            return self.connection.close()
        data = out if isinstance(out, bytes) else json.dumps(out).encode()
        self.send_response(code)
        if code == 302:
            self.send_header("Location", "/v1/checkout/sessions")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    do_GET = do_POST = do_DELETE = do

    def refunds(self, f, b):
        if self.command == "GET":
            pi = self.path.split("payment_intent=")[1].split("&")[0]
            return 200, {"data": [r for r in f.refunds.values() if r["payment_intent"] == pi]}
        page = next((s for s in f.pages.values() if s.get("payment_intent") == b["payment_intent"]), None)
        if not page:
            return 404, {"error": {"code": "resource_missing", "message": "No such payment_intent"}}
        i = self.headers["idempotency-key"]
        if i not in f.idem:
            gone = sum(r["amount"] for r in f.refunds.values() if r["payment_intent"] == b["payment_intent"] and r["status"] != "failed")
            if gone + int(b["amount"]) > page["amount_total"]:
                return 400, {"error": {"code": "charge_already_refunded", "message": "already refunded"}}
            id = f"re_{len(f.refunds) + 1}"
            f.idem[i] = f.refunds[id] = {"id": id, "amount": int(b["amount"]), "status": f.refund_status, "payment_intent": b["payment_intent"],
                                         "metadata": {"refund": b["metadata[refund]"]}}
        if f.lose:                                      # done, but the answer never arrives
            f.lose -= 1
            return 0, None
        return 200, f.idem[i]

    def answer(self, f, name, parts, b):
        for start, (code, out) in f.fail.items():
            if name.startswith(start):
                return code, out
        if self.headers["authorization"].removeprefix("Bearer ") not in {LIVE, LIVE2, TEST} - f.revoked:
            return 401, {"error": {"message": "bad key"}}
        if parts[0] == "webhook_endpoints":
            if self.command == "DELETE":
                return 200, f.hooks.pop(parts[1], {})
            h = {"id": "we_" + secrets.token_hex(4), "secret": "pretend-hook"}
            f.hooks[h["id"]] = h
            return 200, h
        if parts[0].startswith("refunds"):
            return self.refunds(f, b)
        if len(parts) == 2 and self.command == "POST":
            i = self.headers["idempotency-key"]
            if i not in f.idem:
                id = f"cs_{len(f.idem) + 1}"
                f.idem[i] = f.pages[id] = {
                    "id": id, "url": "https://checkout.example.test/" + id, "status": "open", "payment_status": "unpaid",
                    "amount_total": int(b["line_items[0][price_data][unit_amount]"]), "currency": "sek",
                    "client_reference_id": b["client_reference_id"], "payment_intent": "pi_" + id}
            return 200, f.idem[i]
        if parts[1].startswith("sessions?payment_intent="):
            return 200, {"data": [s for s in f.pages.values() if s.get("payment_intent") == parts[1].split("=")[1]]}
        s = f.pages[parts[2]]
        if len(parts) == 4:
            if s["status"] != "open":
                return 400, {"error": {"message": "not open"}}
            s["status"] = "expired"
        return 200, s


class Money(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = FakeStripe()

    @classmethod
    def tearDownClass(cls):
        cls.fake.shutdown()
        cls.fake.server_close()

    def setUp(self):
        self.fake.clear()
        self.dir = tempfile.mkdtemp(prefix="slab-money-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.out = io.StringIO()
        quiet = contextlib.redirect_stdout(self.out)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.time, base = 0, boot({"DATA_DIR": self.dir, "STRIPE_API": f"http://127.0.0.1:{self.fake.server_port}"})
        self.x = replace(base, now=lambda: time.time_ns() // 1_000_000 + self.time, memo={}, deadline=time.monotonic() + 50)
        self.p = next(p for p in self.x.store.query("PRODUCT") if p["slug"] == "bookmatch-ek")
        self.stock(1)

    # ---------- helpers ----------
    def ctx(self): return fresh(self.x, 50)
    def product(self): return self.x.store.get("PRODUCT", key(self.p["id"]))
    def setting(self): return self.x.store.get(*S)
    def buyers(self, email="kund@example.test"): return (self.x.store.get("BUYER#" + email) or {"n": 0})["n"]
    def logged(self, event): return f'"event": "{event}"' in self.out.getvalue()
    def calls(self, start): return [c for c in self.fake.calls if c[0].startswith(start)]

    def stock(self, n):
        self.x.store.write(update("PRODUCT", key(self.p["id"]), "SET #stock = :n", n=n))
        self.p = self.product()

    def live(self, mode="live"):
        stripe.connect(self.x, LIVE if mode == "live" else TEST)
        self.fake.calls.clear()

    def code(self, code="VINTER", dpk="DISCOUNT", **over):
        id = self.x.store.next_id("discount")
        d = {"id": id, "code": code, "kind": "percent", "value": 10, "starts": "2020-01-01", "ends": None, "max_uses": 1,
             "used": 0, "first_order": 0, "active": 1, "subscriber_id": None, "version": 1, **over}
        self.x.store.write(put(dpk, key(id), d))
        self.x.store.write(put("CODE#" + code, "-", {"id": id, "dpk": dpk}))
        return lambda: self.x.store.get(dpk, key(id))

    def order(self, x, code="", **over):
        """What shop.py builds from the page the customer saw."""
        q, s, id = market.quote(x, self.p, code, "Kund@example.test"), x.conf("stripe"), x.store.next_id("order")
        d = q.get("d") or {}
        return {"id": id, "ref": f"NS-{id:08X}", "kind": "order", "created": js.iso(x.now()), "product_id": self.p["id"],
                "product_name": self.p["name"], "wood": self.p["wood"], "category": self.p["category"],
                "amount": q["total"], "rea": 0, "discount": q["off"], "discount_code": code if q["off"] else "",
                "discount_id": d.get("id"), "dpk": d.get("dpk", ""), "store": "Stockholm", "pay": "Stripe",
                "name": "Åsa Kund", "phone": "070", "email": "Kund@example.test",
                "status": WAITING if s["key"] else "Ny", "test": 0 if s["mode"] == "live" else 1, "token": "hemlig" + str(id),
                "expires": x.now() // 1000 + 1860, "base": x.cfg.shop_url, **over}

    def buy(self, code="", rev=None, **over):
        x = self.ctx()
        o = self.order(x, code, **over)
        got = orders.reserve(x, o, self.p, code, x.conf("stripe")["rev"] if rev is None else rev)
        return got, orders.by_ref(x, o["ref"])

    def paid(self, code="", **over):
        got, o = self.buy(code, **over)
        self.assertEqual(got, "ok")
        self.fake.pages[stripe.pay_page(self.ctx(), o)["id"]].update(status="complete", payment_status="paid")
        o = stripe.settle(self.ctx(), orders.by_ref(self.x, o["ref"]))
        self.assertEqual((o["status"], o["paid"]), ("Ny", 1))
        return o

    def many(self, n, fn):
        """n people at once. Nobody writes before everyone has read, otherwise the pretend table is so quick that they take turns."""
        gate, been, send = threading.Barrier(n), threading.local(), self.x.store._transact

        def wait_first(ops):
            if not getattr(been, "here", False):
                been.here = True
                gate.wait(20)
            return send(ops)
        with mock.patch.object(self.x.store, "_transact", wait_first), ThreadPoolExecutor(n) as pool:
            return [f.result() for f in [pool.submit(fn) for _ in range(n)]]

    # ---------- reserve ----------
    def test_last_plank_is_sold_once(self):
        self.live()
        got = self.many(12, self.buy)
        self.assertEqual(sorted(g for g, _ in got), ["ok"] + ["sold"] * 11)
        self.assertEqual((self.product()["stock"], self.product()["version"]), (0, self.p["version"] + 1))
        self.assertEqual([len(self.x.store.query(k)) for k in ("ORDER", "PENDING")], [1, 1])
        self.assertEqual(self.buyers(), 1)

    def test_one_use_code_is_used_once(self):
        self.live(), self.stock(20)
        d = self.code()
        pages = [self.ctx() for _ in range(8)]
        ready = [(x, self.order(x, "VINTER")) for x in pages]  # everyone has seen the lower price
        got = self.many(8, lambda: (lambda t: orders.reserve(*t, self.p, "VINTER", 1))(ready.pop()))
        self.assertEqual(sorted(got), ["changed"] * 7 + ["ok"])
        self.assertEqual((d()["used"], self.product()["stock"]), (1, 19))

    def test_first_order_code(self):
        self.live(), self.stock(20)
        self.code("HEJ", "PCODE", first_order=1, max_uses=None)
        ready = [(x, self.order(x, "HEJ")) for x in (self.ctx() for _ in range(6))]
        got = self.many(6, lambda: (lambda t: orders.reserve(*t, self.p, "HEJ", 1))(ready.pop()))
        self.assertEqual(sorted(got), ["changed"] * 5 + ["ok"])
        o = orders.by_id(self.x, self.x.store.query("PENDING")[0]["id"])
        orders.release(self.x, o)
        self.assertEqual(self.buyers(), 0)  # a cancelled order does not count, so the code works again
        self.assertEqual(self.buy("HEJ")[0], "ok")

    def test_test_orders_touch_nothing(self):
        self.live("test")
        d, before = self.code(), self.product()
        got, o = self.buy("VINTER")
        self.assertEqual((got, o["test"], d()["used"], self.product(), self.buyers()), ("ok", 1, 0, before, 0))
        self.assertEqual(orders.release(self.x, o)["status"], CANCELLED)
        self.assertEqual((d()["used"], self.product()), (0, before))
        self.stock(0)
        self.assertEqual(self.buy()[0], "sold")

    def test_without_stripe(self):
        got, o = self.buy()
        self.assertEqual((got, o["status"], o["test"], orders.pending(self.x)), ("ok", "Ny", 1, []))

    def test_every_answer(self):
        self.live()
        x, no = self.ctx(), self.product()
        o = self.order(x)
        ask = lambda **k: orders.reserve(self.ctx(), {**o, **k}, self.p, "", 1)
        self.assertEqual(orders.reserve(x, o, self.p, "", 0), "locked")
        self.x.store.write(update(*S, "SET #lock_until = :t", t=self.x.now() + 9000))
        self.assertEqual(ask(), "locked")
        self.x.store.write(update(*S, "SET #lock_until = :t", t=0))
        self.assertEqual(ask(amount=o["amount"] - 1), "changed")
        self.assertEqual(ask(discount_id=5), "changed")
        for field, bad in (("price", 1), ("published", 0), ("buy_online", 0), ("stock", 0)):
            self.x.store.write(update("PRODUCT", key(no["id"]), f"SET #{field} = :v", v=bad))
            self.assertEqual(ask(), "sold", field)
            self.x.store.write(update("PRODUCT", key(no["id"]), f"SET #{field} = :v", v=no[field]))
        self.assertEqual((self.product(), self.x.store.query("ORDER"), self.buyers()), (no, [], 0))
        self.assertEqual(ask(), "ok")
        self.assertEqual(ask(), "ok")  # the same order once more, after a lost answer
        self.assertEqual(ask(id=999), "locked")  # another order with the same number is never overwritten
        self.assertEqual((self.product()["stock"], len(self.x.store.query("ORDER"))), (0, 1))
        self.x.store.write(delete("PRODUCT", key(no["id"])))
        self.assertEqual(ask(id=5, ref="NS-5"), "sold")

    def test_sale_price_is_read_fresh(self):
        self.live()
        x = self.ctx()
        x.rows("SALE")  # remembered by the page
        self.x.store.write(put("SALE", key(1), {"id": 1, "everything": 1, "products": "[]", "kind": "percent", "value": 10,
                                                "starts": "2020-01-01", "ends": None, "active": 1, "version": 1}))
        o = self.order(self.ctx())
        self.assertEqual(o["amount"], self.p["price"] - self.p["price"] // 10)
        self.assertEqual(orders.reserve(x, {**o, "amount": self.p["price"]}, self.p, "", 1), "changed")
        self.assertEqual(orders.reserve(x, o, self.p, "", 1), "ok")

    # ---------- payment ----------
    def test_paid(self):
        self.live()
        d = self.code()
        got, o = self.buy("VINTER")
        s = stripe.pay_page(self.ctx(), o)
        o = orders.by_ref(self.x, o["ref"])
        self.assertEqual((s["amount_total"], o["session"], orders.by_session(self.x, s["id"])), (o["amount"] * 100, s["id"], o))
        name, body, head = self.calls("POST")[0]
        self.assertEqual({k.lower(): v for k, v in head.items()}["idempotency-key"], "order-" + o["ref"])
        self.assertEqual(body["success_url"], f"http://localhost:4180/tack?o={o['ref']}&t={o['token']}")
        self.assertEqual(body["line_items[0][price_data][product_data][description]"], "Hämtas i Stockholm")
        self.assertEqual(stripe.settle(self.ctx(), o)["status"], WAITING)  # coming back is no proof of payment
        self.fake.pages[s["id"]].update(status="complete", payment_status="paid")
        got = self.many(6, lambda: stripe.settle(self.ctx(), o))
        self.assertEqual({(g["status"], g["paid"]) for g in got}, {("Ny", 1)})
        self.assertEqual(stripe.abandon(self.ctx(), o)["paid"], 1)  # paid just before pressing "back"
        self.assertEqual((self.product()["stock"], d()["used"], self.buyers(), orders.pending(self.x)), (0, 1, 1, []))
        self.assertFalse(self.logged("paid_without_order"))

    def outbox(self): return sorted(f.read_text("utf-8") for f in Path(self.dir, "outbox").glob("*.txt"))

    def test_mails_about_a_paid_order_go_out_once(self):
        self.live()
        _, o = self.buy()
        s = stripe.pay_page(self.ctx(), o)
        o = orders.by_ref(self.x, o["ref"])
        self.assertEqual(stripe.settle(self.ctx(), o)["status"], WAITING)
        self.assertEqual((self.outbox(), self.x.store.query("JOB")), ([], []))
        self.fake.pages[s["id"]].update(status="complete", payment_status="paid")
        self.many(6, lambda: stripe.settle(self.ctx(), o))
        jobs.run(self.ctx(), {"job": "kick"})
        shop_mail, mine = sorted(self.outbox(), key=lambda t: "Kund@example.test" in t)     # exactly two
        self.assertTrue(mine.startswith("Till: Kund@example.test\nÄmne: Din beställning " + o["ref"]))
        address = next(s["address"] for s in self.x.store.query("STORE") if s["name"] == "Stockholm")
        for part in (o["ref"], self.p["name"], js.thousands(o["amount"], "\u00a0") + "\u00a0kr", "Stockholm, " + address,
                     "Vänta tills dess med att åka till butiken.", "14 dagars ångerrätt"):
            self.assertIn(part, mine)
        self.assertTrue(shop_mail.startswith("Till: test@localhost\nÄmne: Ny beställning: "))
        self.assertIn(f"{self.x.cfg.admin_url}/#/orders/{o['id']}", shop_mail)
        for private in ("Åsa", "Kund@", "070\n"):
            self.assertNotIn(private, shop_mail)

    def test_no_mail_for_a_test_order_or_a_cancelled_one(self):
        self.live("test")
        self.paid()
        jobs.run(self.ctx(), {"job": "kick"})
        self.assertEqual((self.outbox(), self.x.store.query("JOB")), ([], []))
        self.live()
        with mock.patch.object(self.x, "kick"):
            o = self.paid()
        self.x.store.write(update("ORDER", key(o["id"]), "SET #status = :s", s=CANCELLED))
        jobs.run(self.ctx(), {"job": "kick"})
        self.assertEqual((self.outbox(), self.x.store.query("JOB")), ([], []))

    def test_order_mails_wait_for_the_mailbox_and_go_first(self):
        self.live()
        x = replace(self.ctx(), kick=lambda: None)
        x.store.write(job(x.now(), "forgot", email="a@example.test"))
        orders.question(x, {"created": js.iso(x.now()), "ref": "NS-1", "name": "Åsa", "email": "a@example.test", "message": "Hemligt"})
        order = []
        with mock.patch.object(jobs, "_send", lambda x, j: order.append(j["kind"])):
            jobs.run(self.ctx(), {"job": "kick"})
        self.assertEqual(order, ["question_shop", "forgot"])
        for j in x.store.query("JOB"):
            x.store.write(update("JOB", j["id"], "SET #state = :new", new="new"))
        away = replace(self.ctx(), cfg=replace(self.x.cfg, secure=True))
        jobs.run(away, {"job": "kick"})
        left, = x.store.query("JOB")
        ttl = [i["ttl"] for page in x.store._pages("JOB", None, None) for i in page["Items"]][0]
        self.assertEqual((left["kind"], int(ttl["N"]) - left["created"] // 1000), ("question_shop", 14 * 86400))
        jobs.run(self.ctx(), {"job": "kick"})
        mail, = self.outbox()
        self.assertTrue(mail.startswith("Till: test@localhost\nÄmne: Ny fråga från en kund\n"))
        self.assertNotIn("Hemligt", mail)

    def test_order_mails_survive_a_long_mail_failure(self):
        self.live()
        with mock.patch.object(self.x, "kick"):
            o = self.paid()
        real, tried, now, late = mail.send, [], self.x.now(), []

        def down(x, to, *a, **k):
            tried.append(to)
            if len(tried) <= 10:        # five times for each of the two mails
                raise mail.MailError("Mejlservern svarade 535")
            real(x, to, *a, **k)
        with mock.patch.object(mail, "send", down), mock.patch.object(jobs, "log", lambda level, event, **k: late.append((level, event))):
            for minutes in (0, 1, 2, 6, 14, 30, 61, 62, 63, 200):
                t = now + minutes * 60_000 + 5000
                jobs.send_mails(replace(self.ctx(), now=lambda t=t: t), time.monotonic() + 50)
        self.assertEqual((len(tried), len(self.outbox()), self.x.store.query("JOB")), (12, 2, []))
        self.assertTrue(any(o["ref"] in t for t in self.outbox()))
        self.assertEqual([e for e in late if e[0] == "ERROR"], [("ERROR", "mail_late")] * 2)

    def test_an_order_mail_ends_after_14_days_and_never_goes_twice(self):
        x = replace(self.ctx(), kick=lambda: None)
        for error, days, left in ((mail.MailError("nej"), 13, 1), (mail.MailError("nej"), 15, 0),
                                  (mail.MailError("Mejlservern svarar inte", True), 0, 0)):
            x.store.write(job(x.now() - days * 86_400_000, "order_shop", 14, order=1))
            j, = x.store.query("JOB")
            with mock.patch.object(market, "send_job", side_effect=error):
                jobs._send(x, {**j, "tries": 400 if days else 0})
            rows = x.store.query("JOB")
            self.assertEqual(len(rows), left, (error, days))
            for r in rows:
                self.assertEqual(r["next"] // 60_000 - x.now() // 60_000, 60)
                x.store.write(delete("JOB", r["id"]))

    def test_release_gives_back_once(self):
        self.live()
        d = self.code()
        _, o = self.buy("VINTER")
        self.assertEqual({r["status"] for r in self.many(8, lambda: orders.release(self.ctx(), o))}, {CANCELLED})
        self.assertEqual((self.product()["stock"], d()["used"], self.buyers(), orders.pending(self.x)), (1, 0, 0, []))
        self.assertEqual(orders.mark_paid(self.x, o)["status"], CANCELLED)

    def test_release_after_product_and_code_are_deleted(self):
        self.live()
        d = self.code()
        _, o = self.buy("VINTER")
        self.x.store.write(delete("PRODUCT", key(self.p["id"])))
        self.x.store.write(delete("DISCOUNT", key(d()["id"])))
        self.assertEqual(orders.release(self.x, o)["status"], CANCELLED)
        self.assertIsNone(self.product())
        self.assertRaises(Bad, orders.set_status, self.x, o["id"], "Ny")

    def test_mismatch_is_never_paid(self):
        self.live()
        _, o = self.buy()
        s = self.fake.pages[stripe.pay_page(self.ctx(), o)["id"]]
        for wrong in ({"amount_total": 1}, {"currency": "eur"}, {"client_reference_id": "NS-X"}):
            keep = dict(s)
            s.update(status="complete", payment_status="paid", **wrong)
            self.assertRaises(RuntimeError, stripe.settle, self.ctx(), orders.by_ref(self.x, o["ref"]))
            s.update(keep)
        self.assertTrue(self.logged("payment_mismatch"))
        self.assertEqual(orders.by_ref(self.x, o["ref"])["status"], WAITING)

    def test_unclear_answers_keep_the_order(self):
        self.live()
        _, o = self.buy()
        for code, out in ((409, {}), (429, {}), (401, {}), (403, {}), (500, {}), (200, b"<html>"), (302, {}), (0, {})):
            self.fake.fail = {"POST checkout": (code, out)}
            self.assertRaises(stripe.StripeError, stripe.settle, self.ctx(), o)
            self.assertEqual((orders.by_ref(self.x, o["ref"])["status"], self.product()["stock"]), (WAITING, 0), code)
        self.assertEqual(len(self.calls("GET")), 0)  # no redirect was followed
        self.fake.fail = {"POST checkout": (400, {"error": {"message": "nej"}})}
        with self.assertRaisesRegex(stripe.StripeError, "Stripe säger: nej"):
            stripe.pay_page(self.ctx(), o)
        self.assertEqual(stripe.settle(self.ctx(), o)["status"], CANCELLED)
        self.assertEqual(self.product()["stock"], 1)

    def test_stored_500_ends_when_the_page_would_have(self):
        self.live()
        _, o = self.buy()
        self.fake.fail = {"POST checkout": (500, {"error": {"message": "down"}})}  # Stripe repeats it for the same key
        self.assertRaises(stripe.StripeError, stripe.settle, self.ctx(), o)
        self.time = (1860 + 62) * 1000
        n = len(self.fake.calls)
        self.assertEqual(stripe.settle(self.ctx(), o)["status"], CANCELLED)
        self.assertEqual((self.product()["stock"], len(self.fake.calls)), (1, n))

    def test_a_page_we_cannot_remember_is_closed(self):
        self.live()
        _, o = self.buy()
        orders.release(self.x, o)
        self.assertRaises(stripe.StripeError, stripe.pay_page, self.ctx(), o)
        self.assertEqual(self.fake.idem["order-" + o["ref"]]["status"], "expired")

    def test_lost_session_is_found_again(self):
        self.live()
        _, o = self.buy()
        with mock.patch.object(orders, "save_session", side_effect=Busy):
            self.assertRaises(stripe.StripeError, stripe.pay_page, self.ctx(), o)
        s = stripe.pay_page(self.ctx(), o)
        self.assertEqual((s["id"], s["status"], len(self.fake.pages)), (orders.by_ref(self.x, o["ref"])["session"], "open", 2))

    def test_old_view_cannot_release_a_newer_page(self):
        self.live()
        _, old = self.buy()
        stripe.pay_page(self.ctx(), old)
        self.assertEqual(orders.release(self.x, old)["status"], WAITING)
        self.assertEqual(self.product()["stock"], 0)

    def test_abandon(self):
        self.live()
        _, o = self.buy()
        stripe.pay_page(self.ctx(), o)
        o = orders.by_ref(self.x, o["ref"])
        self.assertEqual(stripe.abandon(self.ctx(), o)["status"], CANCELLED)
        self.assertEqual((self.product()["stock"], self.fake.pages[o["session"]]["status"]), (1, "expired"))
        self.assertIsNone(stripe.abandon(self.ctx(), None))

    def test_token(self):
        self.live()
        _, o = self.buy()
        self.assertEqual(orders.by_token(self.x, o["ref"], o["token"])["id"], o["id"])
        for ref, t in ((o["ref"], "x"), (o["ref"], None), (o["ref"], ""), (None, o["token"]), ("y" * 9000, "x"), ("NS-0", "")):
            self.assertIsNone(orders.by_token(self.x, ref, t))

    # ---------- webhook and sweep ----------
    def hook(self, body, secret="pretend-hook", age=0, raw=None):
        raw = raw or json.dumps(body).encode()
        t = str(self.x.now() // 1000 - age)
        sig = hmac.new(secret.encode(), t.encode() + b"." + raw, hashlib.sha256).hexdigest()
        return stripe.webhook(self.ctx(), raw, f"t={t},v1=00,v1={sig}")

    def test_webhook(self):
        self.x.cfg = replace(self.x.cfg, secure=True)
        self.assertEqual(self.hook({}), 400)  # nothing connected
        self.live()
        self.assertEqual(self.setting()["hook_id"], list(self.fake.hooks)[0])
        _, o = self.buy()
        s = self.fake.pages[stripe.pay_page(self.ctx(), o)["id"]]
        e = {"type": "checkout.session.completed", "data": {"object": {"id": s["id"], "payment_status": "paid"}}}
        self.assertEqual(self.hook(e), 200)
        self.assertEqual(orders.by_ref(self.x, o["ref"])["status"], WAITING)  # the event alone is no proof
        s.update(status="complete", payment_status="paid")
        for bad in ({"secret": "x"}, {"age": 400}, {"age": -400}):
            self.assertEqual(self.hook(e, **bad), 400)
        for header in (None, "", "t=1", "t=,v1=", "v1=å", "t=nan,v1=x"):
            self.assertEqual(stripe.webhook(self.ctx(), b"{}", header), 400)
        self.assertEqual(orders.by_ref(self.x, o["ref"])["status"], WAITING)
        self.assertEqual((self.hook(e), self.hook(e)), (200, 200))
        self.assertEqual(orders.by_ref(self.x, o["ref"])["paid"], 1)
        self.assertEqual([self.hook(b) for b in ({}, {"data": None}, {"data": {"object": {"id": "cs_x"}}})], [200] * 3)

    def test_failed_payment_event_releases(self):
        self.x.cfg = replace(self.x.cfg, secure=True)
        self.live()
        _, o = self.buy()
        s = stripe.pay_page(self.ctx(), o)
        self.fake.pages[s["id"]]["status"] = "complete"
        self.hook({"type": "checkout.session.async_payment_failed", "data": {"object": {"id": s["id"]}}})
        self.assertEqual((orders.by_ref(self.x, o["ref"])["status"], self.product()["stock"]), (CANCELLED, 1))

    def test_sweep(self):
        stripe.sweep(self.ctx(), 5)  # not connected: nothing happens
        self.live(), self.stock(3)
        a, b, c = (self.buy()[1] for _ in range(3))
        for o, how in ((a, {"status": "complete", "payment_status": "paid"}), (b, {"status": "expired"})):
            self.fake.pages[stripe.pay_page(self.ctx(), o)["id"]].update(how)
        stripe.pay_page(self.ctx(), c)
        stripe.sweep(self.ctx(), 5)
        self.assertEqual(len(orders.pending(self.x)), 3)  # too young
        self.time = 121_000
        stripe.sweep(self.ctx(), 0)
        self.assertEqual(len(orders.pending(self.x)), 3)  # no time left
        stripe.sweep(self.ctx(), 5)
        self.assertEqual([orders.by_ref(self.x, o["ref"])["status"] for o in (a, b, c)], ["Ny", CANCELLED, WAITING])
        self.assertFalse(self.logged("pending_old"))
        self.time, self.fake.fail = 3_700_000, {"GET": (0, {})}
        self.assertRaises(stripe.StripeError, stripe.sweep, self.ctx(), 5)
        self.assertTrue(self.logged("pending_old"))

    # ---------- connecting ----------
    def test_wrong_keys(self):
        for k, text in ((None, "ser inte ut"), ("pk_" + "live_x", "publika"), ("sk_" + "live_x", "full tillgång"), ("hej", "ser inte ut"),
                        ("rk_live_" + "å" * 9, "ser inte ut"), ("rk_live_" + "wrongwrong", "känner inte igen")):
            with self.assertRaisesRegex(stripe.StripeError, text):
                stripe.connect(self.ctx(), k)
        self.assertEqual((self.setting()["key"], self.setting()["lock_until"], self.setting()["rev"]), ("", 0, 0))
        self.x.cfg = replace(self.x.cfg, secure=True)
        with self.assertRaisesRegex(stripe.StripeError, "testnyckel"):
            stripe.connect(self.ctx(), TEST)

    def test_connect_replaces_and_disconnects(self):
        self.x.cfg = replace(self.x.cfg, secure=True)
        self.live()
        first, was = list(self.fake.hooks), self.setting()
        self.assertNotIn(LIVE, json.dumps(was))
        with mock.patch.object(self.x.vault, "drop") as drop:
            stripe.connect(self.x, f" {LIVE2} ")
            self.assertEqual([c.args[0] for c in drop.call_args_list], [was["key"], was["hook_secret"]])
        now = self.setting()
        self.assertEqual((now["rev"], now["last4"], self.x.vault.open(now["key"])), (2, LIVE2[-4:], LIVE2))
        self.assertEqual(len(self.fake.hooks), 1)
        self.assertNotEqual(list(self.fake.hooks), first)
        stripe.set_open(self.x, True)
        stripe.disconnect(self.x)
        s = self.setting()
        self.assertEqual((s["key"], s["hook_secret"], s["closed"], s["rev"], self.fake.hooks), ("", "", 1, 3, {}))
        self.assertFalse(stripe.connected(self.x) or stripe.live(self.x) or stripe.site_open(self.x))  # disconnecting closes the shop

    def test_nobody_connects_while_a_customer_pays(self):
        self.live()
        _, o = self.buy()
        for fn in (lambda: stripe.connect(self.ctx(), LIVE2), lambda: stripe.disconnect(self.ctx())):
            with self.assertRaisesRegex(stripe.StripeError, "betalar just nu"):
                fn()
        self.assertEqual((self.setting()["rev"], self.setting()["lock_until"], self.fake.calls), (1, 0, []))

    def test_a_new_key_saves_the_orders_of_a_revoked_one(self):
        self.live(), self.stock(2)
        a, b = (self.buy()[1] for _ in range(2))
        pages = [self.fake.pages[stripe.pay_page(self.ctx(), o)["id"]] for o in (a, b)]

        def refused(key=LIVE2):
            with self.assertRaisesRegex(stripe.StripeError, "betalar just nu"):
                stripe.connect(self.ctx(), key)
        self.fake.revoked = {LIVE}
        refused()  # a customer may still be on the payment page
        self.time, self.fake.revoked = 1_861_000, set()
        refused()  # the old key still works
        self.fake.revoked = {LIVE}
        refused(LIVE)
        self.fake.fail = {"GET checkout/sessions/" + pages[1]["id"]: (404, {})}
        refused()  # a key for another account cannot see the payments
        self.fake.fail = {}
        with self.assertRaisesRegex(stripe.StripeError, "betalar just nu"):
            stripe.disconnect(self.ctx())
        self.assertEqual((self.setting()["rev"], self.setting()["lock_until"]), (1, 0))
        stripe.connect(self.ctx(), LIVE2)
        self.assertEqual(self.setting()["last4"], LIVE2[-4:])
        pages[0].update(status="complete", payment_status="paid")
        pages[1].update(status="expired")
        stripe.sweep(self.ctx(), 5)
        self.assertEqual([orders.by_ref(self.x, o["ref"])["status"] for o in (a, b)], ["Ny", CANCELLED])
        self.assertEqual((self.product()["stock"], orders.pending(self.x)), (1, []))

    def test_a_revoked_key_and_an_order_without_a_page(self):
        self.live()
        self.buy()
        self.fake.revoked = {LIVE}
        with self.assertRaisesRegex(stripe.StripeError, "betalar just nu"):
            stripe.connect(self.ctx(), LIVE2)

    # ---------- the checkout page ----------
    def checkout(self, **over):
        x = self.ctx()
        form = {"pris": self.p["price"], "butik": "Stockholm", "namn": "Åsa", "telefon": "070", "ort": "Umeå", "epost": "kund@example.test", **over}
        return shop.shop_post(x, "/kassa/" + self.p["slug"], Query(js.form(form.items())))

    def lose_the_first_answer(self, after=None):
        """Stripe makes the page, but the shop never hears of it."""
        real, seen = stripe._call, []

        def call(x, method, path, *a, **k):
            got = real(x, method, path, *a, **k)
            if method == "POST" and path == "checkout/sessions" and not seen:
                seen.append(1)
                raise stripe.StripeError(stripe.DOWN)
            if method == "GET" and after:
                raise after
            return got
        p = mock.patch.object(stripe, "_call", call)
        p.start()
        self.addCleanup(p.stop)

    def test_lost_answer_still_leads_to_the_payment_page(self):
        self.live()
        self.lose_the_first_answer()
        r = self.checkout()
        self.assertEqual((r.code, r.to), (303, list(self.fake.pages.values())[-1]["url"]))
        self.assertEqual(len(orders.pending(self.x)), 1)

    def test_lost_answer_twice_gives_the_plank_back(self):
        self.live()
        real = stripe.settle
        self.lose_the_first_answer()

        def settle(x, o):  # the page is found, but Stripe goes away before its address is read
            o = real(x, o)
            self.fake.fail = {"GET": (500, {})} if o["status"] == WAITING else {}
            return o
        expire = lambda name: name.endswith("/expire") and self.fake.fail.clear()
        self.fake.before = expire
        with mock.patch.object(stripe, "settle", settle):
            self.assertEqual(self.checkout().code, 502)
        self.assertEqual((self.product()["stock"], orders.pending(self.x)), (1, []))

    def test_one_address_cannot_hold_every_plank(self):
        self.live(), self.stock(9)
        codes = [self.checkout(epost=e).code for e in ["kund@example.test"] * 3 + ["KUND@example.test", "annan@example.test"]]
        self.assertEqual(codes, [303] * 3 + [429, 303])
        self.assertEqual(self.product()["stock"], 5)
        self.fake.pages[orders.by_id(self.x, orders.pending(self.x)[0]["id"])["session"]].update(status="complete", payment_status="paid")
        self.time = 121_000
        stripe.sweep(self.ctx(), 5)
        self.assertEqual(self.checkout().code, 303)  # one is paid, so there is room for a new one

    def test_the_shops_rights_cover_its_own_limits_only(self):
        iam = (Path(__file__).resolve().parents[2] / "infra/iam.tf").read_text("utf-8")
        allowed = re.findall(r'"(RATE#[^"]*)"', iam.split("shop_both = [")[1].split("]")[0])
        with mock.patch.object(self.x.store, "allow", return_value=True) as allow:
            self.checkout()  # without Stripe
            self.live()
            self.checkout()
            shop.shop_post(self.ctx(), "/fraga", Query(js.form({"namn": "A", "epost": "a@b.se", "meddelande": "Hej"}.items())))
            shop.shop_post(self.ctx(), "/nyhetsbrev", Query("epost=a@b.se"))
            self.x.store.write(update("PRODUCT", key(self.p["id"]), "SET #stock = :z, #soon = :one", z=0, one=1))
            shop.shop_post(self.ctx(), "/bevaka", Query(f"produkt={self.p['id']}&epost=a@b.se"))
        used = ["RATE#" + c.args[0] for c in allow.call_args_list]
        self.assertEqual(len(used), 8)
        for k in used:
            self.assertTrue(any(fnmatchcase(k, a) for a in allowed), k)
        for k in ("RATE#u1", "RATE#nadmin", "RATE#pw1", "RATE#fa@b.se", "RATE#f*"):  # the admin app's
            self.assertFalse(any(fnmatchcase(k, a) for a in allowed), k)

    # ---------- the customer comes back ----------
    ME = "m" * 32

    def back(self, kop=ME, path=None, kod=""): return shop.shop_get(self.ctx(), path or "/kassa/" + self.p["slug"], Query(), kod, kop)

    def press(self, kop=ME, **over):
        form = {"pris": self.p["price"], "butik": "Stockholm", "namn": "Åsa", "telefon": "070", "ort": "Umeå", "epost": "kund@example.test", **over}
        return shop.shop_post(self.ctx(), "/kassa/" + self.p["slug"], Query(js.form(form.items())), kop)

    def waiting(self): return [orders.by_id(self.x, w["id"]) for w in orders.pending(self.x)]
    def pay(self): list(self.fake.pages.values())[-1].update(status="complete", payment_status="paid")

    def test_back_and_pay_again_gives_the_same_payment_page(self):
        self.live()
        first = self.press()
        page = self.back()
        self.assertEqual(page.code, 200)
        for t in ("Du har redan börjat betala.", 'value="kund@example.test"', 'value="Åsa"'):
            self.assertIn(t, page.html)
        self.assertNotIn("data-fel", page.html)
        self.assertIn("Fortsätt ditt köp", self.back(path="/produkt/" + self.p["slug"]).html)
        again = self.press()
        self.assertEqual((again.code, again.to, first.to), (303, first.to, first.to))
        self.assertEqual((len(self.x.store.query("ORDER")), self.product()["stock"]), (1, 0))

    def press_twice(self, at: int):
        """The first press is saved while the second one is checked: just before its price is worked out for the time number `at`."""
        real, seen, first = market.quote, [], []

        def quote(*a, **k):
            seen.append(1)
            if len(seen) == at:
                first.append(self.press())
            return real(*a, **k)
        with mock.patch.object(market, "quote", quote):
            second = self.press()
        return first[0], second

    def test_the_own_first_press_never_looks_like_somebody_else(self):
        self.live()
        first, second = self.press_twice(2)  # the second one has just seen that there is no order, and now the plank is gone
        self.assertEqual((first.code, second.code, second.to), (303, 303, first.to))
        self.assertEqual((len(self.x.store.query("ORDER")), self.product()["stock"]), (1, 0))

    def test_the_own_first_press_does_not_fill_the_limit(self):
        self.live(), self.stock(5)
        for kop in ("a" * 32, "b" * 32):
            self.assertEqual(self.press(kop).code, 303)
        first, second = self.press_twice(1)
        self.assertEqual((first.code, second.code, second.to), (303, 303, first.to))
        self.assertEqual((len(orders.pending(self.x)), self.press("c" * 32).code), (3, 429))

    def test_the_way_back_when_the_product_is_coming_again(self):
        self.live()
        self.x.store.write(update("PRODUCT", key(self.p["id"]), "SET #soon = :one", one=1))
        self.press()
        url = "/produkt/" + self.p["slug"]
        mine, other = self.back(path=url).html, self.back("", url).html
        self.assertIn("Fortsätt ditt köp", mine)
        self.assertNotIn("Slut just nu", mine)
        self.assertIn("Slut just nu", other)
        self.assertNotIn("Fortsätt ditt köp", other)

    def test_nobody_else_gets_that_order(self):
        self.live()
        self.press()
        o = self.waiting()[0]
        self.assertNotIn(self.ME, json.dumps(o))
        for kop in ("", "x" * 32):  # the same details and address, but another browser
            r = self.press(kop)
            self.assertEqual((r.code, r.to), (409, None))
            self.assertIn("Någon hann före", r.html)
            self.assertEqual(self.back(kop).to, "/produkt/" + self.p["slug"])
            self.assertNotIn("Fortsätt ditt köp", self.back(kop, "/produkt/" + self.p["slug"]).html)
        self.assertEqual(self.waiting(), [o])

    def test_back_with_other_details_closes_the_old_page(self):
        self.live()
        self.press()
        old = self.waiting()[0]
        r = self.press(butik="Göteborg")
        now, = self.waiting()
        self.assertEqual((r.code, r.to), (303, self.fake.pages[now["session"]]["url"]))
        self.assertEqual((now["store"], self.fake.pages[old["session"]]["status"]), ("Göteborg", "expired"))
        self.assertEqual((orders.by_id(self.x, old["id"])["status"], self.product()["stock"], self.buyers()), (CANCELLED, 0, 1))

    def test_never_charged_twice(self):
        self.live(), self.stock(2)
        self.press()
        o = self.waiting()[0]
        self.pay()
        tack = f"/tack?o={o['ref']}&t={o['token']}"
        self.assertEqual(self.press(namn="Annan").to, tack)  # paid, but the shop had not heard of it
        self.assertEqual(self.press().to, tack)              # an old form
        self.assertEqual((len(self.x.store.query("ORDER")), self.product()["stock"]), (1, 1))
        page = self.back().html
        self.assertIn("Betalar du igen köper du en till.", page)
        self.assertIn('name="igen" value="1"', page)
        self.assertNotIn(self.press(igen="1").to, (None, tack))  # one more, on purpose
        self.pay()
        self.press(igen="1")
        self.assertEqual((self.back().code, self.back().to.split("?")[0]), (303, "/tack"))  # sold out, and it is theirs

    def test_paid_but_not_confirmed_is_not_ordered_again(self):
        self.live()
        self.press()
        list(self.fake.pages.values())[-1]["status"] = "complete"  # Stripe is still working on it
        for over in ({}, {"namn": "Annan"}):
            self.assertTrue(self.press(**over).to.startswith("/tack?"))
        self.assertEqual(len(self.x.store.query("ORDER")), 1)

    def test_a_code_works_when_the_customer_comes_back(self):
        self.live()
        d = self.code(first_order=1)
        less = self.p["price"] - self.p["price"] // 10
        first = self.press(pris=less, kod="vinter")
        page = self.back().html
        self.assertIn("Koden är inlagd.", page)
        self.assertIn(f'name="pris" value="{less}"', page)
        self.assertEqual(self.press(pris=less, kod="VINTER").to, first.to)
        self.assertEqual(self.press(pris=less, kod="VINTER", ort="Lund").code, 303)
        self.assertEqual((d()["used"], self.buyers(), self.waiting()[0]["amount"]), (1, 1, less))
        self.press(ort="Lund")  # without the code, and then with it again
        self.assertIn("Koden är inlagd.", self.press(kod="VINTER", anvand="1").html)
        self.assertEqual(self.press(pris=less, kod="VINTER").code, 303)
        self.assertEqual((d()["used"], self.buyers()), (1, 1))

    def test_a_refused_code_then_back(self):
        self.live()
        first = self.press(kod="FEL", visatfel="FEL")
        self.assertEqual((self.press(kod="FEL", visatfel="FEL").to, first.code), (first.to, 303))
        self.assertIn("Koden finns inte", self.press(kod="FEL").html)  # a code typed after coming back is not ignored
        self.assertEqual(len(self.waiting()), 1)

    def test_stripe_down_and_up_again(self):
        self.live()
        d = self.code()
        less = self.p["price"] - self.p["price"] // 10
        self.fake.fail = {"POST": (500, {})}
        r = self.press(pris=less, kod="VINTER")
        self.assertEqual(r.code, 502)
        self.assertIn("Koden är inlagd.", r.html)
        for over in ({}, {"namn": "Annan"}):
            r = self.press(**{"pris": less, "kod": "VINTER", **over})
            self.assertEqual(r.code, 502)
            self.assertIn("Du har redan ett köp av den här varan", r.html)
        self.assertEqual(len(self.x.store.query("ORDER")), 1)
        self.fake.fail = {}
        self.assertTrue(self.press(pris=less, kod="VINTER").to.startswith("https://checkout.example.test/"))
        self.assertEqual((len(self.x.store.query("ORDER")), d()["used"]), (1, 1))

    def test_double_click(self):
        self.live()
        real, slow = stripe._call, threading.Event()

        def call(x, method, path, *a, **k):  # Stripe refuses the same key while it is still working on the first request
            if method == "POST" and path == "checkout/sessions" and not slow.is_set():
                slow.set()
                raise stripe.StripeError("samtidigt", 409)
            return real(x, method, path, *a, **k)
        self.assertEqual(self.buy(browser=shop.vault.sha(self.ME), name="Åsa", city="Umeå", email="kund@example.test")[0], "ok")
        with mock.patch.object(stripe, "_call", call):
            r = self.press()
        self.assertEqual((r.code, r.to), (303, list(self.fake.pages.values())[-1]["url"]))
        self.assertEqual(len(self.x.store.query("ORDER")), 1)

    def test_double_click_at_the_same_moment(self):
        for n in (1, 2):
            with self.subTest(stock=n):
                self.fake.clear()
                for w in self.waiting():
                    orders.release(self.x, w)
                if n == 1:
                    self.live()
                self.stock(n)
                got = self.many(2, self.press)
                self.assertEqual([r.code for r in got], [303, 303])
                self.assertEqual(got[0].to, got[1].to)
                self.assertEqual((len(self.waiting()), self.product()["stock"]), (1, n - 1))

    def test_double_click_without_stripe(self):
        first = self.press()
        self.assertEqual((first.code, self.press().to), (303, first.to))
        self.assertEqual(len(self.x.store.query("ORDER")), 1)
        self.time = 61_000
        self.assertNotEqual(self.press().to, first.to)  # a new try, not a double click

    def test_cancelled_after_payment(self):
        self.live()
        o = self.paid()
        orders.set_status(self.x, o["id"], CANCELLED)
        page = shop.shop_get(self.ctx(), "/tack", Query(f"o={o['ref']}&t={o['token']}")).html
        self.assertIn("Beställningen är avbruten", page)
        for wrong in ("är reserverad åt dig", "Inga pengar har dragits"):
            self.assertNotIn(wrong, page)

    def test_the_way_back_after_a_cancelled_purchase(self):
        self.live()
        self.press()
        o = self.waiting()[0]
        page = shop.shop_get(self.ctx(), "/kassa-avbruten", Query(f"o={o['ref']}&t={o['token']}")).html
        self.assertIn(f'href="/produkt/{self.p["slug"]}"', page)

    # ---------- an order that gets stuck ----------
    def test_abandon_without_a_saved_page(self):
        self.live()
        _, o = self.buy()
        self.assertEqual(stripe.abandon(self.ctx(), o)["status"], CANCELLED)
        self.assertEqual((self.product()["stock"], self.fake.idem["order-" + o["ref"]]["status"]), (1, "expired"))

    def stuck(self):
        _, o = self.buy(self.code()()["code"])
        stripe.pay_page(self.ctx(), o)
        self.fake.revoked = {LIVE}
        return lambda: orders.by_ref(self.x, o["ref"])

    def test_staff_decide_when_the_key_is_dead(self):
        self.live()
        o = self.stuck()
        for self.time in (0, (1860 + 3500) * 1000):  # too early
            with self.assertRaisesRegex(stripe.StripeError, "känner inte igen"):
                stripe.resolve(self.ctx(), o(), False)
        self.time = (1860 + 3700) * 1000
        with self.assertRaisesRegex(stripe.StripeError, "Avsluta den under Beställningar"):
            stripe.disconnect(self.ctx())
        for bad in ((500, {}), (429, {}), (0, {})):  # may work again later
            self.fake.fail = {"GET": bad}
            self.assertRaises(stripe.StripeError, stripe.resolve, self.ctx(), o(), False)
        self.assertEqual((o()["status"], self.product()["stock"]), (WAITING, 0))
        self.fake.fail, now = {}, o()

        def end():
            try:
                return stripe.resolve(self.ctx(), now, False)["status"]
            except Bad as e:
                return e.http
        self.assertEqual(set(self.many(4, end)), {CANCELLED})
        self.assertEqual((self.product()["stock"], self.buyers(), orders.pending(self.x)), (1, 0, []))
        with self.assertRaises(Bad) as e:
            stripe.resolve(self.ctx(), o(), True)
        self.assertEqual(e.exception.http, 409)
        self.fake.pages.clear()
        stripe.connect(self.ctx(), LIVE2)  # any account, now that nobody waits
        self.assertEqual(self.setting()["last4"], LIVE2[-4:])

    def test_staff_say_it_is_paid(self):
        self.live()
        o = self.stuck()
        self.time = (1860 + 3700) * 1000
        r = stripe.resolve(self.ctx(), o(), True)
        self.assertEqual((r["status"], r["paid"], self.product()["stock"], self.buyers()), ("Ny", 1, 0, 1))

    def test_stripes_own_word_wins(self):
        self.live()
        o = self.stuck()
        self.time, self.fake.revoked = (1860 + 3700) * 1000, set()
        self.pay()
        with self.assertRaises(Bad) as e:
            stripe.resolve(self.ctx(), o(), False)
        self.assertEqual((e.exception.http, o()["paid"], self.product()["stock"]), (409, 1, 0))

    def test_a_key_that_is_gone_does_not_stop_a_new_one(self):
        self.live()
        _, o = self.buy()
        stripe.pay_page(self.ctx(), o)
        self.time, real, dead = 1_861_000, self.x.vault.open, self.setting()["key"]

        def lost(code):
            def read(sealed):
                if sealed == dead:
                    raise ClientError({"Error": {"Code": code}}, "GetParameter")
                return real(sealed)
            return mock.patch.object(self.x.vault, "open", read)
        with lost("ThrottlingException"), self.assertRaisesRegex(stripe.StripeError, "svarar inte"):
            stripe.connect(self.ctx(), LIVE2)
        with lost("ParameterNotFound"):
            stripe.connect(self.ctx(), LIVE2)
        self.assertEqual(self.setting()["last4"], LIVE2[-4:])

    def test_nobody_pays_while_connecting(self):
        self.live()
        got, seen = [], []

        def during(name):
            if name == "POST checkout/sessions" and not seen:
                seen.append(1)
                got.append(self.buy()[0])
                with self.assertRaises(stripe.StripeError):  # and two people cannot change the key at once
                    stripe.disconnect(self.ctx())
        x = self.ctx()
        o = self.order(x)  # the page was opened before the change
        self.fake.before = during
        stripe.connect(self.ctx(), LIVE2)
        self.assertEqual((got, orders.reserve(x, o, self.p, "", 1), self.buy()[0]), (["locked"], "locked", "ok"))

    def test_failed_save_leaves_no_trace(self):
        self.x.cfg = replace(self.x.cfg, secure=True)
        self.live()
        was = self.setting()

        def slow(name):  # the lock runs out while Stripe is slow
            if name == "POST webhook_endpoints":
                self.time += 61_000
        self.fake.before = slow
        with mock.patch.object(self.x.vault, "drop") as drop, self.assertRaises(stripe.StripeError):
            stripe.connect(self.ctx(), LIVE2)
        self.assertEqual(self.setting(), was)
        self.assertEqual((list(self.fake.hooks), drop.call_count), ([was["hook_id"]], 2))
        self.assertNotIn(was["key"], [c.args[0] for c in drop.call_args_list])

    def test_saved_but_the_answer_was_lost(self):
        self.live()
        x = self.ctx()
        real = x.store
        x.store = mock.Mock(wraps=real)

        def fake_write(op):
            done = real.write(op)
            if "key" in op.vals:
                raise Busy
            return done
        x.store.write.side_effect = fake_write
        with mock.patch.object(x.vault, "drop") as drop, self.assertRaises(stripe.StripeError):
            stripe.connect(x, LIVE2)
        self.assertEqual(drop.call_count, 0)  # the new key is in use, so it must not be deleted
        self.assertEqual(x.vault.open(self.setting()["key"]), LIVE2)

    def test_opening(self):
        secure = replace(self.x, cfg=replace(self.x.cfg, secure=True))
        self.assertTrue(stripe.site_open(self.x) and stripe.site_open(secure))  # before Stripe and before any account
        self.live()
        for p in self.x.store.query("PRODUCT"):
            self.x.store.write(update("PRODUCT", key(p["id"]), "SET #stock = :z", z=0))
        self.stock(1)
        stripe.set_steps(self.x, [3, True, 1.0, "2", 9])
        self.assertEqual(stripe.status(self.x), {"connected": True, "mode": "live", "last4": LIVE[-4:], "open": True, "needLive": False,
                                                 "steps": [1, 3], "shop": "http://localhost:4180", "sellable": 1})
        stripe.set_open(self.x, False)
        self.assertFalse(stripe.site_open(self.x))
        stripe.set_open(self.x, True)
        stripe.disconnect(self.x)
        self.assertFalse(stripe.site_open(self.x))
        stripe.set_open(self.x, True)  # may be opened again without Stripe
        self.assertTrue(stripe.site_open(self.x))

    # ---------- admin ----------
    def test_cancel_and_undo(self):
        self.live()
        d = self.code()
        o = self.paid("VINTER")
        state = lambda: (self.product()["stock"], d()["used"], self.buyers())
        orders.set_status(self.x, o["id"], "Klar att hämta")
        self.assertEqual(state(), (0, 1, 1))
        self.many(5, lambda: orders.set_status(self.ctx(), o["id"], CANCELLED))
        self.assertEqual(state(), (1, 0, 0))
        self.many(5, lambda: orders.set_status(self.ctx(), o["id"], "Ny"))
        self.assertEqual(state(), (0, 1, 1))
        orders.set_status(self.x, o["id"], CANCELLED)
        self.stock(0)
        with self.assertRaisesRegex(Bad, "inte längre i lager"):
            orders.set_status(self.x, o["id"], "Ny")
        for bad in ("Besvarad", None, ["Ny"], WAITING):
            with self.assertRaisesRegex(Bad, "Ogiltig status"):
                orders.set_status(self.x, o["id"], bad)

    def test_an_old_screen_cannot_undo_a_cancellation(self):
        self.live()
        o = self.paid()
        orders.set_status(self.x, o["id"], CANCELLED, "Ny")
        with self.assertRaisesRegex(Bad, "Någon annan har ändrat") as e:
            orders.set_status(self.x, o["id"], "Klar att hämta", "Ny")
        self.assertEqual((e.exception.http, self.product()["stock"], orders.by_id(self.x, o["id"])["status"]), (409, 1, CANCELLED))
        orders.set_status(self.x, o["id"], CANCELLED, "Ny")  # two people press the same button
        orders.set_status(self.x, o["id"], "Ny", CANCELLED)
        self.assertEqual(self.product()["stock"], 0)

    def test_remove(self):
        self.live()
        o = self.paid()
        with self.assertRaisesRegex(Bad, "Avsluta eller avbryt"):
            orders.remove(self.x, o["id"])
        orders.set_status(self.x, o["id"], "Hämtad")
        orders.remove(self.x, o["id"])
        kept = orders.by_id(self.x, o["id"])
        self.assertEqual([kept[k] for k in ("name", "phone", "email", "message", "token", "session", "hidden", "amount", "wood")],
                         [""] * 6 + [1, o["amount"], self.p["wood"]])
        self.assertEqual((orders.listing(self.x), orders.by_ref(self.x, o["ref"]), orders.by_session(self.x, o["session"])), ([], None, None))
        self.assertEqual(self.buyers(), 0)
        for fn in (lambda: orders.remove(self.x, o["id"]), lambda: orders.set_status(self.x, o["id"], "Ny")):
            with self.assertRaises(Bad) as e:
                fn()
            self.assertEqual(e.exception.http, 404)

    def test_only_a_town_is_kept_of_a_deleted_customer(self):
        self.live(), self.stock(2)
        for city, kept in (("Mariefred", "Mariefred"), ("Storgatan 4, Mariefred", "")):
            o = self.paid(city=city)
            orders.set_status(self.x, o["id"], "Hämtad")
            orders.remove(self.x, o["id"])
            self.assertEqual(orders.by_id(self.x, o["id"])["city"], kept)

    def test_only_test_orders_disappear_by_themselves(self):
        def ttl(pk): return [i.get("ttl") for page in self.x.store._pages(pk, None, None) for i in page["Items"]][-1]
        _, o = self.buy()
        end = {"N": str(self.x.now() // 1000 + 30 * 86400)}
        self.assertEqual((o["test"], ttl("ORDER"), ttl("REF#" + o["ref"])), (1, end, end))
        self.live()
        _, o = self.buy()
        self.assertEqual((o["test"], ttl("ORDER"), ttl("REF#" + o["ref"])), (0, None, None))

    def test_remove_cancelled(self):
        self.live(), self.stock(2)
        self.paid()
        _, o = self.buy()
        with self.assertRaisesRegex(Bad, "betalar just nu"):
            orders.remove(self.x, o["id"])
        orders.release(self.x, o)
        orders.remove(self.x, o["id"])
        self.assertIsNone(orders.by_id(self.x, o["id"]))
        self.assertEqual(self.buyers(), 1)  # the paid order still counts, the cancelled one is not taken off twice

    def test_questions_never_push_out_orders(self):
        def rows(kind, n):
            for _ in range(n):
                i = self.x.store.next_id("order")
                self.x.store.write(put("ORDER", key(i), {**orders.EMPTY, "id": i, "ref": f"NS-{i}", "kind": kind, "created": ""}))
        rows("order", 3), rows("question", 205), rows("order", 1)
        L = orders.listing(self.x)
        self.assertEqual([sum(o["kind"] == k for o in L) for k in ("order", "question")], [4, 200])
        self.assertEqual([o["id"] for o in L], sorted((o["id"] for o in L), reverse=True))

    def test_the_list_stops_reading_when_it_is_full(self):
        def newest(pk):
            for i in range(9999, 0, -1):
                yield {"id": i, "kind": "order" if i % 2 else "question"}
                read.append(i)
        read = []
        x = SimpleNamespace(store=SimpleNamespace(newest=newest))
        self.assertEqual((len(orders.listing(x)), len(read) < 1100), (700, True))
        x.store.newest = lambda pk: ({"id": read.append(i) or i, "kind": "order"} for i in range(30000))
        read.clear()
        self.assertEqual((len(orders.listing(x)), len(read) < 5100), (500, True))     # no questions at all

    def test_question_and_listing(self):
        base = {"created": js.iso(self.x.now()), "name": "A", "email": "a@example.test", "message": "Hej"}
        for i in range(3):
            orders.question(self.x, {**base, "id": self.x.store.next_id("order"), "ref": f"NS-{i}"})
        L = orders.listing(self.x)
        self.assertEqual([o["ref"] for o in L], ["NS-2", "NS-1", "NS-0"])
        self.assertEqual(list(L[0])[-3:], ["rea", "discount", "discount_code"])
        self.assertEqual((L[0]["kind"], L[0]["status"], L[0]["amount"]), ("question", "Ny", None))
        orders.set_status(self.x, L[0]["id"], "Besvarad")
        with self.assertRaisesRegex(Bad, "Ogiltig status"):
            orders.set_status(self.x, L[0]["id"], "Hämtad")
        orders.remove(self.x, L[0]["id"])
        self.assertIsNone(orders.by_id(self.x, L[0]["id"]))
        self.assertEqual(self.buyers("a@example.test"), 0)


if __name__ == "__main__":
    unittest.main()

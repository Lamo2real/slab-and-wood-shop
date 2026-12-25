"""Discounts, sign-up, waits, campaigns and the worker's jobs, on the real Store with a pretend DynamoDB."""
import json
import shutil
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dev.ddb import open_table  # noqa: E402
from dev.vault import LocalVault  # noqa: E402
from slab import js, mail, market, seed, vault  # noqa: E402
from slab.check import Bad  # noqa: E402
from slab.conf import Ctx, load  # noqa: E402
from slab.store import Store, delete, job, key, put, update  # noqa: E402
from slab import jobs  # noqa: E402

MIN, HOUR, DAY = 60_000, 3_600_000, 86_400_000
START = 1_780_000_000_000       # 2026-05-28


class Crash(BaseException):
    """The process dies: nothing in the code may catch this."""


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="slab-market-")
        self.addCleanup(shutil.rmtree, self.dir)
        client, table = open_table(self.dir)
        self.addCleanup(client.close)
        self.t, self.kicks, self.box, self.answer = START, 0, [], {}
        cfg = load({"DATA_DIR": self.dir, "MAIL_GAP": "1"})
        self.x = Ctx(cfg=cfg, store=Store(client, table, lambda: self.t), vault=LocalVault(self.dir, {}), files=None,
                     smtp=lambda: None, kick=self.kick, now=lambda: self.t, deadline=time.monotonic() + 80)
        seed.init(self.x, new_link=False)
        p = patch("slab.mail.send", self.send)
        p.start()
        self.addCleanup(p.stop)
        quiet = patch("builtins.print")     # the log lines
        self.print = quiet.start()
        self.addCleanup(quiet.stop)

    def kick(self):
        self.kicks += 1

    def send(self, x, to, subject, text, html=None, headers=None):
        """The pretend mail server. self.answer[address]: no, silence, crash, or a function to run first."""
        a = self.answer.get(to)
        if callable(a):
            a()
        if a == "crash":
            raise Crash()
        if a == "no":
            raise mail.MailError("Mejlservern svarade 550")
        self.box.append((to, subject, text, html, headers))
        if a == "silence":
            raise mail.MailError("Mejlservern svarar inte", True)

    def logs(self):
        return [json.loads(c.args[0]) for c in self.print.call_args_list]

    def to(self, subject=""):
        return [m[0] for m in self.box if subject in m[1]]

    def pump(self):
        self.x.forget()
        market.pump(self.x, time.monotonic() + 50)

    def api(self, path, method="GET", b=None, me=1):
        self.x.forget()
        r = market.manage(self.x, method, path.split("/"), b or {}, {"id": me})
        return r and r.body

    def bad(self, text, fn, *a, http=400):
        with self.assertRaises(Bad) as e:
            fn(*a)
        self.assertEqual((e.exception.message, e.exception.http), (text, http))

    def product(self, slug="trissa-i-alm", **over):
        p = next(p for p in self.x.store.query("PRODUCT") if p["slug"] == slug)
        if over:
            self.x.store.write(update("PRODUCT", key(p["id"]), "SET " + ", ".join(f"#{k} = :{k}" for k in over), **over))
        return {**p, **over}

    def join(self, *names):
        """Active subscribers, without codes."""
        for n in names:
            i = self.x.store.next_id("sub")
            row = {"id": i, "email": n + "@example.test", "status": "active", "created": js.iso(self.t),
                   "confirmed": js.iso(self.t), "discount_id": None}
            self.x.store.tx(lambda: ([put("SUB", key(i), row), put("SUBMAIL#" + row["email"], "-", {"id": i})], None))
        self.t += 1000

    def campaign(self, send=True, **over):
        i = self.api("campaigns", "POST", {"subject": "God jul", "heading": "God <b>jul</b>", "body": "Hej", "products": 1, **over})["id"]
        if send:
            self.api(f"campaigns/{i}/send", "POST", {"version": 1})
        return i

    def state(self, i):
        c = next(c for c in self.api("campaigns") if c["id"] == i)
        return c["status"], c["sent"], c["failed"]


class Codes(Case):
    def code(self, **over):
        return self.api("discounts", "POST", {"code": "host15", "kind": "percent", "value": 15, "active": 1, **over})["id"]

    def test_quote(self):
        p = self.product(price=1001)
        i = self.code()
        q = market.quote(self.x, p, " host15 ")
        self.assertEqual((q["total"], q["off"], q["code"], q["d"]["id"], q["d"]["dpk"]), (851, 150, "HOST15", i, "DISCOUNT"))
        self.assertEqual(market.quote(self.x, p, " höst15 "), q)        # as people write it
        self.assertEqual(market.quote(self.x, p, None), {"total": 1001, "off": 0, "code": ""})
        err = lambda code="HOST15", p=p, **k: market.quote(self.x, p, code, **k).get("err")  # noqa: E731
        change = lambda **k: self.x.store.write(update("DISCOUNT", key(i), "SET " + ", ".join(f"#{n} = :{n}" for n in k), **k))  # noqa: E731
        self.assertEqual(err("NEJ"), "Koden finns inte. Kontrollera att den är rätt skriven.")
        change(first_order=1)
        self.assertIsNone(err(email="A@example.test"))
        self.x.store.write(put("BUYER#a@example.test", "-", {"n": 1}))
        self.assertEqual(err(email="A@example.test"), "Koden gäller bara ditt första köp.")
        change(max_uses=1, used=1)
        self.assertEqual(err(), "Koden är redan använd så många gånger som den gäller.")
        change(ends="2026-01-01")
        self.assertEqual(err(), "Koden har gått ut.")
        change(starts="2026-12-24")
        self.assertEqual(err(), "Koden börjar gälla 24 december 2026.")
        change(active=0)
        self.assertEqual(err(), "Koden finns inte. Kontrollera att den är rätt skriven.")
        change(active=1, starts="2026-01-01", ends=None, max_uses=None, first_order=0, kind="amount", value=2000)
        self.assertEqual(err(), "Koden gäller köp över 2\u00a0003\u00a0kr.")

    def test_quote_takes_the_code_off_the_sale_price(self):
        p = self.product(price=1000)
        self.x.rows("SALE")         # remembered from before the sale: must not be used
        self.x.store.write(put("SALE", key(1), {"id": 1, "everything": 1, "products": "[]", "kind": "percent", "value": 50,
                                               "starts": "2026-01-01", "ends": None, "active": 1, "version": 1}))
        self.code()
        q = market.quote(self.x, p, "HOST15")
        self.assertEqual((q["total"], q["off"]), (425, 75))

    def test_admin(self):
        i = self.code(max_uses="2", ends="2026-12-31")
        row = self.api("discounts")[0]
        self.assertEqual(row, {"id": i, "code": "HOST15", "kind": "percent", "value": 15, "starts": js.today(self.t), "ends": "2026-12-31",
                               "max_uses": 2, "used": 0, "first_order": 0, "active": 1, "subscriber_id": None, "version": 1, "usable": True})
        self.assertEqual(list(row)[-1], "usable")
        self.bad("Den koden finns redan", lambda: self.code())
        self.bad("Koden får bara ha bokstäver, siffror och bindestreck, minst 3 tecken", lambda: self.code(code="A_B"))
        self.bad("Rabatten måste vara ett heltal, 0 eller mer", lambda: self.code(code="ABC", value=91))
        self.bad("Välj hur stor rabatten är", lambda: self.code(code="ABC", value=0))
        self.bad("Slutdatum är inget giltigt datum", lambda: self.code(code="ABC", ends="2026-02-31"))
        self.bad("Slutdatum måste vara efter startdatum", lambda: self.code(code="ABC", starts="2026-02-02", ends="2026-02-01"))
        self.bad("Antal användningar måste vara minst 1", lambda: self.code(code="ABC", max_uses=0))
        self.x.store.write(update("DISCOUNT", key(i), "SET #used = :n", n=1))
        self.assertEqual(self.api(f"discounts/{i}", "PUT", {"code": "våår", "value": 10, "active": 1, "version": 1}), {"id": i})
        row = self.api("discounts")[0]
        self.assertEqual((row["code"], row["used"], row["version"], row["max_uses"]), ("VAAR", 1, 2, None))
        self.assertIsNone(self.x.store.get("CODE#HOST15"))
        self.assertEqual(self.x.store.get("CODE#VAAR"), {"id": i, "dpk": "DISCOUNT"})
        self.bad("Någon annan har ändrat detta. Ladda om och försök igen.", self.api, f"discounts/{i}", "PUT", {"code": "VAAR", "value": 10, "version": 1}, http=409)
        self.api(f"discounts/{i}", "PUT", {"code": "VAAR", "value": 10, "version": 2})      # the same code again
        j = self.code()
        self.bad("Den koden finns redan", self.api, f"discounts/{j}", "PUT", {"code": "vaar", "value": 10, "version": 1})
        self.bad("Finns inte längre", self.api, "discounts/99", "DELETE", http=404)

    def test_delete_leaves_no_trace_and_is_refused_during_a_campaign(self):
        i = self.code()
        self.join("anna")
        draft, sent = self.campaign(send=False, discount_id=i), self.campaign(discount_id=i)
        self.api(f"campaigns/{sent}/pause", "POST")
        self.bad("Koden används i ett utskick som inte är klart", self.api, f"discounts/{i}", "DELETE")
        self.api(f"campaigns/{sent}", "DELETE")
        self.assertEqual(self.api(f"discounts/{i}", "DELETE"), {})
        self.assertIsNone(self.x.store.get("CODE#HOST15"))
        self.assertIsNone(self.x.store.get("CAMPAIGN", key(draft))["discount_id"])


class SignUp(Case):
    def link(self, use, email="anna@example.test"):
        return vault.sign(self.x, use, self.x.store.get("SUBMAIL#" + email)["id"])

    def test_the_whole_way(self):
        x = self.x
        self.assertFalse(market.subscribe(x, "x"))
        self.assertTrue(market.subscribe(x, " Anna@example.test "))
        self.assertEqual((self.kicks, self.box), (1, []))           # the page never waits for the mail server
        jobs.run(x, {"job": "kick"})
        self.assertEqual(self.box[0][:2], ("anna@example.test", "Bekräfta och få 10 % rabatt"))
        t = self.link("ja")
        self.assertIn(f"/bekrafta?t={t}", self.box[0][2])
        self.assertEqual(market.pending(x, t)["status"], "pending")
        self.assertIsNone(market.pending(x, self.link("sluta")))
        self.assertIsNone(market.confirm(x, "999." + t.split(".")[1]))
        self.assertIsNone(market.confirm(x, None))
        d = market.confirm(x, t)["d"]
        self.assertRegex(d["code"], r"\AHEJ-[A-HJ-NP-Z2-9]{8}\Z")
        self.assertEqual((d["value"], d["max_uses"], d["first_order"], d["ends"]), (10, 1, 1, js.iso(self.t + 30 * DAY)[:10]))
        jobs.run(x, {"job": "kick"})
        self.assertIn("DIN RABATTKOD: " + d["code"], self.box[1][2])
        self.assertEqual(self.box[1][4]["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        self.assertEqual(market.confirm(x, t)["d"]["code"], d["code"])      # again: the same code and no new mail
        self.assertEqual(x.store.query("JOB"), [])
        q = market.quote(x, self.product(price=1000), d["code"], "anna@example.test")
        self.assertEqual((q["total"], q["d"]["dpk"]), (900, "PCODE"))
        self.assertEqual(self.api("discounts"), [])
        self.assertEqual(self.api("subscribers"), [{"id": 1, "email": "anna@example.test", "status": "active", "created": js.iso(self.t),
                                                    "confirmed": js.iso(self.t), "code": d["code"], "used": 0}])
        self.assertTrue(market.subscribe(x, "anna@example.test"))           # already active: silently nothing
        self.assertEqual(x.store.query("JOB"), [])
        self.assertTrue(market.leave(x, self.link("sluta")))
        self.assertFalse(market.leave(x, t))
        self.assertEqual(self.api("subscribers")[0]["status"], "left")
        self.assertEqual(self.api("subscribers/1", "DELETE"), {})
        self.assertEqual(self.api("subscribers/1", "DELETE"), {})
        for pk in ("SUB", "PCODE"):
            self.assertEqual(x.store.query(pk), [])
        for pk in ("SUBMAIL#anna@example.test", "CODE#" + d["code"]):
            self.assertIsNone(x.store.get(pk))

    def test_without_a_welcome_gift(self):
        self.api("welcome", "PUT", {"on": False, "kind": "amount", "value": 50, "daily": 7})
        self.assertIsNone(market.welcome(self.x))
        market.subscribe(self.x, "anna@example.test")
        jobs.run(self.x, {"job": "kick"})
        self.assertEqual(self.to("Bekräfta din anmälan"), ["anna@example.test"])
        self.assertEqual(market.confirm(self.x, self.link("ja")), {"d": None})
        self.assertEqual(self.x.store.query("JOB"), [])

    def test_an_old_code_is_not_shown_as_a_new_one(self):
        market.subscribe(self.x, "anna@example.test")
        t = self.link("ja")
        d = market.confirm(self.x, t)["d"]
        change = lambda **k: self.x.store.write(update("PCODE", key(d["id"]), "SET #used = :used", **k))  # noqa: E731
        change(used=1)
        market.leave(self.x, self.link("sluta"))
        self.assertIsNone(market.confirm(self.x, t)["d"])
        self.assertEqual(self.api("subscribers")[0]["status"], "active")
        change(used=0)
        self.assertEqual(market.confirm(self.x, t)["d"]["code"], d["code"])
        self.t += 40 * DAY
        self.assertIsNone(market.confirm(self.x, t)["d"])
        self.assertEqual(len(self.x.store.query("PCODE")), 1)

    def test_two_clicks_at_once_make_one_code(self):
        market.subscribe(self.x, "anna@example.test")
        t = self.link("ja")
        with ThreadPoolExecutor(4) as pool:
            codes = {r["d"]["code"] for r in pool.map(lambda _: market.confirm(replace(self.x, memo={}), t), range(4))}
        self.assertEqual((len(codes), len(self.x.store.query("PCODE"))), (1, 1))
        self.assertEqual([j["kind"] for j in self.x.store.query("JOB")].count("code"), 1)

    def test_limits(self):
        for _ in range(5):
            self.assertTrue(market.subscribe(self.x, "anna@example.test"))
        self.assertEqual(len(self.x.store.query("JOB")), 3)
        self.assertEqual(len(self.x.store.query("SUB")), 1)
        self.t += HOUR + 1000
        market.subscribe(self.x, "anna@example.test")
        self.assertEqual(len(self.x.store.query("JOB")), 4)

    def test_settings(self):
        self.assertEqual(self.api("welcome"), {"on": True, "kind": "percent", "value": 10, "daily": 400, "left": 400,
                                               "ready": False, "local": True, "active": 0})
        self.bad("Välj hur stor rabatten är", self.api, "welcome", "PUT", {"value": 0, "daily": 1})


class Jobs(Case):
    def add(self, **over):
        op = job(self.t, "forgot", email="a@example.test")
        self.x.store.write(put("JOB", op.sk, {**op.item, **over}))
        return op.sk

    def run_with(self, forgot):
        with patch.object(jobs.admin, "forgot_mail", forgot, create=True):
            return jobs.run(self.x, {"job": "kick"})

    def test_three_tries_then_given_up(self):
        seen = []

        def no(x, email):
            seen.append(email)
            raise mail.MailError("Mejlservern svarade 550")
        self.add()
        self.run_with(no)
        self.run_with(no)       # too soon
        self.assertEqual(len(seen), 1)
        for n in (2, 3, 3):
            self.t += MIN
            self.run_with(no)
            self.assertEqual(len(seen), n)
        self.assertEqual(self.x.store.query("JOB"), [])
        self.assertIn("mail_given_up", [r["event"] for r in self.logs()])
        self.assertNotIn("a@example.test", json.dumps(self.logs()))

    def test_no_answer_or_a_crash_is_never_sent_twice(self):
        seen = []

        def silent(x, email):
            seen.append(1)
            raise mail.MailError("Mejlservern svarar inte", True)

        def crash(x, email):
            seen.append(1)
            raise Crash()
        self.add()
        self.run_with(silent)
        self.assertEqual(self.x.store.query("JOB"), [])
        self.add()
        with self.assertRaises(Crash):
            self.run_with(crash)
        self.run_with(crash)
        self.assertEqual((len(seen), len(self.x.store.query("JOB"))), (2, 1))
        self.t += 10 * MIN + 1
        self.run_with(crash)
        self.assertEqual((len(seen), self.x.store.query("JOB")), (2, []))

    def test_cloud_without_a_mailbox(self):
        self.x.cfg = load({"HTTPS": "1", "ADMIN_HOST": "admin.example.test", "SHOP_HOST": "example.test"})
        self.add()
        self.run_with(lambda x, e: self.fail("sent"))
        self.assertEqual(self.x.store.query("JOB"), [])
        self.assertIn("mail_not_configured", [r["event"] for r in self.logs()])

    def test_no_time_left(self):
        self.add()
        self.x.deadline = time.monotonic() + 20
        self.run_with(lambda x, e: self.fail("sent"))
        self.assertEqual(self.x.store.query("JOB")[0]["state"], "new")

    def test_tick(self):
        def no(x, budget):
            raise OSError
        order = []
        with patch.object(jobs.sale, "fresh", side_effect=OSError), patch.object(jobs.market, "pump", lambda x, u: order.append("pump")):
            with patch.object(jobs.stripe, "sweep", lambda x, b: order.append(b), create=True):
                self.assertEqual(jobs.run(self.x, {"job": "tick"}), {"ok": True})
            self.assertEqual([r["event"] for r in self.logs()], ["step_failed", "tick_ok"])
            with patch.object(jobs.stripe, "sweep", no, create=True):
                self.assertEqual(jobs.run(self.x, {"job": "tick"}), {"ok": False})
        self.assertEqual(order, [20, "pump", "pump"])
        self.assertEqual([r["event"] for r in self.logs()].count("tick_ok"), 1)

    def test_other_jobs(self):
        self.assertEqual(jobs.run(self.x, {"job": "init"}), {"seeded": False, "setup": False})
        self.x.store.write(put("USER", key(1), {"id": 1, "username": "a", "email": "", "pass": "", "epoch": 4, "link_sha": "x"}))
        self.assertEqual(jobs.run(self.x, {"job": "lockdown"}), {"users": 1})
        u = self.x.store.get("USER", key(1))
        self.assertEqual((u["epoch"], u["link_sha"]), (5, ""))
        self.assertEqual(self.x.store.get("SETTING", "stripe")["closed"], 1)     # a restored shop may not sell yet
        with self.assertRaises(ValueError):
            jobs.run(self.x, {})

    def test_the_shop_is_told_about_the_mailbox(self):
        for ready in (False, True, False):
            with patch.object(jobs.mail, "ready", lambda x: ready):
                jobs._mailbox(self.x)
            self.x.forget()
            self.assertEqual(self.x.conf("mail"), {**self.x.conf("mail"), "name": "mail", "ready": int(ready)})

    def test_the_price_history_starts_although_a_tick_came_first(self):
        d = tempfile.mkdtemp(prefix="slab-market-")
        self.addCleanup(shutil.rmtree, d)
        client, table = open_table(d)
        self.addCleanup(client.close)
        self.x.store, self.x.memo = Store(client, table, lambda: self.t), {}
        jobs.run(self.x, {"job": "tick"})
        self.assertTrue(jobs.run(self.x, {"job": "init"})["seeded"])
        p = self.product()
        n = len(self.x.store.query("PRICELOG"))
        jobs.run(self.x, {"job": "init"})       # every deploy runs it again
        self.assertEqual(len(self.x.store.query("PRICELOG")), n)
        self.t += MIN
        jobs.sale.manage(self.x, "POST", 0, {"products": [p["id"]], "kind": "percent", "value": 20, "active": 1})
        self.assertEqual(jobs.sale.offer(self.x, p)["was"], p["price"])

    def test_after_a_restore_nothing_is_sent_again(self):
        self.join("a", "b")
        i, sub = self.campaign(), self.x.store.next_id("sub")
        draft = self.campaign(send=False)
        self.add()
        jobs.run(self.x, {"job": "lockdown"})
        self.run_with(lambda x, e: self.fail("sent"))
        self.assertEqual((self.box, self.x.store.query("JOB")), ([], []))
        self.assertEqual((self.state(i)[0], self.state(draft)[0]), (market.PAUSED, market.DRAFT))
        self.assertEqual(self.x.store.get("CAMPAIGN", key(i))["error"], market.RESTORED)
        self.assertGreater(self.x.store.next_id("sub"), sub + 1000)     # old signed links hit nobody new


class Waits(Case):
    def test_order_failure_and_clean_up(self):
        x, a, b = self.x, self.product("trissa-i-alm", stock=0, soon=1), self.product("bookmatch-ek", stock=0, soon=1)
        self.assertFalse(market.wait_for(x, a["id"], "x"))
        market.wait_for(x, str(b["id"]), "eva@example.test")
        for e in ("eva@example.test", "EVA@example.test", "bo@example.test", "cia@example.test"):
            self.assertTrue(market.wait_for(x, a["id"], e))
        self.assertTrue(market.wait_for(x, 999, "eva@example.test"))
        counts = self.api("waits")
        self.assertEqual(counts, {str(a["id"]): 3, str(b["id"]): 1})
        self.assertEqual(list(counts), sorted(counts, key=int))
        self.pump()
        self.assertEqual(self.box, [])          # still sold out
        self.product("trissa-i-alm", stock=1)
        self.product("bookmatch-ek", stock=1)
        self.answer = {"bo@example.test": "no", "cia@example.test": "silence"}
        self.pump()
        self.assertEqual([(m[0], m[1]) for m in self.box], [("eva@example.test", b["name"] + " finns igen"), ("eva@example.test", a["name"] + " finns igen"),
                                                            ("cia@example.test", a["name"] + " finns igen")])
        self.assertEqual([(w["email"], w["state"], w["tries"]) for w in x.store.query("WAIT")], [("bo@example.test", "new", 1)])
        self.assertEqual(x.store.count("MAILLOG"), 3)
        self.answer = {"bo@example.test": "crash"}
        self.pump()                             # not again within the hour
        self.t += HOUR + 1
        with self.assertRaises(Crash):
            self.pump()
        self.answer = {}
        self.t += HOUR // 2
        self.pump()
        self.assertEqual(x.store.query("WAIT")[0]["state"], "sending")
        self.t += HOUR
        self.pump()
        self.assertEqual((x.store.query("WAIT"), len(self.box)), ([], 3))

    def test_given_up_after_five_tries_and_a_new_sign_up_works(self):
        p = self.product(stock=0, soon=1)
        market.wait_for(self.x, p["id"], "eva@example.test")
        self.product(stock=1)
        self.answer = {"eva@example.test": "no"}
        for left in (1, 1, 1, 1, 0):
            self.pump()
            self.assertEqual(len(self.x.store.query("WAIT")), left)
            self.t += HOUR + 1
        self.assertEqual([r["level"] for r in self.logs() if r["event"] == "wait_given_up"], ["ERROR"])
        self.assertNotIn("eva@", json.dumps(self.logs()))
        self.answer = {}
        self.product(stock=0)
        market.wait_for(self.x, p["id"], "eva@example.test")
        self.product(stock=1)
        self.pump()
        self.assertEqual(self.to("finns igen"), ["eva@example.test"])

    def test_nothing_goes_out_while_the_shop_is_closed(self):
        p = self.product(stock=0, soon=1)
        market.wait_for(self.x, p["id"], "eva@example.test")
        self.product(stock=1)
        self.join("a")
        i = self.campaign()
        close = lambda n: self.x.store.write(update("SETTING", "stripe", "SET #closed = :n", n=n))  # noqa: E731
        close(1)
        self.pump()
        self.assertEqual((self.box, len(self.x.store.query("WAIT")), self.state(i)[0]), ([], 1, market.SENDING))
        close(0)
        self.pump()
        self.assertEqual((sorted(self.to()), self.x.store.query("WAIT")), (["a@example.test", "eva@example.test"], []))

    def test_closing_the_shop_stops_a_run_that_is_going(self):
        p = self.product(stock=0, soon=1)
        for n in ("eva", "ida"):
            market.wait_for(self.x, p["id"], n + "@example.test")
        self.product(stock=1)
        self.join("a", "b")
        i = self.campaign()
        shop = lambda n: self.x.store.write(update("SETTING", "stripe", "SET #closed = :n", n=n))  # noqa: E731
        self.answer = {n + "@example.test": lambda: shop(1) for n in ("eva", "ida", "a", "b")}
        for sent, waits, state in ((1, 1, "Skickas"), (2, 0, "Skickas"), (3, 0, "Skickas"), (4, 0, "Skickad")):    # one mail, then closed
            shop(0)
            self.pump()
            self.pump()
            self.assertEqual((len(self.box), len(self.x.store.query("WAIT")), self.state(i)[0]), (sent, waits, state))
        self.assertEqual(sorted(self.to()), [n + "@example.test" for n in ("a", "b", "eva", "ida")])

    def test_a_deleted_product(self):
        a = self.product(stock=0, soon=1)
        market.wait_for(self.x, a["id"], "eva@example.test")
        self.x.store.write(delete("PRODUCT", key(a["id"])))
        self.assertEqual(self.api("waits"), {})
        self.pump()
        self.assertEqual((self.x.store.query("WAIT"), self.box), ([], []))


class Campaigns(Case):
    def test_one_refused_address_does_not_stop_the_others(self):
        self.join("anna", "bo", "cia")
        self.answer = {"bo@example.test": "no"}
        i = self.campaign()
        self.pump()
        self.assertEqual(self.to(), ["anna@example.test", "cia@example.test"])
        self.assertEqual(self.state(i), ("Skickad", 2, 1))
        html, headers = self.box[0][3], self.box[0][4]
        self.assertIn("God &#60;b&#62;jul", html)
        t = headers["List-Unsubscribe"].split("t=")[1][:-1]
        self.assertEqual(market.leaving(self.x, t)["email"], "anna@example.test")
        self.pump()
        self.assertEqual(len(self.box), 2)

    def test_crash_after_the_claim(self):
        self.join("anna", "bo", "cia")
        self.answer = {"bo@example.test": "crash"}
        i = self.campaign()
        with self.assertRaises(Crash):
            self.pump()
        self.answer = {}
        self.x.store.write(update("LEASE#pump", "-", "SET #owner = :o, #until = :u", upsert=True, o="x", u=self.t + 100_000))
        self.pump()             # another run still holds the queue
        self.assertEqual(self.to(), ["anna@example.test"])
        self.t += 100_001
        self.pump()
        self.assertEqual(self.to(), ["anna@example.test", "cia@example.test"])
        self.assertEqual(self.state(i)[0], "Skickad")

    def test_the_code_ends_midway(self):
        self.join("anna", "bo")
        d = self.api("discounts", "POST", {"code": "JUL20", "value": 20, "active": 1})["id"]
        i = self.campaign(discount_id=d)
        self.answer = {"anna@example.test": lambda: self.x.store.write(update("DISCOUNT", key(d), "SET #active = :no", no=0))}
        self.pump()
        self.assertEqual(self.to(), ["anna@example.test"])
        self.assertIn("?kod=JUL20", self.box[0][2])
        c = self.api("campaigns")[0]
        self.assertEqual((c["status"], c["error"], c["sent"]), ("Pausad", "Rabattkoden gäller inte längre.", 1))
        self.x.store.write(update("DISCOUNT", key(d), "SET #active = :yes", yes=1))
        self.answer = {}
        self.api(f"campaigns/{i}/resume", "POST")
        self.pump()
        self.assertEqual((self.to(), self.state(i)), (["anna@example.test", "bo@example.test"], ("Skickad", 2, 0)))

    def test_confirmed_after_the_start_gets_nothing(self):
        self.join("anna")
        i = self.campaign()
        self.t += 1000
        self.join("bo")
        self.pump()
        self.assertEqual((self.to(), self.state(i)), (["anna@example.test"], ("Skickad", 1, 0)))

    def test_the_unsubscribe_link_of_a_test_mail(self):
        i = self.campaign(send=False)
        c = self.x.store.get("CAMPAIGN", key(i))
        self.assertIn("/avsluta?test\n", market.letter(self.x, c, None)[1] + "\n")

    def test_leaving_while_the_queue_runs(self):
        self.join("anna", "bo")
        self.campaign()
        self.answer = {"anna@example.test": lambda: market.leave(self.x, vault.sign(self.x, "sluta", 2))}
        self.pump()
        self.assertEqual(self.to(), ["anna@example.test"])

    def test_pause_and_resume_twice(self):
        self.join("anna", "bo", "cia")
        i = self.campaign()
        pause = lambda: self.api(f"campaigns/{i}/pause", "POST")  # noqa: E731
        self.answer = {"anna@example.test": "no", "bo@example.test": pause}
        self.pump()
        self.assertEqual((self.to(), self.state(i)), (["bo@example.test"], ("Pausad", 1, 1)))
        self.api(f"campaigns/{i}/resume", "POST")
        self.assertEqual(self.state(i), ("Skickas", 1, 0))
        self.api(f"campaigns/{i}/resume", "POST")       # a second press changes nothing
        self.pump()
        self.assertEqual(self.state(i), ("Skickad", 2, 1))
        self.api(f"campaigns/{i}/resume", "POST")       # finished: stays finished
        self.assertEqual(self.state(i)[0], "Skickad")
        self.assertEqual(self.to(), ["bo@example.test", "cia@example.test"])

    def test_failed_addresses_get_one_new_try_after_resume(self):
        self.join(*"abcdefg")
        self.answer = {f"{n}@example.test": "no" for n in "abcde"}
        i = self.campaign()
        self.pump()
        c = self.api("campaigns")[0]
        self.assertEqual((c["status"], c["failed"], self.box), ("Pausad", 5, []))
        self.assertEqual(c["error"], "Mejlservern tar inte emot. Kontrollera e-postinställningarna och fortsätt sedan.")
        self.assertIn("campaign_paused", [r["event"] for r in self.logs()])
        self.answer = {"a@example.test": "no"}
        self.api(f"campaigns/{i}/resume", "POST")
        self.pump()
        self.assertEqual((self.state(i), self.to()), (("Skickad", 6, 1), [f"{n}@example.test" for n in "bcdefg"]))

    def test_two_silent_answers_pause_and_are_never_repeated(self):
        self.join("a", "b", "c")
        self.answer = {"a@example.test": "silence", "b@example.test": "silence"}
        i = self.campaign()
        self.pump()
        self.assertEqual(self.state(i), ("Pausad", 0, 2))
        self.answer = {}
        self.api(f"campaigns/{i}/resume", "POST")
        self.pump()
        self.assertEqual((self.to(), self.state(i)), ([f"{n}@example.test" for n in "abc"], ("Skickad", 1, 2)))
        self.assertEqual(self.x.store.count("MAILLOG"), 3)

    def test_daily_limit_and_time(self):
        self.join("a", "b", "c")
        self.api("welcome", "PUT", {"on": 1, "value": 10, "daily": 2})
        i = self.campaign()
        self.x.deadline = time.monotonic() + 20
        self.pump()
        self.assertEqual(self.box, [])
        self.x.deadline = time.monotonic() + 80
        self.pump()
        self.pump()
        self.assertEqual((self.state(i), self.api("welcome")["left"]), (("Skickas", 2, 0), 0))
        self.t += DAY + 1
        self.pump()
        self.assertEqual(self.state(i), ("Skickad", 3, 0))

    def test_two_queues_at_once_send_one_mail_each(self):
        self.join(*"abcd")
        i = self.campaign()
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _: market.pump(replace(self.x, memo={}), time.monotonic() + 50), range(3)))
        self.assertEqual((sorted(self.to()), self.state(i)), ([f"{n}@example.test" for n in "abcd"], ("Skickad", 4, 0)))

    def test_oldest_first(self):
        self.join("a")
        one, two = self.campaign(send=False, subject="Ett"), self.campaign(send=False, subject="Två")
        for i in (two, one):
            self.api(f"campaigns/{i}/send", "POST", {"version": 1})
            self.t += 1000
        self.pump()
        self.assertEqual([m[1] for m in self.box], ["Två", "Ett"])

    def test_deleting_a_subscriber_or_a_campaign(self):
        self.join("a", "b")
        i = self.campaign()
        self.answer = {"b@example.test": lambda: self.api("subscribers/2", "DELETE")}
        self.pump()
        self.assertEqual(self.state(i), ("Skickad", 1, 0))
        self.api("subscribers/1", "DELETE")
        self.assertEqual((self.state(i), self.x.store.query(f"SEND#{i}")), (("Skickad", 0, 0), []))
        self.join("c")
        j = self.campaign()
        self.bad("Pausa utskicket först", self.api, f"campaigns/{j}", "DELETE")
        self.pump()
        self.api(f"campaigns/{j}", "DELETE")
        self.assertEqual(self.x.store.query(f"SEND#{j}"), [])
        self.bad("Finns inte längre", self.api, f"campaigns/{j}", "DELETE", http=404)

    def test_admin(self):
        b = {"subject": " God \n jul ", "heading": "H", "body": "B", "image": "/img/hero.jpg", "link": "constructor"}
        self.bad("Ogiltig bild", self.api, "campaigns", "POST", {**b, "image": "https://evil.example/x.png"})
        self.bad("Rabattkoden finns inte längre", self.api, "campaigns", "POST", {**b, "discount_id": 9})
        i = self.api("campaigns", "POST", b)["id"]
        self.assertEqual(self.api("campaigns"), [{
            "id": i, "subject": "God jul", "heading": "H", "body": "B", "image": "/img/hero.jpg", "discount_id": None, "link": "bordsplankor",
            "button": "", "products": 0, "status": "Utkast", "created": js.iso(self.t), "started": None, "error": "", "version": 1,
            "sent": 0, "failed": 0, "orders": 0}])
        self.bad("Det finns inga prenumeranter än", self.api, f"campaigns/{i}/send", "POST", {"version": 1})
        self.assertEqual(self.api(f"campaigns/{i}", "PUT", {**b, "version": 1}), {"id": i})
        self.bad("Någon annan har ändrat detta. Ladda om och försök igen.", self.api, f"campaigns/{i}", "PUT", {**b, "version": 1}, http=409)
        self.x.store.write(put("USER", key(1), {"id": 1, "email": ""}))
        self.bad("Lägg till din e-post under Konton först", self.api, f"campaigns/{i}/test", "POST")
        self.x.store.write(put("USER", key(1), {"id": 1, "email": "agare@example.test"}, cond=""))
        self.assertEqual(self.api(f"campaigns/{i}/test", "POST"), {"to": "agare@example.test"})
        self.assertEqual(self.to("Test: God jul"), ["agare@example.test"])
        self.answer = {"agare@example.test": "no"}
        self.bad("Mejlet kunde inte skickas. Kontrollera e-postinställningarna.", self.api, f"campaigns/{i}/test", "POST")
        self.join("a")
        self.bad("Någon annan har ändrat detta. Ladda om och försök igen.", self.api, f"campaigns/{i}/send", "POST", {"version": 9}, http=409)
        self.assertEqual(self.api(f"campaigns/{i}/send", "POST", {"version": 2}), {})
        self.bad("Utskicket är redan skickat. Gör en kopia i stället.", self.api, f"campaigns/{i}", "PUT", {**b, "version": 2})
        self.assertIsNone(self.api(f"campaigns/{i}/other", "POST"))
        self.assertIsNone(self.api("products"))
        html = self.api("campaigns/preview", "POST", {"products": 1})["html"]
        self.assertIn("Rubrik", html)
        self.assertIn('src="/img/', html)

    def test_orders_with_the_code(self):
        d = self.api("discounts", "POST", {"code": "JUL20", "value": 20, "active": 1})["id"]
        self.campaign(send=False, discount_id=d)
        good = {"kind": "order", "test": 0, "paid": 1, "status": "Ny", "discount_id": d, "hidden": 1}
        for n, over in enumerate(({}, {"test": 1}, {"paid": 0}, {"status": "Avbruten"}, {"kind": "fraga"}, {"discount_id": None}), 1):
            self.x.store.write(put("ORDER", key(n), {"id": n, **good, **over}))
        self.assertEqual(self.api("campaigns")[0]["orders"], 1)


class Lists(Case):
    def test_woods_and_templates(self):
        n = len(self.api("woods"))
        self.assertEqual(len(self.api("woods", "POST", {"name": "Örtträ"})), n + 1)
        rows = self.api("woods", "POST", {"name": "örtTRÄ"})
        self.assertEqual((len(rows), rows[-1]["name"], list(rows[0])), (n + 1, "Örtträ", ["id", "name"]))
        self.assertEqual(len(self.api(f"woods/{rows[-1]['id']}", "DELETE")), n)
        self.bad("Träslaget måste fyllas i", self.api, "woods", "POST", {})
        p, n = self.product(), len(self.api("templates"))
        rows = self.api("templates", "POST", {"from": p["id"], "name": "Min"})
        self.assertEqual((len(rows), rows[-1]["name"], rows[-1]["data"]["name"]), (n + 1, "Min", p["name"]))
        self.assertEqual(list(rows[-1]["data"])[-1], "specs")
        self.assertEqual(len(self.api(f"templates/{rows[-1]['id']}", "DELETE")), n)
        self.bad("Finns inte längre", self.api, "templates", "POST", {"from": 999, "name": "x"}, http=404)


if __name__ == "__main__":
    unittest.main()

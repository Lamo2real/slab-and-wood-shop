"""Returns: a customer can always undo, money goes back once, and every message gets a receipt. Pretend Stripe, pretend table."""
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from unittest import mock

from slab import jobs, js, orders, refunds, returns, shop, stats, stripe
from slab.check import Bad
from slab.orders import CANCELLED
from slab.store import key, update
from slab.wire import Query
from tests import test_money as money

ME = {"id": 1, "username": "anna"}


class Returns(money.Money):
    # ---------- helpers ----------
    def setUp(self):
        super().setUp()
        self.x = replace(self.x, kick=lambda: None)  # the mails wait until a test sends them

    def now(self, o): return orders.by_id(self.x, o["id"])
    def give(self, o, kr, seen=None): return refunds.give(self.ctx(), self.now(o), kr, refunds.back(self.now(o)) if seen is None else seen, "anna")
    def rows(self, o): return refunds.rows(self.x, o["id"])
    def jobs(self): return sorted(j["kind"] for j in self.x.store.query("JOB"))
    def staff(self, m, path, **b): return returns.manage(self.ctx(), m, path.split("/"), b, ME)
    def get(self, path, q=""): return shop.shop_get(self.ctx(), path, Query(q))
    def post(self, path, **f): return shop.shop_post(self.ctx(), path, Query(js.form(f.items())))
    def posted(self): return [c for c in self.fake.calls if c[0] == "POST refunds"]

    def sale(self, **over):
        if not stripe.connected(self.ctx()):
            self.live()
        o = self.paid(**over)
        self.x.store.purge([("JOB", j["id"]) for j in self.x.store.query("JOB")])
        return o

    def mails(self):
        sent = []
        with mock.patch("slab.mail.send", lambda x, to, subject, text, html=None, headers=None: sent.append((to, subject, text))), \
                mock.patch("slab.mail.ready", lambda x: True), mock.patch("slab.mail.own", lambda x: "butik@example.test"):
            jobs.send_mails(self.ctx(), money.time.monotonic() + 20)
        return sent

    # ---------- money ----------
    def test_whole_refund(self):
        o = self.sale()
        r = self.give(o, o["amount"])
        self.assertEqual((r["status"], self.now(o)["refunded"], refunds.left(self.now(o))), ("succeeded", o["amount"], 0))
        name, body, head = self.posted()[0]
        self.assertEqual((body["amount"], body["payment_intent"], body["metadata[order]"]), (str(o["amount"] * 100), "pi_" + o["session"], o["ref"]))
        self.assertEqual(self.jobs(), ["refund"])
        self.assertFalse(self.x.store.query("REFUNDING"))
        with self.assertRaisesRegex(Bad, "högst 0 kr"):
            self.give(o, 1)
        self.assertEqual(len(self.posted()), 1)

    def test_parts_never_more_than_paid(self):
        o = self.sale()
        self.give(o, 100), self.give(o, 100)
        self.assertEqual((self.now(o)["refunded"], len(self.rows(o)), len(self.posted())), (200, 2, 2))
        for bad in (o["amount"] - 199, 0, "", "tio", -5, 1.5):
            with self.assertRaises(Bad):
                self.give(o, bad)
        self.assertEqual(len(self.posted()), 2)

    def test_two_clicks_pay_once(self):
        o = self.sale()

        def click():
            try:
                return self.give(o, 100, 0)["status"]
            except Bad as e:
                return e.http
        self.assertEqual(sorted(map(str, self.many(6, click))), ["409"] * 5 + ["succeeded"])
        self.assertEqual((self.now(o)["refunded"], len(self.posted())), (100, 1))

    def test_lost_answer_is_not_paid_twice(self):
        o = self.sale()
        self.fake.lose = 1
        self.assertEqual(self.give(o, 500)["status"], "asked")
        self.assertEqual((self.now(o)["refunded"], self.jobs()), (500, []))  # held back, and nobody is told yet
        with self.assertRaises(Bad):
            orders.remove(self.ctx(), self.set(o, "Hämtad"))
        jobs.tick(self.ctx())
        self.assertEqual((self.rows(o)[0]["status"], self.now(o)["refunded"], len(self.fake.refunds)), ("succeeded", 500, 1))
        self.assertEqual(len(self.posted()), 1)

    def set(self, o, status):
        orders.set_status(self.ctx(), o["id"], status)
        return o["id"]

    def test_refund_that_never_arrived_is_asked_again(self):
        o = self.sale()
        self.fake.fail["POST refunds"] = (500, {})
        self.assertEqual(self.give(o, 500)["status"], "asked")
        refunds.sweep(self.ctx())
        self.assertEqual(self.rows(o)[0]["status"], "asked")
        self.fake.fail.clear()
        refunds.sweep(self.ctx())
        self.assertEqual(self.rows(o)[0]["status"], "succeeded")
        self.assertEqual(len({{k.lower(): v for k, v in h.items()}["idempotency-key"] for _, _, h in self.posted()}), 1)

    def test_after_a_day_it_is_given_up(self):
        o = self.sale()
        self.fake.fail["POST refunds"] = (500, {})
        self.give(o, 500)
        self.fake.fail.clear()
        self.time, before = 24 * 3_600_000, len(self.posted())
        refunds.sweep(self.ctx())
        self.assertEqual((self.rows(o)[0]["status"], self.now(o)["refunded"], len(self.posted())), ("failed", 0, before))
        self.assertEqual(self.jobs(), ["refund_failed"])

    def test_clear_no_leaves_nothing(self):
        o = self.sale()
        for code, said in ((400, "charge_disputed"), (403, ""), (401, "")):
            self.fake.fail["POST refunds"] = (code, {"error": {"message": "nej", "code": said}})
            with self.assertRaisesRegex(stripe.StripeError, "tvisten" if said else "."):
                self.give(o, 500)
            self.assertEqual((self.now(o)["refunded"], self.rows(o), self.x.store.query("REFUNDING"), self.jobs()), (0, [], [], []))

    def test_order_from_before_refunds(self):
        o = self.sale()
        for c in ("intent", "refunded", "case", "collected"):
            self.x.store.write(update("ORDER", key(o["id"]), f"REMOVE #{c}"))
        self.x.store.purge([("CS#pi_" + o["session"], "-")])
        self.assertEqual(self.give(o, 500)["status"], "succeeded")
        self.assertEqual((self.now(o)["refunded"], self.now(o)["intent"]), (500, "pi_" + o["session"]))
        self.assertTrue(orders.by_session(self.x, "pi_" + o["session"]))

    def test_payment_page_unreadable(self):
        o = self.sale()
        self.x.store.write(update("ORDER", key(o["id"]), "SET #intent = :e", e=""))
        self.fake.fail["GET checkout"] = (500, {})
        with self.assertRaises(stripe.StripeError):
            self.give(o, 500)
        self.assertEqual((self.now(o)["refunded"], self.posted()), (0, []))

    def hook(self, kind, thing):
        raw = js.dumps({"type": kind, "data": {"object": thing}}).encode()
        t = str(self.x.now() // 1000)
        sig = money.hmac.new(b"pretend-hook", f"{t}.".encode() + raw, money.hashlib.sha256).hexdigest()
        x = self.ctx()
        with mock.patch.object(type(x), "conf", lambda s, n: {**(s.store.get("SETTING", n) or {}), **({"hook_secret": "x"} if n == "stripe" else {})}), \
                mock.patch.object(stripe, "_open", lambda x, sealed: "pretend-hook" if sealed == "x" else x.vault.open(sealed)):
            return stripe.webhook(x, raw, f"t={t},v1={sig}")

    def test_refund_fails_later(self):
        o = self.sale()
        self.give(o, 500)
        re = next(iter(self.fake.refunds.values()))
        re.update(status="failed", failure_reason="expired_or_canceled_card")
        self.assertEqual(self.hook("refund.failed", {**re, "status": "succeeded"}), 200)  # Stripe is asked, the message is not believed
        self.assertEqual((self.rows(o)[0]["status"], self.now(o)["refunded"], self.jobs()), ("failed", 0, ["refund", "refund_failed"]))
        self.hook("refund.failed", re)
        self.assertEqual(self.jobs(), ["refund", "refund_failed"])  # told once
        text = " ".join(t for _, _, t in self.mails())
        self.assertIn("kom inte fram", text)
        self.assertEqual(self.give(o, 500)["status"], "succeeded")

    def test_refund_made_at_stripe(self):
        o = self.sale()
        re = self.fake.refunds["re_x"] = {"id": "re_x", "amount": 30050, "status": "pending", "payment_intent": "pi_" + o["session"], "metadata": {}}
        self.hook("refund.created", re), self.hook("refund.created", re)
        self.assertEqual((self.now(o)["refunded"], len(self.rows(o)), self.rows(o)[0]["by"]), (301, 1, "Stripe"))
        self.assertEqual(self.hook("refund.created", {**re, "payment_intent": "pi_other"}), 200)
        self.assertEqual(self.hook("refund.created", {"id": "re_y", "payment_intent": None}), 200)

    def test_unpaid_waiting_and_question(self):
        self.live()
        _, o = self.buy()
        with self.assertRaises(Bad):
            self.give(o, 10)
        orders.release(self.ctx(), o)
        with self.assertRaisesRegex(Bad, "inte betald"):
            self.give(o, 10)
        self.assertFalse(self.posted())

    def test_test_order_moves_no_money(self):
        _, o = self.buy(pay="Test")
        self.assertEqual(self.give(o, o["amount"])["status"], "succeeded")
        self.assertEqual((self.fake.calls, self.jobs()), ([], []))

    def test_key_without_the_right(self):
        self.fake.fail["POST refunds"] = (403, {"error": {"message": "no"}})
        with self.assertRaisesRegex(stripe.StripeError, "Charges and Refunds"):
            stripe.connect(self.x, money.LIVE)
        self.assertFalse(self.setting()["key"])

    def test_restock_closes_everything(self):
        o = self.sale()
        self.post("/angra", order=o["ref"], namn="Åsa", epost=o["email"], bekrafta=1)
        self.assertEqual((self.product()["stock"], self.now(o)["case"]), (0, returns.UNDO))
        self.staff("POST", f"returns/{o['id']}/refund", amount=o["amount"], seen=0, restock=True)
        now = self.now(o)
        self.assertEqual((self.product()["stock"], now["status"], now["case"], now["refunded"]), (1, CANCELLED, "", o["amount"]))
        with self.assertRaisesRegex(Bad, "återbetalda"):
            orders.set_status(self.ctx(), o["id"], "Ny")
        orders.remove(self.ctx(), o["id"])
        self.assertEqual((self.x.store.query("CASE"), len(self.rows(o))), ([], 1))  # the bookkeeping stays, the person does not

    def test_statistics(self):
        now = "2026-12-28T12:00:00Z"
        row = {**stats.ORDER, "kind": "order", "paid": 1, "status": "Hämtad", "created": now, "amount": 1000}
        run = lambda *o: stats.stats({"orders": list(o), "products": [], "waits": [], "subscribers": []}, "", now)
        r = run(row, {**row, "refunded": 300}, {**row, "refunded": 1000}, {**row, "status": CANCELLED, "refunded": 1000})
        self.assertEqual((r["total"], r["n"], r["cancelled"]), (1700, 2, {"n": 2, "kr": 2000}))

    # ---------- the customer ----------
    def test_undo_in_two_steps(self):
        o = self.sale()
        page = self.get("/angra", f"o={o['ref']}&t={o['token']}").html
        self.assertIn(f'value="{o["ref"]}"', page)
        self.assertIn('value="Kund@example.test"', page)
        check = self.post("/angra", order=o["ref"], namn="Åsa", epost="KUND@example.test").html
        self.assertIn("Bekräfta att jag ångrar avtalet", check)
        self.assertIn(o["product_name"], check)
        self.assertFalse(self.x.store.query("CASE"))
        for _ in range(8):  # pressed again, reloaded: one message, and never "too many"
            done = self.post("/angra", order=o["ref"].lower(), namn="Åsa", epost="kund@example.test", bekrafta=1)
            self.assertEqual(done.code, 200)
            self.assertIn("Vi har fått ditt meddelande", done.html)
        self.assertEqual((len(self.x.store.query("CASE")), self.jobs()), (1, ["case", "case_shop"]))
        mails = dict((to, text) for to, _, text in self.mails())
        self.assertIn("Jag ångrar köpet", mails["kund@example.test"])
        self.assertRegex(mails["kund@example.test"], r"Mottaget: \d+ \w+ \d{4} kl\. \d\d:\d\d:\d\d, svensk tid")
        self.assertNotIn("Åsa", mails["butik@example.test"])

    def test_unknown_number_still_counts(self):
        o = self.sale()
        for f in ({"order": o["ref"], "epost": "annan@example.test"}, {"order": "NS-00000000", "epost": "b@example.test"}):
            page = self.post("/angra", namn="Bo", **f).html
            self.assertIn("Vi hittar ingen beställning", page)
            self.assertNotIn(o["product_name"], page.split("<main>")[1].split("</main>")[0])
            self.assertIn("Vi har fått ditt meddelande", self.post("/angra", namn="Bo", bekrafta=1, **f).html)
        self.assertFalse(self.x.store.query("CASE"))
        self.assertIn("ÅNGRAT KÖP", next(q for q in self.x.store.query("ORDER") if q["kind"] == "question")["message"])
        self.assertEqual(self.jobs(), ["case", "case", "question_shop", "question_shop"])
        self.assertEqual({to for to, _, _ in self.mails()}, {"annan@example.test", "b@example.test", "butik@example.test"})

    def test_claim(self):
        o = self.sale()
        r = self.post("/reklamera", order=o["ref"], namn="Åsa", epost=o["email"], fel="<b>Sprucken</b>", vill="Laga varan")
        self.assertIn("&#60;b&#62;Sprucken", r.html)
        self.assertEqual((self.now(o)["case"], orders.listing(self.ctx())[0]["case"]), (returns.CLAIM, returns.CLAIM))
        for bad in ({"fel": ""}, {"epost": "x"}, {"namn": ""}, {"namn": "https://spam.test"}):
            self.assertEqual(self.post("/reklamera", **{"namn": "A", "epost": "a@b.se", "fel": "x", **bad}).code, 400)
        self.assertEqual([self.post("/reklamera", namn="A", epost="a@b.se", fel=str(i)).code for i in range(6)], [200] * 5 + [429])
        self.assertEqual(self.post("/reklamera", webb="x").code, 303)

    def test_refusal_names_the_board(self):
        o = self.sale()
        self.post("/reklamera", order=o["ref"], namn="Åsa", epost=o["email"], fel="Repa")
        c, path = self.staff("GET", f"returns/{o['id']}").body["cases"][0], f"returns/{o['id']}/case"
        with self.assertRaises(Bad):
            self.staff("PUT", path, id=c["id"], status="Nekad", answer="")
        with self.assertRaises(Bad):
            orders.remove(self.ctx(), self.set(o, "Hämtad"))
        self.staff("PUT", "terms", days=30, arn="nej", company="Provbolaget AB")
        self.mails()
        self.staff("PUT", path, id=c["id"], status="Nekad", answer="Repan syns på bilden.")
        (to, _, text), = self.mails()
        self.assertEqual(to, o["email"])
        for part in ("Repan syns", "Box 174, 101 23 Stockholm", "www.arn.se", "Vi deltar inte"):
            self.assertIn(part, text)
        self.assertEqual(self.now(o)["case"], "")
        with self.assertRaises(Bad):
            self.staff("PUT", path, id=c["id"], status="Nekad", answer="igen")

    def test_staff_register(self):
        o = self.sale()
        self.staff("POST", f"returns/{o['id']}/case", kind="undo", what="Ringde")
        self.assertEqual([(c["kind"], c["by"], c["late"]) for c in self.staff("GET", f"returns/{o['id']}").body["cases"]], [(returns.UNDO, "anna", False)])
        for path, b in ((f"returns/{o['id']}/case", {"kind": "claim"}), (f"returns/{o['id']}/case", {"kind": "x"}), ("returns/999", {}), (f"returns/{o['id']}/x", {})):
            with self.assertRaises(Bad):
                self.staff("POST", path, **b)

    def test_test_order_gets_no_mail(self):
        _, o = self.buy(pay="Test")
        page = self.post("/angra", order=o["ref"], namn="Åsa", epost=o["email"], bekrafta=1).html
        self.assertIn("testorder", page)
        self.assertEqual(self.jobs(), [])

    # ---------- terms and time ----------
    def test_terms(self):
        for b in ({"days": 13}, {"days": ""}, {"days": 14, "arn": "kanske"}):
            with self.assertRaises(Bad):
                self.staff("PUT", "terms", **b)
        page = self.get("/kopvillkor").html
        for part in ("14 dagars ångerrätt", "info@slabandwoodshop.se", "070-781 80 46", "i tre år", "Ångerblankett", "Box 174", 'href="/angra"'):
            self.assertIn(part, page)
        self.staff("PUT", "terms", days="60", free="1", company="<Prov> AB", orgnr="556000-0000", extra="Hej")
        page = self.get("/kopvillkor").html
        for part in ("60 dagars ångerrätt", "Lagen ger dig 14 dagar", "Vi betalar returen", "&#60;Prov&#62; AB", "556000-0000"):
            self.assertIn(part, page)
        self.assertIn("60 dagars ångerrätt", self.get("/kassa/" + self.p["slug"]).html)

    def test_order_mail_has_it_all(self):
        self.live()
        o = self.paid()
        text = next(t for to, _, t in self.mails() if to == o["email"])
        for part in ("ÅNGERRÄTT", "ÅNGERBLANKETT", "FEL PÅ VARAN", f"/angra?o={o['ref']}&t={o['token']}", "/reklamera", "info@slabandwoodshop.se", "frakten själv", "www.arn.se"):
            self.assertIn(part, text)

    def test_links_on_every_page(self):
        for path in ("/", "/kontakt", "/bordsplankor", "/produkt/" + self.p["slug"], "/finns-inte"):
            self.assertIn('href="/angra">Ångra avtalet här</a>', self.get(path).html)

    def test_last_day(self):
        at = lambda y, m, d, h=12: int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp() * 1000)
        for got, last in ((at(2026, 12, 1), "2026-12-15"), (at(2026, 12, 10), "2026-12-28"),      # Christmas Eve, then a weekend
                          (at(2026, 12, 17), "2027-01-04"), (at(2027, 3, 12), "2027-03-30"),      # New Year; Good Friday to Easter Monday
                          (at(2027, 6, 11), "2027-06-28"), (at(2027, 4, 22), "2027-05-07"),       # Midsummer Eve; Ascension Day
                          (at(2026, 11, 30, 23), "2026-12-15")):                                   # already the next day in Sweden
            self.assertEqual(returns.last_day(got, 14), last)

    def test_collected_day(self):
        o = self.sale()
        self.set(o, "Hämtad")
        d = self.staff("GET", f"returns/{o['id']}").body
        self.assertEqual(d["last"], returns.last_day(self.now(o)["collected"], 14))
        self.time = 40 * 86_400_000
        self.staff("POST", f"returns/{o['id']}/case", kind="undo")
        self.assertTrue(self.staff("GET", f"returns/{o['id']}").body["cases"][0]["late"])
        self.set(o, "Klar att hämta")
        self.assertEqual(self.now(o)["collected"], 0)

    def test_shop_may_use_these_rows(self):
        iam = (money.Path(__file__).resolve().parents[2] / "infra/iam.tf").read_text("utf-8").split("shop_both = [")[1].split("]")[0]
        for k in ("CASE", "REFUND", "REFUNDING", "RATE#r*"):
            self.assertIn(f'"{k}"', iam)


for name in dir(money.Money):  # only its helpers are wanted here, its tests run in their own file
    if name.startswith("test"):
        setattr(Returns, name, None)

if __name__ == "__main__":
    unittest.main()

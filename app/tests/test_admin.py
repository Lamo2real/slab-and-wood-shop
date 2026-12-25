"""The admin API on the real modules with a pretend DynamoDB. Stripe itself is replaced, nothing leaves this computer."""
import contextlib
import io
import os
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dev.boot import boot  # noqa: E402
from slab import admin, js, mail, store, vault  # noqa: E402
from slab.store import key, put  # noqa: E402
from slab.wire import Request  # noqa: E402

PW, PW2 = "ett-langt-losen", "ett-annat-losen"
PRODUCT = {"name": "Ny planka", "category": "bordsplankor", "price": "1200", "buy_online": True, "stock": 1, "published": True,
           "specs": [{"l": "Mått", "v": "2 m"}], "images": ["/img/barn.jpg"]}
OLD_LINK = "Länken är använd eller för gammal. Be om en ny."


class Case(unittest.TestCase):
    cloud = False

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = {"DATA_DIR": tmp.name}
        if self.cloud:
            env |= {"HTTPS": "1", "SHOP_HOST": "example.test", "ADMIN_HOST": "admin.example.test"}
        self.out = io.StringIO()
        quiet = contextlib.redirect_stdout(self.out)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.x = boot({**env, "PATH": os.environ.get("PATH", "")})
        self.t = self.x.now()
        self.x.now = self.x.store.now = lambda: self.t
        self.kicks = []
        self.x.kick = lambda: self.kicks.append(1)
        self.addCleanup(lambda: self.x.store.client.close())

    def call(self, path, body=None, method=None, sid=""):
        self.x.memo.clear()  # each request has its own memory
        return admin.api(self.x, Request(method or ("POST" if body is not None else "GET"), {"cookie": sid} if sid else {}), path, body or {})

    def ok(self, *a, **k):
        r = self.call(*a, **k)
        self.assertEqual(r.code, 200, r.body)
        return r.body

    def no(self, code, text, *a, **k):
        r = self.call(*a, **k)
        self.assertEqual((r.code, r.body), (code, {"error": text}))

    def account(self, name="anna", **more):
        r = self.call("setup", {"username": name, "email": name + "@example.test", "password": PW, **more})
        self.assertEqual(r.code, 200, r.body)
        return self.sid(r)

    def sid(self, r):
        return r.cookies[0].split(";")[0]

    def login(self, name="anna", pw=PW):
        return self.call("login", {"username": name, "password": pw})

    def link(self, name, sid):
        """A second account and the token of its link."""
        return self.ok("users", {"username": name, "email": name + "@example.test"}, sid=sid)["url"].split("/")[-1]


class Setup(Case):
    def test_first_account(self):
        self.assertEqual(self.ok("start"), {"setup": True, "needLink": False})
        self.no(400, "Lösenordet måste ha minst 10 tecken", "setup", {"username": "a", "email": "a@b.se", "password": "kort"})
        self.no(400, "Användarnamnet får inte innehålla @", "setup", {"username": "a@b", "email": "a@b.se", "password": PW})
        r = self.call("setup", {"username": "Anna", "email": "ANNA@example.test", "password": PW})
        self.assertEqual(r.body, {"id": 1, "username": "Anna"})
        self.assertRegex(r.cookies[0], r"\Asid=[\w-]{43}; HttpOnly; SameSite=Strict; Path=/; Max-Age=1209600\Z")
        self.assertEqual(self.ok("me", sid=self.sid(r)), {"id": 1, "username": "Anna"})
        self.no(403, "Appen är redan klar att använda. Logga in i stället.", "setup", {})
        self.assertEqual(self.ok("start")["setup"], False)
        for name in ("anna", "ANNA", "  anna ", "Anna@Example.test"):
            self.assertEqual(self.login(name).code, 200, name)

    def test_race_gives_one_account(self):
        gate, codes = threading.Barrier(4), []
        real = admin._password

        def slow(p):
            gate.wait(20)
            return real(p)

        def one(i):
            x = self.x.__class__(**{**vars(self.x), "memo": {}})
            codes.append(admin.api(x, Request("POST", {}), "setup", {"username": f"u{i}", "email": f"u{i}@a.se", "password": PW}).code)
        with mock.patch.object(admin, "_password", slow):
            ts = [threading.Thread(target=one, args=(i,)) for i in range(4)]
            [t.start() for t in ts]
            [t.join(30) for t in ts]
        self.assertEqual(sorted(codes), [200, 403, 403, 403])
        self.assertEqual(self.x.store.count("USER"), 1)


class Cloud(Case):
    cloud = True

    def test_link_is_needed_once(self):
        file, f = self.dir / "setup-link.txt", {"username": "a", "email": "a@example.test", "password": PW}
        url = file.read_text().strip()
        self.assertTrue(url.startswith("https://admin.example.test/#/start/"))
        self.assertEqual(self.ok("start"), {"setup": True, "needLink": True})
        for extra in ({}, {"code": "x"}, {"code": None}):
            self.no(403, "Länken stämmer inte. Använd den senaste länken.", "setup", {**f, **extra})
        r = self.call("setup", {**f, "code": url.split("/")[-1]})
        self.assertEqual(r.code, 200)
        self.assertTrue(r.cookies[0].endswith("; Max-Age=1209600; Secure"))
        self.assertFalse(file.exists())
        self.assertEqual(self.call("setup", {**f, "code": url.split("/")[-1]}).code, 403)


class Sessions(Case):
    def test_session_ends(self):
        sid = self.account()
        for bad in ("", "sid=x", "xsid=" + sid[4:]):
            self.no(401, "Logga in igen", "me", sid=bad)
        self.assertEqual(self.ok("me", sid="kod=A; " + sid)["id"], 1)
        r = self.call("logout", {}, sid=sid)
        self.assertEqual(r.cookies, ["sid=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"])
        self.no(401, "Logga in igen", "me", sid=sid)
        sid = self.sid(self.login())
        self.t += 14 * admin.DAY
        self.no(401, "Logga in igen", "me", sid=sid)

    def test_opening_the_app_renews_the_session(self):
        sid = self.account()
        self.t += admin.DAY - 1
        self.assertEqual(self.call("me", sid=sid).cookies, [])
        for _ in range(4):  # 40 days in all
            self.t += 10 * admin.DAY
            self.assertEqual(self.call("me", sid=sid).cookies, [sid + "; HttpOnly; SameSite=Strict; Path=/; Max-Age=1209600"])
        self.assertEqual(self.x.store.get("SESSION#" + vault.sha(sid[4:]))["expires"], self.t + 14 * admin.DAY)
        self.ok("logout", {}, sid=sid)
        self.no(401, "Logga in igen", "me", sid=sid)
        sid = self.sid(self.login())
        self.t += 14 * admin.DAY
        self.no(401, "Logga in igen", "me", sid=sid)

    def test_lockout_and_reset_opens_it(self):
        sid = self.account()
        token = self.link("bo", sid)
        for _ in range(5):
            self.no(401, "Fel användarnamn eller lösenord", "login", {"username": "bo", "password": "fel"})
        self.no(429, "För många försök. Vänta 15 minuter.", "login", {"username": "BO@example.test", "password": PW2})
        self.assertEqual(self.ok("link", {"token": token}), {"username": "bo"})
        self.no(400, "Lösenordet måste ha minst 10 tecken", "reset", {"token": token, "password": "kort"})
        r = self.call("reset", {"token": token, "password": PW2})
        self.assertEqual(self.ok("me", sid=self.sid(r))["username"], "bo")
        self.assertEqual(self.login("bo", PW2).code, 200)
        self.no(400, OLD_LINK, "reset", {"token": token, "password": PW2})
        self.no(400, OLD_LINK, "link", {"token": token})

    def test_lock_ends_and_unknown_names_lock_too(self):
        self.account()
        for _ in range(5):
            self.assertEqual(self.login("ingen").code, 401)
        self.assertEqual(self.login("INGEN").code, 429)
        self.t += admin.QUARTER + 1
        self.assertEqual(self.login("ingen").code, 401)
        for _ in range(7):  # right passwords never lock
            self.assertEqual(self.login().code, 200)

    def test_unknown_name_still_runs_scrypt(self):
        with mock.patch.object(vault, "verify_pw", return_value=True) as v:
            self.assertEqual(self.login("ingen").code, 401)
        v.assert_called_once_with(PW, vault.DUMMY)

    def test_reset_wins_over_a_login_under_way(self):
        sid, real = self.account(), vault.verify_pw
        token = self.link("bo", sid)
        self.ok("reset", {"token": token, "password": PW})
        token = self.ok("users/2", {}, sid=sid)["url"].split("/")[-1]

        def slow(pw, stored):
            with mock.patch.object(vault, "verify_pw", real):
                self.ok("reset", {"token": token, "password": PW2})
            return real(pw, stored)
        with mock.patch.object(vault, "verify_pw", slow):
            r = self.login("bo")
        self.assertEqual(r.code, 200)
        self.no(401, "Logga in igen", "me", sid=self.sid(r))

    def test_newer_link_replaces_older_and_links_age(self):
        sid = self.account()
        first = self.link("bo", sid)
        second = self.ok("users/2", {}, sid=sid)["url"].split("/")[-1]
        self.no(400, OLD_LINK, "link", {"token": first})
        self.assertEqual(self.ok("link", {"token": second})["username"], "bo")
        self.t += 7 * admin.DAY
        self.no(400, OLD_LINK, "link", {"token": second})
        self.no(400, OLD_LINK, "link", {})


class OwnAccount(Case):
    def test_password(self):
        sid = self.account()
        other = self.sid(self.login())
        self.no(400, "Lösenordet stämmer inte", "password", {"old": "fel", "new": PW2}, sid=sid)
        self.no(400, "Lösenordet måste ha minst 10 tecken", "password", {"old": PW, "new": 12}, sid=sid)
        self.assertEqual(self.ok("password", {"old": PW, "new": PW2}, sid=sid), None)
        self.assertEqual(self.ok("me", sid=sid)["id"], 1)
        self.no(401, "Logga in igen", "me", sid=other)
        self.assertEqual((self.login().code, self.login(pw=PW2).code), (401, 200))
        for _ in range(5):
            self.assertEqual(self.call("password", {"old": "fel", "new": PW2}, sid=sid).code, 400)
        self.no(429, "För många försök. Vänta 15 minuter.", "password", {"old": PW2, "new": PW}, sid=sid)

    def test_email(self):
        sid = self.account()
        token = self.link("bo", sid)
        r = self.call("reset", {"token": token, "password": PW})
        bo = self.sid(r)
        self.no(400, "E-postadressen används redan", "email", {"email": "Anna@example.test", "password": PW}, sid=bo)
        for _ in range(2):  # the same address twice, and an old link stops working each time
            token = self.ok("users/2", {}, sid=sid)["url"].split("/")[-1]
            self.ok("email", {"email": "ny@example.test", "password": PW}, sid=bo)
            self.no(400, OLD_LINK, "link", {"token": token})
            self.assertEqual(self.login("ny@example.test").code, 200)
        self.assertEqual(self.ok("me", sid=bo)["id"], 2)
        self.assertEqual(self.login("bo@example.test").code, 401)
        self.link("eva", sid)
        self.ok("users", {"username": "bo2", "email": "bo@example.test"}, sid=sid)  # the old address is free again

    def test_forgot(self):
        self.account()
        for to in ("ingen@example.test", "Anna@example.test"):
            self.assertEqual(self.ok("forgot", {"email": to}), {"test": True})
        jobs = self.x.store.query("JOB")
        self.assertEqual({j["email"] for j in jobs}, {"ingen@example.test", "anna@example.test"})
        self.assertEqual(len(self.kicks), 2)
        for j in jobs:
            admin.forgot_mail(self.x, j["email"])
        letters = [p.read_text() for p in (self.dir / "outbox").glob("*.txt")]
        self.assertEqual(len(letters), 1)
        token = re.search(r"/#/losenord/([\w-]+)", letters[0])[1]
        self.assertIn("Ämne: Nytt lösenord\n\nHej!\n\nVälj ett nytt lösenord för anna här:\n", letters[0])
        self.t += admin.HOUR - 1
        self.assertEqual(self.ok("link", {"token": token}), {"username": "anna"})
        self.t += 1
        self.no(400, OLD_LINK, "link", {"token": token})
        self.no(400, "Ange en giltig e-postadress", "forgot", {"email": "x"})

    def test_forgot_limits(self):
        for _ in range(3):
            self.ok("forgot", {"email": "a@example.test"})
        self.no(429, "För många försök. Vänta en timme.", "forgot", {"email": "a@example.test"})
        self.t += admin.HOUR + 1
        for i in range(40):
            self.ok("forgot", {"email": f"b{i}@example.test"})
        self.no(429, "För många försök. Vänta en timme.", "forgot", {"email": "c@example.test"})


class Users(Case):
    def test_users(self):
        sid = self.account()
        self.no(400, "Användarnamnet är upptaget", "users", {"username": "ANNA", "email": "x@example.test"}, sid=sid)
        self.no(400, "E-postadressen används redan", "users", {"username": "x", "email": "anna@example.test"}, sid=sid)
        self.link("Bo", sid)
        self.link("aa", sid)
        self.assertEqual(self.ok("users", sid=sid), [
            {"id": 3, "username": "aa", "email": "aa@example.test"}, {"id": 1, "username": "anna", "email": "anna@example.test"},
            {"id": 2, "username": "Bo", "email": "Bo@example.test".lower()}])
        self.no(404, "Finns inte längre", "users/99", {}, sid=sid)
        self.no(404, "Finns inte längre", "users/1.5", {}, sid=sid)
        self.no(400, "Du kan inte ta bort ditt eget konto", "users/1", method="DELETE", sid=sid)
        self.no(404, "Finns inte", "users/2", method="PUT", sid=sid)
        self.ok("users/2", method="DELETE", sid=sid)
        self.ok("users/2", method="DELETE", sid=sid)
        self.assertEqual(self.login("bo").code, 401)
        self.link("bo", sid)  # name and address are free again

    def test_capital_letters_with_dots_and_rings(self):
        sid = self.account()
        self.ok("reset", {"token": self.link("Åsa", sid), "password": PW})
        for name in ("Åsa", "åsa", "ÅSA", "A\u030asa"):
            self.assertEqual(self.login(name).code, 200, name)
        self.no(400, "Användarnamnet är upptaget", "users", {"username": "åsa", "email": "x@example.test"}, sid=sid)
        self.ok("users/2", method="DELETE", sid=sid)
        self.assertEqual(self.login("åsa").code, 401)
        self.link("åsa", sid)  # the name is free again

    def test_older_accounts_with_capital_letters(self):
        sid = self.account()

        def older(name):  # an account under the key it had before
            self.link("bo", sid)
            id = self.x.store.get("LOGIN#bo")["id"]
            self.x.store.write(store.delete("LOGIN#bo", "-"))
            self.x.store.write(put("LOGIN#" + name, "-", {"id": id}))
            self.x.store.write(store.delete("LOGIN#bo@example.test", "-"))
            self.x.store.write(store.update("USER", key(id), "SET #username = :name, #email = :none, #pass = :pw", name=name, none="", pw=vault.hash_pw(PW)))
            return id
        big = older("Örjan")
        for name in ("Örjan", "örjan"):
            self.assertEqual(self.login(name).body["id"], big, name)
        self.no(400, "Användarnamnet är upptaget", "users", {"username": "örjan", "email": "x@example.test"}, sid=sid)
        small = older("örjan")  # both spellings could be accounts of their own
        self.assertEqual([self.login(n).body["id"] for n in ("Örjan", "örjan")], [big, small])
        self.ok(f"users/{big}", method="DELETE", sid=sid)
        self.assertIsNone(self.x.store.get("LOGIN#Örjan"))
        self.assertEqual(self.login("örjan").body["id"], small)  # the other account keeps its name

    def test_two_who_delete_each_other(self):
        anna = self.account()
        bo = self.sid(self.call("reset", {"token": self.link("bo", anna), "password": PW}))
        real, done = self.x.store._transact, []

        def between(ops):
            if not done:
                done.append(1)
                self.ok("users/1", method="DELETE", sid=bo)
            return real(ops)
        with mock.patch.object(self.x.store, "_transact", between):
            self.no(401, "Logga in igen", "users/2", method="DELETE", sid=anna)
        self.assertEqual([u["username"] for u in self.x.store.query("USER")], ["bo"])

    def test_invite_by_mail(self):
        sid = self.account()
        with mock.patch.object(mail, "ready", return_value=True), mock.patch.object(mail, "send") as send:
            r = self.ok("users", {"username": "bo", "email": "bo@example.test"}, sid=sid)
            self.assertEqual(r["sent"], True)
            _, to, subject, body = send.call_args[0]
            self.assertEqual((to, subject), ("bo@example.test", "Välj ditt lösenord"))
            self.assertIn(r["url"], body)
            send.side_effect = mail.MailError("nej")
            self.assertEqual(self.ok("users/2", {}, sid=sid)["sent"], False)
        self.assertNotIn("bo@example.test", self.out.getvalue())


class Shop(Case):
    def setUp(self):
        super().setUp()
        self.me = self.account()

    def put(self, path, body):
        return self.call(path, body, "PUT", self.me)

    def test_unknown_routes(self):
        self.no(404, "Finns inte", "hittepa", sid=self.me)
        self.no(404, "Finns inte", "", sid=self.me)
        self.no(401, "Logga in igen", "hittepa")
        self.no(401, "Logga in igen", "login")
        self.no(405, "Går inte", "stores/1", method="DELETE", sid=self.me)
        self.no(400, "Nya butiker läggs till av utvecklaren", "stores", {}, sid=self.me)
        self.assertEqual(admin.api(self.x, Request("POST", {"cookie": self.me}), "prices", [1]).body, {"error": "Träslaget måste fyllas i"})

    def test_settings(self):
        seed = self.ok("settings", sid=self.me)
        self.assertEqual(list(seed), list(admin.TEXTS))
        self.assertEqual(self.put("settings", {"notice": " Hej ", "x": 1}).body, {**seed, "notice": "Hej"})
        self.assertEqual(self.put("settings", {"notice": "Nej", "special_title": "a" * 101}).body, {"error": "Texten är för långt"})
        self.assertEqual(self.ok("settings", sid=self.me)["notice"], "Hej")

    def test_product_rules(self):
        for change, error in [
                ({"price": ""}, "Ange ett pris för att sälja online"), ({"price": 0}, "Ange ett pris för att sälja online"),
                ({"price": "1,5"}, "Priset måste vara ett heltal, 0 eller mer"), ({"category": "x"}, "Välj en avdelning"),
                ({"specs": None}, "Ogiltiga detaljer"), ({"specs": [{}] * 21}, "Ogiltiga detaljer"),
                ({"specs": [{"l": "a"}]}, "Detaljen måste fyllas i"), ({"name": " "}, "Namnet måste fyllas i"),
                ({"stock": -1}, "Antal i lager måste vara ett heltal, 0 eller mer"), ({"soon_text": "a" * 27}, "Texten på bandet är för långt"),
                ({"sort": ""}, "Ordningen måste vara ett heltal, 0 eller mer"), ({"images": ["/etc/passwd"]}, "Ogiltig bild")]:
            with self.subTest(change):
                self.no(400, error, "products", {**PRODUCT, **change}, sid=self.me)

    def test_a_price_with_a_thousands_point(self):
        self.assertEqual(self.ok("products", {**PRODUCT, "price": "12.000"}, sid=self.me)["price"], 12000)
        self.no(400, "Priset måste vara ett heltal, 0 eller mer", "products", {**PRODUCT, "price": "12.00"}, sid=self.me)

    def test_product_life(self):
        r = self.ok("products", {**PRODUCT, "name": "Éken å äö!"}, sid=self.me)
        self.assertEqual(list(r), list(store.SHAPES["PRODUCT"]))
        self.assertEqual((r["slug"], r["version"], r["soon_text"], r["specs"], r["created"]),
                         ("eken-a-ao", 1, "Kommer snart igen", [{"l": "Mått", "v": "2 m"}], js.iso(self.t)))
        id = r["id"]
        self.assertEqual(self.ok("products", {**PRODUCT, "name": "Eken a ao"}, sid=self.me)["slug"], "eken-a-ao-2")
        row = next(p for p in self.ok("products", sid=self.me) if p["id"] == id)
        self.assertEqual(list(row)[-1], "now")
        self.assertIsNone(row["now"])
        r = self.put(f"products/{id}", {**PRODUCT, "version": 1})
        self.assertEqual((r.body["version"], r.body["name"], r.body["slug"], r.body["created"]), (2, "Ny planka", "eken-a-ao", js.iso(self.t)))
        self.assertEqual(len(self.kicks), 1)
        self.assertEqual(self.put(f"products/{id}", {**PRODUCT, "version": 1}).code, 409)
        self.assertEqual(self.put("products/999", PRODUCT).code, 404)
        self.assertEqual([p["price"] for p in self.x.store.query("PRICELOG", prefix=key(id) + "#")], [1200])
        self.ok("sales", {"products": [id], "kind": "percent", "value": 10, "active": 1}, sid=self.me)
        row = next(p for p in self.ok("products", sid=self.me) if p["id"] == id)
        self.assertEqual(row["now"]["price"], 1080)
        for n, who in enumerate((id, id, id * 10), 1):
            self.x.store.write(put("WAIT", f"{who}#m{n}@a.se", {"id": n, "product_id": who, "email": f"m{n}@a.se"}))
        self.ok(f"products/{id}", method="DELETE", sid=self.me)
        self.assertEqual([w["id"] for w in self.x.store.query("WAIT")], [3])
        self.assertEqual(self.ok("sales", sid=self.me), [])
        self.assertIsNone(self.x.store.get("SLUG#eken-a-ao"))
        self.assertEqual(self.call(f"products/{id}", method="DELETE", sid=self.me).code, 404)
        self.assertGreater(self.ok("products", PRODUCT, sid=self.me)["id"], id + 1)  # a number is never used again

    def test_price_log_failure_does_not_hide_the_save(self):
        with mock.patch.object(admin.sale, "track", side_effect=store.Busy()):
            self.assertEqual(self.call("products", PRODUCT, sid=self.me).code, 200)
        self.assertIn('"price_log_failed"', self.out.getvalue())

        self.assertEqual(self.x.store.get("META", "prices"), {"day": ""})
        admin.sale.fresh(self.x)  # the worker's next round writes what is missing
        self.assertEqual([p["price"] for p in self.x.store.query("PRICELOG")][-1], 1200)

    def test_a_raised_price_never_hides_the_lower_one_before_it(self):
        id = self.ok("products", PRODUCT, sid=self.me)["id"]
        self.x.store.purge([("PRICELOG", f"{key(id)}#{key(1)}"), ("META", "prices")])  # as if the worker had not run yet
        self.assertEqual(self.put(f"products/{id}", {**PRODUCT, "price": 2000, "version": 1}).code, 200)
        self.assertEqual([p["price"] for p in self.x.store.query("PRICELOG", prefix=key(id) + "#")], [1200, 2000])
        self.ok("sales", {"products": [id], "kind": "price", "value": 1500, "active": 1}, sid=self.me)
        now = next(p for p in self.ok("products", sid=self.me) if p["id"] == id)["now"]
        self.assertEqual((now["price"], now["low"], now["was"]), (1500, 1200, None))  # 1500 is no cut: it has cost 1200

    def test_products_with_the_same_name_at_once(self):
        slugs = []

        def one():
            x = self.x.__class__(**{**vars(self.x), "memo": {}})
            slugs.append(admin.api(x, Request("POST", {"cookie": self.me}), "products", PRODUCT).body["slug"])
        ts = [threading.Thread(target=one) for _ in range(4)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        self.assertEqual(sorted(slugs), ["ny-planka", "ny-planka-2", "ny-planka-3", "ny-planka-4"])

    def test_slug(self):
        for name, slug in [("Bänk & Bord", "bank-bord"), ("!!!", "produkt"), ("ab" * 40, ("ab" * 40)[:60]),
                           ("a" * 59 + " b", "a" * 59 + "-")]:  # the dash is trimmed before the cut, as before
            self.assertEqual(admin._slug(name), slug)

    def test_prices_stores_posts(self):
        self.no(400, "Välj en enhet", "prices", {"species": "Ek", "label": "x", "unit": "kg"}, sid=self.me)
        r = self.ok("prices", {"species": "Ek", "label": "x", "unit": "kr/m³", "amount": ""}, sid=self.me)
        self.assertIsNone(r["amount"])
        self.ok(f"prices/{r['id']}", method="DELETE", sid=self.me)
        s = self.ok("stores", sid=self.me)[0]
        self.assertEqual(self.put("stores/1", {**s, "hours": []}).body, {"error": "Ogiltiga öppettider"})
        self.assertEqual(self.put("stores/1", {**s, "booking": 0}).body, {**s, "booking": 0, "version": s["version"] + 1})
        post = {"date": "2026-02-31", "title": "T", "body": "B", "images": [], "published": 1}
        for bad in ("2026-13-01", "2026-02-32", "2026-2-1", "2026-02-01\n", None):
            self.no(400, "Ange ett datum", "posts", {**post, "date": bad}, sid=self.me)
        ids = [self.ok("posts", {**post, "date": d}, sid=self.me)["id"] for d in ("2099-01-01", "2099-01-02", "2099-01-02")]
        self.assertEqual([p["id"] for p in self.ok("posts", sid=self.me)][:3], [ids[2], ids[1], ids[0]])

    def order(self, id, **more):
        row = {"id": id, "ref": f"NS-{id:08d}", "kind": "order", "created": js.iso(self.t), "product_id": 1, "product_name": "P", "amount": 100,
               "store": "", "pay": "", "name": "N", "phone": "", "email": "k@a.se", "message": "", "status": "Ny", "test": 0, "paid": 1,
               "token": "t", "session": "", "expires": 0, "rea": 0, "discount": 0, "discount_code": "", "discount_id": None, "dpk": "",
               "wood": "", "category": "", "hidden": 0, "base": ""}
        self.x.store.write(put("ORDER", key(id), {**row, **more}))

    def test_orders(self):
        self.order(1)
        self.order(2, hidden=1, paid=0)
        self.order(3, status="Väntar på betalning", paid=0)
        with mock.patch.object(admin.stripe, "sweep", side_effect=OSError) as sweep:
            self.assertEqual([o["id"] for o in self.ok("orders", sid=self.me)], [3, 1])
        self.assertEqual(sweep.call_args[0][1], 8.0)
        for m in ("PUT", "DELETE", "POST"):
            self.no(404, "Finns inte längre", "orders/2", {"status": "Ny"}, m, self.me)
            self.no(404, "Finns inte längre", "orders/x", {"status": "Ny"}, m, self.me)
            self.no(400, "Kunden betalar just nu. Vänta tills betalningen är klar.", "orders/3", {"status": "Ny"}, m, self.me)
        self.assertEqual(self.put("orders/1", {"status": "Hittepå"}).body, {"error": "Ogiltig status"})
        self.no(400, "Avsluta eller avbryt beställningen först", "orders/1", method="DELETE", sid=self.me)
        self.assertEqual(self.put("orders/1", {"status": "Hämtad"}).code, 200)
        self.ok("orders/1", method="DELETE", sid=self.me)
        self.no(404, "Finns inte längre", "orders/1", method="DELETE", sid=self.me)
        self.assertEqual(self.ok("stats", sid=self.me)["total"], 100)  # the sale is still counted

    def test_staff_end_a_waiting_order(self):
        s, wait = admin.stripe, "Väntar på betalning"
        self.order(3, status=wait, paid=0, expires=self.t // 1000 + 900)
        row = next(o for o in self.ok("orders", sid=self.me) if o["id"] == 3)
        self.assertEqual(row["expires"], self.t // 1000 + 900)
        self.no(401, "Logga in igen", "orders/3", {"status": "Avbruten"}, "PUT")
        end = lambda b={"status": "Avbruten"}: self.put("orders/3", b)
        for answer, code, body in (({"status": "Avbruten"}, 200, {"status": "Avbruten"}), ({"status": "Ny"}, 200, {"status": "Ny"}),
                                   ({"status": wait}, 400, {"error": s.DOWN})):
            with mock.patch.object(s, "abandon", return_value=answer):
                self.assertEqual((end().code, end().body), (code, body))
        with mock.patch.object(s, "abandon", side_effect=s.StripeError("Nej", 401)):
            self.assertEqual((end().code, end().body), (400, {"error": "Nej"}))
            self.order_expires(3, self.t // 1000 - 3700)
            self.assertEqual(end().body, {"status": wait, "ask": True})
        with mock.patch.object(s, "settle", side_effect=s.StripeError("Nej", 401)):
            self.assertEqual(end({"resolve": "unpaid", "password": "fel"}).body, {"error": "Lösenordet stämmer inte"})
            self.assertEqual(end({"resolve": "x", "password": PW}).body, {"error": "Ogiltig status"})
            self.assertEqual(self.x.store.get("ORDER", key(3))["status"], wait)
            self.assertEqual(end({"resolve": "paid", "password": PW}).body, {"status": "Ny"})
        self.assertEqual(self.x.store.get("ORDER", key(3))["paid"], 1)

    def order_expires(self, id, at): self.x.store.write(store.update("ORDER", key(id), "SET #expires = :at", at=at))

    def test_two_people_and_one_order(self):
        self.order(1, status="Avbruten")
        r = self.put("orders/1", {"status": "Klar att hämta", "was": "Ny"})
        self.assertEqual((r.code, r.body), (409, {"error": admin.TAKEN}))
        self.assertEqual(self.x.store.get("ORDER", key(1))["status"], "Avbruten")

    def test_an_old_screen_cannot_cancel_a_paid_order(self):
        self.order(1, paid=1)  # paid after the screen was opened
        stock = self.x.store.get("PRODUCT", key(1))["stock"]
        r = self.put("orders/1", {"status": "Avbruten", "was": "Väntar på betalning"})
        self.assertEqual((r.code, r.body), (409, {"error": admin.TAKEN}))
        o = self.x.store.get("ORDER", key(1))
        self.assertEqual((o["status"], o["paid"], self.x.store.get("PRODUCT", key(1))["stock"]), ("Ny", 1, stock))
        app = (Path(__file__).resolve().parents[1] / "admin/app.js").read_text("utf-8")
        sent = re.findall(r"put\(\{ status: [^}]*\}\)", app)  # every button must say which status the screen showed
        self.assertEqual(len(sent), 2)
        for s in sent:
            self.assertIn("was: o.status", s)

    def test_stats(self):
        month = js.today(self.t)[:7]
        self.assertEqual(self.ok("stats", sid=self.me)["period"], month)
        self.assertEqual(self.ok("stats/12m", sid=self.me)["period"], "12m")
        self.no(400, "Välj en månad eller period", "stats/2099-01", sid=self.me)
        self.no(404, "Finns inte", "stats", {}, sid=self.me)
        self.no(401, "Logga in igen", "stats")

    def test_stripe(self):
        s = admin.stripe
        with mock.patch.object(s, "connect", side_effect=s.StripeError("Stripe svarar inte")) as connect, mock.patch.object(s, "disconnect") as off:
            self.no(400, "Lösenordet stämmer inte", "stripe", {"password": "fel", "key": "k"}, sid=self.me)
            self.no(400, "Lösenordet stämmer inte", "stripe", method="DELETE", sid=self.me)
            self.assertFalse(connect.called or off.called)
            self.no(400, "Stripe svarar inte", "stripe", {"password": PW, "key": "k"}, sid=self.me)
            self.assertFalse(self.ok("stripe", {"password": PW}, "DELETE", self.me)["connected"])
            self.assertTrue(off.called)
        self.assertEqual(self.put("stripe", {"steps": [3, 1, True, "2"], "open": True}).body["open"], True)
        self.assertEqual(self.ok("stripe", sid=self.me)["steps"], [1, 3])
        self.assertEqual(self.put("stripe", {"open": 0}).body["open"], False)

    def test_preview_and_market(self):
        url = self.ok("preview", {}, sid=self.me)["url"]
        self.assertTrue(vault.good_ticket(self.x, "link", url.split("?t=")[1]))
        self.assertTrue(self.ok("woods", sid=self.me))


if __name__ == "__main__":
    unittest.main()

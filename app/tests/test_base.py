"""js, check, letters, wire and conf. The expected values were made by running the Node version (Node 26)."""
import base64
import contextlib
import hashlib
import io
import json
import math
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from slab import check, conf, js, letters, wire  # noqa: E402

EMOJI = "\U0001f600"


class Js(unittest.TestCase):
    def table(self, f, rows):
        for given, want in rows:
            with self.subTest(given=given):
                self.assertEqual(f(given), want)

    def test_string(self):
        self.table(js.string, [
            (None, ""), (True, "true"), (False, "false"), (0, "0"), (5.0, "5"), (1.5, "1.5"), (-0.0, "0"), (0.1, "0.1"), (1e-6, "0.000001"),
            (1e-7, "1e-7"), (1.5e-10, "1.5e-10"), (1e20, "100000000000000000000"), (1e21, "1e+21"), (1.2345e25, "1.2345e+25"),
            (math.nan, "NaN"), (-math.inf, "-Infinity"), (9007199254740993, "9007199254740992"), ([], ""), ([1, 2], "1,2"),
            ([None, [1, "a"]], ",1,a"), ({"a": 1}, "[object Object]"), (" x ", " x "),
        ])

    def test_num(self):
        self.table(js.num, [
            (None, 0), ("", 0), (" 5 ", 5), ("\ufeff7\u00a0", 7), ("0x10", 16), ("0b11", 3), ("0o17", 15), ("1e3", 1000), ("+.5", .5), ("1.", 1),
            (True, 1), ([], 0), ([5], 5), (["7"], 7), ("Infinity", math.inf), ("1e400", math.inf), (10**400, math.inf),
        ])
        for v in ("1,5", "1_0", "-0x1", "inf", "nan", "infinity", ".", "0x", "٥", "5\x1c", "\x85 5", [1, 2], {}):
            with self.subTest(v=v):
                self.assertTrue(math.isnan(js.num(v)))

    def test_ident(self):
        self.table(js.ident, [("3", 3), (3.0, 3), (" 3 ", 3), (None, 0), ("x", 0), ("1.5", 0), ("Infinity", 0), ("1e300", 0), ({}, 0), (True, 1)])

    def test_text(self):
        self.table(js.trim, [("\ufeff a \u00a0\u2028", "a"), ("\x1ca\x85", "\x1ca\x85"), ("\u200ba", "\u200ba")])
        self.table(js.length, [("abc", 3), ("åäö", 3), (EMOJI, 2)])
        self.assertEqual([js.cut("a" + EMOJI + "b", n) for n in (0, 1, 2, 3, 4)], ["", "a", "a\ufffd", "a" + EMOJI, "a" + EMOJI + "b"])
        self.assertEqual(js.ascii_lower("ABC Åäö İ"), "abc Åäö İ")

    def test_truthy(self):
        self.table(js.truthy, [([], True), ({}, True), ("0", True), (-1, True), ("", False), (0, False), (0.0, False), (math.nan, False), (None, False), (False, False)])

    def test_dumps(self):
        self.assertEqual(js.dumps({"a": 5.0, "å": [None, True, "<\"\\\n\x01\u2028>"], "n": math.nan, "i": math.inf, "f": 1.5}),
                         '{"a":5,"å":[null,true,"<\\"\\\\\\n\\u0001\u2028>"],"n":null,"i":null,"f":1.5}')
        self.assertEqual(js.dumps("\ud83d"), '"\\ud83d"')
        with self.assertRaises(TypeError):
            js.dumps({"a": b"x"})

    def test_loads(self):
        self.assertEqual(js.loads(b' {"a":[1.0,1e3],"a":2} '), {"a": 2})
        self.assertEqual(js.dumps(js.loads("[1.0,1e3,-0,12345678901234567890,1e400]")), "[1,1000,0,12345678901234567000,null]")
        self.assertEqual(js.loads('["\\ud83d\\ude00","\\ud83d"]'), [EMOJI, "\ufffd"])
        for bad in (b"NaN", b"[Infinity]", b"", b"{", b"[1,]", b'"\xff"', "\ufeff{}", "\ufeff{}".encode(), '"\t"', "01", "1" * 5000 + "x", "[" * 200000):
            with self.subTest(bad=bad[:12]), self.assertRaises(ValueError):
                js.loads(bad)

    def test_addresses(self):
        self.assertEqual(js.encode("a+b c~*'()!.-_/?:åäö\n"), "a%2Bb%20c~*'()!.-_%2F%3F%3A%C3%A5%C3%A4%C3%B6%0A")
        self.assertEqual(js.form([("a[b]", "x y~*'()!å&="), ("n", 5), ("t", True)]), "a%5Bb%5D=x+y%7E*%27%28%29%21%C3%A5%26%3D&n=5&t=true")

    def test_thousands(self):
        self.assertEqual([js.thousands(n, "&nbsp;") for n in (0, 999, 1000, 1234567)], ["0", "999", "1&nbsp;000", "1&nbsp;234&nbsp;567"])

    def test_dates(self):
        self.table(js.sv_date, [
            ("2026-12-05", "5 december 2026"), ("2026-02-31", "3 mars 2026"), ("2024-02-30", "1 mars 2024"), ("2026-02-32", "Invalid Date"),
            ("2026-13-01", "Invalid Date"), ("2026-1-1", "Invalid Date"), ("", "Invalid Date"),
        ])
        self.table(js.iso, [(0, "1970-01-01T00:00:00.000Z"), (1766600000123, "2025-12-24T18:13:20.123Z")])

    def test_today(self):
        utc = lambda *a: int(js.datetime(*a, tzinfo=js.timezone.utc).timestamp() * 1000)
        self.table(js.today, [
            (utc(2026, 12, 24, 22, 59), "2026-12-24"), (utc(2026, 12, 24, 23), "2026-12-25"),  # winter, one hour ahead
            (utc(2026, 7, 1, 21, 59), "2026-07-01"), (utc(2026, 7, 1, 22), "2026-07-02"),  # summer, two hours
            (utc(2026, 3, 28, 22, 30), "2026-03-28"), (utc(2026, 3, 29, 22), "2026-03-30"),  # summer time starts 29 March
            (utc(2026, 10, 24, 22), "2026-10-25"), (utc(2026, 10, 25, 22, 30), "2026-10-25"),  # and ends 25 October
            (utc(2026, 12, 31, 23), "2027-01-01"),
        ])

    def test_sort(self):
        words = ["Ö", "Zebrano", "e", "É", "é", "E", "Ådra", "ek", "Ek", "Valnöt (US)", "Valnöt (EU)", "Valnöt", "Ädel", "Alm", "2 m", "10", "Ax", "ez"]
        self.assertEqual(sorted(words, key=js.sv_key),
                         ["10", "2 m", "Alm", "Ax", "e", "E", "é", "É", "ek", "Ek", "ez", "Valnöt", "Valnöt (EU)", "Valnöt (US)", "Zebrano", "Ådra", "Ädel", "Ö"])


class Check(unittest.TestCase):
    def bad(self, message, f, *a):
        with self.assertRaises(check.Bad) as e:
            f(*a)
        self.assertEqual((e.exception.message, str(e.exception), e.exception.http), (message, message, 400))

    def test_text(self):
        self.assertEqual([check.text(v, "N", 5) for v in (" a ", None, 5.0, EMOJI * 2)], ["a", "", "5", EMOJI * 2])
        self.bad("N måste fyllas i", check.text, " ", "N", 5, True)
        self.bad("N är för långt", check.text, EMOJI * 3, "N", 5)

    def test_whole(self):
        self.assertEqual([check.whole(v, "N") for v in (0, "5", " 5 ", "1e3", 10**8, True, " ", 5.0)], [0, 5, 5, 1000, 10**8, 1, 0, 5])
        for v in (None, "", "x", -1, "1,5", 1.5, 10**8 + 1, "Infinity", math.nan, {}):
            with self.subTest(v=v):
                self.bad("N måste vara ett heltal, 0 eller mer", check.whole, v, "N")

    def test_thousands_as_people_write_them(self):
        for v in ("12.000", "12 000", "12\u00a0000", " 12.000 "):
            self.assertEqual(check.whole(v, "N"), 12000, v)
        self.assertEqual(check.whole("1.250.000", "N"), 1250000)
        for v in ("12.00", "12.0", "12 00", "12.0000", "1.2.000", "0.500", "5.", ".5", "12,000", "1.5e3"):
            with self.subTest(v=v):
                self.bad("N måste vara ett heltal, 0 eller mer", check.whole, v, "N")

    def test_pics(self):
        self.assertEqual(check.pics(["/img/a.jpg", "/uploads/a-b_1.webp"]), '["/img/a.jpg","/uploads/a-b_1.webp"]')
        self.assertEqual(check.pics([]), "[]")
        for v in (None, "x", {}, [None], ["/img/a.jpg\n"], ["/img/å.jpg"], ["/img/../a.jpg"], ["/img/a.gif"], ["/img/a.jpg"] * 13):
            with self.subTest(v=v):
                self.bad("Ogiltig bild", check.pics, v)

    def test_mail(self):
        self.assertEqual([check.mail_ok(v) for v in (" A@B.se ", "å@ö.se", "a@b.c.d")], ["a@b.se", "å@ö.se", "a@b.c.d"])
        self.bad("E-post måste fyllas i", check.mail_ok, "")
        self.bad("E-post är för långt", check.mail_ok, "x" * 200 + "@b.se")
        for v in ("a@b", "a b@c.d", "a\u00a0@b.c", "a@@b.c", "<a@b.c>", "a@b.c\nx", "a;b@c.d"):
            with self.subTest(v=v):
                self.bad("Ange en giltig e-postadress", check.mail_ok, v)


CODE = dict(code="HEJ-<1>", kind="percent", value=10, ends="2026-12-31", subscriber_id=3, max_uses=1, first_order=1)
LETTER = dict(
    subject='Ämne "1"', heading="Rubrik's", body="Rad ett\nrad två\n \ufeff\n  Nytt & <b>\n\n\nslut " + "x" * 110, image="/img/hero.jpg", discount=CODE,
    button=dict(t="Köp", url="https://x/?kod=1&t='"), address="Gatan 1", unsub="https://x/avsluta?t=1.a&b", why="För att",
    products=[dict(name="Bok & <ek>", size="2 m", price="10\u00a0000\u00a0kr", was=None, image="/img/a.jpg", url="https://x/p?a=1&b=2"),
              dict(name="B", size="", price="5 kr", was="9 kr", image="https://y/z.jpg", url="u")],
)


class Letters(unittest.TestCase):
    def test_parts(self):
        self.assertEqual(letters.esc("&<>\"'å"), "&#38;&#60;&#62;&#34;&#39;å")
        self.assertEqual(letters.esc(None), "")
        self.assertEqual(letters.worth(CODE), "10 % rabatt")
        self.assertEqual(letters.worth({"kind": "amount", "value": 500}), "500 kr rabatt")
        self.assertEqual(letters.terms(CODE), "Gäller till och med 31 december 2026. Kan användas en gång. Gäller ditt första köp.")
        self.assertEqual(letters.terms({"max_uses": 5}), "Gäller de 5 första köpen.")
        self.assertEqual(letters.terms({"max_uses": 1}), "Kan bara användas en gång, först till kvarn.")
        self.assertEqual(letters.terms({}), "")

    def test_outlook_never_squashes_a_picture(self):
        html = letters.render(LETTER, "")[0]
        for part in re.findall(r"<!--\[if mso\]>(.*?)<!\[endif\]-->", html):
            self.assertNotIn("height=", part)
        self.assertEqual(html.count("<!--[if mso]><img "), 2)
        self.assertIn("mso-font-alt:'Arial'", html)

    def test_same_bytes_as_node(self):
        amount = dict(CODE, kind="amount", value=500, ends=None, subscriber_id=None, max_uses=5, first_order=0)
        for m, base, want in (
            (LETTER, "https://butik.example", "8aa6b6f5bc9889ae5b8825c822bcb06d378adcd8910ab66998d8055337c4880c"),
            (LETTER, "", "a1207ae1c2c10b8cef89672997fcf5341139559bf0e3c10af6c72f0e6d39d930"),
            (dict(LETTER, discount=amount, products=LETTER["products"][:1]), "https://b", "4c6e309ad6715fc1303cee791aa93009c5e48355501967f3d6ae19c7e38e92d5"),
        ):
            with self.subTest(base=base):
                self.assertEqual(hashlib.sha256(letters.render(m, base)[0].encode()).hexdigest(), want)

    def test_text(self):
        self.assertEqual(letters.render(LETTER, "")[1], (
            "Rubrik's\n\n" + LETTER["body"] + "\n\nDIN RABATTKOD: HEJ-<1>\n10 % rabatt. Gäller till och med 31 december 2026. "
            "Kan användas en gång. Gäller ditt första köp.\n\nKöp: https://x/?kod=1&t='\n\nBok & <ek>, 10\u00a0000\u00a0kr\nhttps://x/p?a=1&b=2\n\n"
            "B, nu 5 kr (30-dagarspris 9 kr)\nu\n\nGatan 1\nFör att\n\nAvsluta prenumerationen: https://x/avsluta?t=1.a&b"))

    def test_little(self):
        html, text = letters.render({"heading": "R", "body": "x" * 109 + EMOJI, "address": "A", "why": "V"}, "")
        self.assertEqual(text, "R\n\n" + "x" * 109 + EMOJI + "\n\nA\nV")
        self.assertIn("x\ufffd</div>", html)  # the preview line is cut in the middle of the emoji
        for part in ('class="hero"', "<a ", "Din rabattkod"):
            self.assertNotIn(part, html)


class Wire(unittest.TestCase):
    def test_clean_path(self):
        for raw, want in (
            ("/", "/"), ("", "/"), ("//evil/x", "/x"), ("//evil", "/"), ("///a/b", "/b"), ("//evil\\x", "/x"), ("/a/..", "/"), ("/a/.", "/a/"), ("/..", "/"),
            ("/a/%2e%2E/b", "/b"), ("/a/.%2e/b", "/b"), ("/a\\..\\b", "/b"), ("/a//b", "/a//b"), ("/...", "/..."), ("/%252e%252e/x", "/%2e%2e/x"),
            ("/%2f..%2fx", "/%2f..%2fx".replace("%2f", "/")), ("/%C3%A5", "/å"), ("/a?b/../c", "/a"), ("/a#b", "/a"), ("/%25", "/%"), ("/%5c", "/\\"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(wire.clean_path(raw), want)
        for raw in ("/%", "/%z1", "/%C3", "/%ED%A0%80", "/%C0%AE"):
            with self.subTest(raw=raw), self.assertRaises(wire.BadPath):
                wire.clean_path(raw)

    def test_query(self):
        q = wire.Query("tack&a=1&a=2&b=%C3%A5+x&c=%ff%zz&=v&d=e=f")
        self.assertEqual([q.get(k) for k in ("tack", "a", "b", "c", "", "d", "no")], ["", "1", "å x", "\ufffd%zz", "v", "e=f", None])
        self.assertEqual((q.has("tack"), q.has("no"), wire.Query("?x=1").get("x")), (True, False, "1"))

    def event(self, **more):
        return {"version": "2.0", "rawPath": "/p", "rawQueryString": "a=%C3%A5", "requestContext": {"http": {"method": "POST"}},
                "headers": {"Host": "api", "X-Viewer-Host": "Butik.SE", "x-viewer-uri": "/%61"}, **more}

    def test_from_event(self):
        r = wire.from_event(self.event(cookies=["kod=ABC", "sid=x-1"], body="åäö"))
        self.assertEqual((r.method, r.host, r.raw_path, r.raw_query, r.body), ("POST", "butik.se", "/%61", "a=%C3%A5", "åäö".encode()))
        self.assertEqual(wire.cookie(r, r"(?:^|; )sid=([\w-]+)"), "x-1")
        self.assertIsNone(wire.cookie(r, r"(?:^|; )pv=([\w-]+)"))
        r = wire.from_event(self.event(headers={}, isBase64Encoded=True, body=base64.b64encode(b"\xff\x00").decode()))
        self.assertEqual((r.host, r.raw_path, r.body), ("", "/p", b"\xff\x00"))  # without x-viewer-host nothing is guessed
        self.assertEqual(wire.from_event(self.event()).body, b"")

    def test_to_result(self):
        page = wire.Response(200, "å".encode(), {"Content-Type": "text/html; charset=utf-8"}, ["a=1; Path=/"])
        self.assertEqual(wire.to_result(page, "GET"), {
            "statusCode": 200, "headers": page.headers, "cookies": ["a=1; Path=/"], "body": "å", "isBase64Encoded": False})
        self.assertEqual(wire.to_result(page, "HEAD")["body"], "")
        for kind, body, packed in (("image/png", b"\x89P", True), ("application/json", b"{}", False), ("application/manifest+json", b"{}", False), ("text/plain", b"\xff", True)):
            with self.subTest(kind=kind):
                r = wire.to_result(wire.Response(200, body, {"content-type": kind}), "GET")
                self.assertEqual(r["isBase64Encoded"], packed)
                self.assertEqual(base64.b64decode(r["body"]) if packed else r["body"].encode(), body)


class Conf(unittest.TestCase):
    def test_local(self):
        c = conf.load({})
        self.assertEqual((c.shop, c.admin, c.shop_url, c.admin_url), ("localhost:4180", "admin.localhost:4180", "http://localhost:4180", "http://admin.localhost:4180"))
        self.assertEqual((c.local, c.secure, c.mail_gap, c.site, c.port, c.stripe_api), (True, False, 1000, "", 4180, "https://api.stripe.com"))
        self.assertEqual(Path(c.data_dir).parts[-2:], ("app", "data"))
        self.assertEqual(conf.load({"STRIPE_API": "http://x", "MAIL_GAP": "0"}).stripe_api, "http://x")
        self.assertEqual(conf.load({"MAIL_GAP": "0"}).mail_gap, 0)

    def test_cloud(self):
        c = conf.load({"HTTPS": "1", "SHOP_HOST": "Butik.SE", "ADMIN_HOST": "admin.localhost", "SHOP_ALIASES": "A.net, www.butik.se,", "SITE": "shop", "STRIPE_API": "http://x"})
        self.assertEqual((c.shop_url, c.shop_aliases, c.admin_aliases, c.local, c.stripe_api), ("https://butik.se", ("a.net", "www.butik.se"), (), False, "https://api.stripe.com"))
        self.assertFalse(conf.load({"ADMIN_HOST": "admin.localhost.evil.se"}).local)
        with self.assertRaises(ValueError):
            conf.load({"SITE": "Shop"})

    def test_ctx(self):
        class Store:
            asked = 0

            def query(self, pk):
                self.asked += 1
                return [{"name": "texts", "notice": "Hej"}]

        x = conf.Ctx(conf.load({}), Store(), None, None, lambda: None, lambda: None, lambda: 0, conf.time.monotonic() + 9)
        self.assertEqual((x.conf("texts")["notice"], x.conf("stripe"), len(x.rows("SETTING")), x.store.asked), ("Hej", {}, 1, 1))
        x.forget()
        x.rows("SETTING")
        self.assertEqual(x.store.asked, 2)
        self.assertTrue(8 < x.left() <= 9)

    def test_log(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            conf.log("ERROR", "x", ref="NS-1", error=ValueError("a@b.se\n"))
        self.assertEqual(json.loads(out.getvalue()), {"level": "ERROR", "event": "x", "ref": "NS-1", "error": "ValueError"})
        self.assertEqual(out.getvalue().count("\n"), 1)
        self.assertNotIn("pass" + "word", repr(conf.Smtp("h", 465, "u", "p", "f")))


if __name__ == "__main__":
    unittest.main()

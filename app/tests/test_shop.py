"""The shop pages with pretend neighbours: texts, prices, dates, escaping and every answer of the checkout."""
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from slab import js, shop  # noqa: E402
from slab.store import Busy, Unclear  # noqa: E402
from slab.wire import Query  # noqa: E402

NOW = 1_779_271_200_000  # 2026-05-20
DAY = 86_400_000


class StripeError(Exception):
    status = 500


class X:
    """The parts of Ctx that shop.py uses."""
    def __init__(self, **tables):
        self.t, self.ids, self.forgot = tables, 40, 0
        self.now, self.cfg, self.store = lambda: NOW, NS(shop_url="http://localhost:1", local=True), NS(next_id=self.next_id, allow=self.allow)
        self.tried = {}

    def allow(self, k, limit, ms, *, sliding):
        self.tried[k] = self.tried.get(k, 0) + 1
        return self.tried[k] <= limit

    def next_id(self, kind):
        assert kind == "order"
        self.ids += 1
        return self.ids

    def rows(self, pk): return self.t.get(pk, [])
    def conf(self, name): return next((r for r in self.rows("SETTING") if r["name"] == name), {})
    def forget(self): self.forgot += 1


def product(id=1, **o):
    return {"id": id, "slug": f"p{id}", "name": f"Planka {id}", "category": "bordsplankor", "wood": "Ek", "size": "1 × 2", "fit": "", "descr": "", "price": 12000, "price_text": "",
            "price_note": "", "buy_online": 1, "stock": 1, "published": 1, "sort": 0, "specs": "[]", "images": '["/img/a.jpg"]', "version": 1, "soon": 0,
            "soon_text": "Kommer snart igen", "created": "", **o}


def shop_row(id, name, booking=0, hours='["","","12–18","","","",""]'):
    return {"id": id, "name": name, "address": "Vägen 1, Å", "hours": hours, "booking": booking, "version": 1}


SALE = {"id": 1, "everything": 0, "products": "[1]", "kind": "price", "value": 10900, "starts": "2026-05-20", "ends": None, "active": 1, "version": 1}
LOG = {"product_id": 1, "n": 1, "price": 12000, "rea": 0, "at": NOW - 40 * DAY}
FORM = {"pris": "12000", "butik": "Stockholm", "namn": "Test Kund", "telefon": "070", "ort": "118 20 stockholm", "epost": "kund@example.test"}


class Case(unittest.TestCase):
    def setUp(self):
        self.x = X(PRODUCT=[product()], STORE=[shop_row(2, "Halmstad", 1), shop_row(1, "Stockholm")], PRICE=[], POST=[], SALE=[], PRICELOG=[LOG],
                   SETTING=[{"name": "texts", "notice": "", "special_title": "", "special_text": "", "special_rows": ""}, {"name": "stripe", "rev": 7}])
        self.codes, self.calls, self.saved = {}, [], None
        self.answer, self.live, self.connected, self.pay_error, self.settled = "ok", True, True, None, None
        self.hello = {"kind": "percent", "value": 10}
        order = lambda: self.saved
        market = NS(quote=self.quote, off=lambda d: f"{d['value']} %" if d["kind"] == "percent" else f"{d['value']} kr", welcome=lambda x: self.hello,
                    subscribe=lambda x, v: "@" in v, pending=lambda x, t: {"email": "<a@b.se>", "discount_id": None} if t == "ok&" else None,
                    confirm=lambda x, t: {"code": {"d": {"code": "HEJ-1", "kind": "percent", "value": 10, "ends": None, "max_uses": 1, "first_order": 1, "subscriber_id": 1}}, "none": {"d": None}}.get(t),
                    leaving=lambda x, t: {"email": "a@b.se"} if t == "ok&" else None, leave=lambda x, t: t == "ok&", wait_for=lambda x, id, v: self.log("wait", id, v) or "@" in v)
        orders = NS(WAITING="Väntar på betalning", reserve=self.reserve, question=lambda x, o: self.log("question", o), by_ref=lambda x, ref: order(), unpaid=lambda x, email: 0,
                    by_token=lambda x, ref, t: order() if t == "hemlig" else None)
        stripe = NS(StripeError=StripeError, live=lambda x: self.live, connected=lambda x: self.connected, pay_page=self.pay_page, settle=self.settle,
                    abandon=lambda x, o: self.log("abandon") or self.settle(x, o))
        for name, fake in (("market", market), ("orders", orders), ("stripe", stripe), ("log", lambda *a, **k: self.log("log", a, k))):
            p = patch.object(shop, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def log(self, *a): self.calls.append(a)
    def called(self, name): return [c for c in self.calls if c[0] == name]

    def quote(self, x, p, code, email=None, own=None):
        code, total = js.trim(code or "").upper(), shop.sale.cost(x, p)["price"]
        if not code:
            return {"total": total, "off": 0, "code": ""}
        d = self.codes.get(code)
        return {"total": total - d["value"], "off": d["value"], "code": code, "d": d} if d else {"total": total, "off": 0, "code": code, "err": "Koden finns inte."}

    def reserve(self, x, o, p, code, rev):
        self.log("reserve", o, code, rev)
        if isinstance(self.answer, Exception):
            raise self.answer
        self.saved = o if self.answer == "ok" else None
        return self.answer

    def pay_page(self, x, o):
        if self.pay_error:
            raise self.pay_error
        return {"url": "https://checkout.example.test/1"}

    def settle(self, x, o):
        self.log("settle")
        if isinstance(self.settled, Exception):
            raise self.settled
        return {**o, **(self.settled or {})}

    def get(self, path, q="", kod=""): return shop.shop_get(self.x, path, Query(q), kod)
    def post(self, path, **b): return shop.shop_post(self.x, path, Query(js.form(b.items())))
    def buy(self, **b): return self.post("/kassa/p1", **{**FORM, **b})


class Pages(Case):
    def test_every_view_renders(self):
        for v in shop.V:
            if v in ("tom", "kassa"):
                self.assertEqual(self.get("/" + v).code, 404)
                continue
            r = self.get("/" if v == "index" else "/" + v)
            self.assertEqual(r.code, 200, v)
            self.assertNotRegex(r.html, r"\{\{|None|NaN|undefined")
            for b in re.findall(r'<(?:a|button) [^>]*class="btn[^>]*>', r.html):
                self.assertIn(b + '<svg class="wi', r.html)

    def test_missing_pages(self):
        self.x.t["PRODUCT"] = [product(published=0)]
        for path in ("/finns-inte", "/produkt/p1", "/kassa/p1", "/produkt/p1\n", "/Produkt/p1"):
            self.assertEqual(self.get(path).code, 404, path)

    def test_escaping_and_template_signs(self):
        self.x.t["PRODUCT"] = [product(name="<b>\"'&</b> {{NOTICE}} \\1 $&", specs='[{"l":"<l>","v":"<v>"}]')]
        for path in ("/bordsplankor", "/produkt/p1", "/kassa/p1"):
            html = self.get(path).html
            self.assertIn("&#60;b&#62;&#34;&#39;&#38;&#60;/b&#62; {{NOTICE}} \\1 $&#38;", html)
            self.assertNotIn("<b>\"", html)
        self.assertIn("<span>&#60;l&#62;</span><b class=\"b\">&#60;v&#62;</b>", self.get("/produkt/p1").html)

    def test_prices_and_buttons(self):
        for want, p in (("Köp för 12&nbsp;000&nbsp;kr", {}), ('<span class="btn sold">Såld</span>', {"stock": 0}), ("På förfrågan", {"price": None}),
                        ("Från 5&#38;", {"price_text": "Från 5&", "buy_online": 0}), ('class="band">Kommer snart igen', {"stock": 0, "soon": 1})):
            self.x.t["PRODUCT"] = [product(**p)]
            self.assertIn(want, self.get("/bordsplankor").html)

    def test_sale_price_everywhere(self):
        self.x.t["SALE"] = [SALE]
        tag = '<small>30-dagarspris <s>12&nbsp;000&nbsp;kr</s></small> <b><span class="vh">Nu </span>10&nbsp;900&nbsp;kr</b></span>'
        self.assertIn('<span class="rea">' + tag, self.get("/bordsplankor").html)
        self.assertIn('<span class="rea big">' + tag, self.get("/produkt/p1").html)
        self.assertIn("Från 10&nbsp;900&nbsp;kr.", self.get("/").html)
        kassa = self.get("/kassa/p1").html
        self.assertIn('<li><span>30-dagarspris</span><b class="b"><s>12&nbsp;000&nbsp;kr</s></b></li><li><span>Reapris</span><b class="b">10&nbsp;900&nbsp;kr</b></li>', kassa)
        self.assertIn('name="pris" value="10900"', kassa)
        self.x.t["PRICELOG"] = [{**LOG, "price": 10000}]  # it has been cheaper: only the new price is shown
        html = self.get("/produkt/p1").html
        self.assertNotIn('class="rea', html)
        self.assertIn('<p class="price">10&nbsp;900&nbsp;kr</p>', html)

    def test_price_list_posts_and_hours(self):
        self.x.t["PRICE"] = [{"id": i, "species": s, "label": "", "dim": "", "amount": a, "unit": "kr/m³"} for i, (s, a) in enumerate((("Ö", 1), ("Ek", 30000), ("Å", None)), 1)]
        html = self.get("/prislista").html
        self.assertEqual(re.findall(r'class="sp" id="(.)', html), ["E", "Å", "Ö"])
        self.assertIn("<span>30&nbsp;000&nbsp;kr/m³</span>", html)
        self.assertIn("<span>På förfrågan</span>", html)
        self.x.t["POST"] = [{"id": i, "date": d, "title": t, "body": "a\n \u00a0\nb\nc", "images": "[]", "published": p} for i, d, t, p in
                            ((1, "2026-12-05", "Ny", 1), (2, "2026-12-05", "Nyast", 1), (3, "2025-01-01", "Gammal", 1), (4, "2027-01-01", "Dold", 0))]
        self.x.t["SETTING"][0].update(special_title="Jul", special_rows="Ort: 10:00\n\nBara text")
        html = self.get("/aktuellt").html
        self.assertEqual(re.findall(r"margin-top:8px\">(\w+)<", html), ["Nyast", "Ny", "Gammal"])
        self.assertIn("5 december 2026", html)
        self.assertIn("<p>a</p><p>b<br>c</p>", html)
        self.assertIn('<li><span>Ort</span><b class="b">10:00</b></li><li><span>Bara text</span><b class="b"></b></li>', html)

    def test_price_on_request_never_shows_an_amount(self):
        self.x.t["PRICE"] = [{"id": 1, "species": "Ek", "label": "", "dim": "", "amount": 9500, "unit": "På förfrågan"}]
        html = self.get("/prislista").html
        self.assertIn("<span>På förfrågan</span>", html)
        self.assertNotIn("9&nbsp;500", html)

    def test_special_hours_are_not_cut_inside_a_time(self):
        self.x.t["SETTING"][0].update(special_title="Jul", special_rows="Julafton 24/12 10:00–13:00\nLund:10:00–12:00\nÅre 24/12: Stängt")
        self.assertIn('<li><span>Julafton 24/12 10:00–13:00</span><b class="b"></b></li><li><span>Lund</span><b class="b">10:00–12:00</b></li>'
                      '<li><span>Åre 24/12</span><b class="b">Stängt</b></li>', self.get("/butiker").html)

    def test_descriptions_keep_their_lines(self):
        for category, path in (("mobler", "/mobler"), ("bordsskivor", "/mobler"), ("specialtra", "/specialtra"), ("bordsplankor", "/produkt/p1")):
            self.x.t["PRODUCT"] = [product(category=category, descr="Ett <b>\n\nTvå")]
            self.assertIn("Ett &#60;b&#62;<br><br>Två</p>", self.get(path).html, category)

    def test_top_bar_buys_this_product(self):
        bar = lambda: re.search(r"<header[\s\S]*?</header>", self.get("/produkt/p1").html)[0]
        self.assertIn('href="/kassa/p1"', bar())
        self.x.t["PRODUCT"] = [product(stock=0)]
        self.assertNotIn("/kassa/", bar())

    def test_closed_page(self):
        html = shop.closed(self.x)
        for t in ("Webbshoppen är stängd just nu", "<title>Stängt just nu", "Ring och boka →"):
            self.assertIn(t, html)
        self.assertNotIn("{{", html)

    def test_dress(self):
        d = lambda path, kod="": shop.dress(self.x, path, self.get(path).html, kod)
        self.assertIn('class="pop" hidden', d("/"))
        self.assertNotIn('class="pop"', d("/om-oss"))
        self.assertIn('<li><a href="/nyhetsbrev">Nyhetsbrev</a></li>', d("/om-oss"))
        self.assertEqual(d("/kassa/p1"), self.get("/kassa/p1").html)
        self.codes["TIO"] = {"id": 1, "kind": "amount", "value": 10}
        self.assertIn("Din rabattkod <b>TIO</b> ger 10 kr.", d("/", "TIO"))
        self.assertNotIn('class="pop"', d("/", "TIO"))
        self.assertIn('class="pop"', d("/", "FEL"))
        # Without a mailbox nobody is told to look for a mail that never comes.
        self.x.cfg.local = False
        for ready in (0, 1):
            self.x.t["SETTING"] = [s for s in self.x.rows("SETTING") if s["name"] != "mail"] + [{"name": "mail", "ready": ready}]
            for html in (d("/"), self.get("/nyhetsbrev", "tack").html):
                self.assertEqual(("Kolla din e-post" in html, "Utskicken är inte igång än" in html), (bool(ready), not ready))


    def test_old_addresses_lead_on(self):
        """Every address in the former site's sitemaps gets a permanent answer that leads to a page."""
        old = """gitarramnen bestallningssortiment nyheter kundgalleri bordsplankor specialtra-2 mobler-till-salu oppetider gitarrvirke bookmatch-bergsask bookmatch-amerikansk-valnot
            soffbord-planka-bergsask soffbord-planka-bergsask-2 bookmatch-bergsask-2 alm-slab amerikansk-black-cherry amerikansk-valnot-okantad-extra-breda amerikansk-ek
            amerikansk-valnot-extra-prime-boules ek-okantad-ab-kvalitet zebrano-kantad wenge-kantad sapeli-kantad-okantad amerikansk-black-cherry-extra-prime saman-monkey-pod-okantad
            breda-ekplankor amerikansk-ek-2 mappa-burl knivamnen bergsalm-okantad amerikansk-valnot-kantad-fas-f1 bordskiva-amerikansk-valnot lonn-okantad alm-slab-2
            category/produkter/bordsskivor category/produkter/bordsplankor category/produkter/gitarramnen category/produkter/specialtra category/produkter/lagersortiment
            category/produkter/bestallningsvaror tag/ek-europeisk tag/mappaburl tag/lonn-flammig""".split()
        for p in old:
            r = self.get(f"/{p}/")
            self.assertEqual(r.code, 301, p)
            self.assertTrue(r.to.isascii(), p)
            self.assertEqual(self.get(r.to.partition("#")[0]).code, 200, p)
        self.assertEqual([self.get(p).to for p in ("/oppetider", "/nyheter/", "/bordsplankor/", "/lonn-okantad/")], ["/butiker", "/aktuellt", "/bordsplankor", "/prislista#L%C3%B6nn"])
        for p in ("//evil.test/", "/\\evil.test/", "/x//", "/å/", "/"):  # never to another site
            self.assertIsNone(self.get(p).to, p)

    def test_unusual_hours_are_told_beside_the_ordinary(self):
        for path in ("/", "/kontakt", "/butiker"):
            self.assertNotIn("Avvikande tider:", self.get(path).html)
        self.x.t["SETTING"][0].update(special_title="Jul & nyår")
        for path in ("/", "/kontakt", "/butiker"):
            self.assertIn('<b class="b">Avvikande tider:</b> Jul &#38; nyår. <a class="u" href="/butiker#avvikande">', self.get(path).html)
        self.assertIn('id="avvikande"', self.get("/butiker").html)
        self.assertNotIn("#avvikande", shop.closed(self.x))  # that link would only lead back to the closed page

    def test_closed_page_tells_the_unusual_hours_above_the_ordinary(self):
        self.assertNotIn('id="avvikande"', shop.closed(self.x))
        self.x.t["SETTING"][0].update(special_title="Jul & nyår", special_rows="Alla butiker: Stängt 23/12–9/1")
        html = shop.closed(self.x)
        row = '<li><span>Alla butiker</span><b class="b">Stängt 23/12–9/1</b></li>'
        self.assertIn('<h2 class="d">Jul &#38; nyår</h2>', html)
        self.assertIn(row, html)
        self.assertLess(html.index(row), html.index("Besök oss"))

    def test_typed_price_stays_whole(self):
        self.x.t["PRODUCT"] = [product(price=None, buy_online=0, price_text="2 500–4 500 kr st")]
        self.assertIn('<p class="price">2&nbsp;500–4&nbsp;500&nbsp;kr st</p>', self.get("/produkt/p1").html)

    def test_photos_can_be_opened(self):
        self.x.t["PRODUCT"] = [product(images='["/img/a.jpg","/uploads/b.jpg"]')]
        html = self.get("/produkt/p1").html
        self.assertEqual(re.findall(r'<a class="im zoom" href="([^"]+)" aria-label="([^"]+)"><img src="([^"]+)"', html),
                         [("/img/a.jpg", "Förstora bild 1", "/img/a.jpg"), ("/uploads/b.jpg", "Förstora bild 2", "/uploads/b.jpg")])
        self.x.t["PRODUCT"] = [product(images="[]")]
        self.assertNotIn("zoom", self.get("/produkt/p1").html)

    def test_shops_come_from_the_table(self):
        foot = lambda: re.search(r"<h4>Butiker</h4><ul>(.*?)</ul>", self.get("/om-oss").html)[1]
        self.x.t["STORE"] = [{**shop_row(1, "Stockholm"), "address": "Vägen 1, Länna"}, {**shop_row(2, "Göteborg"), "address": "Vägen 2"}, shop_row(3, "Halmstad")]
        for path in ("/", "/produkt/p1"):
            self.assertIn("Hämta i Stockholm, Göteborg eller Halmstad", self.get(path).html)
        self.assertEqual(foot(), "<li>Stockholm, Länna</li><li>Göteborg</li><li>Halmstad, Å</li>")
        self.x.t["STORE"][2] = shop_row(3, "Halmstad", 1)
        for path in ("/", "/produkt/p1"):
            self.assertIn("Hämta i Stockholm eller Göteborg", self.get(path).html)
        self.assertTrue(foot().endswith("<li>Halmstad, bokad tid</li>"))
        self.x.t["STORE"] = []
        self.assertIn("<li>Hämta i butik</li>", self.get("/produkt/p1").html)

    def test_shared_links_show_picture_and_text(self):
        for v in shop.V:
            if v not in ("tom", "kassa", "meny"):
                html = self.get("/" if v == "index" else "/" + v).html
                self.assertRegex(html, r'<meta name="description" content="[^"<>]{20,}"><meta property="og:title" content="[^"<>]+">', v)
                self.assertIn('<meta property="og:image" content="http://localhost:1/img/hero.jpg">', html, v)
        self.x.t["PRODUCT"] = [product(name='"Ek"', descr="Fin <planka>")]
        head = self.get("/produkt/p1").html.partition("</head>")[0]
        self.assertIn('<meta property="og:title" content="&#34;Ek&#34;"><meta property="og:description" content="12&nbsp;000&nbsp;kr. Fin &#60;planka&#62;">'
                      '<meta property="og:image" content="http://localhost:1/img/a.jpg">', head)
        self.x.t["PRODUCT"] = [product(stock=0, images="[]")]
        head = self.get("/produkt/p1").html.partition("</head>")[0]
        self.assertIn('og:description" content="1 × 2"', head)  # sold: no price to promise
        self.assertIn("/img/hero.jpg", head)

    def test_wide_oak_planks_say_ex_moms(self):
        """The shop's own price list gives them ex moms, so the product must say so too."""
        p = next(p for p in js.loads((Path(shop.__file__).parent.parent / "seed.json").read_text("utf-8"))["products"] if p["slug"] == "breda-ekplankor")
        self.assertIn("ex moms", p["price_text"])
        self.assertIn("Priserna är ex moms.", p["descr"])
        self.assertIn("<span>Att betala inkl. moms</span>", self.get("/kassa/p1").html)

    def test_styles_that_keep_things_in_view(self):
        css = (Path(shop.__file__).parent.parent / "public/style.css").read_text("utf-8")
        self.assertRegex(css, r"\.pop\{[^}]*max-height:calc\(100dvh - 44px\);overflow:auto")       # a phone held sideways reaches the close button
        self.assertIn(".docked .pop{bottom:82px;max-height:calc(100dvh - 104px)}", css)
        self.assertIn(".btn.buy-s{gap:0}", css)
        self.assertIn(".spec li>:last-child{white-space:normal;margin-left:auto}", css)


class Forms(Case):
    def test_contact(self):
        self.x.t["PRODUCT"] = [product(published=0)]
        self.assertEqual(self.post("/fraga", webb="spam").to, "/kontakt?skickat")
        self.assertEqual(self.post("/fraga", namn="A", epost="x", meddelande="Hej").code, 400)
        self.assertFalse(self.calls)
        self.assertEqual(self.post("/fraga", namn="A", epost="a@b.se", meddelande=" Hej ", produkt="1").to, "/kontakt?skickat")
        o = self.calls[0][1]
        self.assertEqual((o["kind"], o["status"], o["message"], o["product_id"], o["product_name"], o["created"][:10]), ("question", "Ny", "Hej", 1, "Planka 1", "2026-05-20"))

    def test_contact_has_a_limit(self):
        ask = lambda e: self.post("/fraga", namn="A", epost=e, meddelande="Hej")
        codes = [ask(e).code for e in ("a@b.se", "A@b.se", "a@b.se", "a@b.se")]
        self.assertEqual(codes, [303, 303, 303, 429])
        self.assertIn("Meddelandet skickades inte", ask("a@b.se").html)
        codes = [ask(f"{i}@b.se").code for i in range(30)]
        self.assertEqual(codes, [303] * 27 + [429] * 3)  # 30 in an hour from everyone together
        self.assertEqual(len(self.called("question")), 30)

    def test_a_refused_message_is_not_lost(self):
        b = {"namn": 'A "b"', "epost": "namn@gmail", "meddelande": "Rad 1\n<Rad 2>", "produkt": "1"}
        for _ in range(3):
            self.post("/fraga", **{**b, "epost": "a@b.se"})
        for r, code, words in ((self.post("/fraga", **b), 400, "en giltig e-postadress"), (self.post("/fraga", **{**b, "epost": "a@b.se"}), 429, "Försök igen om en timme")):
            self.assertEqual(r.code, code)
            self.assertRegex(r.html, f'id="svar" tabindex="-1" role="alert" data-fel>[^<]*{words}')
            for part in ('action="/fraga#svar"', 'name="produkt" value="1"', 'name="namn" value="A &#34;b&#34;"', ">Rad 1\n&#60;Rad 2&#62;</textarea>"):
                self.assertIn(part, r.html)
        self.assertIn('name="epost" value="namn@gmail"', self.post("/fraga", **b).html)

    def test_newsletter(self):
        self.assertEqual(self.post("/nyhetsbrev", epost="a@b.se").to, "/nyhetsbrev?tack")
        self.assertEqual(self.post("/nyhetsbrev", epost="x").code, 400)
        self.assertIn("&#60;a@b.se&#62;", self.get("/bekrafta", "t=ok%26").html)
        self.assertIn('name="t" value="ok&#38;"', self.get("/bekrafta", "t=ok%26").html)
        self.assertEqual(self.get("/bekrafta").code, 404)
        r = self.post("/bekrafta", t="code")
        self.assertEqual((r.code, r.kod), (200, "HEJ-1"))
        self.assertIn("/bordsplankor?kod=HEJ-1", r.html)
        self.assertIn("Nu är du anmäld", self.post("/bekrafta", t="none").html)
        self.assertEqual(self.post("/bekrafta", t="x").code, 404)
        self.assertIn('action="/avsluta?t=ok%26"', self.get("/avsluta", "t=ok%26").html)
        self.assertEqual((self.post("/avsluta", t="ok&").to, self.post("/avsluta", t="x").code), ("/avsluta?klart", 404))

    def test_confirm_button_promises_only_a_code_that_works(self):
        s = {"email": "a@b.se", "discount_id": 5}
        shop.market.pending, self.x.store.get = lambda x, t: s, lambda pk, sk: (pk, sk)
        for works in (True, False):
            shop.market.usable = lambda x, d: works and d == ("PCODE", "000000000005")
            self.assertEqual("Visa min kod" in self.get("/bekrafta", "t=1").html, works)
        s["discount_id"] = None
        self.assertIn("Visa min kod", self.get("/bekrafta", "t=1").html)

    def test_the_link_in_a_test_mail(self):
        r = self.get("/avsluta", "test")
        self.assertEqual((r.code, "Det här är ett testmejl" in r.html), (200, True))

    def test_back_in_stock_without_a_mailbox(self):
        self.x.t["PRODUCT"], self.x.cfg.local = [product(stock=0, soon=1)], False
        for ready in (0, 1):
            self.x.t["SETTING"] = [s for s in self.x.rows("SETTING") if s["name"] != "mail"] + [{"name": "mail", "ready": ready}]
            for q in ("", "bevakar"):
                html = self.get("/produkt/p1", q).html
                self.assertEqual(("om du undrar när den finns igen" in html, "mejl" in html.split('id="bevaka"')[1].split("</div>")[0]), (not ready, bool(ready)))

    def test_back_in_stock(self):
        self.assertEqual(self.post("/bevaka", produkt="1", epost="a@b.se").to, "/produkt/p1?bevakar#bevaka")
        self.assertEqual(self.post("/bevaka", produkt="1", epost="x").to, "/produkt/p1#bevaka")
        self.assertEqual(self.post("/bevaka", produkt="9", epost="a@b.se").code, 404)
        self.assertEqual(self.called("wait")[0], ("wait", 1, "a@b.se"))


class Checkout(Case):
    def test_ok(self):
        self.x.t["SALE"], self.codes["HUNDRA"] = [SALE], {"id": 9, "dpk": "PCODE", "kind": "amount", "value": 100}
        r = self.buy(pris="10800", kod=" hundra ")
        self.assertEqual((r.code, r.to), (303, "https://checkout.example.test/1"))
        _, o, code, rev = self.called("reserve")[0]
        want = {"id": 41, "kind": "order", "product_id": 1, "wood": "Ek", "category": "bordsplankor", "amount": 10800, "rea": 1100, "discount": 100, "discount_code": "HUNDRA",
                "discount_id": 9, "dpk": "PCODE", "store": "Stockholm", "pay": "Stripe", "status": "Väntar på betalning", "test": 0, "paid": 0, "hidden": 0,
                "expires": NOW // 1000 + 1860, "base": "http://localhost:1", "session": ""}
        self.assertEqual({k: o[k] for k in want}, want)
        self.assertRegex(o["ref"], r"\ANS-[0-9A-F]{8}\Z")
        self.assertRegex(o["token"], r"\A[0-9a-f]{36}\Z")
        self.assertTrue(all(v is None or type(v) in (str, int) for v in o.values()))  # all that the store accepts
        self.assertEqual((code, rev), ("hundra", 7))

    def test_every_answer_of_reserve(self):
        for answer, code, words in (("changed", 409, "Priset har ändrats. Kontrollera beloppet innan du betalar."), ("sold", 409, "Någon hann före"),
                                    ("locked", 502, "Betalningen kunde inte startas. Inga pengar har dragits."), (Busy(), 502, "Betalningen kunde inte startas.")):
            with self.subTest(answer):
                self.answer = answer
                r = self.buy()
                self.assertEqual(r.code, code)
                self.assertIn(words, r.html)
        self.assertEqual(self.x.forgot, 4)
        self.answer, self.codes["TIO"] = "changed", {"id": 1, "kind": "amount", "value": 10}
        self.assertIn("Rabattkoden tog precis slut.", self.buy(pris="11990", kod="TIO").html)

    def test_lost_answer_but_saved(self):
        self.answer, self.saved = Unclear(), {"ref": "NS-1", "paid": 0}
        self.assertEqual(self.buy().to, "https://checkout.example.test/1")

    def test_wrong_input_never_reserves(self):
        for b in ({"namn": "\u00a0\ufeff"}, {"telefon": ""}, {"ort": "11820"}, {"epost": "a@b .se"}, {"epost": "a@b.se@"}, {"butik": "Halmstad"}, {"kod": "FEL"}):
            self.assertEqual(self.buy(**b).code, 400, b)
        for b in ({"pris": "1"}, {"pris": "abc"}, {"pris": ""}):
            self.assertEqual(self.buy(**b).code, 409, b)
        self.assertFalse(self.calls)

    def test_code_buttons(self):
        self.codes["TIO"] = {"id": 1, "kind": "amount", "value": 10}
        r = self.buy(kod="tio", anvand="1", namn="")
        self.assertEqual((r.code, r.kod), (200, "tio"))
        self.assertIn("Koden är inlagd. Du sparar 10&nbsp;kr.", r.html)
        self.assertIn('name="visatfel" value="FEL"', self.buy(kod="fel").html)
        self.assertEqual(self.buy(kod="fel", visatfel="FEL").code, 303)
        self.assertEqual(self.called("reserve")[0][2], "")
        self.assertIn("Beloppet har ändrats.", self.buy(kod="tio").html)

    def test_sold_out_or_not_for_sale(self):
        self.x.t["PRODUCT"] = [product(stock=0)]
        self.assertEqual((self.get("/kassa/p1").code, self.get("/kassa/p1").to), (303, "/produkt/p1"))
        self.x.t["PRODUCT"] = [product(buy_online=0)]
        self.assertEqual((self.get("/kassa/p1").code, self.buy().code), (404, 404))

    def test_without_stripe(self):
        self.live = self.connected = False
        page = self.get("/kassa/p1").html
        self.assertIn('name="test" value="1"', page)
        self.assertNotIn("hos Stripe", page)
        r = self.buy(test="1")
        o = self.called("reserve")[0][1]
        self.assertEqual((o["test"], o["pay"], o["status"]), (1, "Test", "Ny"))
        self.assertEqual((r.code, r.to), (303, f"/tack?o={o['ref']}&t={o['token']}"))  # a reload does not order again
        done = shop.thanks(self.x, o).html
        self.assertIn("Inga pengar har dragits, och Planka 1 är inte reserverad.", done)
        self.assertNotIn("Tack för din beställning", done)
        self.saved = o
        self.assertIn("Testköpet är klart", self.get("/tack", f"o=NS-1&t=hemlig").html)
        self.assertFalse(self.called("settle"))
        for _ in range(9):
            self.assertEqual(self.buy().code, 303)
        self.assertEqual(self.buy().code, 429)

    def test_stripe_connected_while_the_page_was_open(self):
        r = self.buy(test="1")
        self.assertEqual(r.code, 409)
        self.assertIn("riktiga betalningar", r.html)
        self.assertFalse(self.called("reserve"))
        self.assertEqual(self.buy(test="0").code, 303)

    def test_one_way_to_write_a_town(self):
        for s in ("stockholm", "118 20  STOCKHOLM", "118\u00a0 20 Stockholm", "SE 118 20 Stockholm", "s-11820 stockholm", "118 20, Stockholm", "Stockholm 118 20", "Stockholm, SE-118 20", "Stockholm."):
            self.assertEqual(shop.town(s), "Stockholm", s)
        for s, t in (("Borås 506 30", "Borås"), ("Malmo\u0308", "Malmö"), ("ØLSTYKKE", "Ølstykke"), ("upplands-väsby", "Upplands-Väsby"), ("Київ", "Київ"), ("東京", "東京"), ("118 20", ""), (" - ", "")):
            self.assertEqual(shop.town(s), t, s)

    def test_town_only_as_a_postcode(self):
        r = self.buy(ort="118 20")
        self.assertEqual(r.code, 400)
        self.assertIn("Skriv namnet på din ort", r.html)
        self.assertIn('value="118 20"', r.html)

    def test_an_error_is_scrolled_to(self):
        html = self.buy(ort="118 20").html
        self.assertIn('action="/kassa/p1#fel"', html)
        self.assertIn('id="fel" tabindex="-1" role="alert"', html)
        self.assertNotIn('id="fel"', self.get("/kassa/p1").html)

    def test_only_an_answer_to_a_form_sounds_like_a_failure(self):
        self.assertIn("data-fel", self.buy(namn="").html)
        self.assertNotIn("data-fel", self.get("/kassa/p1", kod="FEL").html)

    def test_stripe_says_no(self):
        self.pay_error = StripeError()
        for self.settled in (None, RuntimeError("x")):
            r = self.buy()
            self.assertEqual(r.code, 502)
            self.assertIn("Inga pengar har dragits.", r.html)
        self.assertEqual(len(self.called("settle")), 2)
        self.assertNotIn("kund@", str(self.called("log")))
        self.pay_error = KeyError("a bug is not hidden")
        with self.assertRaises(KeyError):
            self.buy()

    def test_after_payment(self):
        self.saved = {"ref": "NS-1", "product_name": "<P>", "store": "Stockholm", "pay": "Stripe", "test": 0, "paid": 0, "status": "Väntar på betalning"}
        page = lambda path, t="hemlig": self.get(path, f"o=NS-1&t={t}")
        self.assertEqual(page("/tack", "x").code, 404)
        for self.settled, words in (({"paid": 1}, "Tack för din beställning"), ({"status": "Avbruten"}, "Köpet avbröts"), ({}, "Vi väntar på betalningen"), (OSError(), "Vi väntar på betalningen")):
            self.assertIn(words, page("/tack").html)
        self.settled = {"paid": 1}
        self.assertIn("&#60;P&#62; är reserverad åt dig.", page("/kassa-avbruten").html)
        self.assertEqual(len(self.called("abandon")), 1)

    def test_thanks_say_what_happens_next(self):
        self.x.t["SETTING"][0].update(special_title="Jul")
        o = {"ref": "NS-1", "product_name": "P", "store": "Stockholm", "test": 0, "amount": 12000, "status": "Ny"}
        html = shop.thanks(self.x, o).html
        for part in ("Vänta tills vi hör av oss innan du åker.", 'Betalt: <b class="b">12&nbsp;000&nbsp;kr</b>', "070-781 80 46", "Vägen 1, Å", '<span>Onsdag</span><span class="b">12–18</span>', "Avvikande tider:"):
            self.assertIn(part, html)
        self.assertIn("Vänta tills", shop.thanks(self.x, {**o, "store": "Borttagen"}).html)  # the shop has another name now
        self.assertNotIn("Vänta tills", shop.thanks(self.x, {**o, "status": "Klar att hämta"}).html)  # the shop has called


class Pictures(unittest.TestCase):
    def test_only_the_first_pictures_are_fetched_at_once(self):
        page = '<header><img src="a"></header><main>' + '<img src="b">' * 4 + '</main><footer><img src="c"></footer>'
        with mock.patch.object(shop.market, "welcome", return_value=None):
            html = shop.dress(None, "/", page, "")
        self.assertEqual(html.count("<img "), 6)
        self.assertEqual(html.count('<img loading="lazy" decoding="async" src="b">'), 2)
        self.assertEqual(html.index("lazy"), page.index('<img src="b">') + 2 * len('<img src="b">') + len('<img loading="'))


if __name__ == "__main__":
    unittest.main()

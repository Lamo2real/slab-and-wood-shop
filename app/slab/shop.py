"""The customer site: design templates filled from the database."""
import itertools
import re
import secrets
import unicodedata
from pathlib import Path

from slab import js, market, orders, returns, sale, stripe, vault
from slab.conf import log
from slab.letters import esc, terms, worth
from slab.store import Busy, key
from slab.wire import Page, Query

V = {f.stem: f.read_text("utf-8") for f in (Path(__file__).resolve().parent.parent / "views").glob("*.html")}
HOUR = 3_600_000
DAYS = ["Måndag", "Tisdag", "Onsdag", "Torsdag", "Fredag", "Lördag", "Söndag"]
PARAGRAPH = re.compile(f"\n[{js.WS}]*\n")
MAIL = re.compile(f"[^{js.WS}@]+@[^{js.WS}@]+\\.[^{js.WS}@]+")


# ---------- small helpers ----------
def kr(n) -> str: return js.thousands(n, "&nbsp;") + "&nbsp;kr"
def text(t) -> str: return "".join(f"<p>{p.replace('\n', '<br>')}</p>" for p in PARAGRAPH.split(esc(t)))
def lines(t) -> str: return esc(t).replace("\n", "<br>")
def setting(x, k) -> str: return x.conf("texts").get(k) or ""
def href(p) -> str: return "/produkt/" + p["slug"]
def ask(p) -> str: return f"/kontakt?produkt={p['id']}"
def later(p) -> bool: return bool(p["soon"]) and p["stock"] <= 0
def can_buy(p) -> bool: return bool(p["buy_online"]) and (p["price"] or 0) > 0
def buyable(p) -> bool: return can_buy(p) and p["stock"] > 0


def parsed(p) -> dict:
    return {**p, "specs": js.loads(p["specs"]), "images": js.loads(p["images"])}


def visible(x) -> list[dict]: return [p for p in x.rows("PRODUCT") if p["published"]]
def by_id(x, v): return next((p for p in visible(x) if p["id"] == js.ident(v)), None)
def by_slug(x, slug): return next((parsed(p) for p in visible(x) if p["slug"] == slug), None)


def products(x, cat) -> list[dict]:
    return [parsed(p) for p in sorted((p for p in visible(x) if p["category"] == cat), key=lambda p: (p["sort"], p["id"]))]


def shops(x) -> list[dict]:
    """All stores in order, with their opening hours as seven texts (empty = closed)."""
    out = []
    for s in sorted(x.rows("STORE"), key=lambda s: s["id"]):
        h = js.loads(s["hours"])
        out.append({**s, "hours": [(h[i] if i < len(h) else "") or "" for i in range(7)]})
    return out


def pickup(x) -> list[dict]: return [s for s in shops(x) if not s["booking"]]


def im(src, alt, p=None) -> str:
    if not src:
        return ""
    img = f'<img src="{esc(src)}" alt="{esc(alt)}">'
    return f'<span class="slut">{img}<span class="band">{esc(p["soon_text"])}</span></span>' if p and later(p) else img


def pic(p) -> str: return im(p["images"][0] if p["images"] else "", p["name"], p)


# ---------- prices ----------
def tag(c, big=False) -> str:
    """Sale price: the 30-day price struck through, the new one larger, on a dark wooden tag."""
    return f'<span class="rea{" big" if big else ""}"><small>30-dagarspris <s>{kr(c["was"])}</s></small> <b><span class="vh">Nu </span>{kr(c["price"])}</b></span>'


def plain(p) -> str:  # a typed price never breaks inside a number
    return re.sub(r"(?<=[0-9]) (?=[0-9]|kr)", "&nbsp;", esc(p["price_text"] or ("" if p["price"] else "På förfrågan"))) or kr(p["price"])


def price(x, p) -> str:
    if not can_buy(p):
        return plain(p)
    if p["stock"] <= 0:
        return kr(p["price"])
    c = sale.offer(x, p)
    return tag(c) if c["was"] else kr(c["price"])


def sale_tag(x, p, big=False) -> str:
    c = sale.offer(x, p) if buyable(p) else None
    return tag(c, big) if c and c["was"] else ""


def for_sale(x) -> list[int]: return [sale.cost(x, p)["price"] for p in products(x, "bordsplankor") if buyable(p)]


# ---------- parts of pages ----------
def spec(rows) -> str:
    return f'<ul class="spec" style="margin:24px 0">{"".join(f"<li><span>{esc(l)}</span><b class=\"b\">{v}</b></li>" for l, v in rows if v)}</ul>'


def details(p) -> list: return [(s.get("l"), esc(s.get("v"))) for s in p["specs"]]


def buy_btn(x, p, card=False) -> str:
    """On a card the button leads to the product, on other pages straight to the checkout."""
    if later(p):
        return f'<a class="btn o" href="{href(p)}#bevaka">Meddela mig</a>'
    if not can_buy(p):
        return f'<a class="btn o" href="{ask(p)}">{"Fråga om priset" if card else "Fråga oss"}</a>'
    if p["stock"] <= 0:
        return '<span class="btn sold">Såld</span>'
    return f'<a class="btn" href="{href(p) if card else "/kassa/" + p["slug"]}">Köp för {kr(sale.cost(x, p)["price"])}</a>'


def card(x, p) -> str:
    return (f'<div class="card buy"><a class="im" href="{href(p)}">{pic(p)}{sale_tag(x, p)}</a><h3 class="d"><a href="{href(p)}">{esc(p["name"])}</a></h3>'
            f'<p>{esc(p["fit"] or p["wood"])}</p><p class="mut sm">{esc(p["size"])}{"" if can_buy(p) else f"<br>{price(x, p)}"}</p>{buy_btn(x, p, True)}</div>')


def store(s) -> str:
    hours = "".join(f'<li><span>{d}</span><span class="b">{esc(h)}</span></li>' for d, h in zip(DAYS, s["hours"]) if h)
    link = ('<a class="u b" href="/kontakt">Boka tid →</a>' if s["booking"] else
            f'<a class="u b" href="https://www.google.com/maps/search/?api=1&query={js.encode(s["address"])}">Hitta hit →</a>')
    return f'<div class="store"><h3 class="d">{esc(s["name"])}</h3><p class="mut">{esc(s["address"])}</p><ul class="hrs">{hours}</ul>{link}</div>'


def stores(x, c=None) -> str: return f'<div class="g4 one">{"".join(map(store, shops(x)))}</div>'


def unusual(x) -> str:
    """Goes above the ordinary hours while other hours apply."""
    t = setting(x, "special_title")
    return f'<p class="msg"><b class="b">Avvikande tider:</b> {esc(t)}. <a class="u" href="/butiker#avvikande">Se tiderna →</a></p>' if t else ""


def towns(x, c=None) -> str:
    """Where goods can be collected: "A, B eller C"."""
    a = [esc(s["name"]) for s in pickup(x)]
    return " eller ".join(filter(None, [", ".join(a[:-1]), *a[-1:]])) or "butik"


def footer_shops(x, c) -> str:
    def one(s):
        m = re.search(r", *([^,0-9]+)$", s["address"])
        return f'<li>{esc(s["name"])}{", bokad tid" if s["booking"] else ", " + esc(m[1]) if m else ""}</li>'
    return "".join(map(one, shops(x)))


def week(x, c) -> str:
    all_ = shops(x)

    def line(i, d):
        cells = "".join(f'<span><span class="phone lb">{esc(s["name"])}</span><span>{esc(s["hours"][i])}</span></span>' if s["hours"][i]
                        else '<span class="mut no">Stängt</span>' for s in all_)
        return f'<div class="ln"><span class="b">{d}</span>{cells}{"" if any(s["hours"][i] for s in all_) else "<span class=\"phone mut\">Stängt</span>"}</div>'
    head = "".join(f'<span>{esc(s["name"])}</span>' for s in all_)
    return f'<div class="week"><div class="ln h mut sm"><span>Dag</span>{head}</div>{"".join(line(i, d) for i, d in enumerate(DAYS))}</div>'


def notice(x, c) -> str:
    n = setting(x, "notice")
    return f'<div class="note"><span>{esc(n)}</span><a class="u far" href="/butiker">Se öppettider →</a></div>' if n else ""


def featured(x, c) -> str:
    all_ = products(x, "bordsplankor")
    cards = "".join(card(x, p) for p in ([p for p in all_ if buyable(p)] or all_)[:3])
    return f'<div class="g3 one">{cards or "<p>Nya plankor är på väg in. Ring oss gärna.</p>"}</div>'


def hero_price(x, c) -> str:
    a = for_sale(x)
    return f"Från {kr(min(a))}. Hämta i butik." if a else "Ring oss så hjälper vi dig"


def range_(x, c) -> str:
    a = for_sale(x)
    return f'{len(a)} {"planka" if len(a) == 1 else "plankor och trissor"} att köpa direkt, från {kr(min(a))}.' if a else "Ring oss, så berättar vi vad som är på väg in."


def chosen(c) -> str: return c["q"].get("tra") or ""


def chips(x, c) -> str:
    on, woods = chosen(c), dict.fromkeys(p["wood"] for p in products(x, "bordsplankor") if p["wood"])
    links = "".join(f'<a class="chip {"on" if w == on else ""}" href="/bordsplankor?tra={js.encode(w)}">{esc(w)}</a>' for w in woods)
    return f'<div class="chips scroll" style="margin-bottom:36px"><a class="chip {"" if on else "on"}" href="/bordsplankor">Alla</a>{links}</div>'


def planks(x, c) -> str:
    on = chosen(c)
    cards = "".join(card(x, p) for p in products(x, "bordsplankor") if not on or p["wood"] == on)
    return f'<div class="g3">{cards}<a class="cta" href="/kontakt"><h3 class="d">Hittar du inte rätt planka?</h3><p>Berätta vilka mått och träslag du söker.<br><span class="u b">Fråga oss →</span></p></a></div>'


def furniture(x, c) -> str:
    def one(p):
        pics = "".join(f'<div style="aspect-ratio:4/5;overflow:hidden">{im(i, p["name"], p)}</div>' for i in p["images"][:2])
        return (f'<div id="{p["slug"]}"><div class="g2" style="gap:12px">{pics}</div><h2 class="d" style="font-size:34px;margin:22px 0 8px">{esc(p["name"])}</h2>'
                f'<p class="mut">{lines(p["descr"])}</p>{spec([("Storlek", esc(p["size"])), *details(p), ("Pris", price(x, p))])}{buy_btn(x, p)}</div>')
    items = "".join(map(one, products(x, "mobler")))
    return f'<section class="pad"><div class="head"><h2 class="d">Möbler till salu</h2></div><div class="g2 one">{items}</div></section>' if items else ""


def tops(x, c) -> str:
    return "".join(
        f'<section class="sec" id="{p["slug"] if i else "bordsskivor"}"><div class="row" style="align-items:center"><div class="c5" style="aspect-ratio:3/4;overflow:hidden">{pic(p)}</div>'
        f'<div class="s7"><h2 class="d">{esc(p["name"])}</h2><p class="lead" style="margin:20px 0 28px">{lines(p["descr"])}</p>'
        f'{spec([("Storlek", esc(p["size"])), *details(p), ("Pris", price(x, p))])}{buy_btn(x, p)}</div></div></section>'
        for i, p in enumerate(products(x, "bordsskivor")))


def special_chips(x, c) -> str:
    return "".join(f'<a class="chip" href="#{p["slug"]}">{esc(p["name"])}</a>' for p in products(x, "specialtra"))


def special(x, c) -> str:
    return "".join(
        f'<section class="pad" id="{p["slug"]}" style="padding-bottom:88px"><div class="row" style="align-items:center"><div class="{"s7 flip" if i % 2 else "c6"}" style="aspect-ratio:6/5;overflow:hidden">{pic(p)}</div>'
        f'<div class="{"c5 first" if i % 2 else "s8"}"><h2 class="d">{esc(p["name"])}</h2><p style="margin-top:16px">{lines(p["descr"])}</p>'
        f'{spec([("Storlek", esc(p["size"])), ("Pris", price(x, p)), *details(p)])}{buy_btn(x, p)}</div></div></section>'
        for i, p in enumerate(products(x, "specialtra")))


def species(x) -> list:
    m = {}
    for r in sorted(x.rows("PRICE"), key=lambda r: r["id"]):
        m.setdefault(r["species"], []).append(r)
    return sorted(m.items(), key=lambda kv: js.sv_key(kv[0]))


def price_chips(x, c) -> str:
    return "".join(f'<a class="chip" style="background:var(--paper);border-color:var(--paper)" href="#{esc(t)}">{esc(t)}</a>' for t, _ in species(x))


def price_list(x, c) -> str:
    def row(r):
        amount = "På förfrågan" if r["amount"] is None or r["unit"] == "På förfrågan" else kr(r["amount"])[:-2] + esc(r["unit"])  # the unit replaces "kr"
        return f'<div class="pl"><span>{esc(r["label"])}</span><span>{esc(r["dim"])}</span><span>{amount}</span></div>'
    return "".join(f'<div class="sp" id="{esc(t)}"><h3 class="d">{esc(t)}</h3><div class="rows">{"".join(map(row, rows))}</div></div>' for t, rows in species(x))


def posts(x, c) -> str:
    def one(p):
        pics = "".join(f'<div style="aspect-ratio:4/5;overflow:hidden">{im(i, p["title"])}</div>' for i in js.loads(p["images"]))
        grid = f'<div class="g2" style="gap:12px;margin-top:24px">{pics}</div>' if pics else ""
        return (f'<article class="post"><div class="row"><div class="c4"><p class="mut">{js.sv_date(p["date"])}</p><h2 class="d" style="font-size:34px;margin-top:8px">{esc(p["title"])}</h2></div>'
                f'<div class="s6">{text(p["body"])}{grid}</div></div></article>')
    return "".join(map(one, sorted((p for p in x.rows("POST") if p["published"]), key=lambda p: (p["date"], p["id"]), reverse=True)))


def special_hours(x, c) -> str:
    title = setting(x, "special_title")
    if not title:
        return ""
    rows = ""
    for l in filter(None, setting(x, "special_rows").split("\n")):
        day, *hours = re.split("(?<![0-9]):|:(?![0-9])", l, maxsplit=1)  # not inside a time such as 10:00
        rows += f'<li><span>{esc(day)}</span><b class="b">{esc(js.trim("".join(hours)))}</b></li>'
    return (f'<section class="pad" id="avvikande" style="padding-top:72px;padding-bottom:88px"><div class="sage row panel"><div class="c5"><h2 class="d">{esc(title)}</h2>'
            f'<p style="margin-top:16px;max-width:380px">{esc(setting(x, "special_text"))}</p></div><div class="s7"><ul class="spec" style="--line:#141514">{rows}</ul></div></div></section>')


SLOT = {"NOTICE": notice, "STORES": lambda x, c: unusual(x) + stores(x), "PICKUP": towns, "SHOPS": footer_shops, "BASE": lambda x, c: x.cfg.shop_url,
        "WEEK": week, "FEATURED": featured, "HEROPRICE": hero_price, "RANGE": range_, "CHIPS": chips, "PLANKS": planks,
        "FURNITURE": furniture, "TOPS": tops, "SPECCHIPS": special_chips, "SPECIAL": special, "PCHIPS": price_chips, "PRICES": price_list, "POSTS": posts,
        "SPECIAL_HOURS": special_hours}
ICON = {"leaf": "M5 20C4 11 10 4 20 4c0 10-5 16-13 16M4 21 14 10M9 15.500V11M9 15.500h4.500", "tree": "M12 21v-5M12 3 7 9.500h2.500L5 16h14l-4.500-6.500H17z",
        "table": "M2.500 9h19l-2.500-3.500H5zM5 9v10.500M19 9v10.500M8 9v2.500h8V9", "plank": "M3.500 16.500 15 3.500l5.500 4L9 20.500zM8 15.500l6.500-7.500M11 17l3-3.500"}


def icon(n) -> str: return f'<svg class="wi wi-{n}" viewBox="0 0 24 24" aria-hidden="true"><path d="{ICON[n]}"/></svg>'


def wood(html) -> str:
    """Every button gets a wooden icon that fits its text."""
    def one(m):
        t, a, c = m.groups()
        n = ("plank" if re.search(r"Köp planka|Köp<span|Välj din", c) else "table" if re.search(r"Köp|Betala", c) else
             "leaf" if re.search(r"Fråg|Meddela|Skicka|Ring|Mejla|Tillbaka", c) else "tree")
        return f"<{t} {a}>{icon(n)}{re.sub(r' ?<span>→</span>', '', c, count=1)}</{t}>"
    return re.sub(r'<(a|button) ([^>]*class="btn[^>]*)>([\s\S]*?)</\1>', one, html)


def render(x, v, **c) -> str:
    def fill(m):
        k = m[1]
        return str(c[k]) if c.get(k) is not None else SLOT[k](x, c) if k in SLOT else ""
    return wood(re.sub(r"\{\{([A-Z_]+)\}\}", fill, V[v]))


def simple(x, t, h, p, code=200) -> Page:
    return Page(code, render(x, "tom", TITLE=t, BODY=f'<div class="title"><h1 class="d">{h}</h1><div class="row"><div class="c7">{p}</div></div></div>'))


# ---------- whole pages ----------
BACK = {"bordsplankor": "Bordsplankor", "mobler": "Möbler", "bordsskivor": "Bordsskivor", "specialtra": "Specialträ"}


def product_box(x, p, waiting, mine=None) -> str:
    if later(p) and not (mine and can_buy(p)):
        form = ('<p style="margin-top:14px"><a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a> om du undrar när den finns igen.</p>' if no_mail(x) else
                '<p class="msg" role="status" style="margin-top:18px">Tack! Vi mejlar dig när den finns igen.</p>' if waiting else
                '<p style="margin:14px 0 18px">Skriv din e-post, så får du ett mejl när den går att köpa.</p><form method="post" action="/bevaka">'
                f'<input type="hidden" name="produkt" value="{p["id"]}"><input class="hp" name="webb" tabindex="-1" autocomplete="off" aria-hidden="true"><label class="fld"><span>E-post</span>'
                '<input type="email" name="epost" required maxlength="200" autocomplete="email"></label><button class="btn xl" style="margin-top:14px">Meddela mig</button></form>'
                '<p class="mut sm" style="margin-top:12px">Du får ett enda mejl. Sedan tar vi bort din adress.</p>')
        cost = f'<p class="mut" style="margin-top:4px">{price(x, p)}</p>' if p["price"] else ""
        return f'<div id="bevaka"><p class="soon">Slut just nu</p><h2 class="d" style="font-size:30px">{esc(p["soon_text"])}</h2>{cost}{form}</div>'
    info = f'<p class="mut" style="margin-bottom:20px">{esc(p["price_note"])}</p>'
    if not can_buy(p):
        return f'<p class="price">{price(x, p)}</p>{info}<a class="btn xl" href="{ask(p)}">Fråga oss <span>→</span></a>'
    shown = sale_tag(x, p, True) or kr(sale.cost(x, p)["price"] if p["stock"] > 0 else p["price"])
    button = f'<a class="btn xl" href="/kassa/{p["slug"]}">Köp nu <span>→</span></a>' if p["stock"] > 0 else f'<a class="btn xl" href="/kassa/{p["slug"]}">Fortsätt ditt köp <span>→</span></a>' if mine else '<span class="btn xl sold">Såld</span>'
    return (f'<p class="price">{shown}</p>{info}{button}<ul class="ok"><li>Hämta i {towns(x)}</li><li>{returns.terms(x)["days"]} dagars ångerrätt när du köper online</li>'
            '<li>Osäker på måtten? <a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a></li></ul>')


def share(x, p) -> str:
    """What a link to the product shows in a chat or on Facebook."""
    cost = plain(p) if not can_buy(p) else kr(sale.cost(x, p)["price"]) if buyable(p) else ""
    d = ". ".join(filter(None, [cost, esc(p["descr"] or p["size"])])) or esc(p["name"])
    return (f'<meta name="description" content="{d}"><meta property="og:title" content="{esc(p["name"])}"><meta property="og:description" content="{d}">'
            f'<meta property="og:image" content="{x.cfg.shop_url}{esc(p["images"][0] if p["images"] else "/img/hero.jpg")}">')


def zoom(src, n, html) -> str: return f'<a class="im zoom" href="{esc(src)}" aria-label="Förstora bild {n}">{html}</a>' if src else ""


def product_page(x, p, waiting, mine=None) -> str:
    url = "mobler" if p["category"] == "bordsskivor" else p["category"]
    more = [q for q in products(x, "bordsplankor") if q["id"] != p["id"] and q["stock"] > 0][:3]
    thumbs = "".join(f'<div>{zoom(i, n, im(i, p["name"]))}</div>' for n, i in enumerate(p["images"][1:], 2))
    others = (f'<section class="sec"><div class="head"><h2 class="d">Fler bordsplankor</h2><a class="u" href="/bordsplankor">Alla bordsplankor →</a></div>'
              f'<div class="g3 one">{"".join(card(x, q) for q in more)}</div></section>') if more else ""
    rows = [("Träslag", esc(p["wood"])), ("Mått", esc(p["size"])), *details(p)]
    return (f'<div class="crumb"><a href="/sortiment">Sortiment</a>  /  <a href="/{url}">{BACK.get(p["category"], "")}</a>  /  {esc(p["name"])}</div>'
            f'<section class="pad" style="padding-top:28px"><div class="row"><div class="c7"><div style="aspect-ratio:4/5;overflow:hidden">{zoom(p["images"][0] if p["images"] else "", 1, pic(p))}</div>{f"<div class=\"thumbs\">{thumbs}</div>" if len(p["images"]) > 1 else ""}</div>'
            f'<div class="c5"><h1 class="d" style="font-size:clamp(44px,5.6cqw,72px)">{esc(p["name"])}</h1><p style="margin:16px 0 28px">{lines(p["descr"])}</p>'
            f'<div class="box">{product_box(x, p, waiting, mine)}</div>{spec(rows)}</div></div></section>{others}')


def bar_buys(p, html) -> str:
    """On a product that can be bought, the button in the top bar buys that product."""
    if not buyable(p):
        return html
    return re.sub(r"<header[\s\S]*?</header>", lambda m: m[0].replace('href="/bordsplankor"', f'href="/kassa/{p["slug"]}"')
                  .replace("Köp planka</a>", "Köp nu</a>", 1).replace("&nbsp;planka</span>", "&nbsp;nu</span>", 1), html, count=1)


def checkout(x, p, f, err="", mine=None) -> str:
    c, now = market.quote(x, p, f.get("kod"), f.get("epost"), mine), sale.offer(x, p)
    bad, less, was = c.get("err"), c["off"], now["was"]

    def option(i, s):
        on = f["butik"] == s["name"] if f.get("butik") else i == 0
        return (f'<label class="opt"><input type="radio" name="butik" value="{esc(s["name"])}" required {"checked" if on else ""}><i class="rd"></i>'
                f'<div><b class="b">{esc(s["name"])}</b><p class="mut sm">{esc(s["address"])}</p></div></label>')

    def field(l, n, t, ac, top):
        return f'<label class="fld"><span>{l}</span><input type="{t}" name="{n}" value="{esc(f.get(n))}" required maxlength="{top}" autocomplete="{ac}"></label>'
    live, pays = stripe.live(x), stripe.connected(x)
    test = "" if live else '<p class="msg" style="margin:20px 0 0"><b class="b">Testläge.</b> Inga pengar dras. Inget beställs eller reserveras.</p>'
    fel = " data-fel" if "namn" in f and "kvar" not in f else ""  # answers a form just sent, so the page may sound like a failure
    alert = f'<p class="msg" id="fel" tabindex="-1" role="alert"{fel} style="margin:12px 0 0">{esc(err)}</p>' if err else ""
    told = ("Du har redan börjat betala. Tryck på Betala för att fortsätta, eller ändra dina uppgifter först." if "kvar" in f else
            "Du har redan köpt den här varan. Betalar du igen köper du en till." if f.get("igen") else "")
    told = f'<p class="msg" role="status" style="margin:12px 0 0">{told}</p>' if told else ""
    more = '<input type="hidden" name="igen" value="1">' if f.get("igen") else ""
    code = f'<p class="kfel" role="alert"{fel}>{esc(bad)}</p>' if bad else f'<p class="kja" role="status">Koden är inlagd. Du sparar {kr(less)}.</p>' if less else ""
    body = (
        f'<main class="kassa"><form class="l" method="post" action="/kassa/{p["slug"]}#fel"><h1 class="d">Kassa</h1>{test}{told}{alert}'
        '<button class="hp" tabindex="-1" aria-hidden="true">Betala</button>'  # Enter in a field pays; it must not press "Använd"
        f'<input type="hidden" name="pris" value="{c["total"]}"><input type="hidden" name="visatfel" value="{esc(c["code"]) if bad else ""}"><input type="hidden" name="test" value="{0 if live else 1}">{more}'
        f'<h2 class="d">1. Var vill du hämta?</h2><div class="opts">{"".join(option(i, s) for i, s in enumerate(pickup(x)))}</div>'
        f'<h2 class="d">2. Dina uppgifter</h2><div class="g2 one" style="gap:20px">{field("Namn", "namn", "text", "name", 100)}{field("Telefon", "telefon", "tel", "tel", 30)}</div>'
        f'<div class="g2 one" style="gap:20px;margin-top:20px">{field("E-post", "epost", "email", "email", 200)}{field("Ort", "ort", "text", "address-level2", 60)}</div>'
        f'<h2 class="d" id="rabatt">3. Rabattkod</h2><div class="kod{" ja" if less else ""}"><label class="fld"><span>Har du en kod? Skriv den här</span>'
        f'<input name="kod" value="{esc(c["code"])}" maxlength="30" autocomplete="off" autocapitalize="characters" spellcheck="false"></label>'
        f'<button class="btn o" name="anvand" value="1" formnovalidate formaction="/kassa/{p["slug"]}#rabatt">Använd</button>{code}</div>'
        f'<h2 class="d">4. Betalning</h2><p>{"Du betalar tryggt hos Stripe i nästa steg." if pays else "I testläget hoppar vi över betalningen."}</p><button class="btn xl">Betala {kr(c["total"])}</button>'
        f'<p class="mut sm" style="margin-top:16px">{returns.short(x)}{" Vi hör av oss när allt är klart att hämta." if live else ""}</p></form>'
        f'<aside class="r"><div class="it"><div class="im">{pic(p)}</div><div><h3 class="d">{esc(p["name"])}</h3><p class="sm" style="margin-top:6px">{esc(p["size"])}</p></div></div>'
        f'<ul class="spec" style="--line:#141514">{f"<li><span>30-dagarspris</span><b class=\"b\"><s>{kr(was)}</s></b></li>" if was else ""}'
        f'<li><span>{"Reapris" if was else "Pris"}</span><b class="b">{kr(now["price"])}</b></li><li><span>Hämta i butik</span><b class="b">0 kr</b></li>'
        f'{f"<li><span>Rabatt {esc(c["code"])}</span><b class=\"b\">−{kr(less)}</b></li>" if less else ""}<li class="tot"><span>Att betala inkl. moms</span><b class="b">{kr(c["total"])}</b></li></ul>'
        '<p class="sm" style="margin-top:20px">Frågor? <a class="u nb" href="tel:0707818046">070-781 80 46</a></p></aside></main>')
    return render(x, "kassa", BACK=f'<a class="u" href="{href(p)}">Tillbaka</a>', BODY=body)


def thanks(x, o) -> Page:
    if o["test"]:
        return simple(x, "Testköp", "Testköpet är klart", f'<p class="lead">Det här var ett test. Inga pengar har dragits, och {esc(o["product_name"])} är inte reserverad.</p>'
                      f'<p style="margin-top:20px">Ordernummer: <b class="b">{o["ref"]}</b></p><p style="margin-top:20px">Vill du köpa på riktigt? <a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a></p>')
    s = next((s for s in shops(x) if s["name"] == o["store"]), None)
    return simple(x, "Tack", "Tack för din beställning", f'<p class="lead">{esc(o["product_name"])} är reserverad åt dig. Hämtas i {esc(o["store"])}.</p>'
                  + ('<p style="margin-top:20px"><b class="b">Vänta tills vi hör av oss innan du åker.</b></p>' if o["status"] == "Ny" else "") +
                  f'<p style="margin-top:20px">Ordernummer: <b class="b">{o["ref"]}</b></p>{f"<p>Betalt: <b class=\"b\">{kr(o["amount"])}</b></p>" if o.get("amount") else ""}'
                  f'<p style="margin:20px 0 40px">Frågor? <a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a></p>{unusual(x) + store(s) if s else ""}')


def own_page(o) -> str: return f"/tack?o={o['ref']}&t={o['token']}"
def bought(o) -> bool: return bool(o and o["paid"] and not o["test"])


def closed(x) -> str:
    visit = re.sub(r'<a class="u b" href="/kontakt">.*?</a>', '<a class="u b" href="tel:0707818046">Ring och boka →</a>', stores(x), count=1)
    special = special_hours(x, None).replace("padding-bottom:88px", "padding-bottom:0", 1)  # the section below brings its own space
    body = (f'<main><section class="h2o"><div class="tx"><h1 class="d">Webbshoppen är stängd just nu</h1><p class="lead">Vi öppnar igen snart. Under tiden är du varmt välkommen till våra butiker.</p>'
            f'<a class="btn xl" href="tel:0707818046">{icon("leaf")}Ring oss</a><p class="mut">070-781 80 46</p></div><div class="ph"><img src="/img/hero.jpg" alt="Runt matbord i massivt trä"></div></section>'
            f'{special}<section class="sec" style="padding-bottom:var(--sec)"><div class="head"><h2 class="d">Besök oss</h2></div>{visit}</section></main>')
    return V["kassa"].replace("{{BACK}}", "", 1).replace("<title>Kassa", "<title>Stängt just nu", 1).replace("{{BODY}}", body, 1)


def no_mail(x) -> bool:
    """The worker writes down whether the shop has a mailbox. Without one, nobody is told to look for a mail."""
    return not x.cfg.local and not x.conf("mail").get("ready")


OFF = ("Utskicken är inte igång än", "Butiken är i testläge, så inget mejl skickas. Välkommen tillbaka när vi har öppnat på riktigt.")


def signup(w) -> str:
    return ('<form method="post" action="/nyhetsbrev" class="sign"><input class="hp" name="webb" tabindex="-1" autocomplete="off" aria-hidden="true"><label class="fld"><span>E-post</span>'
            f'<input type="email" name="epost" required maxlength="200" autocomplete="email"></label><button class="btn">{"Skicka min kod" if w else "Anmäl mig"}</button>'
            '<p class="mut sm">Du får erbjudanden och nyheter från oss via e-post. Avsluta när du vill.</p></form>')


def dress(x, path, html, kod) -> str:
    """Adds the discount strip, sign-up popup and footer link to a finished page."""
    if path.startswith("/kassa"):
        return html
    n = itertools.count()  # only the pictures at the top are fetched at once
    html = re.sub(r"<main[\s\S]*</main>", lambda m: re.sub("<img ", lambda i: i[0] if next(n) < 2 else '<img loading="lazy" decoding="async" ', m[0]), html, count=1)
    html = re.sub(r'<footer[\s\S]*?href="/om-oss">[^<]*</a></li>', lambda m: m[0] + '<li><a href="/nyhetsbrev">Nyhetsbrev</a></li>', html, count=1)
    # A pretend product of a million: is the code valid at all? No id and not for sale, so no sale price can apply.
    c = market.quote(x, {"id": 0, "price": 10**6, "buy_online": 0}, kod) if kod else None
    if c and c["off"]:
        return html.replace('<div class="page">', f'<div class="page"><div class="kodrad">Din rabattkod <b>{esc(c["code"])}</b> ger {market.off(c["d"])}. Den dras av i kassan.</div>', 1)
    w = market.welcome(x)
    if w and re.match(r"/(\Z|bordsplankor|mobler|specialtra|sortiment|prislista|produkt/)", path):
        told = OFF if no_mail(x) else ("Kolla din e-post", "Bekräfta din adress där, så visar vi koden direkt.")
        html = html.replace("</body>", '<aside class="pop" hidden aria-label="Välkomsterbjudande"><button class="stang" type="button" aria-label="Stäng">×</button>'
                            f'<div class="pv"><h2 class="d">{market.off(w)} på ditt första köp</h2><p>Anmäl dig till vårt nyhetsbrev, så får du en rabattkod via e-post.</p>{wood(signup(w))}</div>'
                            f'<div class="pt" hidden role="status"><h2 class="d">{told[0]}</h2><p>{told[1]}</p></div></aside></body>', 1)
    return html


# ---------- GET ----------
# The addresses of the shop's former site, by the page that has taken their place.
OLD = {f"/{old}": new for new, all_ in {
    "/butiker": "oppetider",
    "/aktuellt": "nyheter",
    "/mobler": "mobler-till-salu",
    "/specialtra": "specialtra-2 category/produkter/specialtra",
    "/prislista": "bestallningssortiment category/produkter/bestallningsvaror",
    "/specialtra#gitarr": "gitarramnen gitarrvirke category/produkter/gitarramnen",
    "/specialtra#kniv": "knivamnen",
    "/mobler#bordsskivor": "bordskiva-amerikansk-valnot category/produkter/bordsskivor",
    "/bordsplankor": "breda-ekplankor alm-slab alm-slab-2 bookmatch-amerikansk-valnot bookmatch-bergsask bookmatch-bergsask-2 soffbord-planka-bergsask soffbord-planka-bergsask-2 category/produkter/bordsplankor",
    "/prislista#Alm": "bergsalm-okantad",
    "/prislista#Ek": "amerikansk-ek amerikansk-ek-2 ek-okantad-ab-kvalitet",
    "/prislista#K%C3%B6rsb%C3%A4r": "amerikansk-black-cherry amerikansk-black-cherry-extra-prime",
    "/prislista#L%C3%B6nn": "lonn-okantad",
    "/prislista#Mahogny": "sapeli-kantad-okantad",
    "/prislista#Mappa%20Burl": "mappa-burl",
    "/prislista#Saman": "saman-monkey-pod-okantad",
    "/prislista#Valn%C3%B6t": "amerikansk-valnot-okantad-extra-breda amerikansk-valnot-extra-prime-boules amerikansk-valnot-kantad-fas-f1",
    "/prislista#Wenge": "wenge-kantad",
    "/prislista#Zebrano": "zebrano-kantad",
    "/sortiment": "category/produkter/lagersortiment",
}.items() for old in all_.split()}


def moved(path) -> str | None:
    """The new address of an old one, or of one that ends with a slash. Only plain paths, so nobody is sent to another site."""
    p = path.removesuffix("/")
    if not re.fullmatch(r"(/[a-z0-9_-]+)+", p):
        return None
    return OLD.get(p) or ("/prislista" if p.startswith("/tag/") else p if p != path else None)


def missing(x) -> Page:
    return simple(x, "Sidan finns inte", "Sidan finns inte", '<p class="lead">Den kan ha flyttats eller tagits bort.</p><a class="btn" style="margin-top:28px" href="/bordsplankor">Se bordsplankor</a>', 404)


def newsletter(x, q) -> Page:
    if q.has("tack") and no_mail(x):
        return simple(x, "Nyhetsbrev", OFF[0], f'<p class="lead">{OFF[1]}</p>')
    if q.has("tack"):
        return simple(x, "Nyhetsbrev", "Kolla din e-post", '<p class="lead">Klicka på knappen i mejlet för att bekräfta din adress.</p><p style="margin-top:16px">Är du redan med får du inget nytt mejl.</p>')
    w = market.welcome(x)
    return simple(x, "Nyhetsbrev", f"{market.off(w)} på ditt första köp" if w else "Nyhetsbrev",
                  f'<p class="lead" style="margin-bottom:28px">{"Anmäl dig, så får du en rabattkod via e-post." if w else "Få veta när nya plankor kommer in."}</p>{signup(w)}')


def confirm_page(x, t) -> Page:
    s = market.pending(x, t)
    if not s:
        return simple(x, "Bekräfta", "Länken fungerar inte", '<p class="lead">Anmäl dig igen, så skickar vi en ny.</p><a class="btn" style="margin-top:28px" href="/nyhetsbrev">Anmäl mig</a>', 404)
    shows = market.usable(x, x.store.get("PCODE", key(s["discount_id"]))) if s.get("discount_id") else market.welcome(x)
    return simple(x, "Bekräfta", "Ett klick kvar", f'<p class="lead">Bekräfta att du vill få nyheter och erbjudanden till {esc(s["email"])}.</p><form method="post" action="/bekrafta" style="margin-top:28px">'
                  f'<input type="hidden" name="t" value="{esc(t)}"><button class="btn xl">{"Visa min kod" if shows else "Bekräfta"}</button></form>')


def leave_page(x, q) -> Page:
    if q.has("test"):
        return simple(x, "Avsluta", "Det här är ett testmejl", '<p class="lead">I kundernas mejl avslutar länken prenumerationen.</p>')
    if q.has("klart"):
        return simple(x, "Avslutat", "Du är avanmäld", '<p class="lead">Du får inga fler utskick från oss.</p>')
    s = market.leaving(x, q.get("t"))
    if not s:
        return simple(x, "Avsluta", "Länken fungerar inte", '<p class="lead">Använd länken längst ner i det senaste mejlet, eller ring oss.</p>', 404)
    return simple(x, "Avsluta", "Vill du sluta få våra mejl?", f'<p class="lead">Vi tar bort {esc(s["email"])} från utskicken.</p><form method="post" action="/avsluta?t={js.encode(q.get("t"))}" style="margin-top:28px">'
                  '<button class="btn">Avsluta prenumerationen</button></form>')


def after_payment(x, path, q) -> Page:
    o = orders.by_token(x, q.get("o"), q.get("t"))
    if not o:
        return missing(x)
    if o["pay"] == "Test":  # nothing was paid, so there is nothing to ask Stripe about
        return thanks(x, o)
    try:
        o = (stripe.settle(x, o) if path == "/tack" else stripe.abandon(x, o)) or o
    except Exception as e:  # whatever went wrong, the customer gets the waiting page; the sweep asks Stripe again later
        log("ERROR", "payment_check_failed", ref=o["ref"], error=type(e).__name__, status=getattr(e, "status", None))
    if o["paid"] and o["status"] == "Avbruten":  # cancelled by the shop, which also pays the money back by hand
        return simple(x, "Avbruten", "Beställningen är avbruten", f'<p class="lead">Ordernummer: <b class="b">{o["ref"]}</b></p><p style="margin-top:20px">Har du frågor? <a class="u nb" href="tel:0707818046">Ring 070-781 80 46</a></p>')
    if o["paid"]:
        return thanks(x, o)
    if o["status"] != "Avbruten":
        return simple(x, "Väntar", "Vi väntar på betalningen", '<p class="lead">Det brukar ta några sekunder. Ladda om sidan om en stund.</p><p style="margin-top:20px">Betala inte en gång till.</p>')
    x.forget()  # the plank may be for sale again
    p = by_id(x, o.get("product_id"))
    back = f'<a class="btn" style="margin-top:28px" href="{href(p)}">Tillbaka till varan</a>' if p and buyable(p) else '<a class="btn" style="margin-top:28px" href="/bordsplankor">Se bordsplankor</a>'
    return simple(x, "Avbrutet", "Köpet avbröts", f'<p class="lead">Inga pengar har dragits.</p>{back}')


def contact(x, q) -> Page:
    p = by_id(x, q.get("produkt"))
    sent = '<p class="msg" id="svar" tabindex="-1" role="status">Tack! Ditt meddelande är skickat, vi svarar så snart vi kan.</p>' if q.has("skickat") else ""
    return Page(200, render(x, "kontakt", FORMMSG=sent, ASKID=p["id"] if p else "", ASKTEXT=esc(f"Hej! Jag är intresserad av {p['name']}.") if p else ""))


def refused(x, b, f, msg, code, err) -> Page:
    """The contact page again, with all that the customer wrote."""
    return Page(code, render(x, "kontakt", FORMMSG=f'<p class="msg" id="svar" tabindex="-1" role="alert" data-fel>{err}</p>', ASKID=esc(b.get("produkt")), ASKNAME=esc(f["namn"]),
                             ASKMAIL=esc(f["epost"]), ASKTEXT=esc(msg)))


def shop_get(x, path: str, q: Query, kod: str = "", kop: str = "") -> Page:
    if to := moved(path):
        return Page(301, to=to)
    if path == "/nyhetsbrev":
        return newsletter(x, q)
    if path == "/bekrafta":
        return confirm_page(x, q.get("t"))
    if path == "/avsluta":
        return leave_page(x, q)
    if path in ("/tack", "/kassa-avbruten"):
        return after_payment(x, path, q)
    if path == "/kontakt":
        return contact(x, q)
    if path in returns.PAGES:
        return returns.get(x, path, q, simple)
    if m := re.fullmatch(r"/(produkt|kassa)/([a-z0-9-]+)", path):
        p = by_slug(x, m[2])
        mine = orders.mine(x, kop, p["id"]) if kop and p else None
        open_ = mine if mine and mine["status"] == orders.WAITING else None
        if p and m[1] == "produkt":
            return Page(200, bar_buys(p, render(x, "tom", TITLE=esc(p["name"]), META=share(x, p), BODY=product_page(x, p, q.has("bevakar"), open_))))
        if p and can_buy(p):
            if open_:  # back from the payment page: their own details, and no "sold"
                return Page(200, checkout(x, p, {"namn": open_["name"], "telefon": open_["phone"], "epost": open_["email"], "ort": open_["city"], "butik": open_["store"],
                                                 "kod": open_["discount_code"] or kod, "kvar": 1}, mine=open_))
            if bought(mine) and p["stock"] <= 0:
                return Page(303, to=own_page(mine))
            return Page(200, checkout(x, p, {"kod": kod, "igen": bought(mine)})) if p["stock"] > 0 else Page(303, to=href(p))
    v = "index" if path == "/" else path[1:]
    return Page(200, render(x, v, q=q)) if v in V and v not in ("tom", "kassa") else missing(x)


# ---------- POST ----------
def town(s: str) -> str:
    """'SE-118 20  STOCKHOLM', 'Stockholm, 118 20' and 'stockholm.' are the same town in the statistics. Empty if there is no letter in it."""
    s = re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()
    s = re.sub(r"^(SE?[ -]?)?[0-9]{3} ?[0-9]{2}(?![0-9])|[ ,]+(SE?[ -]?)?[0-9]{3} ?[0-9]{2}$", "", s, flags=re.I)
    s = s.strip(" .,;:-").lower()
    return re.sub(r"(^|[ -])([^\W\d_])", lambda m: m[1] + m[2].upper(), s) if re.search(r"[^\W\d_]", s) else ""


def new_order(x, **data) -> dict:
    """A complete order row, so that every column exists in the table."""
    return {"id": x.store.next_id("order"), "ref": "NS-" + secrets.token_hex(4).upper(), "kind": "order", "created": js.iso(x.now()),
            "product_id": None, "product_name": "", "wood": "", "category": "", "amount": None, "rea": 0, "discount": 0, "discount_code": "", "discount_id": None, "dpk": "",
            "store": "", "pay": "", "name": "", "phone": "", "city": "", "email": "", "message": "", "status": "Ny", "test": 0, "paid": 0, "hidden": 0,
            "token": "", "session": "", "expires": 0, "base": x.cfg.shop_url, "browser": "", **data}


def question(x, b, f, msg) -> Page:
    if b.get("webb"):  # only robots fill in the hidden field
        return Page(303, to="/kontakt?skickat")
    if not f["namn"] or not MAIL.fullmatch(f["epost"]) or not msg:
        return refused(x, b, f, msg, 400, "Fyll i namn, en giltig e-postadress och ett meddelande.")
    if not (x.store.allow("q" + js.ascii_lower(f["epost"]), 3, HOUR, sliding=False) and x.store.allow("q*", 30, HOUR, sliding=False)):
        return refused(x, b, f, msg, 429, "Meddelandet skickades inte. Vi har fått många meddelanden på kort tid. Försök igen om en timme eller ring oss.")
    p = next((p for p in x.rows("PRODUCT") if p["id"] == js.ident(b.get("produkt"))), None)  # hidden products too
    orders.question(x, new_order(x, kind="question", product_id=p["id"] if p else None, product_name=p["name"] if p else "", name=f["namn"], email=f["epost"], message=msg))
    return Page(303, to="/kontakt?skickat")


def confirmed(x, t) -> Page:
    r = market.confirm(x, t)
    if not r:
        return confirm_page(x, None)
    d = r["d"]
    if not d:
        return simple(x, "Välkommen", "Välkommen hem till oss", '<p class="lead">Nu är du anmäld.</p><a class="btn" style="margin-top:28px" href="/bordsplankor">Se bordsplankor</a>')
    r = simple(x, "Välkommen", "Välkommen hem till oss",
               f'<div class="biljett"><span>Din rabattkod</span><b>{esc(d["code"])}</b><span>{esc(worth(d))}</span><span class="mut sm">{esc(terms(d))}</span></div>'
               f'<p style="margin:20px 0 28px">Koden läggs in åt dig i kassan. Vi har också mejlat den till dig.</p><a class="btn xl" href="/bordsplankor?kod={esc(d["code"])}">Välj din planka</a>')
    r.kod = d["code"]
    return r


def shop_post(x, path: str, b: Query, kop: str = "") -> Page:
    def t(k, n): return js.cut(js.trim(js.string(b.get(k))), n)
    f = {"namn": t("namn", 100), "telefon": t("telefon", 30), "epost": t("epost", 200), "ort": t("ort", 60), "butik": t("butik", 60), "kod": t("kod", 30)}
    if path == "/fraga":
        return question(x, b, f, t("meddelande", 3000))
    if path in returns.PAGES[1:]:
        return returns.post(x, path, b, simple, new_order)
    if path == "/nyhetsbrev":
        if b.get("webb") or market.subscribe(x, f["epost"]):
            return Page(303, to="/nyhetsbrev?tack")
        return simple(x, "Nyhetsbrev", "Adressen ser inte rätt ut", '<p class="lead">Kontrollera e-postadressen och försök igen.</p><a class="btn" style="margin-top:28px" href="/nyhetsbrev">Försök igen</a>', 400)
    if path == "/bekrafta":
        return confirmed(x, b.get("t"))
    if path == "/avsluta":
        return Page(303, to="/avsluta?klart") if market.leave(x, b.get("t")) else leave_page(x, Query())
    if path == "/bevaka":
        p = by_id(x, b.get("produkt"))
        if not p:
            return missing(x)
        ok = b.get("webb") or market.wait_for(x, p["id"], f["epost"])
        return Page(303, to=f"{href(p)}{'?bevakar' if ok else ''}#bevaka")
    m = re.fullmatch(r"/kassa/([a-z0-9-]+)", path)
    p = by_slug(x, m[1]) if m else None
    return buy(x, p, b, f, kop) if p and can_buy(p) else missing(x)


def buy(x, p, b, f, kop="") -> Page:
    """A refusal may come from the customer's own first press, saved while this one was checked. Then it is not a refusal."""
    was, now = orders.mine(x, kop, p["id"]) if kop else None, {**f}
    r = _buy(x, p, b, now, was, kop)
    if r.code < 400 or not kop:
        return r
    o = orders.mine(x, kop, p["id"])
    if not o or o["status"] != orders.WAITING or o["ref"] in (now.get("ny"), was and was["ref"]):
        return r
    x.forget()
    return _buy(x, p, b, {**f}, o, kop)


def _buy(x, p, b, f, mine, kop) -> Page:
    def again(code, err): return Page(code, checkout(x, p, f, err, open_))

    def own(keep) -> Page | None:
        """The customer's own unfinished order. None: it is over now, and the plank is free again."""
        try:
            o, url = stripe.resume(x, mine, keep)
        except Exception as e:  # never a second order while the first may still be paid
            log("ERROR", "payment_check_failed", ref=mine["ref"], error=type(e).__name__, status=getattr(e, "status", None))
            return again(502, "Du har redan ett köp av den här varan som väntar på betalning. Försök igen om en stund eller ring oss.")
        x.forget()
        return Page(303, to=url or own_page(o)) if o and o["status"] != orders.CANCELLED else None
    open_ = mine if mine and mine["status"] == orders.WAITING else None
    f["igen"] = b.get("igen") == "1"
    if b.get("anvand"):
        return Page(200, checkout(x, p, f, mine=open_), kod=f["kod"])
    if not f["namn"] or not f["telefon"] or not f["ort"] or not MAIL.fullmatch(f["epost"]) or all(s["name"] != f["butik"] for s in pickup(x)):
        return again(400, "Kontrollera att alla uppgifter är rätt ifyllda.")
    if not town(f["ort"]):
        return again(400, "Skriv namnet på din ort, inte bara postnumret.")
    if mine:
        sent = "" if b.get("visatfel") == f["kod"].upper() else f["kod"].upper()  # a refused code is left out, see below
        same = (f["namn"], f["telefon"], town(f["ort"]), f["epost"], f["butik"], sent, js.num(b.get("pris"))) == tuple(mine[k] for k in ("name", "phone", "city", "email", "store", "discount_code", "amount"))
        if open_ and same:
            if r := own(True):
                return r
            open_ = None
        # A form from before the payment, or a double click on a test order, does not order once more.
        if bought(mine) and not f["igen"] or mine["pay"] == "Test" and same and mine["expires"] - x.now() // 1000 > 1800:
            return Page(303, to=own_page(mine))
    c = market.quote(x, p, f["kod"], f["epost"], open_)
    if c.get("err") and b.get("visatfel") == c["code"]:  # the error was shown and the customer chose full price
        f["kod"] = ""
        c = market.quote(x, p, "")
    if c.get("err"):
        return again(400, c["err"])
    # Test orders are free to make, so robots could fill the list with them. Before the price, so the live check in tools/smoke.py gets here without ordering.
    if not stripe.connected(x) and not (x.store.allow("t" + js.ascii_lower(f["epost"]), 10, HOUR, sliding=False) and x.store.allow("t*", 60, HOUR, sliding=False)):
        return again(429, "Många testköp på kort tid. Försök igen om en timme.")
    if js.num(b.get("pris")) != c["total"]:
        return again(409, "Beloppet har ändrats. Kontrollera det nya beloppet och betala igen." if c["off"] else
                     "Priset har ändrats sedan du öppnade sidan. Kontrollera det nya priset och försök igen.")
    # rev is read before the mode, so a Stripe change in between makes reserve answer "locked".
    rev = x.conf("stripe").get("rev") or 0
    test, pay, d = 0 if stripe.live(x) else 1, stripe.connected(x), c.get("d") or {}  # test orders never touch the real stock
    if b.get("test") == "1" and not test:  # the page said that no money is taken, but Stripe has been connected since
        return again(409, "Butiken tar nu emot riktiga betalningar. Kontrollera beloppet och betala igen.")
    if open_:  # with other details, so the old payment page is closed first
        if r := own(False):
            return r
        open_ = None
    promised = returns.terms(x)
    o = new_order(x, days=promised["days"], free=promised["free"], product_id=p["id"], product_name=p["name"], wood=p["wood"], category=p["category"], amount=c["total"], rea=p["price"] - c["total"] - c["off"], discount=c["off"],
                  discount_code=c["code"] if c["off"] else "", discount_id=d.get("id"), dpk=d.get("dpk") or "", store=f["butik"], pay="Stripe" if pay else "Test",
                  name=f["namn"], phone=f["telefon"], city=town(f["ort"]), email=f["epost"], status=orders.WAITING if pay else "Ny", test=test,
                  token=secrets.token_hex(18), expires=x.now() // 1000 + 1860, browser=vault.sha(kop) if kop else "")
    if pay and orders.unpaid(x, f["epost"]) >= 3:
        return again(429, "Du har redan tre köp som väntar på betalning. Betala dem först, vänta en halvtimme eller ring oss.")
    f["ny"] = o["ref"]
    failed = "Betalningen kunde inte startas. Inga pengar har dragits. Försök igen eller ring oss."
    try:
        got = orders.reserve(x, o, p, f["kod"], rev)
    except Busy as e:  # the answer got lost or the table was too busy: look whether the order was saved
        log("ERROR", "reserve_busy", ref=o["ref"], error=type(e).__name__)
        got = "ok" if orders.by_ref(x, o["ref"]) else "locked"
    x.forget()  # pages below must show what is true now
    if got == "mine":  # a double click: the first one was saved a moment ago
        return buy(x, p, b, f, kop)
    if got == "changed":
        return again(409, "Rabattkoden tog precis slut. Kontrollera beloppet innan du betalar." if c["off"] else "Priset har ändrats. Kontrollera beloppet innan du betalar.")
    if got == "sold":
        return simple(x, "Såld", "Någon hann före", '<p class="lead">Produkten är såld eller håller på att köpas av någon annan. Du har inte betalat något.</p>'
                      '<a class="btn" style="margin-top:28px" href="/bordsplankor">Se fler plankor</a>', 409)
    if got != "ok":
        return again(502, failed)
    if not pay:  # a page of its own, so a reload does not order again
        return Page(303, to=own_page(o))
    o = orders.by_ref(x, o["ref"]) or o
    try:
        return Page(303, to=stripe.pay_page(x, o)["url"])
    except stripe.StripeError as e:
        log("ERROR", "payment_start_failed", ref=o["ref"], error=type(e).__name__, status=getattr(e, "status", None))
    try:
        o = stripe.settle(x, o)  # gives the plank back if Stripe says a clear no
        if o and o["status"] == orders.WAITING and o["session"]:  # only the first answer was lost: the page exists
            try:
                return Page(303, to=stripe.pay_page(x, o)["url"])
            except stripe.StripeError:
                o = stripe.abandon(x, o)  # nobody has the page's address, so close it and free the plank
    except Exception as e:
        log("ERROR", "payment_check_failed", ref=o["ref"], error=type(e).__name__, status=getattr(e, "status", None))
    x.forget()
    open_ = o if o and o["status"] == orders.WAITING else None  # its code still counts as theirs when they try again
    return again(502, failed)

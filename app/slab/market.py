"""Discounts, subscribers, back-in-stock notices and email campaigns."""
import json
import re
import secrets
import time

from slab import js, letters, mail, sale, vault
from slab.check import Bad, mail_ok, pics, text, whole
from slab.conf import log
from slab.store import check, delete, job, key, put, shape, update
from slab.wire import ApiResult

DAY = 86_400_000
HOUR = 3_600_000
RESERVE = 25            # seconds that must remain before a mail is started: one mail may take 20
NB = "\u00a0"
HERO = "/img/hero.jpg"
SPACE = re.compile(f"[{js.WS}]+")
WELCOME = {"on": 1, "kind": "percent", "value": 10, "daily": 400}
LINKS = {"bordsplankor": ("/bordsplankor", "Se plankorna"), "mobler": ("/mobler", "Se möblerna"),
         "specialtra": ("/specialtra", "Se specialträ"), "hem": ("/", "Till butiken")}
WHY_NEWS = "Du får det här för att du har anmält dig till vårt nyhetsbrev."
WHY_SHOP = "Mejlet går bara till butikens egen e-post."
SENDING, PAUSED, DRAFT, DONE = "Skickas", "Pausad", "Utkast", "Skickad"
NO_CODE = "Rabattkoden gäller inte längre."
RESTORED = "Databasen är återställd. En del kan redan ha fått mejlet, så kontrollera innan du fortsätter."
NO_SERVER = "Mejlservern tar inte emot. Kontrollera e-postinställningarna och fortsätt sedan."


def _kr(n: int) -> str:
    return js.thousands(n, NB) + NB + "kr"


def _today(x) -> str:
    return js.today(x.now())


def _sets(row: dict) -> str:
    return "SET " + ", ".join(f"#{k} = :{k}" for k in row)


def _welcome(row: dict | None) -> dict | None:
    s = {**WELCOME, **(row or {})}
    return {"kind": s["kind"], "value": s["value"]} if s["on"] else None


def welcome(x) -> dict | None:
    return _welcome(x.conf("welcome"))


def off(d) -> str:
    return f"{d['value']} %" if d["kind"] == "percent" else f"{d['value']} kr"


# ---------- discounts ----------
def _plain(code: str) -> str:
    """HÖST15 and HOST15 are the same code."""
    return re.sub("[ÅÄ]", "A", code).replace("Ö", "O")


def quote(x, p: dict, code, email=None, own=None) -> dict:
    """What the customer pays. Reads the store directly, because orders.reserve decides with it.

    own: the customer's own unfinished order. A new one replaces it, so it does not count."""
    own = own if own and not own["test"] else None  # test orders are never counted
    code = js.cut(_plain(js.trim(js.string(code) if js.truthy(code) else "").upper()), 30)
    price = sale.cost(x, p, x.store.query("SALE"))["price"]
    none = {"total": price, "off": 0, "code": code}
    if not code:
        return none

    def bad(err):
        return {**none, "err": err}
    ref = x.store.get("CODE#" + code)
    d = x.store.get(ref["dpk"], key(ref["id"])) if ref else None
    now = _today(x)
    if not d or not d["active"]:
        return bad("Koden finns inte. Kontrollera att den är rätt skriven.")
    if d["starts"] > now:
        return bad(f"Koden börjar gälla {js.sv_date(d['starts'])}.")
    if d["ends"] and d["ends"] < now:
        return bad("Koden har gått ut.")
    if d["max_uses"] is not None and d["used"] - bool(own and (own["dpk"], own["discount_id"]) == (ref["dpk"], d["id"])) >= d["max_uses"]:
        return bad("Koden är redan använd så många gånger som den gäller.")
    if d["first_order"] and email and (x.store.get("BUYER#" + js.ascii_lower(email)) or {}).get("n", 0) - bool(own and js.ascii_lower(own["email"]) == js.ascii_lower(email)) > 0:
        return bad("Koden gäller bara ditt första köp.")
    o = price * d["value"] // 100 if d["kind"] == "percent" else d["value"]
    if price - o < 3:
        return bad(f"Koden gäller köp över {_kr(d['value'] + 3)}.")
    return {"total": price - o, "off": o, "code": code, "d": {**d, "dpk": ref["dpk"]}}


def usable(x, d) -> bool:
    now = _today(x)
    return bool(d and d["active"] and d["starts"] <= now and (not d["ends"] or d["ends"] >= now)
                and (d["max_uses"] is None or d["used"] < d["max_uses"]))


def _free(x, code: str, id: int) -> None:
    taken = x.store.get("CODE#" + code)
    if taken and taken["id"] != id:
        raise Bad("Den koden finns redan")


def _discount(x, b: dict, id: int = 0) -> dict:
    code = _plain(text(b.get("code"), "Koden", 24, True).upper())
    if not re.fullmatch(r"[A-Z0-9-]{3,24}", code):
        raise Bad("Koden får bara ha bokstäver, siffror och bindestreck, minst 3 tecken")
    _free(x, code, id)
    kind = "amount" if b.get("kind") == "amount" else "percent"
    value = whole(b.get("value"), "Rabatten", 90 if kind == "percent" else 10**5)
    if value < 1:
        raise Bad("Välj hur stor rabatten är")
    starts = sale.day(b["starts"], "Startdatum") if js.truthy(b.get("starts")) else _today(x)
    ends = sale.day(b["ends"], "Slutdatum") if js.truthy(b.get("ends")) else None
    if ends and ends < starts:
        raise Bad("Slutdatum måste vara efter startdatum")
    most = b.get("max_uses")
    most = None if most is None or most == "" else whole(most, "Antal användningar", 10**6)
    if most == 0:
        raise Bad("Antal användningar måste vara minst 1")
    return {"code": code, "kind": kind, "value": value, "starts": starts, "ends": ends, "max_uses": most,
            "first_order": int(js.truthy(b.get("first_order"))), "active": int(js.truthy(b.get("active")))}


# ---------- emails ----------
def _address(x) -> str:
    s = x.rows("STORE")
    return "Näfveqvarns Slab & Wood Shop" + (f", {s[0]['address']}" if s else "")


def _go(x, path: str, d=None) -> str:
    return x.cfg.shop_url + path + (f"?kod={js.encode(d['code'])}" if d else "")


def _unsub(x, s: dict) -> str:
    return f"{x.cfg.shop_url}/avsluta?t={vault.sign(x, 'sluta', s['id'])}"


def _one_click(x, s: dict) -> dict:
    return {"List-Unsubscribe": f"<{_unsub(x, s)}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}


def _picture(p: dict) -> str:
    return (json.loads(p["images"]) or [""])[0] or HERO


def _showcase(x, d) -> list[dict]:
    P = [p for p in x.rows("PRODUCT") if p["published"] and p["buy_online"] and (p["price"] or 0) > 0 and p["stock"] > 0]
    out = []
    for p in sorted(P, key=lambda p: (p["sort"], p["id"]))[:3]:
        c = sale.offer(x, p)
        out.append({"name": p["name"], "size": p["size"], "price": _kr(c["price"]),
                    "was": _kr(c["was"]) if c["was"] else None, "image": _picture(p),
                    "url": _go(x, "/produkt/" + p["slug"], d)})
    return out


def letter(x, c, sub, base=None) -> tuple[str, str]:
    """One campaign mail as (html, text). sub None: a preview or a test."""
    d = x.store.get("DISCOUNT", key(c["discount_id"])) if c["discount_id"] else None
    path, label = LINKS.get(c["link"], LINKS["bordsplankor"])
    return letters.render({
        "subject": c["subject"], "heading": c["heading"], "body": c["body"], "image": c["image"], "discount": d,
        "button": {"t": c["button"] or ("Använd rabatten" if d else label), "url": _go(x, path, d)},
        "products": _showcase(x, d) if c["products"] else [], "address": _address(x), "why": WHY_NEWS,
        "unsub": _unsub(x, sub) if sub else x.cfg.shop_url + "/avsluta?test",
    }, x.cfg.shop_url if base is None else base)


def _mail(x, to: str, subject: str, m: dict, headers=None) -> None:
    html, plain = letters.render({"subject": subject, "address": _address(x), "image": HERO, **m}, x.cfg.shop_url)
    mail.send(x, to, subject, plain, html, headers)


# ---------- sign-up ----------
def _clean(v) -> str | None:
    try:
        return mail_ok(v)
    except Bad:
        return None


def _by_mail(x, email: str) -> dict | None:
    ref = x.store.get("SUBMAIL#" + email)
    return x.store.get("SUB", key(ref["id"])) if ref else None


def subscribe(x, v) -> bool:
    """False only for a bad address. The answer never reveals who is already signed up."""
    email = _clean(v)
    if not email:
        return False
    if not (x.store.allow("s" + email, 3, HOUR, sliding=False) and x.store.allow("s*", 300, HOUR, sliding=False)):
        return True
    s = _by_mail(x, email)
    if s and s["status"] == "active":
        return True
    new = s["id"] if s else x.store.next_id("sub")

    def fn():
        now, s = x.now(), _by_mail(x, email)
        if s and s["status"] == "active":
            return [], False
        ops = [job(now, "confirm", sub=s["id"] if s else new)]
        if not s:
            row = {"id": new, "email": email, "status": "pending", "created": js.iso(now), "confirmed": None,
                   "discount_id": None}
            ops += [put("SUB", key(new), row), put("SUBMAIL#" + email, "-", {"id": new})]
        return ops, True
    if x.store.tx(fn):
        x.forget()
        x.kick()
    return True


def _by_sign(x, use: str, t) -> dict | None:
    id = vault.check_sign(x, use, t)
    return x.store.get("SUB", key(id)) if id else None


def pending(x, t) -> dict | None:
    return _by_sign(x, "ja", t)


def confirm(x, t) -> dict | None:
    s = _by_sign(x, "ja", t)
    if not s:
        return None
    gift = None if s["discount_id"] else _welcome(x.store.get("SETTING", "welcome"))
    if gift:    # the number and the code are made before the transaction, which may run several times
        new = x.store.next_id("discount")
        code = "HEJ-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))

    def fn():
        now, s = x.now(), pending(x, t)
        if not s:
            return [], (None, False)
        row = {} if s["status"] == "active" else {"status": "active", "confirmed": js.iso(now)}
        ops, d = [], x.store.get("PCODE", key(s["discount_id"])) if s["discount_id"] else None
        made = bool(gift and not s["discount_id"])
        if made:
            d = {"id": new, "code": code, **gift, "starts": js.today(now), "ends": js.iso(now + 30 * DAY)[:10],
                 "max_uses": 1, "used": 0, "first_order": 1, "active": 1, "subscriber_id": s["id"], "version": 1}
            row["discount_id"] = new
            ops = [put("PCODE", key(new), d), put("CODE#" + code, "-", {"id": new, "dpk": "PCODE"}),
                   job(now, "code", sub=s["id"])]
        if row:
            ops.append(update("SUB", key(s["id"]), _sets(row), "#status = :was AND #discount_id = :had",
                              **row, was=s["status"], had=s["discount_id"]))
        return ops, ({"d": d if usable(x, d) else None}, made)     # an old code may be used or have ended
    result, made = x.store.tx(fn)
    x.forget()
    if made:
        x.kick()
    return result


def leaving(x, t) -> dict | None:
    return _by_sign(x, "sluta", t)


def leave(x, t) -> bool:
    s = leaving(x, t)
    if s:
        x.store.write(update("SUB", key(s["id"]), "SET #status = :left", left="left"))
        x.forget()
    return bool(s)


def wait_for(x, product_id, v) -> bool:
    """One single message about one product; the address is removed afterwards."""
    email = _clean(v)
    if not email:
        return False
    p = x.store.get("PRODUCT", key(js.ident(product_id)))
    if (p and p["published"] and p["soon"] and p["stock"] == 0
            and x.store.allow("w" + email, 10, HOUR, sliding=False) and x.store.allow("w*", 300, HOUR, sliding=False)):
        sk = f"{p['id']}#{email}"
        if not x.store.get("WAIT", sk):
            x.store.write(put("WAIT", sk, {
                "id": x.store.next_id("wait"), "product_id": p["id"], "email": email, "created": js.iso(x.now()),
                "tries": 0, "next": 0, "state": "new", "claimed": 0}))
            x.forget()
    return True


def _order_job(x, job: dict) -> None:
    """A paid order to the customer, and a paid order or a question to the shop. The shop's mail has no personal data."""
    o = x.store.get("ORDER", key(job["order"]))
    if not o or o["hidden"] and job["kind"] != "refund_failed":
        return
    from slab import returns  # it needs orders, and orders needs this module
    if job["kind"] in returns.MAILS:
        return returns.send(x, job, o, _mail)
    if o["status"] == "Avbruten":
        return
    if job["kind"] != "order" and o["status"] != "Ny":     # the shop has already seen it
        return
    if job["kind"] == "question_shop":
        _mail(x, mail.own(x), "Ny fråga från en kund", {
            "heading": "Ny fråga från en kund", "image": "",
            "body": f"Frågan gäller {o['product_name']}." if o["product_name"] else "Frågan kommer från kontaktsidan.",
            "button": {"t": "Öppna frågan", "url": f"{x.cfg.admin_url}/#/orders/{o['id']}"}, "why": WHY_SHOP})
        return
    at = next((s["address"] for s in x.rows("STORE") if s["name"] == o["store"]), "")
    facts = (f"Ordernummer: {o['ref']}\nProdukt: {o['product_name']}\nBetalt: {_kr(o['amount'])}\n"
             f"Hämtas i: {o['store']}{', ' + at if at else ''}")
    if job["kind"] == "order_shop":
        _mail(x, mail.own(x), f"Ny beställning: {o['product_name']}", {
            "heading": "Ny betald beställning", "body": facts, "image": "",
            "button": {"t": "Öppna beställningen", "url": f"{x.cfg.admin_url}/#/orders/{o['id']}"}, "why": WHY_SHOP})
        return
    wait = "Vi hör av oss när allt är klart att hämta. Vänta tills dess med att åka till butiken.\n\n" if o["status"] == "Ny" else ""
    _mail(x, o["email"], f"Din beställning {o['ref']}", {
        "heading": "Tack för din beställning",
        "body": f"Vi har fått din betalning.\n\n{facts}\n\n{wait}"
                f"Du har {returns.terms(x, o)['days']} dagars ångerrätt. Vill du ångra köpet eller fråga något? Ring 070-781 80 46.\n\n{returns.written(x, o)}",
        "why": "Du får det här för att du har handlat i vår webbutik."})


def send_job(x, job: dict) -> None:
    """The mails about orders and the two of the sign-up. Raises MailError; does nothing if the reason for the mail is gone."""
    if "order" in job:
        return _order_job(x, job)
    s = x.store.get("SUB", key(job["sub"]))
    if not s:
        return
    if job["kind"] == "confirm":
        if s["status"] == "active":
            return
        w = None if s["discount_id"] else _welcome(x.store.get("SETTING", "welcome"))
        _mail(x, s["email"], f"Bekräfta och få {off(w)} rabatt" if w else "Bekräfta din anmälan", {
            "heading": f"Här väntar {off(w)} rabatt" if w else "Välkommen till oss",
            "body": "Bekräfta din e-post, så visar vi din rabattkod direkt." if w
                    else "Bekräfta din e-post, så hör vi av oss när det händer något i butiken.",
            "button": {"t": "Bekräfta och visa min kod" if w else "Bekräfta",
                       "url": f"{x.cfg.shop_url}/bekrafta?t={vault.sign(x, 'ja', s['id'])}"},
            "why": "Har du inte anmält dig kan du strunta i mejlet. Då hör vi inte av oss igen."})
    elif job["kind"] == "code":
        d = x.store.get("PCODE", key(s["discount_id"])) if s["discount_id"] else None
        if not d or s["status"] != "active":
            return
        _mail(x, s["email"], f"Din rabattkod: {d['code']}", {
            "heading": "Välkommen hem till oss",
            "body": "Tack för att du vill höra av oss. Här är din rabatt på första köpet.", "discount": d,
            "button": {"t": "Välj din planka", "url": _go(x, "/bordsplankor", d)}, "why": WHY_NEWS,
            "unsub": _unsub(x, s)}, _one_click(x, s))


# ---------- the sending queue: one email at a time, continues after a restart ----------
def _left(x) -> int:
    """How many more mails may go out: a limit for each 24 hours."""
    daily = {**WELCOME, **(x.store.get("SETTING", "welcome") or {})}["daily"]
    return daily - x.store.count("MAILLOG", after=f"{x.now() - DAY:013d}")


def _logged(x):
    now = x.now()
    return put("MAILLOG", f"{now:013d}#{secrets.token_hex(8)}", {"at": now, "ttl": (now + 2 * DAY) // 1000})


def _attempt(fn, **about) -> str:
    """sent, failed (certainly not sent) or unknown (no answer; it may have arrived)."""
    try:
        fn()
        return "sent"
    except mail.MailError as e:
        result = "unknown" if e.maybe_sent else "failed"
        log("INFO", "mail_" + result, error=str(e), **about)
        return result
    except Exception as e:      # the mail could not even be written, so nothing was sent
        log("ERROR", "mail_failed", error=type(e).__name__, **about)
        return "failed"


def _closed(x) -> bool:
    """Every link would lead to a closed shop, so the queue waits."""
    return bool((x.store.get("SETTING", "stripe") or {}).get("closed"))


class _Run:
    """What one run of the queue may still do."""

    def __init__(self, x, until: float):
        self.x, self.until, self.left, self.first = x, until, _left(x), True
        self.gap = x.cfg.mail_gap / 1000 if mail.ready(x) else 0

    def next(self) -> bool:
        """Waits out the gap between two mails. False: stop for now."""
        if self.left <= 0:
            return False
        if not self.first and self.gap:
            time.sleep(self.gap)
        self.first = False
        if _closed(self.x):     # closed while the run was going
            return False
        return time.monotonic() < self.until and self.x.left() > RESERVE


def pump(x, until: float) -> None:
    if not mail.ready(x) and not x.cfg.local:
        return
    if _closed(x):
        return
    owner = secrets.token_hex(8)
    if not x.store.lease("pump", owner, 100_000):
        return
    try:
        run = _Run(x, until)
        if run.left > 0 and _waits(x, run):
            while c := min((c for c in x.store.query("CAMPAIGN") if c["status"] == SENDING),
                           key=lambda c: (c["started"], c["id"]), default=None):
                if not _campaign(x, run, c):
                    break
    finally:
        x.forget()
        x.store.unlease("pump", owner)


def _waits(x, run: _Run) -> bool:
    """Back in stock. False: out of time or over the daily limit."""
    waits = sorted(x.store.query("WAIT"), key=lambda w: w["id"])
    products = {p["id"] for p in x.store.query("PRODUCT")} if waits else set()
    for w in waits:
        sk = f"{w['product_id']}#{w['email']}"
        # A row left as sending comes from a run that stopped halfway. The mail may have gone, so it is never repeated.
        if w["product_id"] not in products or w["state"] == "sending" and w["claimed"] < x.now() - HOUR:
            x.store.write(delete("WAIT", sk, "#id = :id", id=w["id"]))
            continue
        if w["state"] != "new" or w["next"] >= x.now():
            continue
        p = x.store.get("PRODUCT", key(w["product_id"]))
        if not p or not p["published"] or p["stock"] <= 0:
            continue
        if not run.next():
            return False
        now = x.now()
        if not x.store.write(update(
                "WAIT", sk, "SET #state = :sending, #claimed = :now, #tries = #tries + :one, #next = :next",
                "#id = :id AND #state = :new AND #tries = :tries", sending="sending", now=now, one=1, next=now + HOUR,
                id=w["id"], new="new", tries=w["tries"])):
            continue
        result = _attempt(lambda: _mail(x, w["email"], f"{p['name']} finns igen", {
            "heading": f"{p['name']} finns igen",
            "body": "Nu kan du köpa den i vår butik. Först till kvarn gäller.", "image": _picture(p),
            "button": {"t": "Se den nu", "url": _go(x, "/produkt/" + p["slug"])},
            "why": "Du bad oss höra av oss om just den här varan. Din adress är nu borttagen från bevakningen."}),
            wait=w["id"])
        if result == "failed" and w["tries"] + 1 >= 5:     # removed, so the customer can sign up again
            log("ERROR", "wait_given_up", wait=w["id"])
            x.store.write(delete("WAIT", sk, "#id = :id", id=w["id"]))
        elif result == "failed":
            x.store.write(update("WAIT", sk, "SET #state = :new", "#id = :id", new="new", id=w["id"]))
        else:
            gone = _logged(x)
            x.store.tx(lambda: ([delete("WAIT", sk), gone], None))
            run.left -= 1
    return True


def _campaign(x, run: _Run, c: dict) -> bool:
    """Sends one campaign as far as possible. True: it is no longer waiting to be sent, take the next one."""
    ck = key(c["id"])
    same = {"cond": "#status = :going AND #run = :run", "going": SENDING, "run": c["run"]}

    def end(status, error):
        x.store.write(update("CAMPAIGN", ck, "SET #status = :to, #error = :error, #misses = :zero",
                             to=status, error=error, zero=0, **same))

    rows = {r["sub"]: r for r in x.store.query(f"SEND#{c['id']}")}
    for s in x.store.query("SUB"):
        sk = key(s["id"])
        if not _wants(c, s) or not _open(c, rows.get(s["id"])):
            continue
        if not run.next():
            return False
        if c["discount_id"] and not usable(x, x.store.get("DISCOUNT", key(c["discount_id"]))):
            end(PAUSED, NO_CODE)
            return True

        def claim():
            now_c, now_s = x.store.get("CAMPAIGN", ck), x.store.get("SUB", sk)
            if not now_c or now_c["status"] != SENDING or now_c["run"] != c["run"]:
                return [], "stop"
            if not now_s or not _wants(c, now_s) or not _open(c, x.store.get(f"SEND#{c['id']}", sk)):
                return [], "skip"
            # Noted first, so nobody gets the same email twice.
            return [check("CAMPAIGN", ck, **same), check("SUB", sk, "#status = :active", active="active"),
                    put(f"SEND#{c['id']}", sk, {"sub": s["id"], "state": "sending", "run": c["run"]},
                        "attribute_not_exists(#pk) OR (#state = :failed AND #run < :run)",
                        failed="failed", run=c["run"])], "go"
        answer = x.store.tx(claim)
        if answer == "stop":
            return True
        if answer == "skip":
            continue
        x.forget()      # prices and stock as they are now

        def post():
            html, plain = letter(x, c, s)
            mail.send(x, s["email"], c["subject"], plain, html, _one_click(x, s))
        result = _attempt(post, campaign=c["id"], sub=s["id"])
        if result != "failed":
            run.left -= 1
        if _note(x, c, sk, result):
            return True
    end(DONE, "")
    return True


def _wants(c: dict, s: dict) -> bool:
    return s["status"] == "active" and bool(s["confirmed"]) and s["confirmed"] <= c["started"]


def _open(c: dict, row: dict | None) -> bool:
    """Not tried yet, or certainly not sent in an earlier run."""
    return not row or row["state"] == "failed" and row["run"] < c["run"]


def _note(x, c: dict, sk: str, result: str) -> bool:
    """Writes down how it went. True: the campaign was paused, because the mail server keeps saying no."""
    entry = _logged(x) if result != "failed" else None

    def fn():
        ops, paused = [entry] if entry else [], False
        now, row = x.store.get("CAMPAIGN", key(c["id"])), x.store.get(f"SEND#{c['id']}", sk)
        if row:     # gone when the subscriber or the campaign was deleted meanwhile
            ops.append(update(f"SEND#{c['id']}", sk, "SET #state = :state", state=result))
        if now:
            this = now["run"] == c["run"]       # "continue" was pressed meanwhile: the new run starts from zero
            new = {}
            if row and (this or result != "failed"):
                new["n_" + result] = now["n_" + result] + 1
            if this:
                new["misses"] = 0 if result == "sent" else now["misses"] + (3 if result == "unknown" else 1)
                if new["misses"] >= 5:
                    new["misses"] = 0
                    if now["status"] == SENDING:
                        new |= {"status": PAUSED, "error": NO_SERVER}
                        paused = True
            if new:
                ops.append(update(
                    "CAMPAIGN", key(c["id"]), _sets(new),
                    "#status = :o1 AND #run = :o2 AND #misses = :o3 AND #n_sent = :o4 AND #n_failed = :o5"
                    " AND #n_unknown = :o6", **new, o1=now["status"], o2=now["run"], o3=now["misses"],
                    o4=now["n_sent"], o5=now["n_failed"], o6=now["n_unknown"]))
        return ops, paused
    paused = x.store.tx(fn)
    if paused:
        log("ERROR", "campaign_paused", campaign=c["id"])
    return paused


# ---------- admin ----------
def _gone():
    raise Bad("Finns inte längre", 404)


def _old():
    raise Bad("Någon annan har ändrat detta. Ladda om och försök igen.", 409)


def _active(x) -> int:
    return sum(s["status"] == "active" for s in x.store.query("SUB"))


def _campaign_row(x, b: dict) -> dict:
    d = None
    if js.truthy(b.get("discount_id")):
        d = x.store.get("DISCOUNT", key(js.ident(b["discount_id"])))
        if not d:
            raise Bad("Rabattkoden finns inte längre")
    link = b.get("link")
    return {"subject": SPACE.sub(" ", text(b.get("subject"), "Ämnesraden", 120, True)),
            "heading": text(b.get("heading"), "Rubriken", 120, True), "body": text(b.get("body"), "Texten", 4000, True),
            "image": json.loads(pics([b["image"]]))[0] if js.truthy(b.get("image")) else "",
            "discount_id": d["id"] if d else None,
            "link": link if isinstance(link, str) and link in LINKS else "bordsplankor",
            "button": text(b.get("button"), "Knappen", 40), "products": int(js.truthy(b.get("products")))}


def manage(x, method, parts: list[str], b: dict, me: dict):
    """The admin routes of this module. None: not one of ours."""
    t, id_s, verb = (list(parts) + ["", "", ""])[:3]
    route = {"woods": _woods, "templates": _templates, "waits": _wait_counts, "welcome": _welcome_page,
             "subscribers": _subscribers, "discounts": _discounts, "campaigns": _campaigns}.get(t)
    if not route:
        return None
    body = route(x, method, id_s, verb, b, me)
    if method != "GET":
        x.forget()
    return None if body is None else ApiResult(body)


def _woods(x, m, id_s, verb, b, me):
    if m == "POST":
        name = text(b.get("name"), "Träslaget", 60, True)
        if not x.store.get("WOOD", name.lower()):
            x.store.write(put("WOOD", name.lower(), {"id": x.store.next_id("wood"), "name": name}))
    if m == "DELETE":
        for w in x.store.query("WOOD"):
            if w["id"] == js.ident(id_s):
                x.store.write(delete("WOOD", w["name"].lower()))
    return [shape("WOOD", w) for w in sorted(x.store.query("WOOD"), key=lambda w: js.sv_key(w["name"]))]


def _templates(x, m, id_s, verb, b, me):
    if m == "POST":
        p = x.store.get("PRODUCT", key(js.ident(b.get("from")))) or _gone()
        data = {k: p[k] for k in ("name", "category", "wood", "size", "fit", "descr", "price", "price_text",
                                  "price_note", "buy_online")}
        data["specs"] = json.loads(p["specs"])
        row = {"name": text(b.get("name"), "Namnet", 80, True), "data": js.dumps(data)}
        new = x.store.next_id("template")
        x.store.write(put("TEMPLATE", key(new), {"id": new, **row}))
    if m == "DELETE":
        x.store.write(delete("TEMPLATE", key(js.ident(id_s))))
    return [{**shape("TEMPLATE", r), "data": json.loads(r["data"])} for r in x.store.query("TEMPLATE")]


def _wait_counts(x, m, id_s, verb, b, me):
    n = {}
    for w in x.store.query("WAIT"):
        n[w["product_id"]] = n.get(w["product_id"], 0) + 1
    # In number order, as JavaScript writes such keys. Waits for a deleted product are cleaned up by the queue.
    return {str(p["id"]): n[p["id"]] for p in x.store.query("PRODUCT") if p["id"] in n}


def _welcome_page(x, m, id_s, verb, b, me):
    if m == "PUT":
        kind = "amount" if b.get("kind") == "amount" else "percent"
        value = whole(b.get("value"), "Rabatten", 90 if kind == "percent" else 10**5)
        daily = whole(b.get("daily"), "Mejl per dygn", 10**5)
        if not value:
            raise Bad("Välj hur stor rabatten är")
        x.store.write(put("SETTING", "welcome", {"name": "welcome", "on": int(js.truthy(b.get("on"))), "kind": kind,
                                                 "value": value, "daily": daily}, cond=""))
    s = {**WELCOME, **(x.store.get("SETTING", "welcome") or {})}
    return {"on": bool(s["on"]), "kind": s["kind"], "value": s["value"], "daily": s["daily"],
            "left": max(0, _left(x)), "ready": mail.ready(x), "local": x.cfg.local, "active": _active(x)}


def _subscribers(x, m, id_s, verb, b, me):
    if m == "DELETE":
        _drop_subscriber(x, js.ident(id_s))
        return {}
    codes = {d["id"]: d for d in x.store.query("PCODE")}
    return [shape("SUB", {**s, **{k: codes.get(s["discount_id"], {}).get(k) for k in ("code", "used")}})
            for s in x.store.query("SUB", desc=True, limit=5000)]


def _drop_subscriber(x, id: int) -> None:
    """Every step can be repeated: if this stops halfway, deleting again finishes it."""
    sk = key(id)
    # First out of the active ones, so a running campaign cannot add new rows behind us.
    if not x.store.write(update("SUB", sk, "SET #status = :left", left="left")):
        return
    for c in x.store.query("CAMPAIGN"):
        def forget_send():
            row, now = x.store.get(f"SEND#{c['id']}", sk), x.store.get("CAMPAIGN", key(c["id"]))
            if not row:
                return [], None
            ops = [delete(f"SEND#{c['id']}", sk, "#state = :state AND #run = :run", state=row["state"], run=row["run"])]
            n = "n_" + row["state"]
            # A mail that failed in an earlier run is no longer in the counter, see "resume".
            if now and now.get(n, 0) > 0 and (row["state"] != "failed" or row["run"] == now["run"]):
                ops.append(update("CAMPAIGN", key(c["id"]), f"SET #{n} = #{n} - :one", f"#{n} > :zero AND #run = :run",
                                  one=1, zero=0, run=now["run"]))
            return ops, None
        x.store.tx(forget_send)

    def fn():
        s = x.store.get("SUB", sk)
        if not s:
            return [], None
        ops = [delete("SUB", sk, "#discount_id = :had", had=s["discount_id"]), delete("SUBMAIL#" + s["email"], "-")]
        d = x.store.get("PCODE", key(s["discount_id"])) if s["discount_id"] else None
        if d:
            ops += [delete("PCODE", key(d["id"])), delete("CODE#" + d["code"], "-")]
        return ops, None
    x.store.tx(fn)


def _discounts(x, m, id_s, verb, b, me):
    id = js.ident(id_s)
    if m == "GET":
        return [{**shape("DISCOUNT", d), "usable": usable(x, d)} for d in x.store.query("DISCOUNT", desc=True)]
    if m == "POST":
        row = _discount(x, b)
        new = x.store.next_id("discount")

        def create():
            _free(x, row["code"], new)
            return [put("DISCOUNT", key(new), {"id": new, **row, "used": 0, "subscriber_id": None, "version": 1}),
                    put("CODE#" + row["code"], "-", {"id": new, "dpk": "DISCOUNT"})], {"id": new}
        return x.store.tx(create)
    if not x.store.get("DISCOUNT", key(id)):
        _gone()
    if m == "PUT":
        row, version = _discount(x, b, id), js.ident(b.get("version"))

        def save():
            d = x.store.get("DISCOUNT", key(id))
            if not d or d["version"] != version:
                _old()
            ops = [update("DISCOUNT", key(id), _sets(row) + ", #version = #version + :one", "#version = :was",
                          **row, one=1, was=version)]
            if d["code"] != row["code"]:
                _free(x, row["code"], id)
                ops += [put("CODE#" + row["code"], "-", {"id": id, "dpk": "DISCOUNT"}),
                        delete("CODE#" + d["code"], "-")]
            return ops, {"id": id}
        return x.store.tx(save)
    if m == "DELETE":
        used = [c for c in x.store.query("CAMPAIGN") if c["discount_id"] == id]
        busy = Bad("Koden används i ett utskick som inte är klart")
        if any(c["status"] in (SENDING, PAUSED) for c in used):
            raise busy
        for c in used:      # the condition stops us if somebody presses send at this moment
            if not x.store.write(update("CAMPAIGN", key(c["id"]), "SET #discount_id = :none",
                                        "#status <> :going AND #status <> :paused", none=None, going=SENDING,
                                        paused=PAUSED)) and x.store.get("CAMPAIGN", key(c["id"])):
                raise busy

        def remove():
            d = x.store.get("DISCOUNT", key(id))
            return ([delete("DISCOUNT", key(id), "#code = :code", code=d["code"]),
                     delete("CODE#" + d["code"], "-")] if d else []), {}
        return x.store.tx(remove)
    return None


def _campaigns(x, m, id_s, verb, b, me):
    if id_s == "preview" and m == "POST":
        def given(k, instead):
            return b[k] if js.truthy(b.get(k)) else instead
        row = _campaign_row(x, {**b, "subject": given("subject", " - "), "heading": given("heading", "Rubrik"),
                                "body": given("body", "Text")})
        return {"html": letter(x, row, None, "")[0]}
    if m == "GET":
        n = {}
        for o in x.store.query("ORDER"):
            if o["kind"] == "order" and not o["test"] and o["paid"] and o["status"] != "Avbruten" and o["discount_id"]:
                n[o["discount_id"]] = n.get(o["discount_id"], 0) + 1
        return [{**shape("CAMPAIGN", c), "sent": c["n_sent"], "failed": c["n_failed"] + c["n_unknown"],
                 "orders": n.get(c["discount_id"], 0)} for c in x.store.query("CAMPAIGN", desc=True)]
    if m == "POST" and not id_s:
        row = _campaign_row(x, b)
        new = x.store.next_id("campaign")
        x.store.write(put("CAMPAIGN", key(new), {
            "id": new, **row, "status": DRAFT, "created": js.iso(x.now()), "started": None, "error": "", "version": 1,
            "run": 1, "misses": 0, "n_sent": 0, "n_failed": 0, "n_unknown": 0}))
        return {"id": new}
    id = js.ident(id_s)
    ck = key(id)
    c = x.store.get("CAMPAIGN", ck) or _gone()
    if m == "PUT":
        if c["status"] != DRAFT:
            raise Bad("Utskicket är redan skickat. Gör en kopia i stället.")
        row = _campaign_row(x, b)
        x.store.write(update("CAMPAIGN", ck, _sets(row) + ", #version = #version + :one",
                             "#version = :was AND #status = :draft", **row, one=1, was=js.ident(b.get("version")),
                             draft=DRAFT)) or _old()
        return {"id": id}
    if m == "DELETE":
        if not x.store.write(delete("CAMPAIGN", ck, "#status <> :going", going=SENDING)) and x.store.get("CAMPAIGN", ck):
            raise Bad("Pausa utskicket först")
        x.store.purge([(f"SEND#{id}", key(r["sub"])) for r in x.store.query(f"SEND#{id}")])
        return {}
    if m != "POST":
        return None
    if verb in ("test", "send", "resume") and not mail.ready(x) and not x.cfg.local:
        raise Bad("E-post är inte inkopplad på servern än")
    if verb == "test":
        to = (x.store.get("USER", key(me["id"])) or {}).get("email")
        if not to:
            raise Bad("Lägg till din e-post under Konton först")
        html, plain = letter(x, c, None)
        try:
            mail.send(x, to, "Test: " + c["subject"], plain, html)
        except mail.MailError as e:
            log("INFO", "mail_test_failed", error=str(e), campaign=id)
            raise Bad("Mejlet kunde inte skickas. Kontrollera e-postinställningarna.") from e
        return {"to": to}
    if verb == "send":
        if c["discount_id"] and not usable(x, x.store.get("DISCOUNT", key(c["discount_id"]))):
            raise Bad("Rabattkoden gäller inte just nu. Ändra koden eller välj en annan.")
        if not _active(x):
            raise Bad("Det finns inga prenumeranter än")
        x.store.write(update("CAMPAIGN", ck, "SET #status = :going, #started = :now, #error = :none",
                             "#status = :draft AND #version = :was", going=SENDING, now=js.iso(x.now()), none="",
                             draft=DRAFT, was=js.ident(b.get("version")))) or _old()
        x.kick()
        return {}
    if verb == "pause":
        x.store.write(update("CAMPAIGN", ck, "SET #status = :paused, #error = :none", "#status = :going",
                             paused=PAUSED, none="", going=SENDING))
        return {}
    if verb == "resume":    # mails that certainly failed get a new try, because they belong to an earlier run
        x.store.write(update("CAMPAIGN", ck, "SET #status = :going, #error = :none, #run = #run + :one,"
                             " #n_failed = :zero, #misses = :zero", "#status = :paused",
                             going=SENDING, none="", one=1, zero=0, paused=PAUSED))
        x.kick()
        return {}
    return None

"""Admin API. Every route except start, setup, login and the password links needs a session on the admin address."""
import json
import re
import secrets
import unicodedata

from slab import js, mail, market, orders, returns, sale, stats, store, stripe, vault
from slab.check import Bad, mail_ok, pics, text, whole
from slab.conf import log
from slab.store import key
from slab.wire import ApiResult, Request, cookie

HOUR = 3_600_000
DAY = 24 * HOUR
QUARTER = 900_000  # how long five wrong passwords lock
SID = r"(?:^|; )sid=([A-Za-z0-9_-]+)"
OLD_LINK = "Länken är använd eller för gammal. Be om en ny."
TAKEN = "Någon annan har ändrat detta. Ladda om och försök igen."


# ---------- what the forms may hold ----------
def _get(o, k: str):
    return o.get(k) if isinstance(o, dict) else None


def _flag(v) -> int:
    return 1 if js.truthy(v) else 0


def _money(v) -> int | None:
    return None if v is None or v == "" else whole(v, "Priset")


def _product(b: dict) -> dict:
    online, price, specs = _flag(b.get("buy_online")), _money(b.get("price")), b.get("specs")
    if online and not price:
        raise Bad("Ange ett pris för att sälja online")
    if b.get("category") not in ("bordsplankor", "bordsskivor", "specialtra", "mobler"):
        raise Bad("Välj en avdelning")
    if not isinstance(specs, list) or len(specs) > 20:
        raise Bad("Ogiltiga detaljer")
    return {
        "name": text(b.get("name"), "Namnet", 120, True), "category": b["category"],
        "wood": text(b.get("wood"), "Träslaget", 60), "size": text(b.get("size"), "Måtten", 120),
        "fit": text(b.get("fit"), "Passar till", 120), "descr": text(b.get("descr"), "Beskrivningen", 3000),
        "price": price, "price_text": text(b.get("price_text"), "Pristexten", 60),
        "price_note": text(b.get("price_note"), "Prisnoten", 120), "buy_online": online,
        "stock": whole(b.get("stock"), "Antal i lager", 10**5), "published": _flag(b.get("published")),
        "soon": _flag(b.get("soon")), "soon_text": text(b.get("soon_text"), "Texten på bandet", 26) or "Kommer snart igen",
        "sort": whole(0 if b.get("sort") is None else b["sort"], "Ordningen", 10**6),
        "specs": js.dumps([{k: text(_get(s, k), "Detaljen", most, True) for k, most in (("l", 60), ("v", 120))} for s in specs]),
        "images": pics(b.get("images")),
    }


def _price(b: dict) -> dict:
    row = {"species": text(b.get("species"), "Träslaget", 60, True), "label": text(b.get("label"), "Beskrivningen", 160, True),
           "dim": text(b.get("dim"), "Måttet", 60), "amount": _money(b.get("amount")), "unit": b.get("unit")}
    if row["unit"] not in ("kr/m³", "kr st", "kr", "På förfrågan"):
        raise Bad("Välj en enhet")
    return row


def _store(b: dict) -> dict:
    hours = b.get("hours")
    if not isinstance(hours, list) or len(hours) != 7:
        raise Bad("Ogiltiga öppettider")
    return {"name": text(b.get("name"), "Namnet", 60, True), "address": text(b.get("address"), "Adressen", 120, True),
            "hours": js.dumps([text(h, "Tiden", 30) for h in hours]), "booking": _flag(b.get("booking"))}


def _post(b: dict) -> dict:
    # As Date.parse: 31 February is accepted (and shown as 3 March), day 32 is not.
    if not isinstance(b.get("date"), str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])", b["date"]):
        raise Bad("Ange ett datum")
    return {"date": b["date"], "title": text(b.get("title"), "Rubriken", 120, True), "body": text(b.get("body"), "Texten", 6000, True),
            "images": pics(b.get("images")), "published": _flag(b.get("published"))}


TABLES = {"products": ("PRODUCT", _product), "prices": ("PRICE", _price), "stores": ("STORE", _store), "posts": ("POST", _post)}
TEXTS = {"notice": 160, "special_title": 100, "special_text": 400, "special_rows": 1000}


def _slug(name: str) -> str:
    s = re.sub("[åä]", "a", name.lower()).replace("ö", "o").replace("é", "e")
    return re.sub(r"^-|-\Z", "", re.sub("[^a-z0-9]+", "-", s))[:60] or "produkt"


def _out(kind: str, row: dict) -> dict:
    r = store.shape(kind, row)
    return {k: json.loads(v) if k in ("specs", "images", "hours") and v else v for k, v in r.items()}


# ---------- accounts ----------
def _password(p) -> str:
    if not isinstance(p, str) or not 10 <= js.length(p) <= 200:
        raise Bad("Lösenordet måste ha minst 10 tecken")
    return vault.hash_pw(p)


def _username(v) -> str:
    s = text(v, "Användarnamnet", 60, True)
    if "@" in s:
        raise Bad("Användarnamnet får inte innehålla @")
    return s


def _login(name: str) -> str:
    """User names and email addresses share one space, so each can belong to one account only."""
    return "LOGIN#" + unicodedata.normalize("NFC", name).lower()


def _old_login(name: str) -> str:
    """The key of accounts from before capital Å, Ä and Ö were made small. New accounts never get it."""
    return "LOGIN#" + js.ascii_lower(name)


def _owner_id(x, name: str) -> int | None:
    """The account a name or address belongs to. The old key goes first, so an older account is never hidden by another."""
    at = x.store.get(_old_login(name)) or x.store.get(_login(name))
    if at or name.isascii():
        return at and at["id"]
    return next((u["id"] for u in x.store.query("USER") if _login(name) in (_login(u.get("username") or ""), _login(u.get("email") or ""))), None)


def _logins(x, id: int, *names: str) -> list:
    """Deletes the account's own keys, old and new."""
    keys = {f(n) for n in names if n for f in (_login, _old_login)}
    return [store.delete(k, "-") for k in sorted(keys) if (x.store.get(k) or {}).get("id") == id]


def _find(x, name: str) -> dict | None:
    id = _owner_id(x, name) if name else None
    return id and x.store.get("USER", key(id))


def _free(x, username: str, email: str, id: int = 0) -> None:
    for name, message in ((username, "Användarnamnet är upptaget"), (email, "E-postadressen används redan")):
        at = _owner_id(x, name) if name else None
        if at and at != id:
            raise Bad(message)


def _new_user(id: int, username: str, email: str, pw: str) -> tuple[dict, list]:
    u = {"id": id, "username": username, "email": email, "pass": pw, "epoch": 0, "link_sha": ""}
    return u, [store.put("USER", key(id), u), store.put(_login(username), "-", {"id": id}), store.put(_login(email), "-", {"id": id})]


def _drop_link(u: dict) -> list:
    return [store.delete("LINK#" + u["link_sha"], "-")] if u["link_sha"] else []


def _link(x, id: int, ms: int) -> str:
    """Only a fingerprint of the link is stored. A new link replaces older ones, and it works once."""
    token = secrets.token_urlsafe(32)
    sha, end = vault.sha(token), x.now() + ms

    def fn():
        u = x.store.get("USER", key(id))
        if not u:
            raise Bad("Finns inte längre", 404)
        return [store.put("LINK#" + sha, "-", {"user_id": id, "expires": end, "ttl": end // 1000}), *_drop_link(u),
                store.update("USER", key(id), "SET #link_sha = :sha", "#link_sha = :old", sha=sha, old=u["link_sha"])], None
    x.store.tx(fn)
    return f"{x.cfg.admin_url}/#/losenord/{token}"


def _owner(x, token) -> dict:
    """The account a password link belongs to."""
    sha = vault.sha(js.string(token))
    at = x.store.get("LINK#" + sha)
    u = at and at["expires"] > x.now() and x.store.get("USER", key(at["user_id"]))
    if not u or u["link_sha"] != sha:
        raise Bad(OLD_LINK)
    return u


def _invite(x, u: dict) -> ApiResult:
    url, sent = _link(x, u["id"], 7 * DAY), False
    if mail.ready(x) and u["email"]:
        try:
            mail.send(x, u["email"], "Välj ditt lösenord", f"Hej!\n\nDu har fått ett konto i Näfveqvarns admin. Ditt användarnamn är {u['username']}.\n\nVälj ditt lösenord här:\n{url}\n\nLänken fungerar en gång och gäller i 7 dagar.")
            sent = True
        except mail.MailError as e:
            log("ERROR", "invite_mail_failed", user=u["id"], error=type(e).__name__)
    return ApiResult({"url": url, "sent": sent})


def forgot_mail(x, email: str) -> None:
    """Called by the mail jobs, so the answer to the visitor takes the same time with and without an account."""
    u = _find(x, email)
    if not u:
        return
    try:
        url = _link(x, u["id"], HOUR)
    except Bad:  # the account was deleted a moment ago
        return
    mail.send(x, u["email"], "Nytt lösenord", f"Hej!\n\nVälj ett nytt lösenord för {u['username']} här:\n{url}\n\nLänken fungerar en gång och gäller i en timme. Har du inte bett om den kan du strunta i mejlet.")


def _session(x, req: Request) -> tuple[str, dict, int] | None:
    """(fingerprint, account, end) of a valid session. A changed password raises epoch, which ends older sessions."""
    c = cookie(req, SID)
    sha = c and vault.sha(c)
    s = sha and x.store.get("SESSION#" + sha)
    u = s and s["expires"] > x.now() and x.store.get("USER", key(s["user_id"]))
    return (sha, u, s["expires"]) if u and u["epoch"] == s["epoch"] else None


def whoami(x, req: Request) -> dict | None:
    s = _session(x, req)
    return s and {"id": s[1]["id"], "username": s[1]["username"]}


def _set_cookie(x, value: str, age: int) -> list[str]:
    return [f"sid={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={age}{'; Secure' if x.cfg.secure else ''}"]


def _stay(x, req: Request, session: str, u: dict, ends: int) -> list[str]:
    """Who opens the app now and then stays logged in: the 14 days start again, at most once a day."""
    end = x.now() + 14 * DAY
    if end - ends < DAY or not x.store.write(store.update("SESSION#" + session, "-", "SET #expires = :end, #ttl = :ttl", "#epoch = :epoch", end=end, ttl=end // 1000, epoch=u["epoch"])):
        return []
    return _set_cookie(x, cookie(req, SID), 14 * 86400)


def _enter(x, u: dict) -> ApiResult:
    """epoch must come from the same read as the password that was checked: then a reset meanwhile wins."""
    token, end = secrets.token_urlsafe(32), x.now() + 14 * DAY
    x.store.write(store.put("SESSION#" + vault.sha(token), "-", {"user_id": u["id"], "epoch": u["epoch"], "expires": end, "ttl": end // 1000}))
    return ApiResult({"id": u["id"], "username": u["username"]}, cookies=_set_cookie(x, token, 14 * 86400))


def _check_pw(x, u: dict, p) -> None:
    k = f"pw{u['id']}"
    if not x.store.allow(k, 5, QUARTER, sliding=True):  # counted before the slow check, so parallel guesses are counted too
        raise Bad("För många försök. Vänta 15 minuter.", 429)
    if not vault.verify_pw(js.cut(js.string(p), 200), u["pass"]):
        raise Bad("Lösenordet stämmer inte")
    x.store.reset(k)


# ---------- routes without a session ----------
def _fresh(x) -> dict | None:
    """First start: nobody has an account."""
    s = x.store.get("SETUP")
    return s if s and not s["done"] else None


def _setup(x, b: dict) -> ApiResult:
    # On a real domain the one-time link is needed, so a stranger can't claim the shop.
    code = vault.sha(js.string(b.get("code")))

    def allowed() -> dict:
        s = _fresh(x)
        if not s:
            raise Bad("Appen är redan klar att använda. Logga in i stället.", 403)
        if not x.cfg.local and not vault.same(code, s["code_sha"]):
            raise Bad("Länken stämmer inte. Använd den senaste länken.", 403)
        return s
    allowed()
    username, email, pw = _username(b.get("username")), mail_ok(b.get("email")), _password(b.get("password"))
    u, ops = _new_user(x.store.next_id("user"), username, email, pw)

    def fn():
        s = allowed()
        return [store.update("SETUP", "-", "SET #done = :one, #code_sha = :none", "#done = :zero AND #code_sha = :old",
                             one=1, zero=0, none="", old=s["code_sha"]), *ops], None
    x.store.tx(fn)
    x.files.clear_setup()
    return _enter(x, u)


def _forgot(x, b: dict) -> ApiResult:
    email = mail_ok(b.get("email"))
    for k, most in (("f" + email, 3), ("f*", 40)):
        if not x.store.allow(k, most, HOUR, sliding=False):
            raise Bad("För många försök. Vänta en timme.", 429)
    # The answer is the same whether or not the address has an account.
    x.store.write(store.job(x.now(), "forgot", email=email))
    x.kick()
    return ApiResult({"test": not mail.ready(x)})


def _reset(x, b: dict) -> ApiResult:
    u = _owner(x, b.get("token"))
    pw = _password(b.get("password"))

    def fn():
        now = _owner(x, b.get("token"))
        new = {**now, "pass": pw, "epoch": now["epoch"] + 1, "link_sha": ""}
        return [store.update("USER", key(now["id"]), "SET #pass = :pw, #epoch = :epoch, #link_sha = :none", "#link_sha = :sha AND #epoch = :old",
                             pw=pw, epoch=new["epoch"], none="", sha=now["link_sha"], old=now["epoch"]), *_drop_link(now)], new
    new = x.store.tx(fn)
    x.store.reset(f"u{u['id']}")
    return _enter(x, new)


def _log_in(x, b: dict) -> ApiResult:
    name = js.cut(js.trim(js.string(b.get("username"))), 200)
    u = _find(x, name)
    k = f"u{u['id']}" if u else "n" + name.lower()
    if not x.store.allow(k, 5, QUARTER, sliding=True):
        raise Bad("För många försök. Vänta 15 minuter.", 429)
    # An unknown name costs the same time as a known one.
    if not vault.verify_pw(js.cut(js.string(b.get("password")), 200), u["pass"] if u else vault.DUMMY) or not u:
        raise Bad("Fel användarnamn eller lösenord", 401)
    x.store.reset(k)
    return _enter(x, u)


# ---------- the own account ----------
def _own(x, u: dict) -> dict:
    """The account again, inside tx. A password changed since the check means: log in again."""
    now = x.store.get("USER", key(u["id"]))
    if not now or now["epoch"] != u["epoch"]:
        raise Bad("Logga in igen", 401)
    return now


def _new_password(x, u: dict, session: str, b: dict) -> ApiResult:
    _check_pw(x, u, b.get("old"))
    pw = _password(b.get("new"))

    def fn():
        now = _own(x, u)
        step = {"next": now["epoch"] + 1, "old": now["epoch"]}
        # Every session gets too old, except this one which follows along.
        return [store.update("USER", key(u["id"]), "SET #pass = :pw, #epoch = :next, #link_sha = :none", "#epoch = :old AND #link_sha = :sha",
                             pw=pw, none="", sha=now["link_sha"], **step), *_drop_link(now),
                store.update("SESSION#" + session, "-", "SET #epoch = :next", "#epoch = :old", **step)], None
    x.store.tx(fn)
    return ApiResult()


def _new_email(x, u: dict, b: dict) -> ApiResult:
    email = mail_ok(b.get("email"))
    _check_pw(x, u, b.get("password"))

    def fn():
        now = _own(x, u)
        _free(x, "", email, u["id"])
        ops = [store.update("USER", key(u["id"]), "SET #email = :email, #link_sha = :none", "#epoch = :epoch AND #email = :old AND #link_sha = :sha",
                            email=email, none="", epoch=now["epoch"], old=now["email"], sha=now["link_sha"]), *_drop_link(now)]
        if _login(email) != _login(now["email"]):
            ops.append(store.put(_login(email), "-", {"id": u["id"]}))
            ops += _logins(x, u["id"], now["email"])
        return ops, None
    x.store.tx(fn)
    return ApiResult()


# ---------- routes with a session ----------
def _settings(x, m: str, b: dict) -> ApiResult:
    if m == "PUT":
        row = {k: text(b[k], "Texten", most) for k, most in TEXTS.items() if k in b}
        if row:
            sets = ", ".join(f"#{k} = :{k}" for k in ("name", *row))
            x.store.write(store.update("SETTING", "texts", "SET " + sets, upsert=True, name="texts", **row))
    now = x.store.get("SETTING", "texts") or {}
    return ApiResult({k: now[k] for k in TEXTS if k in now})


def _stripe(x, m: str, b: dict, u: dict) -> ApiResult:
    if m in ("POST", "DELETE"):
        _check_pw(x, u, b.get("password"))
    if m == "POST":
        stripe.connect(x, b.get("key"))
    if m == "DELETE":
        stripe.disconnect(x)
    if m == "PUT":
        if isinstance(b.get("steps"), list):
            stripe.set_steps(x, b["steps"])
        if "open" in b:
            stripe.set_open(x, js.truthy(b["open"]))
    x.forget()
    return ApiResult(stripe.status(x))


def _users(x, m: str, asked: bool, id: int, b: dict, me: dict) -> ApiResult | None:
    if m == "GET":
        return ApiResult([store.shape("USER", u) for u in sorted(x.store.query("USER"), key=lambda u: js.ascii_lower(u["username"]))])
    if m == "POST":  # no password is chosen for someone else: they get a link and choose their own
        if asked:
            old = x.store.get("USER", key(id))
            if not old:
                raise Bad("Finns inte längre", 404)
            return _invite(x, old)
        username, email = _username(b.get("username")), mail_ok(b.get("email"))
        _free(x, username, email)  # before a number is used up
        u, ops = _new_user(x.store.next_id("user"), username, email, vault.hash_pw(secrets.token_hex(32)))

        def add():
            _free(x, username, email)
            return ops, None
        x.store.tx(add)
        return _invite(x, u)
    if m == "DELETE":
        if id == me["id"]:
            raise Bad("Du kan inte ta bort ditt eget konto")

        def fn():
            if not x.store.get("USER", key(me["id"])):
                raise Bad("Logga in igen", 401)
            u = x.store.get("USER", key(id))
            if not u:
                return [], None
            # The check stops two people from deleting each other at the same moment, which would leave no account.
            return [store.check("USER", key(me["id"]), "attribute_exists(#pk)"),
                    store.delete("USER", key(id), "#email = :email AND #link_sha = :sha", email=u["email"], sha=u["link_sha"]),
                    *_logins(x, id, u["username"], u["email"]), *_drop_link(u)], None
        x.store.tx(fn)
        return ApiResult()
    return None


def _unpaid(x, o: dict, b: dict, u: dict) -> ApiResult:
    """Ends an order that waits for payment. Stripe decides; staff only when Stripe has no answer left to give."""
    if "resolve" in b:
        if b["resolve"] not in ("paid", "unpaid"):
            raise Bad("Ogiltig status")
        _check_pw(x, u, b.get("password"))
        return ApiResult({"status": stripe.resolve(x, o, b["resolve"] == "paid")["status"]})
    try:
        now = stripe.abandon(x, o)
    except stripe.StripeError as e:
        if not stripe.by_hand(x, o, e):
            raise
        return ApiResult({"status": o["status"], "ask": True})
    if not now or now["status"] == orders.WAITING:
        raise stripe.StripeError(stripe.DOWN)
    return ApiResult({"status": now["status"]})


def _orders(x, m: str, id: int, b: dict, u: dict) -> ApiResult:
    if m == "GET":
        try:
            stripe.sweep(x, 8.0)
        except Exception as e:  # the list must open even when Stripe is down
            log("INFO", "sweep_failed", error=type(e).__name__)
        x.forget()
        return ApiResult(orders.listing(x))
    o = x.store.get("ORDER", key(id))
    if not o or o.get("hidden"):
        raise Bad("Finns inte längre", 404)
    if o["status"] == orders.WAITING and m == "PUT" and (b.get("status") == orders.CANCELLED or "resolve" in b):
        return _unpaid(x, o, b, u)
    if o["status"] == orders.WAITING:
        raise Bad("Kunden betalar just nu. Vänta tills betalningen är klar.")
    if m == "PUT":
        orders.set_status(x, id, b.get("status"), b.get("was"))
    if m == "DELETE":
        orders.remove(x, id)
    return ApiResult()


def _add_product(x, row: dict) -> int:
    id, base = x.store.next_id("product"), _slug(row["name"])

    def fn():
        slug, i = base, 2
        while x.store.get("SLUG#" + slug):
            slug, i = f"{base}-{i}", i + 1
        return [store.put("PRODUCT", key(id), {**row, "id": id, "slug": slug, "version": 1, "created": js.iso(x.now())}),
                store.put("SLUG#" + slug, "-", {"id": id})], None
    sale.before(x)
    x.store.tx(fn)
    sale.after(x)
    return id


def _table(x, m: str, t: str, id: int, b: dict) -> ApiResult:
    kind, clean = TABLES[t]
    if m == "GET":
        rows = [_out(kind, r) for r in x.rows(kind)]  # already in id order
        if t == "posts":
            rows.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
        if t == "products":
            rows.sort(key=lambda r: (r["sort"], r["id"]))
            for r in rows:
                now = sale.offer(x, r)
                r["now"] = now if now["id"] else None
        return ApiResult(rows)
    if m == "POST":
        if t == "stores":
            raise Bad("Nya butiker läggs till av utvecklaren")
        row = clean(b)
        if t == "products":
            id = _add_product(x, row)
        else:
            id = x.store.next_id(kind.lower())
            x.store.write(store.put(kind, key(id), {**row, "id": id, "version": 1}))
        return ApiResult(_out(kind, x.store.get(kind, key(id)) or {}))
    if not x.store.get(kind, key(id)):
        raise Bad("Finns inte längre", 404)
    if m == "PUT":
        row = clean(b)
        sets = ", ".join(f"#{k} = :{k}" for k in row)
        if t == "products":
            sale.before(x)
        if not x.store.write(store.update(kind, key(id), f"SET {sets}, #version = #version + :one", "#version = :was",
                                          **row, one=1, was=js.ident(b.get("version")))):
            raise Bad(TAKEN, 409)
        if t == "products":
            sale.after(x)
            x.kick()  # someone may be waiting for this product
        return ApiResult(_out(kind, x.store.get(kind, key(id)) or {}))
    if m == "DELETE" and t != "stores":
        if t == "products":
            sale.remove_product(x, id)
            x.store.purge([("WAIT", f"{id}#{w['email']}") for w in x.store.query("WAIT", prefix=f"{id}#")])
        else:
            x.store.write(store.delete(kind, key(id)))
        return ApiResult()
    raise Bad("Går inte", 405)


def api(x, req: Request, path: str, b: object) -> ApiResult:
    try:
        return _route(x, req, path, b if isinstance(b, dict) else {})
    except stripe.StripeError as e:
        return ApiResult({"error": str(e)}, 400)
    except Bad as e:
        return ApiResult({"error": e.message}, e.http)
    finally:
        if req.method != "GET":
            x.forget()


def _route(x, req: Request, path: str, b: dict) -> ApiResult:
    m = req.method
    if path == "start" and m == "GET":
        return ApiResult({"setup": bool(_fresh(x)), "needLink": not x.cfg.local})
    if m == "POST":
        if path == "setup":
            return _setup(x, b)
        if path == "forgot":
            return _forgot(x, b)
        if path == "link":
            return ApiResult({"username": _owner(x, b.get("token"))["username"]})
        if path == "reset":
            return _reset(x, b)
        if path == "login":
            return _log_in(x, b)

    found = _session(x, req)
    if not found:
        raise Bad("Logga in igen", 401)
    session, u, ends = found
    me = {"id": u["id"], "username": u["username"]}
    if path == "me":
        return ApiResult(me, cookies=_stay(x, req, session, u, ends))
    if path == "logout" and m == "POST":
        x.store.write(store.delete("SESSION#" + session, "-"))
        return ApiResult(cookies=_set_cookie(x, "", 0))
    if path == "password" and m == "POST":
        return _new_password(x, u, session, b)
    if path == "email" and m == "POST":
        return _new_email(x, u, b)
    if path == "settings":
        return _settings(x, m, b)
    if path == "stripe":
        return _stripe(x, m, b, u)
    if path == "preview" and m == "POST":
        return ApiResult({"url": f"{x.cfg.shop_url}/forhandsvisa?t={vault.ticket(x, 'link', 300_000)}"})

    parts = path.split("/")
    t, ids = parts[0], parts[1] if len(parts) > 1 else ""
    id = js.ident(ids)
    if t == "users":
        n = js.num(ids)
        if r := _users(x, m, n == n and n != 0, id, b, me):
            return r
    if t == "orders":
        return _orders(x, m, id, b, u)
    if t == "stats" and m == "GET":
        if ids and not stats.valid(ids, js.today(x.now())):
            raise Bad("Välj en månad eller period")
        return ApiResult(stats.report(x, ids))
    if t == "sales":
        return ApiResult(sale.manage(x, m, id, b))
    if r := returns.manage(x, m, parts, b, me) or market.manage(x, m, parts, b, me):
        return r
    if t not in TABLES:
        raise Bad("Finns inte", 404)
    return _table(x, m, t, id, b)

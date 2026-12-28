"""Orders. The only code that changes an order's status, stock by sale, a code's `used` or BUYER.

Every change is one transaction that repeats, as conditions, what it has just read. So one plank is never sold twice,
a code is never used too often, and stock comes back exactly once."""
from __future__ import annotations

from slab import js, market
from slab.check import Bad
from slab.store import Op, check, delete, job, key, put, shape, update
from slab.vault import same, sha

WAITING, CANCELLED, FETCHED = "Väntar på betalning", "Avbruten", "Hämtad"
STATUSES = {"order": ("Ny", "Klar att hämta", FETCHED, CANCELLED), "question": ("Ny", "Besvarad")}
STRIPE = ("SETTING", "stripe")
# Every column an order has, so no reader ever meets a missing one.
EMPTY = {"product_id": None, "product_name": "", "wood": "", "category": "", "amount": None, "rea": 0, "discount": 0,
         "discount_code": "", "discount_id": None, "dpk": "", "store": "", "pay": "", "name": "", "phone": "", "city": "",
         "email": "", "message": "", "status": "Ny", "test": 0, "paid": 0, "hidden": 0, "token": "", "session": "",
         "expires": 0, "base": "", "browser": "", "collected": 0, "intent": "", "refunded": 0, "case": "", "days": 0, "free": 0}


def _tx(x, fn):
    try:
        return x.store.tx(fn)
    finally:
        x.forget()


# ---------- reading ----------
def by_id(x, id: int) -> dict | None:
    return x.store.get("ORDER", key(id))


def _by(x, pk: str) -> dict | None:
    link = x.store.get(pk)
    return by_id(x, link["id"]) if link else None


def by_ref(x, ref: str) -> dict | None:
    return _by(x, "REF#" + js.string(ref))


def by_session(x, cs: str) -> dict | None:
    return _by(x, "CS#" + js.string(cs))


def by_token(x, ref, token) -> dict | None:
    o = by_ref(x, ref)
    return o if o and o["token"] and same(o["token"], js.string(token)) else None


def _link(browser: str, product_id: int) -> str:
    return f"REF#K-{browser}-{product_id}"


def mine(x, kop: str, product_id: int) -> dict | None:
    """The last order this browser made for the product. kop is the secret in its cookie; only a fingerprint is stored."""
    o = _by(x, _link(sha(kop), product_id)) if kop else None
    return o if o and o["token"] and o["status"] != CANCELLED else None


def pending(x) -> list[dict]:
    return x.store.query("PENDING")


def unpaid(x, email: str) -> int:
    """How many orders this address has waiting for payment. Each one keeps a plank off the shelf."""
    rows = [by_id(x, w["id"]) for w in pending(x)]
    return sum(bool(o) and _buyer(o) == _buyer({"email": email}) for o in rows)


def listing(x) -> list[dict]:
    """The newest ones. Questions have their own limit, so spam can never push out an order."""
    out, room = [], {"order": 500, "question": 200}
    for n, o in enumerate(x.store.newest("ORDER")):
        if n >= 5000 and not room["order"]:  # few questions: do not read every order there is to find more
            break
        if not o.get("hidden") and room[o["kind"]]:
            room[o["kind"]] -= 1
            out.append({**shape("ORDER", o), **{k: o[k] for k in ("case", "refunded") if o.get(k)}})
            if not any(room.values()):
                break
    return out


# ---------- parts of a transaction ----------
def _buyer(o: dict) -> str:
    return "BUYER#" + js.ascii_lower(o["email"])


def _real(o: dict) -> bool:
    return o["kind"] == "order" and not o["test"]


def _product(o: dict) -> str:
    return key(o["product_id"] or 0)  # 0: no product has that number


def _one_less_order(x, o: dict) -> list[Op]:
    b = x.store.get(_buyer(o))
    return [update(_buyer(o), "-", "SET #n = #n - :one", "#n > :zero", one=1, zero=0)] if b and b["n"] > 0 else []


def _one_more_order(o: dict) -> Op:
    return update(_buyer(o), "-", "ADD #n :one", upsert=True, one=1)


def _discount(x, o: dict) -> dict | None:
    return x.store.get(o["dpk"], key(o["discount_id"])) if o["discount_id"] and o.get("dpk") else None


def _give_back(x, o: dict) -> list[Op]:
    """Stock, code and purchase count after a cancelled order. A deleted product or code is left out."""
    ops, d = _one_less_order(x, o), _discount(x, o)
    if x.store.get("PRODUCT", _product(o)):
        ops.append(update("PRODUCT", _product(o), "SET #stock = #stock + :one, #version = #version + :one", one=1))
    if d and d["used"] > 0:
        ops.append(update(o["dpk"], key(d["id"]), "SET #used = #used - :one", "#used > :zero", one=1, zero=0))
    return ops


def _take_again(x, o: dict) -> list[Op]:
    """The opposite, when staff undo a cancellation. The limit of the code is not checked: staff decide."""
    p = x.store.get("PRODUCT", _product(o))
    if not p or p["stock"] < 1:
        raise Bad("Produkten finns inte längre i lager")
    ops = [_one_more_order(o), _take(p, "#stock > :zero", zero=0)]
    if _discount(x, o):
        ops.append(update(o["dpk"], key(o["discount_id"]), "SET #used = #used + :one", one=1))
    return ops


def _take(p: dict, cond: str, **vals) -> Op:
    return update("PRODUCT", key(p["id"]), "SET #stock = #stock - :one, #version = #version + :one", cond,
                  **{**vals, "one": 1})


# ---------- a new order ----------
def reserve(x, o: dict, p: dict, code: str, rev: int) -> str:
    """Saves the order `o` for the product `p` as the customer saw it, and takes the plank off the shelf.

    "ok", "changed" (another price than shown), "sold", "locked" (Stripe is being changed; try again)
    or "mine" (the same browser already has an unfinished order for this product)."""
    o = {**EMPTY, **o}

    def fn():
        now, s, ref = x.now(), x.store.get(*STRIPE), x.store.get("REF#" + o["ref"])
        if ref:  # ours: an earlier try got through although its answer was lost. Another's: nothing is saved.
            return [], "ok" if ref["id"] == o["id"] else "locked"
        link = _link(o["browser"], p["id"]) if o["browser"] else ""
        was = x.store.get(link) if link else None
        if was and (by_id(x, was["id"]) or {}).get("status") == WAITING:
            return [], "mine"
        if not s or s["rev"] != rev or s["lock_until"] >= now:
            return [], "locked"
        q = market.quote(x, p, code, o["email"])
        d = q.get("d") if not q.get("err") else None
        if (q["total"], q["off"], d and d["id"]) != (o["amount"], o["discount"], o["discount_id"]):
            return [], "changed"
        f = x.store.get("PRODUCT", key(p["id"]))
        if not f or f["stock"] < 1 or f["price"] != p["price"] or not f["published"] or not f["buy_online"]:
            return [], "sold"

        # Test orders only check: they never touch the real stock, codes or purchase counts.
        ops = [check(*STRIPE, "#rev = :rev AND #lock_until < :now", rev=rev, now=now)]
        cond = "#stock > :zero AND #price = :price AND #published = :one AND #buy_online = :one"
        vals = {"zero": 0, "price": p["price"], "one": 1}
        ops.append(check("PRODUCT", key(f["id"]), cond, **vals) if o["test"] else _take(f, cond, **vals))
        if d:
            cond, vals = "#version = :v", {"v": d["version"]}
            if d["max_uses"] is not None:
                cond, vals = cond + " AND #used < :max", {**vals, "max": d["max_uses"]}
            at = (o["dpk"], key(d["id"]))
            ops.append(check(*at, cond, **vals) if o["test"]
                       else update(*at, "SET #used = #used + :one", cond, **vals, one=1))
        if d and d["first_order"]:
            cond = "attribute_not_exists(#pk) OR #n = :zero"
            ops.append(check(_buyer(o), "-", cond, zero=0) if o["test"]
                       else update(_buyer(o), "-", "ADD #n :one", cond, upsert=True, one=1, zero=0))
        elif not o["test"]:
            ops.append(_one_more_order(o))
        old = {"ttl": now // 1000 + 30 * 86400} if o["test"] else {}  # test orders disappear by themselves after 30 days
        ops += [put("ORDER", key(o["id"]), {**o, **old}), put("REF#" + o["ref"], "-", {"id": o["id"], **old})]
        if link:
            again = {"cond": "#id = :was", "was": was["id"]} if was else {}
            ops.append(put(link, "-", {"id": o["id"], "ttl": now // 1000 + 86400}, **again))
        if o["status"] == WAITING:
            ops.append(put("PENDING", key(o["id"]), {"id": o["id"], "created": o["created"]}))
        return ops, "ok"
    return _tx(x, fn)


def question(x, o: dict, more: list[Op] = ()) -> None:
    """more: other mails than the usual one to the shop."""
    o = {**EMPTY, **o, "kind": "question"}
    o["id"] = o.get("id") or x.store.next_id("order")
    _tx(x, lambda: ([put("ORDER", key(o["id"]), o), put("REF#" + o["ref"], "-", {"id": o["id"]}),
                     *(more or [_mail(x, "question_shop", o)])], None))
    x.kick()


def _mail(x, kind: str, o: dict) -> Op:
    """In the same transaction as its cause, so it is sent once. It may wait 14 days for the shop to get a mailbox."""
    return job(x.now(), kind, 14, order=o["id"])


# ---------- payment (called by stripe.py) ----------
def save_session(x, o, cs: str) -> bool:
    """Remembers the payment page. False: the order is no longer waiting, or it already has another page."""
    def fn():
        c = by_id(x, o["id"])
        if c and c["session"] == cs:
            return [], True
        if not c or c["status"] != WAITING or c["session"]:
            return [], False
        return [update("ORDER", key(c["id"]), "SET #session = :cs", "#status = :old AND #session = :none",
                       cs=cs, old=WAITING, none=""),
                put(f"CS#{cs}", "-", {"id": c["id"]}, cond="")], True
    return _tx(x, fn)


def _finish(x, o, more, **new) -> dict:
    """Takes a waiting order out of waiting, once. Returns the order as it is now, whoever changed it."""
    def fn():
        c = by_id(x, o["id"])
        # Another payment page than the caller knew of: its answer from Stripe says nothing about this one.
        if not c or c["status"] != WAITING or c["session"] != o["session"]:
            return [], c
        sets = ", ".join(f"#{k} = :{k}" for k in new)
        return [update("ORDER", key(c["id"]), f"SET {sets}", "#status = :old AND #session = :cs",
                       **new, old=WAITING, cs=c["session"]),
                delete("PENDING", key(c["id"])), *more(c)], {**c, **new}
    return _tx(x, fn)


def mark_paid(x, o, intent: str = "") -> dict:
    def mails(c):  # never for a test order: anyone can write any address there
        return [*_known_by(c, intent), *([] if c["test"] else [_mail(x, "order", c), _mail(x, "order_shop", c)])]
    o = _finish(x, o, mails, status="Ny", paid=1, intent=intent)
    if o and o["paid"]:
        x.kick()
    return o


def _known_by(o: dict, intent: str) -> list[Op]:
    """Stripe talks about a refund by the number of the payment, so the order can be found by that too."""
    return [put(f"CS#{intent}", "-", {"id": o["id"]}, cond="")] if intent else []


def save_intent(x, o, intent: str) -> None:
    _tx(x, lambda: ([update("ORDER", key(o["id"]), "SET #intent = :pi", pi=intent), *_known_by(o, intent)], None))


def release(x, o) -> dict:
    return _finish(x, o, lambda c: [] if c["test"] else _give_back(x, c), status=CANCELLED)


# ---------- admin ----------
def _editable(x, id: int) -> dict:
    o = by_id(x, id)
    if not o or o.get("hidden"):
        raise Bad("Finns inte längre", 404)
    if o["status"] == WAITING:
        raise Bad("Kunden betalar just nu. Vänta tills betalningen är klar.")
    return o


def set_status(x, id: int, status, was=None) -> None:
    """was: the status the screen showed. Another one now means that a colleague was faster."""
    def fn():
        o = _editable(x, id)
        if status not in STATUSES[o["kind"]]:
            raise Bad("Ogiltig status")
        if was is not None and o["status"] not in (was, status):
            raise Bad("Någon annan har ändrat detta. Ladda om och försök igen.", 409)
        ops, back = [], status == CANCELLED
        if o["status"] == CANCELLED and not back and o.get("refunded"):
            raise Bad("Pengarna är återbetalda, så beställningen kan inte öppnas igen.")
        # The day the customer got the goods: the time to change their mind is counted from it.
        got = {FETCHED: o.get("collected") or x.now(), CANCELLED: o.get("collected") or 0}.get(status, 0)
        if _real(o) and (o["status"] == CANCELLED) != back:  # cancelling returns the item to stock, undoing takes it back
            ops = _give_back(x, o) if back else _take_again(x, o)
        return [update("ORDER", key(id), "SET #status = :new, #collected = :got", "#status = :old AND #hidden = :zero"
                       + (" AND (attribute_not_exists(#refunded) OR #refunded = :zero)" if o["status"] == CANCELLED else ""), new=status, old=o["status"], zero=0, got=got), *ops], None
    _tx(x, fn)


def remove(x, id: int) -> None:
    def fn():
        o = _editable(x, id)
        if o["kind"] == "order" and o["status"] not in (FETCHED, CANCELLED):
            raise Bad("Avsluta eller avbryt beställningen först")
        if o.get("case"):
            raise Bad("Kunden väntar på svar. Avsluta ärendet först.")
        if x.store.query("REFUNDING", prefix=key(id) + "#"):
            raise Bad("En återbetalning är på väg. Vänta tills den är klar.")
        same_status = {"cond": "#status = :old AND #hidden = :zero AND (attribute_not_exists(#case) OR #case = :none)", "old": o["status"], "zero": 0, "none": ""}
        if _real(o) and o["paid"]:  # the sale stays in the statistics, the customer does not
            gone = dict.fromkeys(("name", "phone", "email", "message", "token", "session", "browser"), "")
            if set(o.get("city") or "") & set("0123456789,"):  # more than a town, maybe a street address
                gone["city"] = ""
            sets = ", ".join(f"#{k} = :{k}" for k in gone)
            ops = [update("ORDER", key(id), f"SET {sets}, #hidden = :one", **same_status, **gone, one=1)]
        else:
            ops = [delete("ORDER", key(id), **same_status)]
            ops += [delete("REFUND", f"{key(id)}#{r['id']}") for r in x.store.query("REFUND", prefix=key(id) + "#")]
            if o.get("intent"):
                ops.append(delete("CS#" + o["intent"], "-"))
        ops.append(delete("REF#" + o["ref"], "-"))
        ops += [delete("CASE", f"{key(id)}#{key(c['id'])}") for c in x.store.query("CASE", prefix=key(id) + "#")]
        if o["session"]:
            ops.append(delete("CS#" + o["session"], "-"))
        if _real(o) and o["status"] != CANCELLED:  # a cancelled one was taken off the count already
            ops += _one_less_order(x, o)
        return ops, None
    _tx(x, fn)

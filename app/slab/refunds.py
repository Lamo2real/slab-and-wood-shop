"""Money back. The only code that changes an order's `refunded`, the kronor that are on their way back or already there.

A refund is written down before Stripe is asked, so a lost answer or a second click can never pay twice. What Stripe
says about it later, also about refunds made in Stripe's own app, is read from Stripe again and never guessed."""
from __future__ import annotations

import re
import secrets

from slab import js, orders, stripe
from slab.check import Bad, whole
from slab.conf import log
from slab.orders import WAITING
from slab.store import Op, delete, job, key, put, update
from slab.stripe import StripeError

UNDO = "Ångrat köp"                        # the kind of case, also used in returns.py
ASKED = "asked"                            # written down, but Stripe has not answered yet
GONE = ("failed", "canceled")              # the money stayed with the shop
OPEN = (ASKED, "pending", "requires_action")
SAFE = 23 * 3_600_000                      # Stripe remembers an idempotency key for at least 24 hours
CHANGED = "Beställningen har ändrats. Ladda om och försök igen."
WHY = {"charge_disputed": "Kunden har bett sin bank om pengarna. Svara på tvisten hos Stripe i stället.",
       "refund_disputed_payment": "Kunden har bett sin bank om pengarna. Svara på tvisten hos Stripe i stället."}


def rows(x, order: int) -> list[dict]:
    return x.store.query("REFUND", prefix=key(order) + "#")


def back(o: dict) -> int:
    return o.get("refunded") or 0


def left(o: dict) -> int:
    """What can still be paid back. A test without Stripe can be tried too: then no money moves."""
    return (o["amount"] or 0) - back(o) if o["kind"] == "order" and o["status"] != WAITING and (o["paid"] or o["pay"] == "Test") else 0


def _sum(o: dict, new: int, cond: str = "", also: str = "", **vals) -> Op:
    old = "#refunded = :old" if back(o) else "attribute_not_exists(#refunded) OR #refunded = :old"
    return update("ORDER", key(o["id"]), "SET #refunded = :new" + also, f"({old}) AND {cond}" if cond else old, new=new, old=back(o), **vals)


def _sk(r: dict) -> str:
    return f"{key(r['order'])}#{r['id']}"


def give(x, o: dict, amount, seen, by: str) -> dict:
    """Pays back. seen: what the screen said was paid back already, so a second click is refused."""
    kr, rid = whole(amount, "Beloppet"), secrets.token_hex(8)
    if kr < 1:
        raise Bad("Beloppet måste vara minst 1 kr")
    if o["pay"] != "Test" and left(o) > 0:
        sync(x, o)                         # money may have been paid back in Stripe's own app: then `seen` below is too old

    def fn():
        c = orders.by_id(x, o["id"])
        if not c or c.get("hidden"):
            raise Bad("Finns inte längre", 404)
        if back(c) != js.num(seen):
            raise Bad(CHANGED, 409)
        if kr > left(c):
            raise Bad("Beställningen är inte betald" if left(c) <= 0 and not back(c) else f"Det går att betala tillbaka högst {js.thousands(left(c), ' ')} kr")
        free = c["pay"] == "Test"
        r = {"id": rid, "order": c["id"], "amount": kr, "created": x.now(), "by": by, "status": "succeeded" if free else ASKED, "stripe": "", "why": ""}
        more = {"ttl": x.now() // 1000 + 30 * 86400} if c["test"] else {}
        ops = [_sum(c, back(c) + kr, "#status = :st AND #hidden = :zero", st=c["status"], zero=0), put("REFUND", _sk(r), {**r, **more})]
        if not free:
            ops.append(put("REFUNDING", _sk(r), {"id": rid, "order": c["id"]}))
        return ops, r
    r = _tx(x, fn)
    log("INFO", "refund_asked", ref=o["ref"], refund=rid, amount=kr)
    if r["status"] != ASKED:
        return r
    try:
        page = _payment(x, o)
        said = _ask(x, o, r, page)
    except StripeError as e:
        code = e.status or 500
        if e.sent and (code >= 500 or code in (409, 429)):
            log("ERROR", "refund_unclear", ref=o["ref"], refund=rid, status=e.status)
            return r                       # the money may be on its way: _sweep finds out
        _forget(x, r)
        raise StripeError(WHY.get(e.code) or str(e), e.status) from None
    return _record(x, o["id"], rid, said) or r


def _tx(x, fn):
    try:
        return x.store.tx(fn)
    finally:
        x.forget()


def _payment(x, o: dict) -> str:
    """Stripe's number for the payment. Orders from before refunds existed only know their payment page."""
    if o.get("intent"):
        return o["intent"]
    try:
        pi = stripe._call(x, "GET", "checkout/sessions/" + o["session"]).get("payment_intent")
        if not isinstance(pi, str) or not pi:
            raise StripeError("Stripe hittar inte betalningen")
    except StripeError as e:
        e.sent = False                     # nothing has been asked for yet
        raise
    orders.save_intent(x, o, pi)
    return pi


def _ask(x, o: dict, r: dict, pi: str) -> dict:
    try:
        return stripe._call(x, "POST", "refunds", {"payment_intent": pi, "amount": r["amount"] * 100, "reason": "requested_by_customer",
                                                   "metadata": {"order": o["ref"], "refund": r["id"]}}, "refund-" + r["id"])
    except StripeError as e:
        e.sent = True
        raise


def _forget(x, r: dict) -> None:
    """Stripe said a clear no, so nothing has happened."""
    def fn():
        o, now = orders.by_id(x, r["order"]), x.store.get("REFUND", _sk(r))
        if not o or not now or now["status"] != ASKED:
            return [], None
        return [_sum(o, back(o) - r["amount"]), delete("REFUND", _sk(r), "#status = :asked", asked=ASKED), delete("REFUNDING", _sk(r))], None
    _tx(x, fn)


def _record(x, order: int, rid: str, said: dict) -> dict | None:
    """Writes down what Stripe says about one refund. The same news twice changes nothing."""
    status = js.string(said.get("status")) or "pending"
    news = {"status": status, "stripe": js.string(said.get("id")), "why": js.string(said.get("failure_reason") or said.get("pending_reason") or "")}

    def fn():
        o, r = orders.by_id(x, order), x.store.get("REFUND", f"{key(order)}#{rid}")
        if not o:
            return [], None
        if r and all(r[k] == v for k, v in news.items()):
            return [], r
        first = not r                      # made in Stripe's own app
        r = r or {"id": rid, "order": order, "amount": -(-int(said.get("amount") or 0) // 100), "created": x.now(), "by": "Stripe", "status": "canceled"}
        new, sk = {**r, **news}, f"{key(order)}#{rid}"
        if o["test"]:
            new["ttl"] = x.now() // 1000 + 30 * 86400
        was, now = (0 if s in GONE else r["amount"] for s in (r["status"], status))
        # The customer hears it once, and not while Stripe waits for the shop's money.
        tell = r["by"] != "Stripe" and not r.get("told") and (status == "succeeded" or status == "pending" and news["why"] != "insufficient_funds")
        if tell:
            new["told"] = 1
        ops = [put("REFUND", sk, new) if first else put("REFUND", sk, new, "#status = :was", was=r["status"])]
        # The customer still has no money, so a case that the refund closed is open again.
        case = next((c for c in reversed(x.store.query("CASE", prefix=key(order) + "#")) if c["kind"] == UNDO and c["status"] == "Klar" and not c["answer"]), None) \
            if was and not now and back(o) >= o["amount"] and not o.get("hidden") else None
        if case:
            ops += [update("CASE", f"{key(order)}#{key(case['id'])}", "SET #status = :ny, #closed = :zero", "#status = :klar", ny="Ny", klar="Klar", zero=0),
                    _sum(o, back(o) + now - was, also=", #case = :flag", flag=UNDO)]
        elif was != now:
            ops.append(_sum(o, back(o) + now - was))
        ops.append(put("REFUNDING", sk, {"id": rid, "order": order}, cond="") if status in OPEN else delete("REFUNDING", sk))
        if not o["test"]:
            if tell and not o.get("hidden"):
                ops.append(job(x.now(), "refund", 14, order=order, refund=rid))
            if was and not now:            # also when the order is removed: somebody is still owed the money
                ops.append(job(x.now(), "refund_failed", 14, order=order, refund=rid))
        return ops, new
    r = _tx(x, fn)
    if r:
        log("ERROR" if status in GONE else "INFO", "refund_" + ("failed" if status in GONE else "recorded"), refund=rid, status=status)
        x.kick()
    return r


def sync(x, o: dict) -> None:
    """Everything Stripe knows about the refunds of one payment. Asks again for one that never arrived."""
    pi = _payment(x, o)
    said = stripe._call(x, "GET", f"refunds?payment_intent={pi}&limit=100").get("data")
    if not isinstance(said, list):
        raise StripeError(stripe.DOWN)
    ours, found = {r["id"]: r for r in rows(x, o["id"])}, set()
    for s in said:
        rid = (s.get("metadata") or {}).get("refund")
        rid = rid if rid in ours else js.string(s["id"])
        found.add(rid)
        _record(x, o["id"], rid, s)
    for rid, r in ours.items():
        if r["status"] != ASKED or rid in found:
            continue
        if x.now() - r["created"] > SAFE:  # after a day a new try could pay twice, and Stripe has never heard of this one
            _record(x, o["id"], rid, {"status": "failed", "failure_reason": "never_arrived"})
            continue
        try:
            _record(x, o["id"], rid, _ask(x, o, r, pi))
        except StripeError as e:
            if e.status in (400, 402, 404):
                _record(x, o["id"], rid, {"status": "failed", "failure_reason": e.code or "refused"})
            else:
                raise


def sweep(x) -> None:
    """Refunds that Stripe has not finished. Those without an answer every minute, the others twice an hour."""
    todo, slow = x.store.query("REFUNDING"), x.now() // 60_000 % 30 == 0
    if not todo or not stripe.connected(x):
        return
    for id in dict.fromkeys(t["order"] for t in todo):
        if x.left() < 20:
            return
        o = orders.by_id(x, id)
        if o and (slow or any(r["status"] == ASKED for r in rows(x, id))):
            try:
                sync(x, o)
            except StripeError as e:
                log("ERROR", "refund_check_failed", ref=o["ref"], status=e.status)


def webhook(x, thing: dict) -> None:
    pi = js.string(thing.get("payment_intent"))
    o = orders.by_session(x, pi)
    if not o and re.fullmatch(r"pi_[A-Za-z0-9_]{1,200}", pi):  # paid before the number was kept
        page = next(iter(stripe._call(x, "GET", "checkout/sessions?payment_intent=" + pi).get("data") or []), None)
        o = orders.by_session(x, js.string(page["id"])) if page else None
    if o:
        sync(x, o)

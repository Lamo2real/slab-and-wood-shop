"""Stripe payments and the "is the shop open" rule. An order only becomes paid through settle, on Stripe's own word."""
from __future__ import annotations

import copy
import hashlib
import hmac
import http.client
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime

from slab import js, orders
from slab.check import Bad
from slab.conf import log
from slab.orders import STRIPE, WAITING
from slab.store import Busy, update
from slab.vault import gone, same

DOWN = "Stripe svarar inte just nu. Försök igen om en stund."
PAYING = "En kund betalar just nu. Försök igen om en halvtimme."
STUCK = "En gammal beställning väntar på svar från Stripe. Avsluta den under Beställningar först."
EVENTS = ("checkout.session.completed", "checkout.session.async_payment_succeeded",
          "checkout.session.async_payment_failed", "checkout.session.expired",
          "refund.created", "refund.updated", "refund.failed")
UNSURE = (401, 403, 409, 429)  # Stripe refused to answer, so nothing is known about the payment
NEVER = (401, 403, 404)        # and this will not change by itself: the key is dead, or belongs to another account


class StripeError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str = ""):  # None: no answer at all
        super().__init__(message)
        self.status, self.code, self.sent = status, code, False


# ---------- settings ----------
def connected(x) -> bool:
    return bool(x.conf("stripe").get("key"))


def live(x) -> bool:
    return x.conf("stripe").get("mode") == "live"


def site_open(x) -> bool:
    """Open from the start, also before Stripe is connected: then the checkout is in test mode. Only closing it in the admin app closes it."""
    return not x.conf("stripe").get("closed")


def status(x) -> dict:
    s = x.conf("stripe")
    return {"connected": connected(x), "mode": s.get("mode") or "", "last4": s.get("last4") or "", "open": site_open(x),
            "needLive": x.cfg.secure, "steps": json.loads(s.get("steps") or "[]"), "shop": x.cfg.shop_url,
            "sellable": _sellable(x.rows("PRODUCT"))}


def _sellable(products: list[dict]) -> int:
    return sum(1 for p in products if p["published"] and p["buy_online"] and (p["price"] or 0) > 0 and p["stock"] > 0)


def set_steps(x, steps: list) -> None:
    # As includes() in JavaScript: true is not 1.
    done = [n for n in (1, 2, 3) if any(type(s) in (int, float) and s == n for s in steps)]
    x.store.write(update(*STRIPE, "SET #steps = :steps", steps=js.dumps(done)))
    x.forget()


def set_open(x, on: bool) -> None:
    x.store.write(update(*STRIPE, "SET #closed = :closed", closed=0 if on else 1))
    x.forget()


# ---------- talking to Stripe ----------
class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):  # the key must never follow a redirect to another address
        return None


_web = urllib.request.build_opener(urllib.request.ProxyHandler({}), _Stay)


def _pairs(o: dict, pre: str = ""):
    for k, v in o.items():
        n = f"{pre}[{k}]" if pre else str(k)
        if isinstance(v, dict):
            yield from _pairs(v, n)
        elif v is not None:
            yield n, js.string(v)


def _read(r, until: float) -> bytes:
    out = b""  # the timeout of a socket is per read; this one is for the whole answer
    while part := r.read1(65536):
        out += part
        if time.monotonic() > until:
            raise TimeoutError
    return out


def _call(x, method: str, path: str, data: dict | None = None, idem: str | None = None, k: str | None = None) -> dict:
    k = k or _key(x)
    head = {"Authorization": "Bearer " + k, **({"Idempotency-Key": idem} if idem else {})}
    wait = min(15, x.left() - 1)
    try:
        if wait <= 0:
            raise TimeoutError
        req = urllib.request.Request(f"{x.cfg.stripe_api}/v1/{path}", js.form(_pairs(data)).encode() if data else None,
                                     head, method=method)
        until = time.monotonic() + wait
        try:
            r, code = _web.open(req, timeout=wait), 200
        except urllib.error.HTTPError as e:
            r, code = e, e.code
        with r:
            j = js.loads(_read(r, until))
    except (OSError, http.client.HTTPException, ValueError) as e:
        log("INFO", "stripe_no_answer", error=type(e).__name__)
        raise StripeError(DOWN) from None
    if code != 200:
        err = j.get("error") if isinstance(j, dict) else None
        said = js.string(err.get("message")) if isinstance(err, dict) else ""
        raise StripeError("Stripe känner inte igen nyckeln. Kopiera den igen." if code == 401 else
                          f"Nyckeln saknar en behörighet. Stripe säger: {said}" if code == 403 else
                          f"Stripe säger: {said or 'okänt fel'}", code, js.string(err.get("code") or "") if isinstance(err, dict) else "")
    if not isinstance(j, dict):
        raise StripeError(DOWN)
    return j


def _open(x, sealed: str) -> str:
    try:
        return x.vault.open(sealed)
    except Exception as e:  # the vault is a service too, and it can be away
        log("ERROR", "stripe_key_unreadable", error=type(e).__name__)
        raise (StripeError("Stripe känner inte igen nyckeln. Kopiera den igen.", 401) if gone(e) else StripeError(DOWN)) from None


def _key(x) -> str:
    sealed = x.conf("stripe").get("key")
    if not sealed:
        raise StripeError("Stripe känner inte igen nyckeln. Kopiera den igen.", 401)
    return _open(x, sealed)


def _try(x, method: str, path: str, k: str | None = None) -> None:
    """A call that is allowed to fail."""
    try:
        _call(x, method, path, k=k)
    except StripeError as e:
        log("INFO", "stripe_cleanup_failed", status=e.status)


def _session(o: dict) -> dict:
    back = f"o={o['ref']}&t={o['token']}"
    return {
        "mode": "payment", "locale": "sv", "client_reference_id": o["ref"], "customer_email": o["email"],
        "expires_at": o["expires"],
        "success_url": f"{o['base']}/tack?{back}", "cancel_url": f"{o['base']}/kassa-avbruten?{back}",
        "metadata": {"order": o["ref"]},
        "payment_intent_data": {"description": f"{o['product_name']}, order {o['ref']}", "metadata": {"order": o["ref"]}},
        "line_items": {0: {"quantity": 1, "price_data": {
            "currency": "sek", "unit_amount": o["amount"] * 100,
            "product_data": {"name": o["product_name"], "description": f"Hämtas i {o['store']}"}}}},
    }


# ---------- connecting ----------
@contextmanager
def _locked(x, undo: list, safe=lambda was, waiting: False):
    """No checkout can start while the key is being changed. Gives the old settings and a function that saves new ones.

    `safe` decides if the key may change although customers are paying: normally never.
    If anything fails, the steps in `undo` are run, but only when it is certain that nothing was saved."""
    now, mine = x.now(), secrets.token_hex(12)
    was = x.store.change(update(*STRIPE, "SET #lock_until = :until, #lock_id = :mine", "#lock_until < :now",
                                until=now + 60_000, mine=mine, now=now))
    if was is None:
        raise StripeError(DOWN)

    def save(**new) -> None:
        sets = ", ".join(f"#{k} = :{k}" for k in new)
        # Still inside the lock's time: after it, a customer may have started to pay with the old key.
        if not x.store.write(update(*STRIPE, f"SET {sets}, #rev = #rev + :one, #lock_until = :zero, #lock_id = :none",
                                    "#lock_id = :mine AND #lock_until > :now",
                                    **new, one=1, zero=0, none="", mine=mine, now=x.now())):
            raise StripeError(DOWN)
    try:
        waiting = orders.pending(x)  # read after the lock, so nobody can slip in between
        if waiting and not safe(was, waiting):
            raise StripeError(STUCK if all(_old(x, orders.by_id(x, w["id"])) for w in waiting) else PAYING)
        yield was, save
    except Exception as why:
        try:
            # Taking the lock off also stops a save whose answer was lost and that has not arrived yet.
            free = x.store.write(update(*STRIPE, "SET #lock_until = :zero, #lock_id = :none", "#lock_id = :mine",
                                        zero=0, none="", mine=mine))
            if free or x.store.get(*STRIPE)["rev"] == was["rev"]:
                for step in undo:
                    step()
        except Exception as e:  # the lock ends by itself, and a leftover secret or webhook does no harm
            log("ERROR", "stripe_unlock_failed", error=type(e).__name__)
        if isinstance(why, Busy):
            raise StripeError(DOWN) from None
        raise
    finally:
        x.forget()


def _leave(x, was: dict, k: str | None) -> None:
    """Cleans up after the old connection, once the new settings are saved."""
    if was["hook_id"] and k:
        _try(x, "DELETE", "webhook_endpoints/" + was["hook_id"], k)
    for sealed in (was["key"], was["hook_secret"]):
        if sealed:
            x.vault.drop(sealed)


def _old_key(x, was: dict) -> str | None:
    """None when it cannot be read: that must not stop anyone from choosing a new key."""
    try:
        return _open(x, was["key"]) if was["key"] and was["hook_id"] else None
    except StripeError:
        return None


def _takes_over(x, was: dict, k: str, waiting: list[dict]) -> bool:
    """Stripe no longer accepts the old key, so it can never settle these orders, but the new key can see every payment.
    Only when the payment pages have closed: until then a customer may still be paying."""
    rows = [orders.by_id(x, w["id"]) for w in waiting]
    if not was["key"] or not all(o and o["session"] and x.now() > o["expires"] * 1000 for o in rows):
        return False  # an order without a page ends by itself, see settle
    pages = [o["session"] for o in rows]

    def answer(key: str | None, page: str) -> int:
        try:
            _call(x, "GET", "checkout/sessions/" + page, k=key or _open(x, was["key"]))
            return 200
        except StripeError as e:
            if e.status is None:
                raise
            return e.status
    return answer(None, pages[0]) == 401 and all(answer(k, p) == 200 for p in pages)


def _may_refund(x, k: str, t: str) -> None:
    """Asks for a refund of a payment that does not exist. Not found is the right answer; only a missing right stops the key."""
    try:
        _call(x, "POST", "refunds", {"payment_intent": "pi_kontroll"}, "aterbetalning-" + t, k)
    except StripeError as e:
        if e.status == 403:
            raise StripeError("Nyckeln får inte göra återbetalningar. Sätt Charges and Refunds till Write hos Stripe och försök igen.", 403) from None
        if e.status not in (400, 404):
            raise


def connect(x, key) -> None:
    """Tries the key for real: opens a payment page and closes it again. No money moves."""
    k = js.trim(js.string(key)) if js.truthy(key) else ""
    if k.startswith("pk_"):
        raise StripeError("Det här är den publika nyckeln. Du behöver den hemliga, som börjar med rk_.")
    if k.startswith("sk_"):
        raise StripeError("Den nyckeln har full tillgång till ert Stripe-konto. "
                          "Skapa en med egna behörigheter i stället, den börjar med rk_.")
    if not re.fullmatch(r"rk_(test|live)_[A-Za-z0-9_]{8,250}", k):
        raise StripeError("Det ser inte ut som en Stripe-nyckel. Den ska börja med rk_.")
    mode = "live" if k.startswith("rk_live_") else "test"
    if x.cfg.secure and mode == "test":
        raise StripeError("Det här är en testnyckel. Använd nyckeln för riktiga betalningar, rk_live_.")
    undo: list = []
    with _locked(x, undo, lambda was, waiting: _takes_over(x, was, k, waiting)) as (was, save):
        t = secrets.token_hex(12)
        s = _call(x, "POST", "checkout/sessions", _session({
            "ref": "KONTROLL", "email": None, "token": t, "amount": 10, "product_name": "Kontroll av anslutning",
            "store": "butik", "expires": x.now() // 1000 + 3600, "base": x.cfg.shop_url}), "kontroll-" + t, k)
        _call(x, "GET", f"checkout/sessions/{s['id']}", k=k)
        _call(x, "POST", f"checkout/sessions/{s['id']}/expire", k=k)
        _may_refund(x, k, t)
        hook = {"id": "", "secret": ""}
        if x.cfg.secure:
            hook = _call(x, "POST", "webhook_endpoints", {
                "url": x.cfg.shop_url + "/stripe/webhook", "enabled_events": dict(enumerate(EVENTS)),
                "description": "Näfveqvarns webbshop"}, "hook-" + t, k)
            undo.append(lambda: _try(x, "DELETE", "webhook_endpoints/" + hook["id"], k))

        def seal(plain: str) -> str:
            sealed = x.vault.seal(plain) if plain else ""
            undo.append(lambda: x.vault.drop(sealed))
            return sealed
        old = _old_key(x, was)
        save(key=seal(k), mode=mode, last4=k[-4:], hook_id=hook["id"], hook_secret=seal(hook["secret"]))
    _leave(x, was, old)


def disconnect(x) -> None:
    with _locked(x, []) as (was, save):
        old = _old_key(x, was)
        save(closed=1, key="", mode="", last4="", hook_id="", hook_secret="")
    _leave(x, was, old)


# ---------- payments ----------
def pay_page(x, o) -> dict:
    """The same idempotency key every time, so a retry can never create a second payment page."""
    if o["session"]:
        return _call(x, "GET", "checkout/sessions/" + o["session"])
    s = _call(x, "POST", "checkout/sessions", _session(o), "order-" + o["ref"])
    try:
        saved = orders.save_session(x, o, s["id"])
    except Busy:  # not known if it is saved. The order still waits, and the next try gets the same page.
        raise StripeError(DOWN) from None
    if not saved:  # the order ended meanwhile. Nobody may pay on a page we do not remember.
        _try(x, "POST", f"checkout/sessions/{s['id']}/expire")
        raise StripeError(DOWN)
    return s


def settle(x, o, failed=False) -> dict:
    """The only place an order becomes paid. The answer always comes from Stripe."""
    if not o or o["status"] != WAITING:
        return o
    if not o["session"] and x.now() > (o["expires"] + 60) * 1000:
        return orders.release(x, o)  # no customer ever got a payment page, and by now it could not be used
    try:
        s = pay_page(x, o)
    except StripeError as e:
        if not o["session"] and e.status and 400 <= e.status < 500 and e.status not in UNSURE:
            return orders.release(x, o)
        raise
    o = {**o, "session": o["session"] or s["id"]}
    if s.get("payment_status") == "paid":
        if (s.get("amount_total"), s.get("currency"), s.get("client_reference_id")) != (o["amount"] * 100, "sek", o["ref"]):
            log("ERROR", "payment_mismatch", ref=o["ref"])
            raise RuntimeError("Betalningen matchar inte order " + o["ref"])
        o = orders.mark_paid(x, o, js.string(s.get("payment_intent") or ""))
        if not o or not o["paid"]:  # should be impossible, but money without an order must be seen by someone
            log("ERROR", "paid_without_order", ref=s["client_reference_id"])
        return o
    if s.get("status") == "expired" or failed:
        return orders.release(x, o)
    return o


def abandon(x, o) -> dict:
    if o and o["status"] == WAITING and not o["session"]:
        o = settle(x, o)  # Stripe may have made the page although its answer was lost
    if not o or o["status"] != WAITING:
        return o
    _try(x, "POST", f"checkout/sessions/{o['session']}/expire")  # fails if just paid; settle finds out
    return settle(x, o)


def resume(x, o, keep: bool) -> tuple[dict | None, str]:
    """The customer is back at an order that waits for payment. keep: with the same details, so on to the same payment page.
    Otherwise the page is closed. Gives the order as it is now, and the address of the page if it can still be paid."""
    until = time.monotonic() + min(8, x.left() - 3)
    while True:
        try:
            if not keep:
                return abandon(x, o), ""
            o = settle(x, o)
            s = pay_page(x, o) if o and o["status"] == WAITING else {}
            return o, s["url"] if s.get("status") == "open" else ""
        except StripeError as e:
            if e.status != 409 or time.monotonic() > until:
                raise
        time.sleep(.5)  # a double click: Stripe is still making the page for the first one
        o = orders.by_id(x, o["id"])


def _old(x, o) -> bool:
    """An hour after its page closed. Nobody can be paying any more."""
    return bool(o) and x.now() > (o["expires"] + 3600) * 1000


def by_hand(x, o, e: StripeError) -> bool:
    """May staff decide themselves? Only when Stripe can never tell if this order is paid."""
    return _old(x, o) and e.status in NEVER


def resolve(x, o, paid: bool) -> dict:
    """What staff found out themselves at Stripe. Stripe is asked once more first, and its own word wins."""
    try:
        o = settle(x, o)
        if o and o["status"] == WAITING:
            raise StripeError(DOWN)
    except StripeError as e:
        if not by_hand(x, o, e):
            raise
        o = (orders.mark_paid if paid else orders.release)(x, o)
        log("INFO", "resolved_by_hand", ref=o and o["ref"], paid=paid)
    if not o or o["status"] == WAITING or bool(o["paid"]) != paid:
        raise Bad("Beställningen är redan avslutad. Ladda om sidan.", 409)
    return o


def webhook(x, raw: bytes, header: str | None) -> int:
    sealed = x.conf("stripe").get("hook_secret")
    if not sealed:
        return 400
    parts = [p.split("=") for p in (header or "").split(",")]
    t = next((p[1] for p in parts if p[0] == "t" and len(p) > 1), "")
    want = hmac.new(_open(x, sealed).encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    if not re.fullmatch(r"[0-9]{1,12}", t) or abs(x.now() / 1000 - int(t)) > 300:
        return 400
    if not any(p[0] == "v1" and len(p) > 1 and same(p[1], want) for p in parts):
        return 400
    try:
        e = js.loads(raw)
        thing, kind = e["data"]["object"], js.string(e.get("type"))
        cs = thing["id"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return 200  # signed by Stripe, but about nothing of ours; asking for it again would not help
    if kind.startswith("refund."):
        from slab import refunds  # it needs this module
        refunds.webhook(x, thing)
        return 200
    o = orders.by_session(x, cs) if isinstance(cs, str) else None
    if o:
        settle(x, o, kind == "checkout.session.async_payment_failed")
    return 200


def sweep(x, budget: float) -> None:
    """Catches anyone who paid or left without coming back. Raises StripeError when Stripe does not answer."""
    if not connected(x):
        return
    y, until = copy.copy(x), time.monotonic() + budget
    y.deadline = min(x.deadline, until + 1)  # one slow answer must not use more than the budget
    for row in orders.pending(x):
        age = x.now() - datetime.fromisoformat(row["created"]).timestamp() * 1000
        if age <= 120_000:
            continue
        if time.monotonic() >= until:
            return
        old = age > 3_600_000
        try:
            o = orders.by_id(x, row["id"])
            o = settle(y, o)
            old = old and bool(o) and o["status"] == WAITING
        except Exception as e:
            log("ERROR", "settle_failed", id=row["id"], error=type(e).__name__, status=getattr(e, "status", None))
            if isinstance(e, StripeError) and e.status is None:
                raise
        finally:
            if old:
                log("ERROR", "pending_old", id=row["id"])

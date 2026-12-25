"""Sale prices ("rea") on one product, several or all of them, and the price history the 30-day rule needs."""
import json
import re
from datetime import date

from slab import js
from slab.check import Bad, whole
from slab.conf import log
from slab.store import Busy, delete, key, put, shape, update

MIN = 3  # Stripe can't charge less than 3 kr
DAYS_30 = 30 * 86_400_000


def day(v, name: str) -> str:
    """A real calendar date written as YYYY-MM-DD, or Bad."""
    try:
        if isinstance(v, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v):
            date.fromisoformat(v)
            return v
    except ValueError:
        pass
    raise Bad(f"{name} är inget giltigt datum")


def _cut(price: int, kind: str, value: int) -> int:
    if kind == "price":
        return value
    return price - (price * value // 100 if kind == "percent" else value)


def _sold(p: dict) -> bool:
    return bool(p.get("buy_online")) and (p.get("price") or 0) > 0


def _logged(p: dict) -> bool:
    """Only prices a customer can buy at belong in the history."""
    return bool(p.get("published")) and _sold(p)


def cost(x, p: dict, sales: list[dict] | None = None) -> dict:
    """What a product costs right now. When several sales cover it, the customer gets the lowest price.

    `sales` are plain SALE rows; the dates and the switch are always checked here.
    covers: how many products the sale is on, 0 = all."""
    best = {"price": p["price"], "off": 0, "ends": None, "id": None, "covers": 0}
    if not (p.get("id") and _sold(p)):
        return best
    now = js.today(x.now())
    for s in x.rows("SALE") if sales is None else sales:
        if not s["active"] or s["starts"] > now or (s["ends"] is not None and s["ends"] < now):
            continue
        ids = [] if s["everything"] else json.loads(s["products"])
        if s["everything"] or p["id"] in ids:
            n = _cut(p["price"], s["kind"], s["value"])
            if MIN <= n < best["price"]:
                best = {"price": n, "off": p["price"] - n, "ends": s["ends"], "id": s["id"], "covers": len(ids)}
    return best


def offer(x, p: dict) -> dict:
    """What the customer is shown. The struck-through price must be the lowest one from the 30 days before the sale
    (7 a § prisinformationslagen), normally the ordinary price. If the product has already been that cheap, only the
    new price is shown."""
    c = cost(x, p)
    low = lowest(x, p, c) if c["id"] else None
    return {**c, "low": low, "was": low if low is not None and low > c["price"] else None}


# ---------- price history: one row each time the price a customer sees changes ----------
def _differs(last: dict | None, c: dict) -> bool:
    return last is None or last["price"] != c["price"] or last["rea"] != (1 if c["id"] else 0)


def track(x) -> None:
    for _ in range(12):
        today, clash = js.today(x.now()), False
        # The log is read before the prices. If another run writes in between, our row number is taken and we start
        # over, so an old price can never land on top of a newer one.
        last = {r["product_id"]: r for r in x.store.query("PRICELOG")}  # in order, so the newest row stays
        sales = x.store.query("SALE")
        for p in x.store.query("PRODUCT"):
            if not _logged(p):
                continue
            c, old = cost(x, p, sales), last.get(p["id"])
            if _differs(old, c):
                n = old["n"] + 1 if old else 1
                row = {"product_id": p["id"], "n": n, "price": c["price"], "rea": 1 if c["id"] else 0, "at": x.now()}
                clash |= not x.store.write(put("PRICELOG", f"{key(p['id'])}#{key(n)}", row))
        if not clash:
            x.store.write(put("META", "prices", {"day": today}, cond=""))
            x.forget()
            return
    raise Busy()


def fresh(x) -> None:
    """A sale can start or end at midnight."""
    if (x.store.get("META", "prices") or {}).get("day") != js.today(x.now()):
        track(x)


def lowest(x, p: dict, c: dict) -> int | None:
    """The lowest price during the 30 days before this reduction began. A reduction that only gets deeper counts as
    the same one."""
    rows = [r for r in x.rows("PRICELOG") if r["product_id"] == p["id"]][::-1]  # newest first
    if _logged(p) and _differs(rows[0] if rows else None, c):  # the log may be a moment behind
        rows.insert(0, {"price": c["price"], "rea": 1 if c["id"] else 0, "at": x.now()})
    if not rows or not rows[0]["rea"]:
        return None
    i = 0
    while i + 1 < len(rows) and rows[i + 1]["rea"] and rows[i + 1]["price"] > rows[i]["price"]:
        i += 1
    start, seen = rows[i]["at"] - DAYS_30, []
    for r in rows[i + 1:]:
        seen.append(r["price"])
        if r["at"] <= start:  # this price was the one in force when the 30 days began
            break
    return min(seen, default=None)


# ---------- admin ----------
def _sale(x, b: dict) -> dict:
    everything, on = js.truthy(b.get("everything")), js.truthy(b.get("active"))
    products = {p["id"]: p for p in x.store.query("PRODUCT")}
    given = b.get("products")
    ids = dict.fromkeys(js.num(v) for v in given) if isinstance(given, list) and not everything else {}
    chosen = [products[i] for i in ids if i in products]
    if on:  # a sale that is off can always be saved, whatever has happened to its products
        chosen = [p for p in chosen if _sold(p)]
    if on and not everything and not chosen:
        raise Bad("Välj minst en produkt")
    kind = b.get("kind")
    if kind == "percent" and js.num(b.get("value")) > 90:
        raise Bad("Rabatten kan vara högst 90 %")
    if kind not in ("amount", "price"):
        kind = "percent"
    value = whole(b.get("value"), "Reapriset" if kind == "price" else "Rabatten", 90 if kind == "percent" else 10**7)
    if value < 1:
        raise Bad("Skriv det nya priset" if kind == "price" else "Välj hur stor rabatten är")
    if kind == "price" and (everything or on and len(chosen) != 1):
        raise Bad("Ett nytt pris kan bara gälla en produkt. Välj procent eller kronor för flera.")
    if on:
        for p in chosen:
            n = _cut(p["price"], kind, value)
            if n >= p["price"]:
                raise Bad(f"Reapriset måste vara lägre än {js.thousands(p['price'], chr(0xA0))} kr")
            if n < MIN:
                raise Bad(f"Rabatten är för stor för {p['name']}")
        if everything and not any(_sold(p) and _cut(p["price"], kind, value) >= MIN for p in products.values()):
            raise Bad("Rabatten är för stor, inget pris sänks")
    today = js.today(x.now())
    starts = day(b["starts"], "Startdatum") if js.truthy(b.get("starts")) else today
    ends = day(b["ends"], "Slutdatum") if js.truthy(b.get("ends")) else None
    if ends and ends < starts:
        raise Bad("Slutdatum måste vara efter startdatum")
    if on and ends and ends < today:
        raise Bad("Slutdatum har redan passerat")
    return {"everything": int(everything), "products": js.dumps([p["id"] for p in chosen]), "kind": kind,
            "value": value, "starts": starts, "ends": ends, "active": int(on)}


def before(x) -> None:
    """Call before a sale or product is changed: the price until now must be in the history first. The empty day makes
    the worker's next tick write the history if this request stops between saving and track."""
    fresh(x)
    x.store.write(put("META", "prices", {"day": ""}, cond=""))


def after(x) -> None:
    """Call after the change. It is already saved, so a failure here must not look like a failed save."""
    x.forget()
    try:
        track(x)
    except Exception as e:
        log("ERROR", "price_log_failed", error=type(e).__name__)


def manage(x, method, id: int, b: dict) -> object:
    if method == "GET":
        return [{**shape("SALE", s), "products": json.loads(s["products"])} for s in x.store.query("SALE", desc=True)]
    if method == "POST":
        row = _sale(x, b)
        before(x)
        new = x.store.next_id("sale")
        x.store.write(put("SALE", key(new), {"id": new, **row, "version": 1}))
        after(x)
        return {"id": new}

    def current() -> dict:
        row = x.store.get("SALE", key(id))
        if not row:
            raise Bad("Finns inte längre", 404)
        return row

    current()
    if method == "PUT":
        before(x)

        def save():
            old, row = current(), _sale(x, b)
            if old["version"] != js.ident(b.get("version")):
                raise Bad("Någon annan har ändrat detta. Ladda om och försök igen.", 409)
            sets = ", ".join(f"#{k} = :{k}" for k in row)
            return [update("SALE", key(id), f"SET {sets}, #version = :next", "#version = :was",
                           **row, next=old["version"] + 1, was=old["version"])], {"id": id}
        done = x.store.tx(save)
    elif method == "DELETE":
        before(x)
        x.store.write(delete("SALE", key(id)))
        done = {}
    else:
        raise Bad("Går inte", 405)
    after(x)
    return done


def remove_product(x, id: int) -> None:
    """A deleted product leaves every sale too, so no sale points at something that is gone."""
    def fn():
        ops, p = [], x.store.get("PRODUCT", key(id))
        if p:
            ops.append(delete("PRODUCT", key(id), "#slug = :slug", slug=p["slug"]))
            # Only the product's own slug; the name could be in use by another one.
            ops.append(delete(f"SLUG#{p['slug']}", "-", "attribute_not_exists(#pk) OR #id = :id", id=id))
        for s in x.store.query("SALE"):
            ids = [] if s["everything"] else json.loads(s["products"])
            if id not in ids:
                continue
            left, same = [i for i in ids if i != id], {"cond": "#version = :was", "was": s["version"]}
            if left:
                ops.append(update("SALE", key(s["id"]), "SET #products = :products, #version = :next",
                                  products=js.dumps(left), next=s["version"] + 1, **same))
            else:
                ops.append(delete("SALE", key(s["id"]), **same))
        return ops, None
    x.store.tx(fn)
    rows = x.store.query("PRICELOG", prefix=key(id) + "#")
    x.store.purge([("PRICELOG", f"{key(id)}#{key(r['n'])}") for r in rows])
    x.forget()

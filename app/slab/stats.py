"""Sales statistics for the admin app. stats() is pure: it can be tested without a store.

A counted sale is a real, paid order that is not cancelled. Each order is one piece of one product, and amount is what
the customer paid, 25 % VAT included. Days, weeks and months follow the calendar in Stockholm.
"""
import re
from datetime import date, datetime, timedelta, timezone

from slab import js

FEW = 5  # fewer values than this say too little for a ranking or a median
CANCELLED, FETCHED = "Avbruten", "Hämtad"
PERSONAL = re.compile(r"HEJ-[A-HJ-NP-Z2-9]{8}")  # welcome codes belong to one person each, so they are shown as one line
MONTH = re.compile(r"20[0-9][0-9]-(0[1-9]|1[0-2])")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _ms(t) -> int:
    """Milliseconds from an ISO time. A number is already that. Without a zone it is UTC."""
    if not isinstance(t, str):
        return int(t)
    d = datetime.fromisoformat(t)
    return ((d if d.tzinfo else d.replace(tzinfo=timezone.utc)) - EPOCH) // timedelta(milliseconds=1)


def _day(t) -> str:  # '2026-12-25' in Stockholm, which also sorts correctly as text
    return js.today(_ms(t))


def _num(d: str) -> int:
    return date.fromisoformat(d).toordinal()


def _add(d: str, n: int) -> str:
    return date.fromordinal(_num(d) + n).isoformat()


def _month(d: str, n: int) -> str:  # first day of the month n months away
    y, m = divmod(int(d[:4]) * 12 + int(d[5:7]) - 1 + n, 12)
    return date(y, m + 1, 1).isoformat()


def _year_ago(d: str) -> str:
    return f"{int(d[:4]) - 1}" + ("-02-28" if d.endswith("-02-29") else d[4:])


def valid(p: str, today: str) -> bool:
    """A period is a month ('2026-12'), '3m' or '12m'. Months that have not started yet are refused."""
    return p in ("3m", "12m") or (MONTH.fullmatch(p) is not None and p <= today[:7])


def rng(period: str, today: str) -> dict:
    if len(period) == 7:  # the running month is compared with equally many days of the month before, a finished one with that whole month
        start = period + "-01"
        end, prev, prev_end = _add(_month(start, 1), -1), _month(start, -1), _add(start, -1)
        running, same = period == today[:7], _add(prev, _num(today) - _num(start))
        days = [_add(start, i) for i in range(_num(end) - _num(start) + 1)]
        return {"from": start, "to": today if running else end,
                "before": {"from": prev, "to": same if running and same < prev_end else prev_end},
                "buckets": [{"from": d, "to": d} for d in days]}
    if period == "12m":
        start = _month(today, -11)
        return {"from": start, "to": today, "before": {"from": _year_ago(start), "to": _year_ago(today)},
                "buckets": [{"from": _month(start, i), "to": today if i == 11 else _add(_month(start, i + 1), -1)} for i in range(12)]}
    weeks = 13  # blocks of 7 days ending today, so no bar is half a week
    start = _add(today, 1 - weeks * 7)
    return {"from": start, "to": today, "before": {"from": _add(start, -weeks * 7), "to": _add(start, -1)},
            "buckets": [{"from": _add(start, i * 7), "to": _add(start, i * 7 + 6)} for i in range(weeks)]}


def _sum(rows) -> int:
    return sum(o["amount"] for o in rows)


def _div(a: int, b: int) -> int:  # Math.round(a / b): a half goes up, where Python's round() goes to the even number
    return (2 * a + b) // (2 * b)


def _median(values) -> int:
    s = sorted(values)
    m = len(s) // 2
    return s[m] if len(s) % 2 else _div(s[m - 1] + s[m], 2)


def _group(rows, key) -> list[dict]:
    found = {}
    for o in rows:
        g = found.setdefault(key(o), {"key": key(o), "n": 0, "kr": 0, "last": ""})
        g["n"] += 1
        g["kr"] += o["amount"]
        g["last"] = max(g["last"], o["created"])
    # Most pieces, most kronor, latest sale. In a full tie Node puts the one found last first, so start from the end.
    out = sorted(reversed(found.values()), key=lambda g: g["last"], reverse=True)
    return sorted(out, key=lambda g: (g["key"] == "", -g["n"], -g["kr"]))  # unknown always comes last


def _lines(groups, name=lambda k: k) -> list[dict]:
    return [{"name": name(g["key"]), "n": g["n"], "kr": g["kr"]} for g in groups]


def _top(groups, name=lambda k: k) -> dict:
    rest = groups[5:]
    return {"rows": _lines(groups[:5], name), "rest": {"n": sum(g["n"] for g in rest), "kr": sum(g["kr"] for g in rest)}}


def stats(data: dict, period: str, now) -> dict:
    """data: orders, products, waits (product_id, n) and subscribers. now: milliseconds or an ISO time."""
    products = data["products"]
    today = _day(now)
    period = period or today[:7]
    R = rng(period, today)

    def within(r, d):
        return r["from"] <= d <= r["to"]

    # What was paid back is not income. An order that was paid back in full is no sale, like a cancelled one.
    real = [{**o, "amount": (o["amount"] or 0) - (o.get("refunded") or 0), "whole": o["amount"] or 0, "day": _day(o["created"])} for o in data["orders"] if o["kind"] == "order" and not o["test"]]
    paid = [o for o in real if o["paid"]]
    sold = [o for o in paid if o["status"] != CANCELLED and not 0 < o["whole"] <= (o.get("refunded") or 0)]
    L = [o for o in sold if within(R, o["day"])]
    before = [o for o in sold if within(R["before"], o["day"])]
    first = min((o["day"] for o in real), default="")
    by_id = {p["id"]: p for p in products}
    # The latest name of the product, also when it has been renamed or deleted since.
    names = {o["product_id"]: o["product_name"] for o in sorted(real, key=lambda o: o["created"]) if o["product_id"] is not None}

    def pkey(o):
        return o["product_id"] if o["product_id"] is not None else "n:" + o["product_name"]

    def pname(k):
        return k[2:] if isinstance(k, str) else by_id[k]["name"] if k in by_id else names.get(k)

    for_sale = [p for p in products if p["published"] and p["buy_online"] and (p["price"] or 0) > 0 and p["stock"] > 0]
    dated = [p for p in for_sale if p["created"]]
    year_start = _add(_year_ago(today), 1)
    year = [o for o in sold if year_start <= o["day"] <= today]
    added = {p["id"]: _num(_day(p["created"])) for p in products if p["created"]}
    waited = [n for o in year if o["product_id"] in added and (n := _num(o["day"]) - added[o["product_id"]]) >= 0]

    def mail(o):
        return js.trim(o["email"] or "").lower()

    times = {}
    for o in sold:
        times[mail(o)] = times.get(mail(o), 0) + 1
    buyers = {mail(o) for o in L} - {""}
    kept = {id(o) for o in sold}
    gone = [o for o in paid if id(o) not in kept and within(R, o["day"])]
    todo = [o for o in sold if o["status"] != FETCHED]
    codes = [{**o, "amount": o["discount"]} for o in L if (o["discount"] or 0) > 0]
    active = [s for s in data["subscribers"] if s["status"] == "active"]
    total, few = _sum(L), len(L) < FEW

    def bar(b):
        x = [o for o in L if within(b, o["day"])]
        return {**b, "kr": _sum(x), "n": len(x)}

    def old(p):
        return {"id": p["id"], "name": p["name"], "days": _num(today) - added[p["id"]], "price": p["price"]}

    waits = [{"id": w["product_id"], "name": by_id.get(w["product_id"], {}).get("name", ""), "n": w["n"]} for w in data["waits"]]
    return {
        "period": period, "today": today, "from": R["from"], "to": R["to"], "any": len(paid) > 0,
        "first": min((o["day"] for o in sold), default=""), "last": max((o["day"] for o in sold), default=""),
        "total": total, "net": _div(total * 4, 5), "n": len(L),
        # hidden until the shop is old enough to compare with
        "before": {**R["before"], "total": _sum(before), "n": len(before)} if first and first <= R["before"]["from"] else None,
        "bars": [bar(b) for b in R["buckets"]],
        "todo": {"n": len(todo), "stores": [{"name": g["key"], "n": g["n"]} for g in _group(todo, lambda o: o["store"])]},
        # reversed: sold in the same millisecond, Node shows the later row first
        "list": [{"name": pname(pkey(o)), "wood": o["wood"], "day": o["day"], "kr": o["amount"]}
                 for o in sorted(reversed(L), key=lambda o: o["created"], reverse=True)] if few else None,
        "top": None if few else {"wood": _top(_group(L, lambda o: o["wood"]), lambda k: k or "Okänt"),
                                 "product": _top(_group(L, pkey), pname), "category": _top(_group(L, lambda o: o["category"]))},
        "oldest": sorted(map(old, dated), key=lambda p: (-p["days"], p["id"]))[:5], "undated": len(for_sale) - len(dated),
        "waits": sorted(waits, key=lambda w: (-w["n"], w["id"]))[:5],
        "typical": None if few else {"median": _median(o["amount"] for o in L), "mean": _div(total, len(L))},
        "time": None if len(waited) < FEW else _median(waited),
        "share": {"sold": len(year), "of": len(year) + sum(p["stock"] for p in for_sale)},
        "cities": _top(_group(L, lambda o: o["city"]), lambda k: k or "Okänd ort"),
        "stores": _lines(_group(L, lambda o: o["store"])),
        "codes": _lines(_group(codes, lambda o: "Välkomstkoder" if PERSONAL.fullmatch(o["discount_code"] or "") else o["discount_code"])),
        "repeat": {"n": sum(times[m] > 1 for m in buyers), "of": len(buyers)},
        "news": {"active": len(active), "fresh": sum(1 for s in active if s["confirmed"] and within(R, _day(s["confirmed"])))},
        "cancelled": {"n": len(gone), "kr": sum(o["whole"] for o in gone)},
    }


# What a column holds when the item lacks it, as the SQL defaults did.
ORDER = {"kind": "", "test": 0, "paid": 0, "status": "", "created": "", "amount": None, "product_id": None, "product_name": "",
         "wood": "", "category": "", "store": "", "city": "", "email": "", "discount": 0, "discount_code": "", "refunded": 0}
PRODUCT = {"id": 0, "name": "", "price": None, "stock": 0, "published": 0, "buy_online": 0, "created": ""}
SUB = {"status": "", "confirmed": None}


def _pick(rows, columns: dict) -> list[dict]:
    return [{k: d if r.get(k) is None else r[k] for k, d in columns.items()} for r in rows]


def report(x, period: str) -> dict:
    """Reads only the columns that are needed. Emails are used for counting and never leave stats()."""
    products = _pick(x.rows("PRODUCT"), PRODUCT)
    ids, waits = {p["id"] for p in products}, {}
    for w in x.rows("WAIT"):
        if w["product_id"] in ids:  # deleting a product and its waits is not one step here, so skip leftovers
            waits[w["product_id"]] = waits.get(w["product_id"], 0) + 1
    return stats({"orders": _pick(x.rows("ORDER"), ORDER), "products": products,
                  "waits": [{"product_id": i, "n": n} for i, n in waits.items()],
                  "subscribers": _pick(x.rows("SUB"), SUB)}, period, x.now())

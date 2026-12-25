"""Fills an empty table from seed.json and makes the link for the first account. Safe to repeat."""
import json
from pathlib import Path
from secrets import token_urlsafe

from slab import js, store, vault

FILE = Path(__file__).resolve().parent.parent / "seed.json"
MANY = 100  # the most writes one transaction can hold

# Columns that seed.json leaves out
DEFAULTS = {
    "PRODUCT": {"wood": "", "size": "", "fit": "", "descr": "", "price": None, "price_text": "", "price_note": "", "sort": 0, "specs": "[]", "images": "[]", "version": 1, "soon": 0, "soon_text": "Kommer snart igen", "created": ""},
    "PRICE": {"dim": "", "amount": None, "version": 1},
    "STORE": {"booking": 0, "version": 1},
    "POST": {"images": "[]", "version": 1},
}
TEMPLATES = [("bookmatch-ek", "Bookmatchade plankor"), ("trissa-i-alm", "Trissa"), ("soffbord-europeisk-valnot", "Soffbord"), ("bordsskiva-amerikansk-valnot", "Bordsskiva")]
TEMPLATE = ["name", "category", "wood", "size", "fit", "descr", "price", "price_text", "price_note", "buy_online"]


def _ops(seed: dict) -> list[store.Op]:
    rows = {kind: [DEFAULTS[kind] | {k: js.dumps(v) if isinstance(v, (list, dict)) else v for k, v in r.items()} | {"id": i} for i, r in enumerate(seed[name], 1)]
            for kind, name in [("PRODUCT", "products"), ("PRICE", "prices"), ("STORE", "stores"), ("POST", "posts")]}
    woods = sorted({p["wood"] for p in rows["PRODUCT"] if p["wood"]} | {p["species"] for p in rows["PRICE"]}, key=str.encode)
    by_slug = {p["slug"]: p for p in rows["PRODUCT"]}
    found = [(name, by_slug[slug]) for slug, name in TEMPLATES if slug in by_slug]
    rows["WOOD"] = [{"id": i, "name": n} for i, n in enumerate(woods, 1)]
    rows["TEMPLATE"] = [{"id": i, "name": n, "data": js.dumps({k: p[k] for k in TEMPLATE} | {"specs": json.loads(p["specs"])})} for i, (n, p) in enumerate(found, 1)]
    # The counters come first, so nothing made meanwhile can get a number that belongs to the seed.
    ops = [store.put("SEQ", kind.lower(), {"n": len(r)}) for kind, r in rows.items()]
    ops += [store.put(kind, r["name"].lower() if kind == "WOOD" else store.key(r["id"]), r) for kind in rows for r in rows[kind]]
    ops += [store.put("SLUG#" + p["slug"], "-", {"id": p["id"]}) for p in rows["PRODUCT"]]
    text = {"notice": "", "special_title": "", "special_text": "", "special_rows": ""}
    ops += [store.put("SETTING", s["name"], s) for s in (
        {"name": "texts"} | text | {k: v for k, v in seed["settings"].items() if k in text},
        {"name": "welcome", "on": 1, "kind": "percent", "value": 10, "daily": 400},
        {"name": "stripe", "key": "", "mode": "", "last4": "", "hook_id": "", "hook_secret": "", "closed": 0, "steps": "[]", "rev": 0, "lock_until": 0, "lock_id": ""},
    )]
    return ops + [store.put("SETUP", "-", {"done": 0, "code_sha": ""})]


def _fill(x) -> bool:
    if x.store.get("META", "seed"):
        return False
    ops = _ops(json.loads(FILE.read_text("utf-8")))
    for i in range(0, len(ops), MANY):
        part = ops[i:i + MANY]
        # Only what is missing, also after a first try that stopped halfway
        x.store.tx(lambda: ([op for op in part if x.store.get(op.pk, op.sk) is None], None))
    return x.store.write(store.put("META", "seed", {"done": 1}))


def _link(x, new_link: bool) -> bool:
    s = x.store.get("SETUP")
    if x.cfg.local or not s or s["done"] or not (new_link or not s["code_sha"]):
        return False
    code = token_urlsafe(24)
    sha = vault.sha(code)
    if not x.store.write(store.update("SETUP", "-", "SET #code_sha = :sha", "#done = :zero AND #code_sha = :old", sha=sha, zero=0, old=s["code_sha"])):
        return False  # the account was made, or another run was faster
    try:
        x.files.save_setup(f"{x.cfg.admin_url}/#/start/{code}")
    except BaseException:  # nobody has seen this link: forget it, so the next run makes a new one
        x.store.write(store.update("SETUP", "-", "SET #code_sha = :none", "#code_sha = :sha", none="", sha=sha))
        raise
    return True


def init(x, new_link: bool) -> dict:
    """seeded: the data was put in now. setup: a new link was saved now. The link itself is never returned."""
    if not x.cfg.local:
        x.vault.create_master()
    result = {"seeded": _fill(x), "setup": _link(x, new_link)}
    x.forget()
    return result

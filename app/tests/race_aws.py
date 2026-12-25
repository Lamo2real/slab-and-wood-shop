"""The race on real DynamoDB: thirty customers, one plank, one-use code. Not a unit test: it costs a little and needs AWS.

Run from app/ with rights to slabwood-race-* tables only:  python tests/race_aws.py
It makes a new temporary table and always deletes it. It never touches another table."""
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_hex

import boto3
from botocore.config import Config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from slab import js, market, orders  # noqa: E402
from slab.conf import Ctx, load  # noqa: E402
from slab.store import Busy, Store, key, put  # noqa: E402

N = 30
PLANK = {"id": 1, "slug": "plank", "name": "Plank", "category": "bordsplankor", "wood": "Ek", "price": 1000, "stock": 1,
         "published": 1, "buy_online": 1, "version": 1}
CODE = {"id": 1, "code": "EN-GANG", "kind": "percent", "value": 10, "starts": "2020-01-01", "ends": None, "max_uses": 1,
        "used": 0, "first_order": 0, "active": 1, "subscriber_id": None, "version": 1}
STRIPE = {"name": "stripe", "key": "x", "mode": "live", "rev": 1, "lock_until": 0, "lock_id": "", "closed": 0}


def now() -> int:
    return time.time_ns() // 1_000_000


def together(fn) -> list:
    """All customers press the button at the same moment."""
    gate = threading.Barrier(N)

    def one(i):
        gate.wait(30)
        try:
            return fn(i)
        except Busy as e:  # allowed: that customer is asked to try again. It must never mean two winners.
            return type(e).__name__.lower()
    with ThreadPoolExecutor(N) as pool:
        return list(pool.map(one, range(N)))


def race(client, table: str) -> None:
    """Raises AssertionError if anything is sold, used or given back more than once."""
    store = Store(client, table, now)

    def ctx() -> Ctx:
        return Ctx(cfg=load({}), store=store, vault=None, files=None, smtp=lambda: None, kick=lambda: None, now=now,
                   deadline=time.monotonic() + 60)

    def expect(name, got, want):
        print(f"{'OK ' if got == want else 'BAD'} {name}: {got}", flush=True)
        assert got == want, name

    def buy(plank, code):
        q = market.quote(ctx(), plank, code)
        d, ids = q.get("d") or {}, [store.next_id("order") for _ in range(N)]

        def one(i):
            id = ids[i]
            o = {"id": id, "ref": f"NS-{id:08X}", "kind": "order", "created": js.iso(now()), "product_id": plank["id"],
                 "product_name": plank["name"], "amount": q["total"], "discount": q["off"], "discount_id": d.get("id"),
                 "dpk": d.get("dpk", ""), "name": "Prov", "email": f"prov{i}@example.test", "status": orders.WAITING, "test": 0}
            return orders.reserve(ctx(), o, plank, code, 1)
        got = Counter(together(one))
        print("   ", dict(got), flush=True)
        return got

    def state(plank):
        return store.get("PRODUCT", key(plank["id"]))["stock"], len(orders.pending(ctx()))

    many = {**PLANK, "id": 2, "slug": "plankor", "stock": N}
    for op in (put("PRODUCT", key(1), PLANK), put("PRODUCT", key(2), many), put("SETTING", "stripe", STRIPE),
               put("DISCOUNT", key(1), CODE), put("CODE#EN-GANG", "-", {"id": 1, "dpk": "DISCOUNT"})):
        store.write(op)

    got = buy(PLANK, "")
    expect("one plank is sold once", (got["ok"], got["changed"] + got["locked"], *state(PLANK)), (1, 0, 0, 1))
    waiting = orders.by_id(ctx(), orders.pending(ctx())[0]["id"])
    together(lambda i: orders.release(ctx(), waiting)["status"])
    expect("a cancelled plank comes back once", state(PLANK), (1, 0))

    got = buy(many, "EN-GANG")
    expect("a one-use code is used once", (got["ok"], got["sold"] + got["locked"], *state(many)), (1, 0, N - 1, 1))
    expect("the code is counted once", store.get("DISCOUNT", key(1))["used"], 1)


def main() -> None:
    # One connection per customer, otherwise they would wait for each other here and there would be no race.
    client = boto3.client("dynamodb", region_name="eu-north-1", config=Config(
        max_pool_connections=N, retries={"mode": "standard", "total_max_attempts": 4}, connect_timeout=2, read_timeout=5))
    table = "slabwood-race-" + token_hex(4)
    print("Table", table, flush=True)
    try:
        client.create_table(
            TableName=table, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("pk", "sk")],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}])
        client.get_waiter("table_exists").wait(TableName=table, WaiterConfig={"Delay": 2, "MaxAttempts": 60})
        race(client, table)
    finally:
        for _ in range(30):  # a table that is still being made cannot be deleted yet
            try:
                client.delete_table(TableName=table)
                break
            except client.exceptions.ResourceInUseException:
                time.sleep(2)
            except client.exceptions.ResourceNotFoundException:
                break


if __name__ == "__main__":
    main()

"""Sale prices: rules, the 30-day history and the admin route, on the real Store with a pretend DynamoDB."""
import os
import sys
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

from slab import sale  # noqa: E402
from slab.check import Bad  # noqa: E402
from slab.store import Store, key, put, update  # noqa: E402

DAY = 86_400_000


def ms(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp() * 1000)


class X:
    """The parts of Ctx that sale.py uses."""
    def __init__(self, client):
        self.t, self.memo = ms("2026-05-20T10:00:00+00:00"), {}
        self.now = lambda: self.t
        self.store = Store(client, "t", self.now)

    def rows(self, pk):
        if pk not in self.memo:
            self.memo[pk] = self.store.query(pk)
        return self.memo[pk]

    def forget(self):
        self.memo.clear()


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):  # one client for the class, because making it is the slow part
        env = unittest.mock.patch.dict(os.environ, {k: "x" for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")})
        env.start()
        cls.addClassCleanup(env.stop)
        os.environ.pop("AWS_PROFILE", None)
        aws = mock_aws()
        aws.start()
        cls.addClassCleanup(aws.stop)
        cls.client = boto3.client("dynamodb", region_name="eu-north-1")

    def setUp(self):
        self.client.create_table(TableName="t", BillingMode="PAY_PER_REQUEST",
                                 KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                                 AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("pk", "sk")])
        self.addCleanup(self.client.delete_table, TableName="t")
        self.x = X(self.client)
        for i, (name, price, online) in enumerate((("Valnöt", 11900, 1), ("Soffbord", 9000, 1), ("Ekplankor", 5000, 0)), 1):
            self.product(i, name, price, online)
        sale.track(self.x)

    def product(self, i, name, price, online=1, published=1):
        self.x.store.write(put("PRODUCT", key(i), {"id": i, "slug": f"p{i}", "name": name, "price": price,
                                                   "buy_online": online, "published": published, "version": 1}))
        self.x.store.write(put(f"SLUG#p{i}", "-", {"id": i}))
        self.x.forget()

    def reprice(self, i, price):
        self.x.store.write(update("PRODUCT", key(i), "SET #price = :p", p=price))
        sale.track(self.x)

    def make(self, **b):
        return sale.manage(self.x, "POST", 0, {"products": [1], "kind": "price", "value": 10900, "active": 1, **b})["id"]

    def put(self, i, **b):
        row = next(s for s in self.sales() if s["id"] == i)
        return sale.manage(self.x, "PUT", i, {**row, **b})

    def drop(self, i):
        self.assertEqual(sale.manage(self.x, "DELETE", i, {}), {})

    def sales(self):
        return sale.manage(self.x, "GET", 0, {})

    def p(self, i):
        return self.x.store.get("PRODUCT", key(i))

    def offer(self, i=1):
        return sale.offer(self.x, self.p(i))

    def price(self, i=1):
        return sale.cost(self.x, self.p(i))["price"]

    def log(self, i=1):
        return [(r["n"], r["price"], r["rea"]) for r in self.x.store.query("PRICELOG") if r["product_id"] == i]

    def bad(self, text, http=400, **b):
        with self.assertRaises(Bad) as e:
            self.make(**b)
        self.assertEqual((str(e.exception.message), e.exception.http), (text, http))


class Rules(Case):
    def test_refused(self):
        one = "Ett nytt pris kan bara gälla en produkt. Välj procent eller kronor för flera."
        for text, b in (
            ("Välj minst en produkt", {"products": []}), ("Välj minst en produkt", {"products": [99999]}),
            ("Välj minst en produkt", {"products": "1"}), ("Välj minst en produkt", {"products": [3]}),
            ("Välj minst en produkt", {"products": ["x", None, 1.5]}),
            ("Reapriset måste vara lägre än 11\u00a0900 kr", {"value": 11900}),
            ("Skriv det nya priset", {"value": 0}), ("Rabatten är för stor för Valnöt", {"value": 2}),
            ("Reapriset måste vara ett heltal, 0 eller mer", {"value": "1,5"}),
            (one, {"products": [1, 2]}), (one, {"everything": 1}),
            ("Rabatten kan vara högst 90 %", {"kind": "percent", "value": 95}),
            ("Välj hur stor rabatten är", {"kind": "percent", "value": 0}),
            ("Rabatten är för stor för Valnöt", {"kind": "amount", "value": 11900}),
            ("Rabatten är för stor, inget pris sänks", {"everything": 1, "kind": "amount", "value": 900000}),
            ("Slutdatum måste vara efter startdatum", {"ends": "2020-01-01"}),
            ("Slutdatum har redan passerat", {"starts": "2020-01-01", "ends": "2020-02-01"}),
            ("Startdatum är inget giltigt datum", {"starts": "2026-02-31"}),
            ("Startdatum är inget giltigt datum", {"starts": "2026-01-01\n"}),
            ("Slutdatum är inget giltigt datum", {"ends": "20270101"}),
        ):
            with self.subTest(b):
                self.bad(text, **b)
        self.assertEqual(self.sales(), [])

    def test_off_future_and_past_do_nothing(self):
        self.make(active=0)
        self.make(starts="2090-01-01")
        self.make(starts="2020-01-01", ends="2020-02-01", active=0)
        self.assertEqual(self.offer(), {"price": 11900, "off": 0, "ends": None, "id": None, "covers": 0, "low": None, "was": None})
        self.assertEqual(self.log(), [(1, 11900, 0)])

    def test_one_product(self):
        i = self.make(products=["1", 1], ends="2026-06-01")
        self.assertEqual(self.offer(), {"price": 10900, "off": 1000, "ends": "2026-06-01", "id": i, "covers": 1,
                                        "low": 11900, "was": 11900})
        self.assertEqual(self.sales(), [{"id": i, "everything": 0, "products": [1], "kind": "price", "value": 10900,
                                         "starts": "2026-05-20", "ends": "2026-06-01", "active": 1, "version": 1}])
        self.assertEqual(list(self.sales()[0]), "id everything products kind value starts ends active version".split())

    def test_lowest_of_several_and_not_sold_online(self):
        one, every = self.make(), self.make(everything=1, kind="percent", value=10)
        self.assertEqual(sale.cost(self.x, self.p(1))["price"], 10710)  # 10 % is lower than 10 900 here
        self.put(one, value=10000)
        self.assertEqual((self.offer()["id"], self.price(), self.price(2)), (one, 10000, 8100))
        self.assertEqual(self.offer(2)["covers"], 0)
        self.assertIsNone(self.offer(3)["id"])
        self.assertEqual([s["id"] for s in self.sales()], [every, one])  # newest first
        self.assertEqual(self.sales()[0]["products"], [])

    def test_percent_rounds_the_cut_down_and_three_kronor_is_the_floor(self):
        self.reprice(1, 995)
        self.make(kind="percent", value=15)
        self.assertEqual(self.price(), 846)  # 149.25 becomes 149
        self.make(everything=1, kind="amount", value=8997)
        self.assertEqual((self.price(), self.price(2)), (846, 3))

    def test_sales_given_by_the_caller_win_over_remembered_ones(self):
        p = self.p(1)
        self.assertEqual(sale.cost(self.x, p)["price"], 11900)  # remembers "no sales"
        self.x.store.write(put("SALE", key(7), {"id": 7, "everything": 1, "products": "[]", "kind": "amount",
                                                "value": 100, "starts": "2026-05-20", "ends": "2026-05-20", "active": 1, "version": 1}))
        self.assertEqual(sale.cost(self.x, p)["price"], 11900)
        rows = self.x.store.query("SALE")
        self.assertEqual(sale.cost(self.x, p, rows)["price"], 11800)
        self.assertEqual(sale.cost(self.x, p, [])["price"], 11900)
        self.x.t += DAY  # the dates of given rows are checked too
        self.assertEqual(sale.cost(self.x, p, rows)["price"], 11900)


class Editing(Case):
    def test_version_and_missing(self):
        i = self.make(everything=1, kind="percent", value=10)
        old = self.sales()[0]
        self.assertEqual(sale.manage(self.x, "PUT", i, {**old, "value": 20}), {"id": i})
        self.assertEqual((self.price(2), self.sales()[0]["version"]), (7200, 2))
        for method, id, b, text, http in (
            ("PUT", i, {**old, "value": 30}, "Någon annan har ändrat detta. Ladda om och försök igen.", 409),
            ("PUT", 99, old, "Finns inte längre", 404), ("DELETE", 99, {}, "Finns inte längre", 404),
            ("PATCH", 99, {}, "Finns inte längre", 404), ("PATCH", i, {}, "Går inte", 405),
        ):
            with self.subTest(method=method, id=id), self.assertRaises(Bad) as e:
                sale.manage(self.x, method, id, b)
            self.assertEqual((e.exception.message, e.exception.http), (text, http))
        self.drop(i)
        self.assertEqual((self.price(2), self.sales()), (9000, []))

    def test_can_always_be_switched_off(self):
        i = self.make()
        self.reprice(1, 10500)
        with self.assertRaises(Bad):
            self.put(i)
        self.put(i, active=0)
        self.assertEqual(self.sales()[0]["active"], 0)

    def test_deleted_product_leaves_every_sale(self):
        self.product(4, "Rea-arv", 13900)
        sale.track(self.x)
        self.make(products=[4, 2], kind="percent", value=10)
        self.make(products=[4], value=900)
        every = self.make(everything=1, kind="percent", value=5)
        self.assertEqual(self.log(4), [(1, 13900, 0), (2, 12510, 1), (3, 900, 1)])
        sale.remove_product(self.x, 4)
        rows = self.sales()
        self.assertEqual([(s["id"], s["products"], s["version"]) for s in rows], [(every, [], 1), (1, [2], 2)])
        self.assertEqual((self.p(4), self.x.store.get("SLUG#p4"), self.log(4)), (None, None, []))
        self.assertEqual(len(self.log(2)), 2)  # the others keep their history
        sale.remove_product(self.x, 4)  # safe to repeat


class History(Case):
    def test_thirty_day_rule(self):
        self.drop(self.make())
        i = self.make(value=11000)  # just sold for 10 900, so this is no reduction to show
        self.assertEqual((self.offer()["price"], self.offer()["low"], self.offer()["was"]), (11000, 10900, None))
        self.drop(i)
        i = self.make(value=9000)
        self.assertEqual(self.offer()["was"], 10900)
        self.drop(i)
        self.x.t += 31 * DAY  # by now only the ordinary price counts
        self.make(value=8000)
        self.assertEqual(self.offer()["was"], 11900)

    def test_a_deeper_cut_is_the_same_reduction(self):
        i = self.make()
        self.x.t += 40 * DAY
        self.put(i, value=9900)
        self.assertEqual(self.offer()["was"], 11900)
        self.put(i, value=10500)  # a higher sale price begins a new one
        self.assertEqual((self.offer()["low"], self.offer()["was"]), (9900, None))

    def test_midnight_in_sweden(self):
        self.make(starts="2026-05-21", ends="2026-05-21")
        self.x.t = ms("2026-05-20T21:59:59+00:00")
        sale.fresh(self.x)
        self.assertEqual((self.price(), len(self.log())), (11900, 1))
        self.x.t += 1000
        # the shop shows the sale at once, before the worker has written the log, and writes nothing itself
        self.x.forget()
        self.assertEqual((self.offer()["price"], self.offer()["was"], len(self.log())), (10900, 11900, 1))
        sale.fresh(self.x)
        self.assertEqual((self.offer()["was"], self.log()), (11900, [(1, 11900, 0), (2, 10900, 1)]))
        sale.fresh(self.x)
        self.assertEqual(len(self.log()), 2)
        self.x.t += DAY
        self.x.forget()
        self.assertEqual((self.offer()["price"], self.offer()["was"]), (11900, None))
        sale.fresh(self.x)
        self.assertEqual(self.log()[-1], (3, 11900, 0))
        self.assertEqual(self.x.store.get("META", "prices"), {"day": "2026-05-22"})

    def test_first_sale_before_the_first_tick_still_knows_the_ordinary_price(self):
        self.x.store.purge([("PRICELOG", f"{key(i)}#{key(1)}") for i in (1, 2)] + [("META", "prices")])
        self.x.forget()
        self.make()
        self.assertEqual((self.log(), self.offer()["was"]), ([(1, 11900, 0), (2, 10900, 1)], 11900))

    def test_a_failed_log_does_not_fail_the_save_and_the_next_tick_repairs_it(self):
        with unittest.mock.patch.object(sale, "track", side_effect=OSError), unittest.mock.patch.object(sale, "log") as log:
            self.make()
        self.assertEqual((log.call_count, len(self.sales()), self.log()), (1, 1, [(1, 11900, 0)]))
        self.assertEqual(self.offer()["was"], 11900)
        sale.fresh(self.x)
        self.assertEqual(self.log(), [(1, 11900, 0), (2, 10900, 1)])

    def test_only_what_a_customer_can_buy_is_logged(self):
        self.product(4, "Dold", 700, published=0)
        sale.track(self.x)
        self.assertEqual((self.log(3), self.log(4)), ([], []))
        self.make(everything=1, kind="percent", value=10)
        self.assertEqual((self.offer(4)["price"], self.offer(4)["was"]), (630, None))

    def test_two_runs_at_once_never_leave_an_old_price_last(self):
        """Another run saves a new price and logs it between this run's read of the log and its write."""
        store, real, state = self.x.store, self.x.store.query, {"n": 0}
        self.x.store.write(update("PRODUCT", key(1), "SET #price = :p", p=12000))

        def query(pk, **k):
            rows = real(pk, **k)
            if pk == "PRODUCT" and not state["n"]:
                state["n"] = 1
                self.reprice(1, 13000)
            return rows
        store.query = query
        sale.track(self.x)
        self.assertEqual(self.log(), [(1, 11900, 0), (2, 13000, 0)])


if __name__ == "__main__":
    unittest.main()

"""Statistics: numbers with known answers. The expected values are the ones of app.test.js."""
import json
import unittest
from itertools import count
from types import SimpleNamespace

from slab.stats import report, rng, stats, valid

NOW = "2026-05-20T10:00:00Z"
nr = count(1)


def order(day, amount, **x):
    n = next(nr)
    return {"kind": "order", "test": 0, "paid": 1, "status": "Hämtad", "created": day if len(day) > 10 else day + "T10:00:00.000Z",
            "amount": amount, "product_id": n + 100, "product_name": f"P{n}", "wood": "Ek", "category": "bordsplankor",
            "store": "Stockholm", "city": "", "email": "", "discount": 0, "discount_code": "", **x}


def prod(id, **x):
    return {"id": id, "name": f"Vara {id}", "price": 1000, "stock": 1, "published": 1, "buy_online": 1, "created": "", **x}


def st(period="3m", now=NOW, **o):
    return stats({"orders": [], "products": [], "waits": [], "subscribers": [], **o}, period, now)


class Stats(unittest.TestCase):
    maxDiff = None

    def test_empty_shop(self):
        for p, bars in (("", 31), ("3m", 13), ("12m", 12)):
            s = st(p)
            self.assertEqual([s["any"], s["total"], s["n"], s["net"], s["before"], s["last"], s["typical"], s["time"], s["share"]["of"], s["repeat"]["of"]],
                             [False, 0, 0, 0, None, "", None, None, 0, 0])
            self.assertEqual(len(s["bars"]), bars)
            json.dumps(s, allow_nan=False)

    def test_key_order(self):
        self.assertEqual(list(st()), "period today from to any first last total net n before bars todo list top oldest undated waits typical time share cities stores codes repeat news cancelled".split())

    def test_only_real_paid_uncancelled_orders_count_after_discount(self):
        s = st(orders=[order("2026-05-19", 10000), order("2026-05-18", 8500, discount=1500, discount_code="HOST15"),
                       order("2026-05-18", 900, discount=100, discount_code="HEJ-ABCDEFGH"), order("2026-05-17", 1800, discount=200, discount_code="HEJ-ZZZZ2222"),
                       order("2026-05-19", 7000, status="Avbruten"), order("2026-05-19", 500, status="Avbruten", paid=0), order("2026-05-19", 3000, test=1),
                       order("2026-05-19", 4000, paid=0, status="Väntar på betalning"), order("2026-05-19", None, kind="question", paid=0)])
        self.assertEqual([s["total"], s["net"], s["n"], s["cancelled"]], [21200, 16960, 4, {"n": 1, "kr": 7000}])
        self.assertEqual(sum(b["kr"] for b in s["bars"]), s["total"])
        self.assertEqual(len(s["list"]), 4)
        self.assertIsNone(s["top"])
        # personal codes are never shown
        self.assertEqual(s["codes"], [{"name": "Välkomstkoder", "n": 2, "kr": 300}, {"name": "HOST15", "n": 1, "kr": 1500}])

    def test_towns(self):
        s = st(orders=[order("2026-05-19", 100 + i, city=c) for i, c in enumerate(["Lund", "", "Umeå", "Lund", "", "", "A", "B", "C"])]
               + [order("2026-05-19", 9, city="Kiruna", test=1), order("2026-05-19", 9, city="Kiruna", status="Avbruten"), order("2020-05-19", 9, city="Kiruna")])["cities"]
        self.assertEqual([(r["name"], r["n"]) for r in s["rows"]], [("Lund", 2), ("C", 1), ("B", 1), ("A", 1), ("Umeå", 1)])
        self.assertEqual(s["rest"], {"n": 3, "kr": 310})  # unknown comes last, also when it is the largest

    def test_months_follow_swedish_time(self):
        def n(t, period):
            return st(period, orders=[order(t, 100)])["n"]
        self.assertEqual([n("2026-01-31T22:59:59Z", "2026-01"), n("2026-01-31T23:00:00Z", "2026-01"), n("2026-01-31T23:00:00Z", "2026-02")], [1, 0, 1])  # winter
        self.assertEqual([n("2026-04-30T21:59:59Z", "2026-04"), n("2026-04-30T22:00:00Z", "2026-04"), n("2026-04-30T22:00:00Z", "2026-05")], [1, 0, 1])  # summer
        self.assertEqual([n("2025-12-31T23:30:00Z", "2025-12"), n("2025-12-31T23:30:00Z", "2026-01")], [0, 1])
        self.assertEqual(st("", "2026-07-31T21:59:00Z")["period"], "2026-07")
        self.assertEqual(st("", "2026-07-31T22:00:00Z")["period"], "2026-08")  # the page itself turns to the new month at midnight in Sweden
        mar = st("2026-03", orders=[order("2026-03-28T23:30:00Z", 5), order("2026-03-29T21:30:00Z", 7), order("2026-03-29T22:30:00Z", 9)])["bars"]
        self.assertEqual([len(mar), mar[28]["kr"], mar[29]["kr"]], [31, 12, 9])  # the clocks change on 29 March

    def test_running_and_finished_month(self):
        def b(p, today):
            r = rng(p, today)
            return [r["from"], r["to"], r["before"]["from"], r["before"]["to"]]
        self.assertEqual(b("2026-05", "2026-05-20"), ["2026-05-01", "2026-05-20", "2026-04-01", "2026-04-20"])
        self.assertEqual(b("2026-04", "2026-05-20"), ["2026-04-01", "2026-04-30", "2026-03-01", "2026-03-31"])
        self.assertEqual(b("2026-03", "2026-03-31"), ["2026-03-01", "2026-03-31", "2026-02-01", "2026-02-28"])
        self.assertEqual(b("2028-03", "2028-03-30")[2:], ["2028-02-01", "2028-02-29"])
        self.assertEqual(b("2026-01", "2026-01-01"), ["2026-01-01", "2026-01-01", "2025-12-01", "2025-12-01"])
        o = [order("2026-05-20", 1), order("2026-05-01", 20), order("2026-04-20", 300), order("2026-04-21", 4000), order("2026-04-01", 50000),
             order("2026-03-31", 600000), order("2026-02-02", 9)]
        may, apr = st("", orders=o), st("2026-04", orders=o)
        self.assertEqual([may["period"], may["total"], may["n"], may["before"]["total"], may["before"]["n"], may["first"]], ["2026-05", 21, 2, 50300, 2, "2026-02-02"])
        self.assertEqual([apr["total"], apr["n"], apr["before"]["total"], apr["bars"][20]["kr"]], [54300, 3, 600000, 4000])
        for s in (may, apr, st("3m", orders=o), st("12m", orders=o)):
            self.assertEqual(sum(x["kr"] for x in s["bars"]), s["total"])
        self.assertEqual(len(may["bars"]), 31)
        self.assertIsNone(st("", orders=o[:3])["before"])

    def test_only_months_that_exist(self):
        for p in ("2026-05", "2025-12", "3m", "12m"):
            self.assertTrue(valid(p, "2026-05-20"), p)
        for p in ("2026-06", "2026-13", "2026-00", "2026-5", "4v", "1999-01", "2026-05-01", "x", "2026-05\n", "3m;", "20٢٦-05"):
            self.assertFalse(valid(p, "2026-05-20"), p)

    def test_3_and_12_months(self):
        r = rng("3m", "2026-05-20")
        self.assertEqual([r["from"], r["before"]["from"], r["before"]["to"], r["buckets"][-1]["from"]], ["2026-02-19", "2025-11-20", "2026-02-18", "2026-05-14"])
        r = rng("12m", "2026-05-20")
        self.assertEqual([r["from"], r["before"]["from"], r["before"]["to"]], ["2025-06-01", "2024-06-01", "2025-05-20"])
        self.assertEqual(r["buckets"][8], {"from": "2026-02-01", "to": "2026-02-28"})
        self.assertEqual(r["buckets"][11], {"from": "2026-05-01", "to": "2026-05-20"})
        self.assertEqual(rng("12m", "2028-02-29")["before"]["to"], "2027-02-28")
        edge = [order("2026-02-19", 1), order("2026-02-18", 20), order("2025-11-20", 300)]
        s = st(orders=edge)
        self.assertEqual(s["total"], 1)
        self.assertEqual(s["before"], {"from": "2025-11-20", "to": "2026-02-18", "total": 320, "n": 2})
        self.assertIsNone(st(orders=edge[:2])["before"])
        s = st(orders=[order("2025-09-04", 5)])
        self.assertEqual([s["any"], s["n"], s["last"]], [True, 0, "2025-09-04"])

    def test_best_sellers_renamed_deleted_medians(self):
        d, plain = "2026-05-10", {"product_id": 3, "wood": "", "category": ""}
        o = [order(d, 1000, product_id=1, product_name="Gammalt namn"), order(d, 1000, product_id=1, product_name="Vara 1"),
             order(d, 5000, product_id=2, product_name="Borttagen före"), order("2026-05-12", 5000, product_id=2, product_name="Borttagen"),
             order(d, 9000, **plain), order(d, 9000, **plain), order(d, 9000, **plain),
             order(d, 2000, product_id=4, wood="Alm", category="mobler", store="Halmstad", status="Ny")]
        s = st(orders=o, products=[prod(1, created="2026-05-01T10:00:00Z"), prod(3, stock=0, created="2026-04-30T10:00:00Z"),
                                   prod(5, stock=3, created="2026-04-20T10:00:00Z"), prod(6), prod(7, published=0, created=d), prod(8, buy_online=0, created=d)])
        self.assertEqual(s["top"]["wood"]["rows"], [{"name": "Ek", "n": 4, "kr": 12000}, {"name": "Alm", "n": 1, "kr": 2000}, {"name": "Okänt", "n": 3, "kr": 27000}])
        self.assertEqual(s["top"]["product"]["rows"], [{"name": "Vara 3", "n": 3, "kr": 27000}, {"name": "Borttagen", "n": 2, "kr": 10000},
                                                       {"name": "Vara 1", "n": 2, "kr": 2000}, {"name": o[-1]["product_name"], "n": 1, "kr": 2000}])
        self.assertEqual(s["typical"], {"median": 5000, "mean": 5125})
        self.assertEqual(s["time"], 10)  # 9, 9, 10, 10, 10
        self.assertEqual([[p["id"], p["days"]] for p in s["oldest"]], [[5, 30], [1, 19]])
        self.assertEqual([s["undated"], s["share"]], [1, {"sold": 8, "of": 13}])
        self.assertEqual(s["todo"], {"n": 1, "stores": [{"name": "Halmstad", "n": 1}]})
        self.assertEqual(s["stores"][1], {"name": "Halmstad", "n": 1, "kr": 2000})
        many = st(orders=[order(d, 100 + i, wood=f"T{i}") for i in range(7)])["top"]["wood"]
        self.assertEqual([len(many["rows"]), many["rows"][0]["name"], many["rest"]], [5, "T6", {"n": 2, "kr": 201}])

    def test_halves_round_up_and_full_ties_as_in_node(self):
        s = st(orders=[order("2026-05-10", a, wood=f"T{i}") for i, a in enumerate((1, 1, 2, 3, 4, 4))])
        self.assertEqual(s["typical"], {"median": 3, "mean": 3})  # both are 2.5
        self.assertEqual([r["name"] for r in s["top"]["wood"]["rows"]], ["T5", "T4", "T3", "T2", "T1"])

    def test_customers_newsletter_waiting_list(self):
        s = st(orders=[order("2025-01-10", 1, email="A@example.test"), order("2026-05-10", 1, email="a@example.test "), order("2026-05-10", 1, email="b@example.test"),
                       order("2026-05-10", 1), order("2026-05-11", 1), order("2026-05-11", 1, email="b@example.test", status="Avbruten")],
               products=[prod(1), prod(2)], waits=[{"product_id": 1, "n": 1}, {"product_id": 2, "n": 4}],
               subscribers=[{"status": "active", "confirmed": "2026-05-01T10:00:00Z"}, {"status": "active", "confirmed": "2025-05-01T10:00:00Z"},
                            {"status": "left", "confirmed": "2026-05-01T10:00:00Z"}, {"status": "pending", "confirmed": None}])
        self.assertEqual([s["repeat"], s["news"]], [{"n": 1, "of": 2}, {"active": 2, "fresh": 1}])
        self.assertEqual([[w["name"], w["n"]] for w in s["waits"]], [["Vara 2", 4], ["Vara 1", 1]])
        self.assertNotIn("@", json.dumps(s))


class Report(unittest.TestCase):
    def test_reads_each_partition_once_and_hides_customers(self):
        sparse = {"id": 3, "kind": "order", "created": "2026-05-12T10:00:00.000Z", "paid": 1, "status": "Ny", "amount": 50, "product_name": "Gammal"}
        rows = {"ORDER": [{**order("2026-05-19", 700, email="a@example.test", product_id=1), "id": 1, "name": "Hemlig Kund", "phone": "070", "hidden": 1}, sparse,
                          {"id": 4, "kind": "question", "created": "2026-05-12T10:00:00.000Z", "status": "Ny", "test": 0, "email": "q@example.test"}],
                "PRODUCT": [prod(1), prod(2, price=None)],
                "WAIT": [{"product_id": i, "email": f"{n}@example.test"} for n, i in enumerate((1, 2, 2, 9))],  # 9 has been deleted
                "SUB": [{"id": 1, "email": "s@example.test", "status": "active", "confirmed": "2026-05-02T10:00:00.000Z"}, {"id": 2, "status": "pending"}]}
        read = []
        x = SimpleNamespace(rows=lambda pk: read.append(pk) or rows[pk], now=lambda: 1779271200000)  # 2026-05-20 10:00 UTC
        s = report(x, None)
        self.assertEqual(sorted(read), ["ORDER", "PRODUCT", "SUB", "WAIT"])
        self.assertEqual([s["today"], s["period"], s["total"], s["n"]], ["2026-05-20", "2026-05", 750, 2])  # a hidden order still counts
        self.assertEqual(s["list"], [{"name": "Vara 1", "wood": "Ek", "day": "2026-05-19", "kr": 700}, {"name": "Gammal", "wood": "", "day": "2026-05-12", "kr": 50}])
        self.assertEqual(s["waits"], [{"id": 2, "name": "Vara 2", "n": 2}, {"id": 1, "name": "Vara 1", "n": 1}])
        self.assertEqual(s["news"], {"active": 1, "fresh": 1})
        self.assertNotRegex(json.dumps(s), "@|Hemlig|070")


if __name__ == "__main__":
    unittest.main()

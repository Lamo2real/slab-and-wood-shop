import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from botocore.exceptions import ClientError, ReadTimeoutError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dev import ddb  # noqa: E402
from slab import seed, store, vault  # noqa: E402
from slab.store import Busy, Store, Unclear, check, delete, key, put, update  # noqa: E402

T0 = 1_766_600_000_000


def refused(code, reasons=(), http=400):
    return ClientError({"Error": {"Code": code}, "CancellationReasons": [{"Code": r} for r in reasons], "ResponseMetadata": {"HTTPStatusCode": http}}, "Call")


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir, self.time = folder.name, T0
        self.s = self.open()

    def open(self):
        return Store(*ddb.open_table(self.dir), lambda: self.time)


class Items(Base):
    def test_values_come_back_and_keys_do_not(self):
        row = {"id": 1, "name": "Ek åäö 🪵", "none": None, "empty": "", "neg": -5}
        self.assertTrue(self.s.write(put("PRODUCT", key(1), row | {"ttl": 9})))
        self.assertEqual(self.s.get("PRODUCT", key(1)), row)
        for bad in (True, 1.5, [], {}, b"x"):
            with self.assertRaises(TypeError):
                self.s.write(put("A", "-", {"v": bad}))

    def test_half_an_emoji_is_stored_as_a_question_mark(self):
        self.s.write(put("A", "-", {"v": "x\ud83e"}))
        self.assertEqual(self.s.get("A"), {"v": "x\ufffd"})

    def test_impossible_keys_are_just_missing(self):
        self.assertIsNone(self.s.get("SLUG#" + "å" * 1100))
        self.assertIsNone(self.s.get("WAIT", "x" * 1025))
        self.assertIsNone(self.s.get("WAIT", ""))

    def test_put_does_not_overwrite_unless_asked(self):
        self.assertTrue(self.s.write(put("A", "-", {"v": 1})))
        self.assertFalse(self.s.write(put("A", "-", {"v": 2})))
        self.assertEqual(self.s.get("A"), {"v": 1})
        self.assertTrue(self.s.write(put("A", "-", {"v": 3}, cond="")))
        self.assertTrue(self.s.write(put("A", "-", {"v": 4}, "#v = :old", old=3)))
        self.assertEqual(self.s.get("A"), {"v": 4})

    def test_update_makes_no_ghosts(self):
        u = update("PRODUCT", key(3), "SET #stock = #stock - :one", "#stock > :zero", one=1, zero=0)
        self.assertFalse(self.s.write(u))
        self.assertIsNone(self.s.change(u))
        self.assertIsNone(self.s.get("PRODUCT", key(3)))
        self.s.write(put("PRODUCT", key(3), {"stock": 2}))
        self.assertEqual(self.s.change(u), {"stock": 1})
        self.assertTrue(self.s.write(u))
        self.assertFalse(self.s.write(u))
        self.assertTrue(self.s.write(update("BUYER#a", "-", "ADD #n :one", upsert=True, one=1)))
        self.assertFalse(self.s.write(update("BUYER#b", "-", "ADD #n :one", "#n = :one OR #n = :two", one=1, two=2)))  # the condition is kept together
        self.assertIsNone(self.s.get("BUYER#b"))

    def test_delete(self):
        self.s.write(put("A", "-", {"v": 1}))
        self.assertFalse(self.s.write(delete("A", "-", "#v = :v", v=2)))
        self.assertTrue(self.s.write(delete("A", "-", "#v = :v", v=1)))
        self.assertTrue(self.s.write(delete("A", "-")))
        self.assertIsNone(self.s.get("A"))

    def test_query_follows_every_page(self):
        big = "x" * 300_000  # a page is at most 1 MB
        for i in range(1, 9):
            self.s.write(put("P", key(i), {"id": i, "t": big}, cond=""))
        ids = lambda **a: [r["id"] for r in self.s.query("P", **a)]
        with mock.patch.object(self.s.client, "query", side_effect=self.s.client.query, create=True) as q:
            self.assertEqual(ids(), list(range(1, 9)))
            self.assertGreater(q.call_count, 1)
        self.assertEqual(ids(desc=True, limit=3), [8, 7, 6])
        self.assertEqual(ids(limit=5), [1, 2, 3, 4, 5])
        self.assertEqual(ids(limit=0), [])
        self.assertEqual(ids(after=key(6)), [7, 8])
        self.assertEqual(self.s.count("P"), 8)
        self.assertEqual(self.s.count("P", after=key(5)), 3)
        self.assertEqual(self.s.query("NONE"), [])

    def test_prefix(self):
        for sk in ("3#a", "3#b", "33#a"):
            self.s.write(put("WAIT", sk, {"id": sk}))
        self.assertEqual([r["id"] for r in self.s.query("WAIT", prefix="3#")], ["3#a", "3#b"])
        self.assertEqual(list(self.s.newest("WAIT")), self.s.query("WAIT", desc=True))

    def test_ids_are_never_reused(self):
        self.assertEqual([self.s.next_id("order"), self.s.next_id("order"), self.s.next_id("sub")], [1, 2, 1])

    def test_purge(self):
        for i in range(60):
            self.s.write(put("SEND#1", key(i), {"id": i}, cond=""))
        self.s.purge([("SEND#1", key(i)) for i in range(59)] + [("SEND#1", key(0)), ("SEND#1", "missing")])
        self.assertEqual(self.s.query("SEND#1"), [{"id": 59}])
        self.s.purge([])

    def test_job(self):
        op = store.job(T0, "forgot", email="a@b.se")
        self.assertRegex(op.sk, r"\A[0-9]{13}#[0-9a-f]{16}\Z")
        self.s.write(op)
        self.assertEqual(self.s.query("JOB"), [{"id": op.sk, "kind": "forgot", "email": "a@b.se", "state": "new", "tries": 0, "next": 0, "created": T0}])

    def test_shape(self):
        self.assertEqual(list(store.shape("PRODUCT", {"id": 1, "x": 2}))[-3:], ["soon", "soon_text", "created"])
        self.assertEqual(list(store.shape("ORDER", {}))[-6:], ["status", "test", "paid", "rea", "discount", "discount_code"])
        self.assertEqual(store.shape("USER", {"id": 1, "username": "a", "pass": "x"}), {"id": 1, "username": "a", "email": None})


class Transactions(Base):
    def test_all_or_nothing(self):
        self.s.write(put("A", "-", {"n": 1}))
        with mock.patch("time.sleep"), self.assertRaises(Busy) as e:
            self.s.tx(lambda: ([put("B", "-", {"n": 1}), check("A", "-", "#n = :two", two=2)], None))
        self.assertNotIsInstance(e.exception, Unclear)
        self.assertIsNone(self.s.get("B"))
        self.assertEqual(self.s.tx(lambda: ([put("B", "-", {"n": 1}), check("A", "-", "#n = :one", one=1)], "ok")), "ok")
        self.assertEqual(self.s.tx(lambda: ([], "nothing")), "nothing")

    def test_fn_reads_again_after_a_lost_race(self):
        self.s.write(put("A", "-", {"n": 1}))
        seen = []

        def fn():
            n = self.s.get("A")["n"]
            seen.append(n)
            if n == 1:  # somebody else is faster
                self.s.write(update("A", "-", "SET #n = :v", v=5))
            return [update("A", "-", "SET #n = #n + :one", "#n = :n", one=1, n=n)], n
        self.assertEqual(self.s.tx(fn), 5)
        self.assertEqual((seen, self.s.get("A")), ([1, 5], {"n": 6}))

    def test_the_last_piece_is_sold_once(self):
        self.s.write(put("PRODUCT", key(1), {"stock": 3}))
        got = []

        def buy(i):
            def fn():
                p = self.s.get("PRODUCT", key(1))
                if not p["stock"]:
                    return [], "sold"
                return [update("PRODUCT", key(1), "SET #stock = #stock - :one", "#stock > :zero", one=1, zero=0), put("ORDER", key(i), {"id": i})], "ok"
            got.append(self.s.tx(fn, tries=50))
        threads = [threading.Thread(target=buy, args=(i,)) for i in range(8)]
        [t.start() for t in threads], [t.join() for t in threads]
        self.assertEqual((got.count("ok"), got.count("sold")), (3, 5))
        self.assertEqual((self.s.get("PRODUCT", key(1)), self.s.count("ORDER")), ({"stock": 0}, 3))

    def test_the_same_item_twice_is_an_error(self):
        with self.assertRaises(ClientError):
            self.s.tx(lambda: ([put("A", "-", {}), delete("A", "-")], None))


class Failures(unittest.TestCase):
    """What the cloud can answer, with a stand-in for the client."""

    def store(self, name, *answers):
        c = mock.Mock()
        getattr(c, name).side_effect = answers
        self.call = getattr(c, name)
        return Store(c, "t", lambda: T0)

    def setUp(self):
        p = mock.patch("time.sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_conflicts_and_throttling_are_tried_again(self):
        s = self.store("transact_write_items", refused("TransactionCanceledException", ["None", "TransactionConflict"]), refused("TransactionCanceledException", ["ThrottlingError"]), {})
        self.assertEqual(s.tx(lambda: ([put("A", "-", {})], 1)), 1)
        s = self.store("transact_write_items", refused("TransactionCanceledException", ["TransactionConflict"]), {})
        self.assertTrue(s.write(put("A", "-", {})))  # busy is not the same as a false condition
        s = self.store("update_item", refused("TransactionConflictException"), {"Attributes": {"n": {"N": "7"}}})
        self.assertEqual(s.next_id("order"), 7)

    def test_our_own_mistakes_are_shown(self):
        for e in (refused("TransactionCanceledException", ["ValidationError"]), refused("ValidationException"), refused("AccessDeniedException")):
            s = self.store("transact_write_items", e)
            with self.assertRaises(ClientError):
                s.tx(lambda: ([put("A", "-", {})], 1))
            self.assertEqual(self.call.call_count, 1)

    def test_a_lost_answer_is_unclear(self):
        for e in (ReadTimeoutError(endpoint_url="x"), refused("InternalServerError", http=500), refused("ThrottlingException")):
            s = self.store("transact_write_items", e)
            with self.assertRaises(Unclear):
                s.tx(lambda: ([put("A", "-", {})], 1))
            self.assertEqual(self.call.call_count, 1)  # trying again could do it twice
        s = self.store("get_item", ReadTimeoutError(endpoint_url="x"))
        with self.assertRaises(Busy) as e:
            s.get("A")
        self.assertNotIsInstance(e.exception, Unclear)

    def test_purge_sends_the_rest_again(self):
        rest = {"UnprocessedItems": {"t": [{"DeleteRequest": {"Key": {"pk": {"S": "A"}, "sk": {"S": "1"}}}}]}}
        self.store("batch_write_item", rest, {}).purge([("A", "1"), ("A", "2")])
        self.assertEqual(self.call.call_count, 2)
        with self.assertRaises(Busy):
            self.store("batch_write_item", *[rest] * 20).purge([("A", "1")])


class Limits(Base):
    def tries(self, n, **a):
        return [self.s.allow("k", 3, 1000, **a) for _ in range(n)]

    def test_fixed(self):
        self.assertEqual(self.tries(4, sliding=False), [True, True, True, False])
        self.time += 1000
        self.assertEqual(self.tries(1, sliding=False), [False])  # like Node: over first when the time has passed
        self.time += 1
        self.assertEqual(self.tries(4, sliding=False), [True, True, True, False])

    def test_sliding(self):
        self.assertEqual(self.tries(1, sliding=True), [True])
        self.time += 900
        self.assertEqual(self.tries(2, sliding=True), [True, True])
        self.time += 900
        self.assertEqual(self.tries(1, sliding=True), [False])
        self.time += 101  # a refused try does not make the wait longer
        self.assertEqual(self.tries(1, sliding=True), [True])

    def test_reset(self):
        self.tries(4, sliding=True)
        self.s.reset("k")
        self.assertEqual(self.tries(1, sliding=True), [True])

    def test_many_at_once(self):
        got = []
        threads = [threading.Thread(target=lambda: got.append(self.s.allow("k", 3, 9999, sliding=True))) for _ in range(10)]
        [t.start() for t in threads], [t.join() for t in threads]
        self.assertEqual(got.count(True), 3)

    def test_lease(self):
        self.assertTrue(self.s.lease("pump", "a", 1000))
        self.assertFalse(self.s.lease("pump", "b", 1000))
        self.assertTrue(self.s.lease("pump", "a", 1000))
        self.s.unlease("pump", "b")
        self.assertFalse(self.s.lease("pump", "b", 1000))
        self.s.unlease("pump", "a")
        self.assertTrue(self.s.lease("pump", "b", 1000))
        self.time += 1001
        self.assertTrue(self.s.lease("pump", "a", 1000))


class Journal(Base):
    def test_everything_is_there_after_a_restart(self):
        s, path = self.s, Path(self.dir, "shop.db")
        s.write(put("A", "-", {"v": "å\n", "n": None}))
        s.write(put("A", "-", {"v": "no"}))
        s.next_id("order"), s.next_id("order")
        s.tx(lambda: ([put("B", "1", {"v": 1}), put("B", "2", {"v": 2}), update("A", "-", "SET #x = :x", x=1)], None))
        s.purge([("B", "1")])
        s.write(put("OLD", "-", {"v": 1, "ttl": 5}))
        self.assertIn("å", path.read_text("utf-8"))
        self.assertTrue(os.path.samefile(path, f"{path}-wal"))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with open(path, "a") as f:
            f.write('["put_item",{"Ta')  # the power went
        for _ in range(2):
            s = self.open()
            self.assertEqual(s.get("A"), {"v": "å\n", "n": None, "x": 1})
            self.assertEqual(s.query("B"), [{"v": 2}])
            self.assertIsNone(s.get("OLD"))
            self.assertEqual(len(path.read_text("utf-8").splitlines()), 3)
            self.assertTrue(os.path.samefile(path, f"{path}-wal"))
        self.assertEqual(s.next_id("order"), 3)
        self.assertEqual(self.open().next_id("order"), 4)

    def test_failed_writes_are_not_noted(self):
        with mock.patch("time.sleep"), self.assertRaises(Busy):
            self.s.tx(lambda: ([put("A", "-", {"v": "secret"}), check("A", "x", "#v = :v", v=1)], None))
        self.assertEqual(Path(self.dir, "shop.db").read_bytes(), b"")

    def test_an_old_database_is_never_touched(self):
        with tempfile.TemporaryDirectory() as d:
            old = b"SQLite format 3\0real orders"
            for name in ("shop.db", "shop.db-wal"):
                Path(d, name).write_bytes(old)
            with self.assertRaises(RuntimeError):
                ddb.open_table(d)
            for name in ("shop.db", "shop.db-wal"):
                self.assertEqual(Path(d, name).read_bytes(), old)

    def test_two_servers_can_not_share_a_folder(self):
        self.s.write(put("A", "-", {"v": 1}))
        before = Path(self.dir, "shop.db").read_bytes()
        code = "import sys, time; time.sleep = lambda s: None; from dev import ddb; ddb.open_table(sys.argv[1])"
        r = subprocess.run([sys.executable, "-c", code, self.dir], cwd=Path(__file__).parent.parent, capture_output=True, text=True, timeout=50)
        self.assertIn("another running server", r.stderr)
        self.assertEqual(Path(self.dir, "shop.db").read_bytes(), before)


class Seed(Base):
    def ctx(self, local=False):
        self.links, self.masters = [], []
        return SimpleNamespace(store=self.s, cfg=SimpleNamespace(local=local, admin_url="https://admin.example"), forget=lambda: None,
                               vault=SimpleNamespace(create_master=lambda: self.masters.append(1)), files=SimpleNamespace(save_setup=self.links.append))

    def test_first_start(self):
        x, src = self.ctx(), json.loads(seed.FILE.read_text("utf-8"))
        self.assertEqual(seed.init(x, False), {"seeded": True, "setup": True})
        self.assertEqual(len(self.masters), 1)
        P = self.s.query("PRODUCT")
        self.assertEqual([p["slug"] for p in P], [p["slug"] for p in src["products"]])
        self.assertEqual([p["id"] for p in P], list(range(1, len(P) + 1)))
        self.assertEqual(set(P[0]), set(store.SHAPES["PRODUCT"]))
        self.assertEqual((P[0]["soon_text"], P[0]["created"], P[0]["version"], json.loads(P[0]["specs"])), ("Kommer snart igen", "", 1, src["products"][0]["specs"]))
        for kind, name in (("PRICE", "prices"), ("STORE", "stores"), ("POST", "posts")):
            rows = self.s.query(kind)
            self.assertEqual(len(rows), len(src[name]))
            self.assertEqual(set(rows[0]), set(store.SHAPES[kind]))
            self.assertEqual(self.s.next_id(kind.lower()), len(rows) + 1)
        self.assertEqual(self.s.next_id("product"), len(P) + 1)
        self.assertEqual(self.s.get("SLUG#" + P[4]["slug"]), {"id": 5})
        woods = sorted(self.s.query("WOOD"), key=lambda w: w["id"])
        names = {p["wood"] for p in src["products"]} | {p["species"] for p in src["prices"]}
        self.assertEqual([w["name"] for w in woods], sorted(names - {""}, key=str.encode))
        T = self.s.query("TEMPLATE")
        self.assertEqual([t["name"] for t in T], ["Bookmatchade plankor", "Trissa", "Soffbord", "Bordsskiva"])
        self.assertEqual(list(json.loads(T[0]["data"])), seed.TEMPLATE + ["specs"])
        self.assertEqual(self.s.get("SETTING", "texts"), {"name": "texts"} | src["settings"])
        self.assertEqual(self.s.get("SETTING", "welcome"), {"name": "welcome", "on": 1, "kind": "percent", "value": 10, "daily": 400})
        self.assertEqual(self.s.get("SETTING", "stripe")["steps"], "[]")
        code = re.fullmatch(r"https://admin\.example/#/start/([\w-]{32})", self.links[0])[1]
        self.assertEqual(self.s.get("SETUP"), {"done": 0, "code_sha": vault.sha(code)})

    def test_again_changes_nothing(self):
        x = self.ctx()
        seed.init(x, False)
        self.s.write(update("PRODUCT", key(1), "SET #price = :p", p=5))
        self.s.write(delete("PRODUCT", key(2)))
        self.assertEqual(seed.init(x, False), {"seeded": False, "setup": False})
        self.assertEqual(self.s.get("PRODUCT", key(1))["price"], 5)
        self.assertIsNone(self.s.get("PRODUCT", key(2)))
        self.assertEqual(seed.init(x, True), {"seeded": False, "setup": True})
        self.assertEqual(len(set(self.links)), 2)
        self.s.write(update("SETUP", "-", "SET #done = :one", one=1))
        self.assertEqual(seed.init(x, True)["setup"], False)

    def test_continues_after_a_stop_halfway(self):
        x, real, n = self.ctx(), self.s._transact, []

        def stops(ops):
            n.append(1)
            if len(n) == 2:
                raise Unclear()
            return real(ops)
        with mock.patch.object(self.s, "_transact", stops), self.assertRaises(Unclear):
            seed.init(x, False)
        self.assertIsNone(self.s.get("META", "seed"))
        self.assertIsNone(self.s.get("SETUP"))
        self.s.write(update("PRODUCT", key(1), "SET #price = :p", p=5))
        self.assertEqual(seed.init(x, False), {"seeded": True, "setup": True})
        self.assertEqual(self.s.get("PRODUCT", key(1))["price"], 5)
        self.assertEqual(self.s.count("PRICE"), 43)

    def test_a_link_that_was_not_saved_is_made_again(self):
        x = self.ctx()
        x.files.save_setup = mock.Mock(side_effect=OSError)
        with self.assertRaises(OSError):
            seed.init(x, False)
        self.assertEqual(self.s.get("SETUP")["code_sha"], "")
        x.files.save_setup = self.links.append
        self.assertTrue(seed.init(x, False)["setup"])

    def test_local_needs_no_link(self):
        self.assertEqual(seed.init(self.ctx(local=True), True), {"seeded": True, "setup": False})
        self.assertEqual((self.links, self.masters), ([], []))


if __name__ == "__main__":
    unittest.main()

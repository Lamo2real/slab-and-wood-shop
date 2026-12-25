"""The only module that talks to DynamoDB. One table, string keys pk and sk."""
import random
import re
import time
from dataclasses import dataclass, field
from secrets import token_hex
from typing import Callable, TypeVar

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, HTTPClientError
from botocore.parsers import ResponseParserError

T = TypeVar("T")


# ---------- one write ----------
@dataclass(frozen=True)
class Op:
    kind: str  # put, update, delete or check
    pk: str
    sk: str
    item: dict | None = None
    expr: str = ""
    cond: str = ""
    vals: dict = field(default_factory=dict)


def put(pk, sk, item, cond="attribute_not_exists(#pk)", **vals) -> Op:
    """A whole new item. cond="" overwrites what is there."""
    return Op("put", pk, sk, item, "", cond, vals)


def update(pk, sk, expr, cond="", upsert=False, **vals) -> Op:
    """Without upsert it never creates an item. With upsert, count with "ADD #n :one": SET #n = #n + … fails on a new item."""
    if not upsert:
        cond = "attribute_exists(#pk)" + (f" AND ({cond})" if cond else "")
    return Op("update", pk, sk, None, expr, cond, vals)


def delete(pk, sk, cond="", **vals) -> Op:
    return Op("delete", pk, sk, None, "", cond, vals)


def check(pk, sk, cond, **vals) -> Op:
    """Only inside tx: nothing is written, but the transaction fails if cond is not true."""
    return Op("check", pk, sk, None, "", cond, vals)


def job(now_ms: int, kind: str, days: int = 2, **data) -> Op:
    """One mail job. Put it in the same tx as its cause. created and next are milliseconds."""
    id = f"{now_ms:013d}#{token_hex(8)}"
    return put("JOB", id, {**data, "id": id, "kind": kind, "state": "new", "tries": 0, "next": 0, "created": now_ms, "ttl": now_ms // 1000 + days * 86400})


def key(id: int) -> str:
    return f"{id:012d}"


# ---------- rows as the admin app gets them ----------
_DISCOUNT = "id code kind value starts ends max_uses used first_order active subscriber_id version"
SHAPES = {k: tuple(v.split()) for k, v in {
    "PRODUCT": "id slug name category wood size fit descr price price_text price_note buy_online stock published sort specs images version soon soon_text created",
    "PRICE": "id species label dim amount unit version",
    "STORE": "id name address hours booking version",
    "POST": "id date title body images published version",
    "WOOD": "id name",
    "TEMPLATE": "id name data",
    "DISCOUNT": _DISCOUNT,
    "PCODE": _DISCOUNT,
    "SALE": "id everything products kind value starts ends active version",
    "PRICELOG": "product_id n price rea at",
    "CAMPAIGN": "id subject heading body image discount_id link button products status created started error version",
    "SUB": "id email status created confirmed code used",
    "ORDER": "id ref kind created product_name amount store pay name phone city email message expires status test paid rea discount discount_code",
    "USER": "id username email",
}.items()}


def shape(kind: str, row: dict) -> dict:
    return {c: row.get(c) for c in SHAPES[kind]}


# ---------- values ----------
def _text(s: str) -> str:
    try:
        s.encode()
        return s
    except UnicodeEncodeError:  # half an emoji is not valid UTF-8; DynamoDB would refuse the whole write
        return s.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _pack(v) -> dict:
    if type(v) is str:
        return {"S": _text(v)}
    if type(v) is int:  # not bool: flags are 0 or 1
        return {"N": str(v)}
    if v is None:
        return {"NULL": True}
    raise TypeError(f"{type(v).__name__} can not be stored")


def _unpack(item: dict) -> dict:
    row = {}
    for name, value in item.items():
        if name not in ("pk", "sk", "ttl"):
            (t, v), = value.items()
            row[name] = int(v) if t == "N" else None if t == "NULL" else v
    return row


def _keys(pk, sk) -> dict:
    return {"pk": {"S": _text(pk)}, "sk": {"S": _text(sk)}}


class Busy(Exception):
    """Retries used up. It says nothing about stock, so never show it as "sold"."""


class Unclear(Busy):
    """The connection failed, so the write may have happened."""


def client(**more):
    """A DynamoDB client with the time limits this module expects."""
    return boto3.client("dynamodb", config=Config(retries={"mode": "standard", "total_max_attempts": 4}, connect_timeout=2, read_timeout=5), **more)


# Reasons that may go away when we read again. Every other reason is a bug in our own request.
_AGAIN = {"None", "ConditionalCheckFailed", "TransactionConflict", "ProvisionedThroughputExceeded", "ThrottlingError"}
_THROTTLED = {"ThrottlingException", "Throttling", "ProvisionedThroughputExceededException", "RequestLimitExceeded", "TransactionInProgressException"}
_LOST = (HTTPClientError, ResponseParserError)


def _code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def _transient(e: ClientError) -> bool:
    return _code(e) in _THROTTLED or e.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) >= 500


def _wait(i: int) -> None:
    time.sleep(random.random() * min(.4, .02 * 2 ** i))


class Store:
    def __init__(self, client, table: str, now: Callable[[], int]):
        self.client, self.table, self.now = client, table, now

    # ---------- reading: always the newest data, always every page ----------
    def _read(self, name: str, **args) -> dict:
        try:
            return getattr(self.client, name)(TableName=self.table, ConsistentRead=True, **args)
        except _LOST as e:
            raise Busy() from e
        except ClientError as e:
            if _transient(e):
                raise Busy() from e
            raise

    def get(self, pk, sk="-") -> dict | None:
        k = _keys(pk, sk)
        # Keys can come from an address or a form. DynamoDB refuses these sizes, so nothing can be stored there.
        if not 0 < len(k["pk"]["S"].encode()) <= 2048 or not 0 < len(k["sk"]["S"].encode()) <= 1024:
            return None
        item = self._read("get_item", Key=k).get("Item")
        return None if item is None else _unpack(item)

    def _pages(self, pk, after, prefix, **args):
        cond, vals = "#pk = :pk", {":pk": _pack(pk)}
        if after is not None and prefix is not None:
            raise ValueError("use after or prefix, not both")
        if after is not None:
            cond, vals[":sk"] = cond + " AND #sk > :sk", _pack(after)
        elif prefix is not None:
            cond, vals[":sk"] = cond + " AND begins_with(#sk, :sk)", _pack(prefix)
        args |= {"KeyConditionExpression": cond, "ExpressionAttributeValues": vals, "ExpressionAttributeNames": {"#pk": "pk"} | ({"#sk": "sk"} if ":sk" in vals else {})}
        while True:
            page = self._read("query", **args)
            yield page
            if not page.get("LastEvaluatedKey"):
                return
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def query(self, pk, *, after=None, prefix=None, desc=False, limit=None) -> list[dict]:
        """Rows in sk order. after means a larger sk, also with desc."""
        if limit is not None and limit <= 0:
            return []
        rows = []
        for page in self._pages(pk, after, prefix, ScanIndexForward=not desc, **({"Limit": limit} if limit else {})):
            rows += map(_unpack, page["Items"])
            if limit and len(rows) >= limit:
                return rows[:limit]
        return rows

    def newest(self, pk):
        """Rows from the last to the first. Reads one page at a time, so stop as soon as you have enough."""
        for page in self._pages(pk, None, None, ScanIndexForward=False):
            yield from map(_unpack, page["Items"])

    def count(self, pk, *, after=None) -> int:
        return sum(page["Count"] for page in self._pages(pk, after, None, Select="COUNT"))

    # ---------- writing ----------
    def _args(self, op: Op) -> dict:
        """The same shape fits a single call and one part of a transaction."""
        a = {"TableName": self.table}
        if op.kind == "put":
            a["Item"] = {k: _pack(v) for k, v in op.item.items()} | _keys(op.pk, op.sk)
        else:
            a["Key"] = _keys(op.pk, op.sk)
        if op.kind == "update":
            a["UpdateExpression"] = op.expr
        if op.cond:
            a["ConditionExpression"] = op.cond
        if names := set(re.findall(r"#(\w+)", f"{op.expr} {op.cond}")):
            a["ExpressionAttributeNames"] = {"#" + n: n for n in names}
        if op.vals:
            a["ExpressionAttributeValues"] = {":" + k: _pack(v) for k, v in op.vals.items()}
        return a

    def _call(self, name: str, **args) -> dict:
        """One write call. A transaction that holds the same item is waited for."""
        for i in range(12):
            try:
                return getattr(self.client, name)(**args)
            except _LOST as e:
                raise Unclear() from e
            except ClientError as e:
                if _transient(e):  # an earlier attempt inside boto3 may have reached the table
                    raise Unclear() from e
                if _code(e) != "TransactionConflictException":
                    raise
            _wait(i)
        raise Busy()

    def _single(self, op: Op, **more) -> dict | None:
        try:
            return self._call(op.kind + "_item", **self._args(op), **more)
        except ClientError as e:
            if _code(e) == "ConditionalCheckFailedException":
                return None
            raise

    def _transact(self, ops: list[Op]) -> list[str] | None:
        """None = written. Otherwise the reasons, and nothing was written. boto3 adds one token per call, so its own retries never write twice."""
        parts = [{"ConditionCheck" if op.kind == "check" else op.kind.capitalize(): self._args(op)} for op in ops]
        try:
            self._call("transact_write_items", TransactItems=parts)
            return None
        except ClientError as e:
            if _code(e) != "TransactionCanceledException":
                raise
            why = [r.get("Code") or "None" for r in e.response.get("CancellationReasons", [])]
            if set(why) - _AGAIN:
                raise
            return why

    def tx(self, fn: Callable[[], tuple[list[Op], T]], tries: int = 12) -> T:
        """All writes or none. fn reads, decides and returns (ops, result). It can run many times: no side effects, no new ids in it."""
        for i in range(tries):
            ops, result = fn()
            if not ops or self._transact(ops) is None:
                return result
            _wait(i)
        raise Busy()

    def write(self, op: Op) -> bool:
        """False = the condition failed."""
        if op.kind in ("put", "delete") and not op.cond:  # doing it twice changes nothing
            self._single(op)
            return True
        # As a transaction, because a plain call that boto3 repeats after a lost answer
        # would count twice, or say False about a write that did succeed.
        for i in range(12):
            why = self._transact([op])
            if why is None:
                return True
            if "ConditionalCheckFailed" in why:
                return False
            _wait(i)
        raise Busy()

    def change(self, op: Op) -> dict | None:
        """An update that returns the new row. None = the condition failed. After a lost answer boto3 may repeat it."""
        if op.kind != "update":
            raise ValueError("change is for update only")
        r = self._single(op, ReturnValues="ALL_NEW")
        return r and _unpack(r["Attributes"])

    def next_id(self, kind: str) -> int:
        return self.change(update("SEQ", kind, "ADD #n :one", upsert=True, one=1))["n"]

    def purge(self, keys: list[tuple[str, str]]) -> None:
        """Deletes many items, not all at once. Safe to repeat."""
        todo = [{"DeleteRequest": {"Key": _keys(*k)}} for k in dict.fromkeys(keys)]
        tries = 0
        while todo:
            left = self._call("batch_write_item", RequestItems={self.table: todo[:25]}).get("UnprocessedItems", {}).get(self.table, [])
            tries = tries + 1 if left else 0
            if tries >= 12:
                raise Busy()
            todo = left + todo[25:]
            if left:
                _wait(tries)

    # ---------- limits and leases ----------
    def allow(self, key: str, limit: int, ms: int, *, sliding: bool) -> bool:
        """True = go ahead, and it is counted. sliding: every counted try starts the time again."""
        now = self.now()
        until = {"until": now + ms, "ttl": (now + ms) // 1000 + 60}
        more = update("RATE#" + key, "-", ("SET #until = :until, #ttl = :ttl " if sliding else "") + "ADD #n :one", "#until >= :now AND #n < :max", now=now, max=limit, one=1, **(until if sliding else {}))
        first = update("RATE#" + key, "-", "SET #n = :one, #until = :until, #ttl = :ttl", "attribute_not_exists(#pk) OR #until < :now", upsert=True, now=now, one=1, **until)
        # The third try is for two first requests at the same moment: the slower one must be counted as number two.
        return any(self._single(op) is not None for op in (more, first, more))

    def reset(self, key: str) -> None:
        self.write(delete("RATE#" + key, "-"))

    def lease(self, name: str, owner: str, ms: int) -> bool:
        """The same owner may take it again, which also makes it longer."""
        now = self.now()
        return self._single(update("LEASE#" + name, "-", "SET #owner = :owner, #until = :until", "attribute_not_exists(#pk) OR #until < :now OR #owner = :owner", upsert=True, owner=owner, until=now + ms, now=now)) is not None

    def unlease(self, name: str, owner: str) -> None:
        self._single(delete("LEASE#" + name, "-", "#owner = :owner", owner=owner))

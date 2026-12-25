"""DynamoDB on this computer: moto in this process, saved as a journal in DATA_DIR/shop.db. Never real AWS."""
import fcntl
import json
import os
import threading
import time
from pathlib import Path
from secrets import token_hex

from moto import mock_aws

from slab import store

WRITES = {"put_item", "update_item", "delete_item", "transact_write_items", "batch_write_item"}
_started = threading.Lock()
_mock = None
_open: dict[str, "Local"] = {}  # one per data folder, so a test can open the same folder again


def _start() -> None:
    global _mock
    with _started:
        if _mock is None:
            os.environ.pop("AWS_PROFILE", None)  # no profile, no saved login and no other endpoint can be used by accident
            os.environ.pop("AWS_ENDPOINT_URL", None)
            os.environ.pop("AWS_ENDPOINT_URL_DYNAMODB", None)
            os.environ.update(AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull, AWS_DEFAULT_REGION="eu-north-1", AWS_EC2_METADATA_DISABLED="true")
            _mock = mock_aws()
            _mock.start()


def _named(args: dict, table: str) -> dict:
    """The same call for another table name. Every start has a new name, so the journal does not depend on it."""
    args = {k: v for k, v in args.items() if k != "ClientRequestToken"}
    if "TableName" in args:
        args["TableName"] = table
    if "TransactItems" in args:
        args["TransactItems"] = [{kind: part | {"TableName": table} for kind, part in one.items()} for one in args["TransactItems"]]
    if "RequestItems" in args:
        args["RequestItems"] = {table: part for part in args["RequestItems"].values()}
    return args


class Local:
    """A client with one lock around every call (moto has none) that writes down each write that succeeded."""

    def __init__(self, client, table: str, path: Path):
        self._client, self._table, self._path = client, table, path
        self._lock, self._fd = threading.RLock(), -1

    def __getattr__(self, name):
        call = getattr(self._client, name)
        if not callable(call):
            return call

        def locked(*a, **args):
            with self._lock:
                result = call(*a, **args)
                if name in WRITES:
                    self._note(self._fd, name, args)
                return result
        return locked

    def _note(self, fd: int, name: str, args: dict) -> None:
        line = (json.dumps([name, _named(args, "")], ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        while line:
            line = line[os.write(fd, line):]

    def _file(self, path: Path, flags: int = 0) -> int:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | flags, 0o600)
        os.fchmod(fd, 0o600)
        return fd

    def load(self) -> None:
        self._fd = self._file(self._path)
        for wait in range(51):  # a server that was just stopped may need a moment to let go
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if wait == 50:
                    self.close()
                    raise RuntimeError(f"{self._path} is used by another running server") from None
                time.sleep(.1)
        data = self._path.read_bytes()
        if data.startswith(b"SQLite format 3\0"):  # real data from the old Node server: never touch it
            self.close()
            raise RuntimeError(f"{self._path} is from the old server. Move the folder away or choose another DATA_DIR.")
        lines = data.split(b"\n")[:-1]  # the last part is empty, or half a line if the power went
        for line in lines:
            name, args = json.loads(line)
            getattr(self._client, name)(**_named(args, self._table))
        self._compact()
        wal = self._path.with_name(self._path.name + "-wal")
        wal.unlink(missing_ok=True)
        os.link(self._path, wal)

    def _compact(self) -> None:
        """One line per living item, else the timers alone would add thousands of lines a day."""
        new = self._path.with_name(self._path.name + "-new")
        new.unlink(missing_ok=True)
        fd, args = self._file(new), {"TableName": self._table}
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            page = self._client.scan(**args)
            for item in page["Items"]:
                if int(item.get("ttl", {}).get("N", 1 << 60)) > time.time():  # like TTL in the cloud
                    self._note(fd, "put_item", {"TableName": self._table, "Item": item})
                else:
                    self._client.delete_item(TableName=self._table, Key={k: item[k] for k in ("pk", "sk")})
            if not page.get("LastEvaluatedKey"):
                break
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        os.replace(new, self._path)
        os.close(self._fd)
        self._fd = fd

    def close(self) -> None:
        with self._lock:
            if self._fd >= 0:
                os.close(self._fd)  # also gives up the lock on the file
            self._fd = -1


def open_table(data_dir: str) -> tuple[Local, str]:
    """(client, table name). The table has everything the journal in data_dir remembers."""
    _start()
    path = Path(data_dir).resolve() / "shop.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    if old := _open.pop(str(path), None):
        old.close()
    client, table = store.client(region_name="eu-north-1", aws_access_key_id="local", aws_secret_access_key="local"), "slabwood-local-" + token_hex(4)
    client.create_table(TableName=table, BillingMode="PAY_PER_REQUEST",
                        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                        AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("pk", "sk")])
    local = Local(client, table, path)
    local.load()
    _open[str(path)] = local
    return local, table

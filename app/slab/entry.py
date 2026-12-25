"""Where AWS Lambda comes in. Clients, secrets and settings are kept between calls in the same container."""
import hmac
import json
import os
import time
from pathlib import Path

import boto3
from botocore.config import Config as Net
from botocore.exceptions import ClientError

from slab import web as site
from slab.conf import Ctx, Smtp, load, log
from slab.store import Store, client
from slab.vault import SsmVault
from slab.wire import from_event, to_result

BASE = Path(__file__).resolve().parent.parent
KEEP = 300                       # seconds a parameter is remembered
_box: dict = {}                  # clients and shared parts of this container
_seen: dict[str, tuple[float, str | None]] = {}


def inside(root: Path, path: str) -> bytes | None:
    """A file below root, or None. Never one outside it."""
    f = os.path.normpath(f"{root}/{path}")
    try:
        return Path(f).read_bytes() if f.startswith(f"{root}/") else None
    except (OSError, ValueError):
        return None


def handle_event(x: Ctx, event: dict) -> dict:
    req = from_event(event)
    return to_result(site.handle(x, req), req.method)


def _client(name: str):
    if name not in _box:
        # Invoking the worker is only a nudge, so it may not hold up the answer.
        net = {"connect_timeout": 2, "read_timeout": 3 if name == "lambda" else 5,
               "retries": {"mode": "standard", "total_max_attempts": 2 if name == "lambda" else 4}}
        _box[name] = boto3.client(name, config=Net(**net))
    return _box[name]


def _param(name: str, keep: float = KEEP) -> str | None:
    """A secret from Parameter Store. None = it does not exist."""
    now, old = time.monotonic(), _seen.get(name)
    if old and now - old[0] < keep:
        return old[1]
    try:
        value = _client("ssm").get_parameter(Name=f"{os.environ['SSM_PREFIX']}/{name}", WithDecryption=True)["Parameter"]["Value"]
    except Exception as e:
        if isinstance(e, ClientError) and e.response["Error"]["Code"] == "ParameterNotFound":
            value = None
        elif old and old[1]:     # a short failure in AWS must not close the shop
            return old[1]
        else:
            raise
    _seen[name] = (now, value)
    return value


def _smtp() -> Smtp | None:
    raw = _param("smtp")
    if not raw:
        return None
    s = json.loads(raw)
    return Smtp(s["host"], int(s.get("port") or 465), s["user"], s["pass"], s.get("from") or s["user"])


def _kick() -> None:
    try:
        _client("lambda").invoke(FunctionName=os.environ["WORKER"], InvocationType="Event", Payload=b'{"job":"kick"}')
    except Exception as e:       # the worker runs every minute anyway
        log("ERROR", "kick_failed", error=type(e).__name__)


class AwsFiles:
    def put(self, name: str, data: bytes, mime: str) -> None:
        _client("s3").put_object(Bucket=os.environ["UPLOADS_BUCKET"], Key="uploads/" + name, Body=data, ContentType=mime,
                                 CacheControl="public, max-age=31536000, immutable")

    def read(self, root: str, path: str) -> bytes | None:
        return inside(BASE / "admin", path) if root == "admin" else None     # CloudFront has the rest from S3

    def outbox(self, to: str, subject: str, text: str, html: str | None) -> None:
        log("INFO", "mail_not_configured")

    def save_setup(self, url: str) -> None:
        _client("ssm").put_parameter(Name=os.environ["SSM_PREFIX"] + "/setup-link", Value=url, Type="SecureString", Overwrite=True)

    def clear_setup(self) -> None:
        try:
            _client("ssm").delete_parameter(Name=os.environ["SSM_PREFIX"] + "/setup-link")
        except Exception as e:   # the code in it no longer works, so the first account is safe anyway
            if not (isinstance(e, ClientError) and e.response["Error"]["Code"] == "ParameterNotFound"):
                log("ERROR", "setup_link_left", error=type(e).__name__)


def _now() -> int:
    return time.time_ns() // 1_000_000


def _ctx(seconds: float, kick=_kick) -> Ctx:
    if "cfg" not in _box:
        if os.environ.get("HTTPS") != "1" or not os.environ.get("TABLE"):
            raise RuntimeError("HTTPS=1 and TABLE must be set")
        _box["store"] = Store(client(), os.environ["TABLE"], _now)
        _box["vault"] = SsmVault(_client("ssm"), os.environ["SSM_PREFIX"])
        _box["cfg"] = load(os.environ)
    return Ctx(cfg=_box["cfg"], store=_box["store"], vault=_box["vault"], files=AwsFiles(), smtp=_smtp, kick=kick, now=_now,
               deadline=time.monotonic() + seconds)


def _from_cloudfront(event: dict) -> bool:
    """CloudFront adds a secret header. During a key change the parameter holds "new,old"."""
    got = (event.get("headers") or {}).get("x-origin-verify") or ""
    for keep in (KEEP, 30):      # an unknown key may be a new one: look again, but not for every stranger
        if any([hmac.compare_digest(k.strip().encode(), got.encode()) for k in (_param("origin-key", keep) or "").split(",") if k.strip()]):
            return True
    return False


def web(event: dict, context) -> dict:
    x = _ctx(25)
    if not _from_cloudfront(event):
        return {"statusCode": 403, "body": ""}
    return handle_event(x, event)


def worker(event: dict, context) -> dict:
    from slab import jobs        # the web functions never need it
    return jobs.run(_ctx(80, kick=lambda: None), event)


if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    _ctx(0)                      # fail at once when settings are missing, and connect while starting is free

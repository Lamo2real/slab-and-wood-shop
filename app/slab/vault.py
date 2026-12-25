"""Secrets: hashes, signed links, passwords and the encrypted values in Parameter Store."""
import base64
import hashlib
import hmac
import re
import secrets
import time

from botocore.exceptions import ClientError

from slab.conf import log

_SCRYPT = dict(n=32768, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=64)   # the same as before, so old hashes still work
DUMMY = "00" * 16 + ":" + "00" * 64    # valid form, matches no known password: an unknown name costs as much time as a known one


def _bytes(s) -> bytes:
    # JavaScript writes half an emoji as U+FFFD; plain encode() would raise on it.
    return str(s).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode()


def sha(s: str) -> str:
    return hashlib.sha256(_bytes(s)).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(_bytes(a), _bytes(b))


def mac(x, s: str) -> str:
    d = hmac.digest(x.vault.master(), _bytes(s), "sha256")
    return base64.urlsafe_b64encode(d).rstrip(b"=").decode()


def _parts(t) -> tuple[str, str]:
    p = str(t or "").split(".")        # like the old code: anything after a second dot is ignored
    return p[0], p[1] if len(p) > 1 else ""


def ticket(x, use, ms) -> str:
    end = str(x.now() + ms)
    return f"{end}.{mac(x, use + end)}"


def good_ticket(x, use, t) -> bool:
    end, m = _parts(t)
    return bool(re.fullmatch(r"[0-9]{1,16}", end)) and int(end) > x.now() and same(m, mac(x, use + end))


def sign(x, use, id) -> str:
    return f"{id}.{mac(x, f'{use}:{id}')}"


def check_sign(x, use, t) -> int:
    id, m = _parts(t)
    return int(id) if re.fullmatch(r"[0-9]{1,16}", id) and same(m, mac(x, f"{use}:{id}")) else 0


def hash_pw(pw: str) -> str:
    salt = secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(_bytes(pw), salt=salt, **_SCRYPT).hex()


def verify_pw(pw: str, stored: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{32}:[0-9a-f]{128}", stored or ""):
        return False
    salt, want = map(bytes.fromhex, stored.split(":"))
    return hmac.compare_digest(hashlib.scrypt(_bytes(pw), salt=salt, **_SCRYPT), want)


def _code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def gone(e: Exception) -> bool:
    """The sealed value no longer exists. Every other error may go away by itself."""
    return isinstance(e, ClientError) and _code(e) == "ParameterNotFound"


class SsmVault:
    """SecureStrings below prefix, for example /slabwood/prod. The database only holds a reference, "ssm:<random>"."""

    def __init__(self, ssm, prefix: str):
        self.ssm, self.prefix = ssm, prefix.rstrip("/")
        self._seen: dict[str, str] = {}    # a sealed value never changes, so it can be kept
        self._master = b""

    def _name(self, sealed: str) -> str:
        # Only our own references: a changed database row must not be able to point at another parameter.
        if not re.fullmatch(r"ssm:[0-9a-f]{32}", sealed or ""):
            raise ValueError("not a sealed value")
        return f"{self.prefix}/sealed/{sealed[4:]}"

    def _put(self, name: str, value: str, **more) -> None:
        try:
            self.ssm.put_parameter(Name=name, Value=value, Type="SecureString", Tier="Standard", Overwrite=False, **more)
        except ClientError as e:
            if _code(e) != "ParameterAlreadyExists":
                raise

    def _get(self, name: str) -> str:
        return self.ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]

    def seal(self, plain: str) -> str:
        sealed = "ssm:" + secrets.token_hex(16)
        # "Already exists" can only be our own first attempt, repeated by boto3 after a lost answer.
        self._put(self._name(sealed), plain, Tags=[{"Key": "app", "Value": "slabwood"}])
        self._seen[sealed] = plain
        return sealed

    def open(self, sealed: str) -> str:
        name = self._name(sealed)
        for wait in (.2, .5, 0):
            if sealed in self._seen:
                break
            try:
                self._seen[sealed] = self._get(name)
            except ClientError as e:       # a value saved a moment ago may not be readable everywhere yet
                if _code(e) != "ParameterNotFound" or not wait:
                    raise
                time.sleep(wait)
        return self._seen[sealed]

    def drop(self, sealed: str) -> None:
        if not sealed:
            return
        self._seen.pop(sealed, None)
        try:
            self.ssm.delete_parameter(Name=self._name(sealed))
        except Exception as e:             # a leftover value is harmless, a failed request is not
            if not (isinstance(e, ClientError) and _code(e) == "ParameterNotFound"):
                log("INFO", "vault_drop_failed", error=type(e).__name__)

    def master(self) -> bytes:
        if not self._master:
            v = self._get(self.prefix + "/master").strip()
            if not re.fullmatch(r"[0-9a-fA-F]{64}", v):
                raise ValueError("master must be 64 hexadecimal characters")
            self._master = bytes.fromhex(v)
        return self._master

    def create_master(self) -> None:
        # Never overwritten: a new one would break every link already sent. No tags, the worker may not set them.
        self._put(self.prefix + "/master", secrets.token_hex(32))

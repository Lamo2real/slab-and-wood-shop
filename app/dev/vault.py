"""The vault on this computer. Never shipped: the standard library has no AES, so this is a small stand-in."""
import base64
import hmac
import os
import re
import secrets
from collections.abc import Mapping


class LocalVault:
    """path: the file secret.key, or the data folder it lies in. SECRET_KEY in env wins over the file."""

    def __init__(self, path: str, env: Mapping):
        key = env.get("SECRET_KEY") or self._file(path if path.endswith(".key") else os.path.join(path, "secret.key"))
        if not re.fullmatch(r"[0-9a-fA-F]{64}", key):
            raise ValueError("SECRET_KEY måste vara 64 hexadecimala tecken")
        self._master = bytes.fromhex(key)

    @staticmethod
    def _file(path: str) -> str:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write(secrets.token_hex(32))
        except FileExistsError:
            pass
        with open(path) as f:
            return f.read().strip()

    def _mix(self, nonce: bytes, data: bytes) -> bytes:
        key = hmac.digest(self._master, b"stream", "sha256")
        pad = b"".join(hmac.digest(key, nonce + i.to_bytes(4), "sha256") for i in range(len(data) // 32 + 1))
        return bytes(a ^ b for a, b in zip(data, pad))

    def _tag(self, data: bytes) -> bytes:
        return hmac.digest(hmac.digest(self._master, b"tag", "sha256"), data, "sha256")

    def seal(self, plain: str) -> str:
        nonce = secrets.token_bytes(16)
        d = nonce + self._mix(nonce, plain.encode())
        return base64.b64encode(self._tag(d) + d).decode()

    def open(self, sealed: str) -> str:
        b = base64.b64decode(sealed, validate=True)
        if len(b) < 48 or not hmac.compare_digest(b[:32], self._tag(b[32:])):
            raise ValueError("not a sealed value")
        return self._mix(b[32:48], b[48:]).decode()

    def master(self) -> bytes:
        return self._master

    def drop(self, sealed: str) -> None:       # the sealed text is the value itself, nothing else to delete
        pass

    def create_master(self) -> None:           # made in __init__
        pass

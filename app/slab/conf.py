"""Settings, the context object that every function gets first, and logging."""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from slab.store import Store


@dataclass(frozen=True)
class Smtp:
    host: str
    port: int
    user: str
    password: str = field(repr=False)  # never in a log or a traceback
    sender: str


@dataclass(frozen=True)
class Config:
    shop: str  # lower-case host, with port when local
    admin: str
    shop_aliases: tuple[str, ...]
    admin_aliases: tuple[str, ...]
    secure: bool
    stripe_api: str
    mail_gap: int  # milliseconds between two campaign mails
    approved: bool
    site: str  # "shop" | "admin" | "" (local: both)
    port: int
    data_dir: str

    @property
    def scheme(self) -> str:
        return "https" if self.secure else "http"

    @property
    def shop_url(self) -> str:
        return f"{self.scheme}://{self.shop}"

    @property
    def admin_url(self) -> str:
        return f"{self.scheme}://{self.admin}"

    @property
    def local(self) -> bool:
        return not self.secure and re.search(r"(^|\.)localhost(:[0-9]+)?\Z", self.admin) is not None


def load(env: Mapping[str, str]) -> Config:
    def hosts(name: str) -> tuple[str, ...]:
        return tuple(h.strip().lower() for h in env.get(name, "").split(",") if h.strip())

    port, secure, site = int(env.get("PORT") or 4180), env.get("HTTPS") == "1", env.get("SITE", "")
    if site not in ("", "shop", "admin"):
        raise ValueError("SITE must be shop, admin or empty")  # a typo must not open both sites
    return Config(
        shop=(env.get("SHOP_HOST") or f"localhost:{port}").lower(),
        admin=(env.get("ADMIN_HOST") or f"admin.localhost:{port}").lower(),
        shop_aliases=hosts("SHOP_ALIASES"),
        admin_aliases=hosts("ADMIN_ALIASES"),
        secure=secure,
        stripe_api=(not secure and env.get("STRIPE_API")) or "https://api.stripe.com",  # override is for local tests only
        mail_gap=int(env.get("MAIL_GAP") or 1000),
        approved=env.get("APPROVED", "1") == "1",  # an empty value counts as not approved
        site=site,
        port=port,
        data_dir=env.get("DATA_DIR") or str(Path(__file__).resolve().parent.parent / "data"),
    )


class Vault(Protocol):
    def seal(self, plain: str) -> str: ...
    def open(self, sealed: str) -> str: ...
    def drop(self, sealed: str) -> None: ...  # never raises; "" is ignored
    def master(self) -> bytes: ...  # 32 bytes
    def create_master(self) -> None: ...  # only if missing


class Files(Protocol):
    def put(self, name: str, data: bytes, mime: str) -> None: ...  # an uploaded picture
    def read(self, root: str, path: str) -> bytes | None: ...  # root: public | uploads | admin
    def outbox(self, to: str, subject: str, text: str, html: str | None) -> None: ...
    def save_setup(self, url: str) -> None: ...
    def clear_setup(self) -> None: ...  # never raises


@dataclass
class Ctx:
    """One request or one job. Always passed first, named x."""
    cfg: Config
    store: Store
    vault: Vault
    files: Files
    smtp: Callable[[], Smtp | None]  # None = mail not connected
    kick: Callable[[], None]  # never raises; call only after the commit
    now: Callable[[], int]  # milliseconds
    deadline: float  # time.monotonic() value
    memo: dict = field(default_factory=dict)

    def left(self) -> float:
        """Seconds to the deadline."""
        return self.deadline - time.monotonic()

    def rows(self, pk: str) -> list[dict]:
        """For showing pages only: decisions that lead to a write read x.store. Do not change the rows."""
        k = ("rows", pk)
        if k not in self.memo:
            self.memo[k] = self.store.query(pk)
        return self.memo[k]

    def conf(self, name: str) -> dict:
        """One SETTING item by its "name", {} if missing. For showing only, like rows."""
        return next((r for r in self.rows("SETTING") if r.get("name") == name), {})

    def forget(self) -> None:
        """Call after every write."""
        self.memo.clear()


def log(level: str, event: str, **data) -> None:
    """One JSON line on stdout. Never pass emails, names, tokens, queries, bodies or cookies."""
    # An object that is no plain value is shown as its class: the text of an exception may hold personal data.
    print(json.dumps({"level": level, "event": event, **data}, default=lambda v: type(v).__name__), flush=True)

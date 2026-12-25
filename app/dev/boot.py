"""Everything the shop needs, on this computer: a pretend DynamoDB in memory, files and mail in DATA_DIR."""
import os
import secrets
import threading
import time
from dataclasses import replace
from pathlib import Path

from dev.ddb import open_table
from dev.vault import LocalVault
from slab import sale, seed
from slab.conf import Ctx, Smtp, load, log
from slab.entry import BASE, inside
from slab.store import Store


def _now() -> int:
    return time.time_ns() // 1_000_000


def _private(path: Path, text: str) -> None:
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8", newline="") as f:
        f.write(text)


class LocalFiles:
    def __init__(self, data_dir: str):
        self.dir = Path(data_dir).resolve()
        self.roots = {"public": BASE / "public", "admin": BASE / "admin", "uploads": self.dir / "uploads"}

    def put(self, name: str, data: bytes, mime: str) -> None:
        (self.roots["uploads"] / name).write_bytes(data)

    def read(self, root: str, path: str) -> bytes | None:
        return inside(self.roots[root], path)

    def outbox(self, to: str, subject: str, text: str, html: str | None) -> None:
        (self.dir / "outbox").mkdir(exist_ok=True)
        name = f"{_now()}-{secrets.token_hex(3)}"
        if html:
            _private(self.dir / "outbox" / (name + ".html"), html)
        _private(self.dir / "outbox" / (name + ".txt"), f"Till: {to}\nÄmne: {subject}\n\n{text}\n")

    def save_setup(self, url: str) -> None:
        _private(self.dir / "setup-link.txt", url + "\n")

    def clear_setup(self) -> None:
        try:
            (self.dir / "setup-link.txt").unlink(missing_ok=True)
        except OSError as e:
            log("ERROR", "setup_link_left", error=type(e).__name__)


class Runner:
    """Does the worker's jobs. One at a time, as the cloud's lease does."""
    def __init__(self, x: Ctx):
        self.x, self.lock, self.wake = x, threading.Lock(), threading.Event()

    def run(self, job: str) -> None:
        from slab import jobs
        with self.lock:
            try:
                jobs.run(fresh(self.x, 80, kick=lambda: None), {"job": job})
            except Exception as e:
                log("ERROR", "job_failed", job=job, error=type(e).__name__)

    def kick(self) -> None:      # without a mail server it is quick, so the mail is there before the answer
        self.wake.set() if self.x.smtp() else self.run("kick")

    def loop(self) -> None:
        tick = time.monotonic() + 120
        while True:
            self.wake.wait(10)
            self.wake.clear()
            due = time.monotonic() >= tick
            if due:
                tick = time.monotonic() + 120
            self.run("tick" if due else "kick")


def fresh(x: Ctx, seconds: float, **over) -> Ctx:
    """The same shop for one more request: its own time limit and memory."""
    return replace(x, deadline=time.monotonic() + seconds, memo={}, **over)


def start(env=os.environ) -> tuple[Ctx, Runner]:
    cfg = load(env)
    os.makedirs(os.path.join(cfg.data_dir, "uploads"), exist_ok=True)
    client, table = open_table(cfg.data_dir)
    user, password, host = env.get("SMTP_USER"), env.get("SMTP_PASS"), env.get("SMTP_HOST")
    smtp = Smtp(host, int(env.get("SMTP_PORT") or 465), user, password, env.get("MAIL_FROM") or user) if host and user and password else None
    x = Ctx(cfg=cfg, store=Store(client, table, _now), vault=LocalVault(os.path.join(cfg.data_dir, "secret.key"), env),
            files=LocalFiles(cfg.data_dir), smtp=lambda: smtp, kick=lambda: None, now=_now, deadline=time.monotonic() + 80)
    runner = Runner(x)
    x.kick = runner.kick
    seed.init(x, new_link=True)
    x.forget()
    sale.fresh(x)                # the price history starts with the shop, as after the worker's init
    return x, runner


def boot(env=os.environ) -> Ctx:
    return start(env)[0]

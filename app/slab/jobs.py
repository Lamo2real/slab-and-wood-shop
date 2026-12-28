"""The worker: direct mails, forgotten payments and the mail queue. Runs every minute and right after a sign-up."""
import time

from slab import admin, mail, market, refunds, sale, seed, stripe
from slab.conf import log
from slab.store import delete, key, put, update

MINUTE = 60_000


def run(x, event: dict) -> dict:
    name = event.get("job")
    if name == "tick":
        return tick(x)
    if name == "kick":
        return kick(x)
    if name == "init":
        done = seed.init(x, bool(event.get("new_link")))
        # The price history starts with the shop. Not fresh: a tick on the empty table may already have marked the day.
        _step(x, "prices", lambda: sale.track(x))
        return done
    if name == "lockdown":
        return lockdown(x)
    raise ValueError("unknown job")


def _step(x, name: str, fn) -> bool:
    """One broken part must not stop the others."""
    x.forget()
    try:
        fn()
        return True
    except Exception as e:
        log("ERROR", "step_failed", step=name, error=type(e).__name__)
        return False


def tick(x) -> dict:
    start = time.monotonic()
    _step(x, "prices", lambda: sale.fresh(x))
    _step(x, "mailbox", lambda: _mailbox(x))
    # Payments must get their turn even when the mail server is slow, so the mails stop in time.
    _step(x, "mails", lambda: send_mails(x, start + 20))
    ok = _step(x, "sweep", lambda: stripe.sweep(x, 20))
    _step(x, "refunds", lambda: refunds.sweep(x))
    _step(x, "pump", lambda: market.pump(x, start + 50))
    if ok:
        log("INFO", "tick_ok")
    return {"ok": ok}


def _mailbox(x) -> None:
    """The shop may not read the mailbox settings, so it is told here whether there is one."""
    ready = int(mail.ready(x))
    if (x.store.get("SETTING", "mail") or {}).get("ready") != ready:
        x.store.write(put("SETTING", "mail", {"name": "mail", "ready": ready}, cond=""))


def kick(x) -> dict:
    start = time.monotonic()
    ok = _step(x, "mails", lambda: send_mails(x, start + 50))
    ok &= _step(x, "pump", lambda: market.pump(x, start + 50))
    return {"ok": ok}


def send_mails(x, until: float) -> None:
    """The mails that somebody is waiting for: orders and questions first, then confirm, code and forgotten password."""
    for j in sorted(x.store.query("JOB"), key=lambda j: "order" not in j):
        sk, now = j["id"], x.now()
        if j["state"] == "sending":
            # Left by a run that stopped halfway. The mail may have gone, so it is not sent again.
            if (j.get("claimed") or 0) < now - 10 * MINUTE:
                x.store.write(delete("JOB", sk, "#state = :sending", sending="sending"))
            continue
        if j["next"] > now:
            continue
        if not mail.ready(x) and not x.cfg.local:
            if "order" in j:        # waits for the mailbox
                continue
            if x.store.write(delete("JOB", sk, "#state = :new", new="new")):
                log("INFO", "mail_not_configured", kind=j["kind"])
            continue
        if time.monotonic() >= until or x.left() <= market.RESERVE:
            return
        if not x.store.write(update("JOB", sk, "SET #state = :sending, #claimed = :now", "#state = :new",
                                    sending="sending", now=now, new="new")):
            continue        # another run took it
        x.forget()
        _send(x, j)


def _send(x, j: dict) -> None:
    sk, again = j["id"], False
    try:
        admin.forgot_mail(x, j["email"]) if j["kind"] == "forgot" else market.send_job(x, j)
    except mail.MailError as e:
        again = not e.maybe_sent        # no answer at the end: it may have arrived, so never twice
        log("INFO", "mail_failed" if again else "mail_unknown", kind=j["kind"], error=str(e))
    except Exception as e:              # nothing was sent: the send function itself only raises MailError
        again = True
        log("ERROR", "mail_failed", kind=j["kind"], error=type(e).__name__)
    # A mail about an order or a question may not get lost, so it is tried for as long as its row is kept, more and more seldom.
    tries, order = j["tries"] + 1, "order" in j
    if again and (tries < 3 or order and x.now() - j["created"] < 14 * 24 * 60 * MINUTE):
        if tries == 3:
            log("ERROR", "mail_late", kind=j["kind"])
        x.store.write(update("JOB", sk, "SET #state = :new, #tries = :tries, #next = :next", new="new",
                             tries=tries, next=x.now() + (min(2 ** tries, 60) if order else 1) * MINUTE))
        return
    if again:
        log("ERROR", "mail_given_up", kind=j["kind"])
    x.store.write(delete("JOB", sk))


def lockdown(x) -> dict:
    """After a restore: the shop is closed, sessions and password links stop working, campaigns are paused and waiting mails are dropped."""
    x.store.write(update("SETTING", "stripe", "SET #closed = :one", one=1))
    for c in x.store.query("CAMPAIGN"):
        x.store.write(update("CAMPAIGN", key(c["id"]), "SET #status = :paused, #error = :why", "#status = :going",
                             paused=market.PAUSED, why=market.RESTORED, going=market.SENDING))
    for j in x.store.query("JOB"):
        x.store.write(delete("JOB", j["id"]))
    # Signed links hold only the number. Numbers given out after the restore point must not come again.
    x.store.write(update("SEQ", "sub", "ADD #n :gap", upsert=True, gap=100_000))
    users = x.store.query("USER")
    for u in users:
        x.store.write(update("USER", key(u["id"]), "SET #epoch = #epoch + :one, #link_sha = :none",
                             one=1, none=""))
    x.forget()
    return {"users": len(users)}

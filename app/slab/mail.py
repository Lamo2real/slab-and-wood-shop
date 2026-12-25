"""Sends mail through the shop's own mailbox (SMTP over TLS). On your own computer, without settings, it goes to x.files.outbox."""
import base64
import re
import secrets
import socket
import ssl
import time
from email.utils import formatdate

NAME = "Näfveqvarns Slab & Wood Shop"
SILENT, CLOSED = "Mejlservern svarar inte", "Mejlservern stängde"


class MailError(Exception):
    def __init__(self, message: str, maybe_sent: bool = False):
        super().__init__(message)
        self.message, self.maybe_sent = message, maybe_sent    # maybe_sent: the server got it all but never answered


def _b64(s: str) -> str:
    # JavaScript writes half an emoji as U+FFFD; plain encode() would raise on it.
    return base64.b64encode(s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode()).decode()


def _mailbox(x):
    s = x.smtp()
    return s if s and s.host and s.user and s.password else None


def ready(x) -> bool:
    return _mailbox(x) is not None


def own(x) -> str:
    """The shop's own address: the one its mails come from."""
    s = _mailbox(x)
    return s.sender or s.user if s else "test@localhost"


def _message(x, sender, to, subject, text, html, headers) -> str:
    def part(kind, s):
        return [f"Content-Type: text/{kind}; charset=utf-8", "Content-Transfer-Encoding: base64", "",
                re.sub(r".{76}", lambda m: m[0] + "\r\n", _b64(s))]
    cut = "del-" + secrets.token_hex(12)
    # Base64 lines never start with a dot, so no line needs an extra one.
    return "\r\n".join([
        f"From: =?UTF-8?B?{_b64(NAME)}?= <{sender}>", f"To: <{to}>", f"Subject: =?UTF-8?B?{_b64(subject)}?=",
        "Date: " + formatdate(x.now() / 1000, usegmt=True).replace("GMT", "+0000"),
        f"Message-ID: <{secrets.token_hex(16)}@{sender.partition('@')[2] or 'localhost'}>",
        *(f"{k}: {v}" for k, v in (headers or {}).items()), "MIME-Version: 1.0",
        *([f'Content-Type: multipart/alternative; boundary="{cut}"', "", "--" + cut, *part("plain", text),
           "--" + cut, *part("html", html), f"--{cut}--"] if html else part("plain", text)), "."])


class _Talk:
    """One conversation with the mail server. Every wait shares the same end time."""

    def __init__(self, host: str, port: int, end: float):
        self.end, self.buf, self.s = end, b"", None
        ctx = ssl.create_default_context()
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT    # as Node: some mail servers have slightly odd certificates
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        for i, (family, kind, proto, _, addr) in enumerate(found):
            raw = socket.socket(family, kind, proto)
            try:
                raw.settimeout(self.left() / (len(found) - i))     # a silent address must leave time for the next
                raw.connect(addr)
                break
            except OSError:
                raw.close()
                if i == len(found) - 1:
                    raise
        try:
            raw.settimeout(self.left())
            self.s = ctx.wrap_socket(raw, server_hostname=host)
        except BaseException:
            raw.close()
            raise

    def left(self) -> float:
        n = self.end - time.monotonic()
        if n <= 0:
            raise TimeoutError
        return n

    def write(self, line: str) -> None:
        d = memoryview((line + "\r\n").encode())
        while d:
            self.s.settimeout(self.left())
            d = d[self.s.send(d):]

    def want(self, code: int) -> None:
        while not (m := re.match(rb"(?:[0-9]{3}-[^\r\n]*\r\n)*([0-9]{3})(?: [^\r\n]*)?\r\n", self.buf)):
            self.s.settimeout(self.left())
            d = self.s.recv(4096)
            if not d or len(self.buf) > 65536:
                raise ConnectionError(CLOSED)
            self.buf += d
        self.buf = self.buf[m.end():]
        if m[1][:1] != str(code)[:1].encode():
            raise MailError("Mejlservern svarade " + m[1].decode())    # a clear no, whenever it comes

    def say(self, line: str, code: int) -> None:
        self.write(line)
        self.want(code)


def send(x, to, subject, text, html=None, headers=None) -> None:
    if re.search(r"[\r\n<>]", to):
        raise MailError("Ogiltig mottagare")
    talk, written = None, False
    try:
        box = _mailbox(x)
        if not box:
            if not x.cfg.local:  # the setting was removed while mails were being sent
                raise MailError("E-post är inte inkopplad")
            x.files.outbox(to, subject, text, html)
            return
        end = time.monotonic() + min(20, x.left() - 3)
        sender = box.sender or box.user
        msg = _message(x, sender, to, subject, text, html, headers)
        talk = _Talk(box.host, box.port, end)
        talk.want(220)
        talk.say("EHLO localhost", 250)
        talk.say("AUTH PLAIN " + _b64(f"\0{box.user}\0{box.password}"), 235)
        talk.say(f"MAIL FROM:<{sender}>", 250)
        talk.say(f"RCPT TO:<{to}>", 250)
        talk.say("DATA", 354)
        talk.write(msg)
        written = True
        talk.want(250)
        try:
            talk.write("QUIT")
        except OSError:
            pass                           # the mail is already accepted
    except MailError:
        raise
    except Exception as e:                 # network, certificate, name lookup, settings
        why = SILENT if isinstance(e, TimeoutError) else CLOSED if isinstance(e, ConnectionError) else type(e).__name__
        raise MailError(why, written) from e
    finally:
        if talk:
            talk.s.close()

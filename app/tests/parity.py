"""Does the Python shop answer exactly like the Node shop did?

Runs one long script (a whole shop life: closed, first account, payments, codes, sales, statistics, campaigns) against
two servers with empty temporary data, and compares every answer byte for byte: status, all headers, cookies, body,
what each asked of Stripe and every email. Only values that must be random or that are the time right now are masked.

    python tests/parity.py                     Node against Python; golden.json against Python once server.js is gone
    python tests/parity.py --save              the same, and writes golden.json if nothing differs
    python tests/parity.py --golden            golden.json against Python
    python tests/parity.py --accept            the same, then writes Python's answers as the new golden.json, after a wanted change
    python tests/parity.py --right node        Node against Node: proves that the script and the masks are stable
    options: --file PATH (another golden.json), --keep (keep the temporary folders), --show N (differences to print),
             --list (print every step with its answer)

Not covered, because the plan accepts the difference or a local server cannot do it: pictures above 4.4 MB, broken
UTF-8 in JSON, reuse of a deleted row's id, limits after a restart, buyers at the same moment, real webhooks.
"""
import argparse, base64, hashlib, http.client, json, os, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode

APP = Path(__file__).resolve().parent.parent
SHOP, ADM = "parity.localhost:4400", "admin.parity.localhost:4400"     # both servers say the same address
MASTER = "5a" * 32                                                      # the same on both, so signed links must be equal
KEY, TKEY, NOKEY = "rk_live_" + "pretend0001", "rk_test_" + "pretend0002", "rk_test_" + "norights003"
PASS = "ett-provlosen-123"
SKIP = {"date", "connection", "keep-alive", "transfer-encoding", "content-length", "server"}      # belong to the transport


# ---------- a pretend Stripe, one per server, so both hand out cs_1, cs_2, … ----------
class Stripe:
    def __init__(self):
        self.pages, self.idem, self.calls, self.fail, me = {}, {}, [], 0, self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def do_GET(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
                code, o = me.answer(self.command, self.path, self.headers, raw); b = b"<html>" if o is None else json.dumps(o).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            do_POST = do_DELETE = do_GET
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H); self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def answer(self, method, path, head, raw):
        idem, key = head.get("idempotency-key") or "", (head.get("authorization") or "").removeprefix("Bearer ")
        who = {KEY: "live", TKEY: "test", NOKEY: "norights"}.get(key, "unknown")
        self.calls.append(f"{method} {path} key={who} idem={idem} {raw}")
        err = lambda code, m: (code, {"error": {"message": m}})
        if who == "unknown": return err(401, "bad key")
        if who == "norights": return err(403, "no <rights>")
        if self.fail == 1: return 200, None                  # an answer that cannot be read counts as no answer
        if self.fail == 409: self.fail = 0; return err(409, "busy")  # once: still working on the first click
        if self.fail: return err(self.fail, "down")
        m = re.fullmatch(r"/v1/checkout/sessions(?:/(\w+)(/expire)?)?", path)
        if not m: return err(404, "no")
        if not m[1]:
            if idem not in self.idem:
                b, id = {k: v[0] for k, v in parse_qs(raw).items()}, f"cs_{len(self.pages) + 1}"
                self.idem[idem] = self.pages[id] = {
                    "id": id, "url": "https://checkout.stripe.com/c/" + id, "status": "open", "payment_status": "unpaid",
                    "amount_total": int(b["line_items[0][price_data][unit_amount]"]), "currency": b["line_items[0][price_data][currency]"],
                    "client_reference_id": b["client_reference_id"], "success": b["success_url"], "cancel": b["cancel_url"]}
            return 200, self.idem[idem]
        o = self.pages.get(m[1])
        if not o: return err(404, "missing")
        if m[2]:
            if o["status"] != "open": return err(400, "not open")
            o["status"] = "expired"
        return 200, o


# ---------- one server ----------
def free_port():
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

@dataclass
class Answer:
    code: int; head: dict; cookies: list; body: bytes; calls: list = field(default_factory=list)
    @property
    def text(self): return self.body.decode("utf-8", "replace")
    @property
    def j(self): return json.loads(self.body)

class Side:
    def __init__(self, kind, home, secure=False):
        self.kind, self.v, self.sid, self.pv, self.mails = kind, {}, "", "", 0
        self.dir = Path(home) / kind; self.dir.mkdir(parents=True); self.stripe, self.port = Stripe(), free_port()
        # A clean environment: nothing of the developer's own keys, mailbox or AWS profile can reach the servers.
        env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "LANG") if k in os.environ} | {
            "HOME": str(self.dir), "AWS_CONFIG_FILE": os.devnull, "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_EC2_METADATA_DISABLED": "true",
            "PYTHONDONTWRITEBYTECODE": "1", "PORT": str(self.port), "DATA_DIR": str(self.dir / "data"), "SHOP_HOST": SHOP, "ADMIN_HOST": ADM,
            "SECRET_KEY": MASTER, "STRIPE_API": self.stripe.url}
        self.shop, self.adm = SHOP, ADM
        if secure: self.shop, self.adm = "example.test", "admin.example.test"; env |= {"HTTPS": "1", "SHOP_HOST": self.shop, "ADMIN_HOST": self.adm}
        self.scheme = "https" if secure else "http"
        cmd = [shutil.which("node") or "node", "server.js"] if kind.startswith("node") else [sys.executable, "-m", "dev.server"]
        self.err = open(self.dir / "stderr.txt", "w+")
        self.proc = subprocess.Popen(cmd, cwd=APP, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self.err, text=True)
        self.up = threading.Event(); threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:                       # keeps reading, so a talkative server never blocks
            if "Admin:" in line: self.up.set()
        self.up.set()

    def ready(self):
        self.up.wait(60)
        if self.proc.poll() is not None or not self.up.is_set(): raise SystemExit(f"{self.kind} did not start:\n{self.errors()}")

    def errors(self): self.err.flush(); return (self.dir / "stderr.txt").read_text()[-3000:]
    def stop(self): self.proc.terminate(); self.proc.wait(10); self.err.close(); self.stripe.http.shutdown(); self.stripe.http.server_close()

    def ask(self, host, method, path, body=None, cookie=None, origin=True, head=None):
        host = {"shop": self.shop, "adm": self.adm}.get(host, host)
        if cookie is None: cookie = self.sid if host == self.adm else self.pv
        if isinstance(body, dict) and host != self.adm: body = urlencode(body)
        elif isinstance(body, (dict, list)): body = json.dumps(body, ensure_ascii=False)
        body = body.encode() if isinstance(body, str) else body
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30); self.stripe.calls.clear()
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True); c.putheader("Host", host)
            if cookie: c.putheader("Cookie", cookie)
            if origin is True and method not in ("GET", "HEAD"): origin = f"{self.scheme}://{host}"
            if isinstance(origin, str): c.putheader("Origin", origin)
            for k, v in (head or {}).items(): c.putheader(k, v)
            if body is not None or method not in ("GET", "HEAD"): c.putheader("Content-Length", str(len(body or b"")))
            c.endheaders(body or None); r = c.getresponse(); b = r.read()
        finally: c.close()
        h = {}
        for k, v in r.getheaders():
            if (k := k.lower()) not in SKIP and k != "set-cookie" and v: h[k] = f"{h[k]}, {v}" if k in h else v
        return Answer(r.status, h, r.headers.get_all("set-cookie") or [], b, list(self.stripe.calls))

    # Shortcuts for the script; these answers are not compared, the steps that use them are.
    def api(self, path): return self.ask("adm", "GET", "/api/" + path).j
    def product(self, slug, **x): return {**next(p for p in self.api("products") if p["slug"] == slug), **x}
    def row(self, kind, where): return next(r for r in self.api(kind) if where(r))
    def page(self): return self.stripe.pages[max(self.stripe.pages, key=lambda k: int(k[3:]))]          # the newest payment page
    def back(self, which): return self.page()[which].replace(f"{self.scheme}://{self.shop}", "")
    def order(self): return self.row("orders", lambda o: o["ref"] == self.page()["client_reference_id"])
    def outbox(self): return sorted((self.dir / "data" / "outbox").glob("*.txt"))
    def link(self, to, word):                                # the newest link with this word in the mails to one address
        for f in reversed(self.outbox()):
            t = f.read_text()
            if t.startswith(f"Till: {to}\n") and (m := re.search(r"https?://\S*" + word + r"\S*", t)): return re.sub(r"https?://[^/]+", "", m[0])
        raise LookupError(f"no {word} mail to {to}")


# ---------- masks: only what is random, or the time right now ----------
MONTHS = "januari februari mars april maj juni juli augusti september oktober november december".split()

def mask(t):
    now = time.time()
    def iso(m):
        d = now - datetime.fromisoformat(m[0]).timestamp()
        return "<now>" if -5 < d < 900 else m[0]             # another time than now is a real difference and stays visible
    def ticket(m): return f"<now+{round((int(m[1]) / 1000 - now) / 60)}min>.<mac>"
    def expires(m): return f"expires_at=<now+{round((int(m[1]) - now) / 60)}min>"
    def closes(m): return '"expires":<half an hour after the order>' if -900 < int(m[1]) - now <= 1860 else m[0]
    for a, b in ((r'"expires":(\d{10})(?!\d)', closes), (r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", iso), (r"(?<!\d)(\d{13})\.[\w-]{43}(?![\w-])", ticket), (r"expires_at=(\d{10})(?!\d)", expires),
                 (r"NS-[0-9A-F]{8}(?![0-9A-Za-z])", "<ref>"), (r"HEJ-[A-HJ-NP-Z2-9]{8}(?![0-9A-Za-z])", "<code>"),
                 (r"(sid=|/losenord/|/start/)[\w-]{43}(?![\w-])", r"\1<token>"), (r"kop=[\w-]{32}(?![\w-])", "kop=<token>"), (r"(?<![0-9a-f])(?:[0-9a-f]{36}|[0-9a-f]{24})(?![0-9a-f])", "<hex>")):
        t = re.sub(a, b, t, flags=re.ASCII)
    return t

def terms(t):
    """Returns and refunds exist only in Python (slab/returns.py, tested in tests/test_returns.py). Its order mail ends with the terms."""
    t = re.sub(r"\n\nVillkor för ditt köp\n\n.*?(?=\n\nNäfveqvarns Slab & Wood Shop, )", "", t, flags=re.S)
    return re.sub(r'<p style="margin:0 0 14px">Villkor för ditt köp</p>.*?(?=</td>)', "", t, flags=re.S)

def stockholm(now):                                          # summer time: last Sunday of March to last Sunday of October, 01:00 UTC
    last = lambda m: (d := datetime(now.year, m, 31, 1, tzinfo=timezone.utc)) - timedelta(days=(d.weekday() + 1) % 7)
    return now + timedelta(hours=2 if last(3) <= now < last(10) else 1)

def mask_day(name, t):
    """For golden.json only, which is read on another day: today, the last day of a welcome code, and the calendar of the statistics."""
    now = datetime.now(timezone.utc); end = now + timedelta(days=30)
    if "/api/stats" in name and t.startswith('{"period"'):
        j = json.loads(t); j["bars"] = [{"kr": b["kr"], "n": b["n"]} for b in j["bars"] if b["n"]]
        t = re.sub(r"\d{4}-\d\d(-\d\d)?", "<day>", json.dumps(j, ensure_ascii=False, separators=(",", ":")))
    if "/api/" in name: t = t.replace(stockholm(now).date().isoformat(), "<today>").replace(now.date().isoformat(), "<today>")
    return t.replace(f"{end.day} {MONTHS[end.month - 1]} {end.year}", "<today+30>")


# ---------- comparing ----------
def record(name, a):
    kind = a.head.get("content-type", ""); r = {"name": name, "code": a.code, "head": {k: mask(v) for k, v in sorted(a.head.items())}}
    if a.cookies: r["cookies"] = [mask(c) for c in a.cookies]
    if a.calls: r["stripe"] = [mask(c) for c in a.calls]
    text = "html" in kind or "plain" in kind or "json" in kind or not kind      # of files only the fingerprint
    r["body"] = mask(a.text) if text else f"{len(a.body)} bytes, sha256 {hashlib.sha256(a.body).hexdigest()}"
    return r

def first_diff(a, b):
    a, b = (x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, indent=1) for x in (a, b))
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b))); s = max(0, i - 70)
    return f"at {i}\n      expected …{a[s:i + 110]!r}\n      got      …{b[s:i + 110]!r}"

PIECE = re.compile(r'(?=<section|<header|<footer|<aside|<div class="card|<article|<tr>|\n)')     # pages share most pieces
def save(path, records):
    parts, out = {}, []
    for r in records: out.append({**r, "body": [parts.setdefault(p, len(parts)) for p in PIECE.split(r["body"])]})
    path.write_text(json.dumps({"parts": list(parts), "answers": out}, ensure_ascii=False, indent=0) + "\n")
def load(path):
    g = json.loads(path.read_text()); return [{**r, "body": "".join(g["parts"][i] for i in r["body"])} for r in g["answers"]]

class Run:
    def __init__(self, sides, golden=None):
        self.sides, self.golden, self.records, self.bad, self.seen = sides, golden, [], [], {}

    def each(self, fn):                                      # the servers work at the same time, each on its own thread
        out = [None] * len(self.sides)
        def go(i):
            try: out[i] = fn(self.sides[i])
            except Exception as e: out[i] = e
        T = [threading.Thread(target=go, args=(i,)) for i in range(len(self.sides))]
        for t in T: t.start()
        for t in T: t.join()
        return out

    def compare(self, name, out):
        self.seen[name] = n = self.seen.get(name, 0) + 1; name = f"{len(self.records) + 1:03d} {name}" + (f" ({n})" if n > 1 else "")
        rec = [{"name": name, "code": f"{type(a).__name__}: {a}", "head": {}, "body": ""} if isinstance(a, Exception) else record(name, a) for a in out]
        self.records.append(rec[0]); got = rec[-1]
        if self.golden is None: want = rec[0]
        else:
            i = len(self.records) - 1; want = self.golden[i] if i < len(self.golden) else {"name": "nothing"}
            got = {**got, "body": mask_day(name, got["body"])}
        for k in ("name", "code", "head", "cookies", "stripe", "body"):
            if want.get(k) != got.get(k): self.bad.append((name, f"{k} {first_diff(want.get(k) or '', got.get(k) or '')}"))
        # A step that fails the same way on both sides would prove nothing.
        if isinstance(out[0], Exception) or not isinstance(rec[0]["code"], int) or rec[0]["code"] == 500 and self.golden is None:
            self.bad.append((name, f"the script itself is wrong here: {rec[0]['code']} {rec[0]['body'][:200]}"))
        return out

    def step(self, host, method, path, body=None, *, note="", keep=None, until=None, **o):
        """One request to every server. path, body and options may be functions of the side, for values that differ."""
        val = lambda x, s: x(s) if callable(x) else x
        def go(s):
            end = time.monotonic() + 15
            while True:
                a = s.ask(host, method, val(path, s), val(body, s), **{k: val(v, s) for k, v in o.items()})
                if not until or until(a) or time.monotonic() > end: break
                time.sleep(.05)
            if keep: keep(s, a)
            return a
        shown = path if isinstance(path, str) else "…"
        return self.compare(f"{host} {method} {shown[:90]}" + (f" [{note}]" if note else ""), self.each(go))

    def get(self, path, **o): return self.step("shop", "GET", path, **o)
    def post(self, path, body=None, **o): return self.step("shop", "POST", path, body, **o)
    def api(self, path, method="GET", body=None, **o):
        return self.step("adm", method, (lambda s: "/api/" + path(s)) if callable(path) else "/api/" + path, body, **({"note": "api"} if callable(path) else {}) | o)
    def do(self, fn):                                        # changes the pretend Stripe or remembers a value; nothing to compare
        for e in self.each(fn):
            if isinstance(e, Exception): self.bad.append((f"after {len(self.records):03d}", f"preparation failed: {type(e).__name__}: {e}"))

    def mail(self, n, note):
        """Exactly n new emails, with the same text and HTML."""
        def go(s):
            end = time.monotonic() + (15 if n else .25)
            while len(s.outbox()) < s.mails + (n or 1) and time.monotonic() < end: time.sleep(.02)
            time.sleep(.05); new = s.outbox()[s.mails:]; s.mails += len(new)
            return Answer(len(new), {}, [], "\n=====\n".join(sorted((terms(f.read_text() + "\n-----\n" + (h.read_text() if (h := f.with_suffix(".html")).exists() else "no html")) for f in new), key=mask)).encode())
        out = self.compare(f"mail: {note}", self.each(go))
        if not isinstance(out[0], Exception) and out[0].code != n: self.bad.append((note, f"expected {n} emails, the first server sent {out[0].code}"))


# ---------- the script ----------
def sid(s, a): s.sid = a.cookies[0].split(";")[0]
def buy(r, slug, pris, note="", **x):
    r.post("/kassa/" + slug, {"pris": pris, "butik": "Stockholm", "namn": "Test Kund", "telefon": "070-000 00 00", "epost": "kund@example.test", "ort": "118 20  göteborg", **x}, note=note)
def paid(s): s.page().update(status="complete", payment_status="paid")
def success(r, note="tack"): r.get(lambda s: s.back("success"), note=note)
def cancel(r, note="avbruten"): r.get(lambda s: s.back("cancel"), note=note)
def edit(r, slug, note="", **x): r.api(lambda s: f"products/{s.product(slug)['id']}", "PUT", lambda s: s.product(slug, **x), note=note or f"edit {slug} {x}")
def order(r, method, body=None, note=""): r.api(lambda s: f"orders/{s.order()['id']}", method, body, note=note or f"order {method} {body}")

PAGES = ("/ /sortiment /bordsplankor /specialtra /mobler /prislista /aktuellt /kundgalleri /butiker /om-oss /kontakt /meny /nyhetsbrev /index").split()
PLANK = {"name": "Ek <script>alert(1)</script> åäö & 'Ö'", "category": "bordsplankor", "wood": "Ek", "size": "1 × 2", "fit": "", "descr": '"x" <b>\nrad två', "price": "5000",
         "price_text": "", "price_note": "", "buy_online": 1, "stock": 2, "published": 1, "sort": 1, "specs": [{"l": "Kant", "v": "Rå"}], "images": ["/img/hero.jpg"]}

def opening(r):
    for p in ("/", "/bordsplankor", "/kassa/bookmatch-ek", "/api/me", "/uploads/x.jpg", "/img/finns-inte.jpg", "/tack", "/avsluta", "/bekrafta?t=1.x"): r.get(p, note="closed")
    r.step("evil.example", "GET", "/"); r.step(ADM.upper(), "GET", "/api/start"); r.post("/fraga", {"namn": "A"}, note="closed")
    # Files, methods, origins and strange addresses
    for p in ("/style.css", "/motion.js", "/sound.js", "/style.css?v=1", "/img/hero.jpg", "/img/seal.png", "/font/Inter.woff2", "/font/SlabFacett.ttf", "/img/../style.css", "/img/%2e%2e/style.css",
              "/img/..%2fstyle.css", "/img/..%2f..%2fserver.js", "/img/", "//evil.example/style.css", "/img\\hero.jpg", "/./style.css", "/%", "/%zz", "/%ff", "/%25", "/%252e", "/server.js", "/STYLE", "/%C3%A5"): r.get(p)
    for p in ("/", "/index.html", "/app.js", "/stats.js", "/sound.js", "/app.css", "/app.webmanifest", "/sw.js", "/icon-180.png", "/img/hero.jpg", "/font/Inter.woff2", "/finns-inte", "/style.css", "/../data/shop.db", "/%2e%2e/data/shop.db",
              "/uploads/..%2fsecret.key", "/uploads/../secret.key", "/server.js", "/%zz"): r.step("adm", "GET", p)
    for h, m, p in (("shop", "HEAD", "/"), ("shop", "HEAD", "/style.css"), ("adm", "HEAD", "/"), ("adm", "HEAD", "/api/start"), ("shop", "PUT", "/"), ("shop", "OPTIONS", "/"), ("adm", "POST", "/"), ("shop", "POST", "/style.css")): r.step(h, m, p)
    for h, p, o in (("shop", "/fraga", False), ("shop", "/fraga", "null"), ("shop", "/fraga", "https://" + SHOP), ("shop", "/fraga", "http://" + ADM), ("adm", "/api/login", "http://" + SHOP), ("adm", "/api/upload", False), ("shop", "/avsluta?t=1.x", False)):
        r.step(h, "POST", p, b"", origin=o, note=f"origin {o}")
    r.post("/stripe/webhook", b"{}", origin=False); r.get("/stripe/webhook"); r.post("/fraga", b"a=" + b"x" * 20000, note="20 002 bytes")
    # Nobody is logged in
    for p in ("me", "products", "prices", "stores", "posts", "orders", "stripe", "users", "settings", "sales", "stats", "stats/12m", "woods", "templates", "waits", "welcome", "subscribers", "discounts", "campaigns", "finns-inte", ""): r.api(p)
    r.api("upload", "POST", b"x"); r.api("stripe", "DELETE", {}); r.api("logout", "POST", {}); r.api("start"); r.api("login", "GET")
    for b in (b"", b"{", b"null", b"[]", b'"x"', b"5", b"{'a':1}", b'{"a":NaN}', b'{"a":1,}', b"x" * 200001): r.api("login", "POST", b, note=repr(b[:12]))
    # The first account
    f = {"username": "admin", "email": "Agare@example.test", "password": PASS}
    for x in ({"password": "kort"}, {"password": 1234567890}, {"password": "x" * 201}, {"email": "x"}, {"email": ""}, {"email": "a@b.se\r\nBcc: c@d.se"}, {"email": "a" * 200 + "@b.se"}, {"username": ""}, {"username": "a@b"}, {"username": "x" * 61}):
        r.api("setup", "POST", f | x, note=str(x)[:40])
    r.api("setup", "POST", f, keep=sid, note="ok"); r.api("setup", "POST", f, note="again"); r.api("start"); r.api("me")
    r.api("login", "POST", {"username": "admin", "password": "fel"}); r.api("login", "POST", {"username": " Agare@Example.test ", "password": PASS}, note="by email"); r.api("login", "POST", {"username": "ADMIN", "password": PASS}, keep=sid)
    for i in range(6): r.api("login", "POST", {"username": "gissa", "password": "x"}, note="lockout")
    r.api("products", "POST", b"{", note="broken JSON"); r.api("products", "POST", b"[]", note="list"); r.api("me", "HEAD"); r.api("me", "DELETE"); r.api("me/x"); r.api("me", cookie="x=1; sid=fel")
    r.api("preview", "POST", {}, keep=lambda s, a: s.v.update(url=a.j["url"].replace("http://" + SHOP, "")))
    r.get("/forhandsvisa?t=9999999999999.x"); r.get("/forhandsvisa"); r.get(lambda s: s.v["url"], note="preview", keep=lambda s, a: setattr(s, "pv", a.cookies[0].split(";")[0])); r.get("/", cookie="pv=9999999999999.x")

def content(r):
    for p in PAGES: r.get(p)
    for p in ("/index.html", "/kassa", "/tom", "/constructor", "/finns-inte", "/kassa/finns-inte", "/kassa/breda-ekplankor", "/produkt/finns-inte", "/produkt/Bookmatch-Ek", "/bordsplankor/", "/bordsplankor?tra=Ek", "/bordsplankor?tra=Valn%C3%B6t",
              "/bordsplankor?tra=", "/bordsplankor?tra=a+%22b%22&tra=Ek", "/kontakt?produkt=1", "/kontakt?produkt=0x2", "/kontakt?produkt=+3+", "/kontakt?produkt=1.5", "/kontakt?produkt=x", "/kontakt?skickat", "/nyhetsbrev?tack", "/nyhetsbrev?tack=1",
              "/bekrafta", "/avsluta", "/avsluta?klart", "/avsluta?test", "/avsluta?t=5.x", "/tack?o=NS-0&t=x", "/kassa-avbruten", "/?kod=ab", "/?kod=nej-1", "/kassa/bookmatch-ek"): r.get(p)
    for slug in ("bookmatch-ek", "trissa-i-alm", "breda-ekplankor", "soffbord-turkisk-valnot", "bordsskiva-amerikansk-valnot", "kniv"): r.get("/produkt/" + slug)
    r.get("/", cookie=lambda s: s.pv + "; kod=NEJ"); r.step("shop", "HEAD", "/bordsplankor"); r.step("shop", "HEAD", "/finns-inte")
    for p in ("products", "prices", "stores", "posts", "orders", "stripe", "users", "settings", "sales", "stats", "stats/3m", "stats/12m", "stats/2024-02", "woods", "templates", "waits", "welcome", "subscribers", "discounts", "campaigns"): r.api(p)
    for p in ("finns-inte", "constructor", "", "stats/x", "stats/2026-13", "stats/2999-01", "stats/3m;", "products/1", "campaigns/99", "upload"): r.api(p)
    for m, p in (("PATCH", "products/1"), ("PATCH", "sales/1"), ("DELETE", "stores/1"), ("POST", "stores"), ("PUT", "products/999"), ("DELETE", "products/x"), ("PUT", "orders/9"), ("DELETE", "sales/9"), ("PUT", "discounts/9"), ("POST", "campaigns/9/send"), ("PATCH", "users/1"), ("POST", "stats"), ("PATCH", "discounts/1"), ("POST", "me")): r.api(p, m, {})
    # Products: every check, and numbers written the way JavaScript reads them
    for x in ({"price": -1}, {"price": "1,5"}, {"price": ""}, {"price": 1.5}, {"price": "12.00"}, {"price": "12 00"}, {"price": "1.5e3"}, {"price": 1e9}, {"stock": ""}, {"stock": None}, {"stock": 100001}, {"sort": "x"}, {"name": ""}, {"name": " \t"}, {"name": "x" * 121}, {"category": "x"}, {"category": None}, {"wood": "x" * 61}, {"soon_text": "x" * 27},
              {"descr": "x" * 3001}, {"images": ["https://evil.example/a.jpg"]}, {"images": "x"}, {"images": ["/img/a.jpg\n"]}, {"images": ["/img/å.jpg"]}, {"images": ["/img/a.jpg"] * 13}, {"specs": "x"}, {"specs": [{}]}, {"specs": [{"l": "a"}]}, {"specs": [{"l": "a", "v": "b"}] * 21}):
        r.api("products", "POST", PLANK | x, note=str(x)[:40])
    r.api("products", "POST", PLANK, note="ok"); r.api("products", "POST", PLANK, note="same name")
    r.api("products", "POST", {**PLANK, "name": "Å" * 70 + " É!", "price": " 0x10 ", "stock": "1e1", "sort": True, "buy_online": "0", "published": [], "soon": 1, "wood": 12, "size": None, "fit": True, "images": [], "specs": [{"l": 5, "v": 1.0}], "extra": 1}, note="odd types")
    r.api("products", "POST", {"name": "!!!", "category": "mobler", "price": None, "price_text": "Från <5>", "stock": 0, "specs": [], "images": []}, note="few fields"); r.api("products")
    r.get("/bordsplankor"); r.get("/mobler"); r.get("/produkt/ek-script-alert-1-script-aao-o"); r.get("/produkt/produkt")
    edit(r, "ek-script-alert-1-script-aao-o", price=6100); edit(r, "ek-script-alert-1-script-aao-o", price="6.100"); edit(r, "ek-script-alert-1-script-aao-o", price="6\u00a0100"); r.api("products/14", "PUT", {**PLANK, "version": 1}, note="old version"); r.api("products/14", "PUT", PLANK, note="no version")
    r.get("/produkt/ek-script-alert-1-script-aao-o"); edit(r, "ek-script-alert-1-script-aao-o", published=0); r.get("/produkt/ek-script-alert-1-script-aao-o"); r.get("/kontakt?produkt=14")
    # Prices, shops, news, notices
    P = {"species": "Ask", "label": "Ny <rad>", "dim": "", "amount": 1234567, "unit": "kr st"}
    for x in ({"species": ""}, {"label": "x" * 161}, {"unit": "x"}, {"amount": "a"}, {"amount": True}, {"amount": [7]}, {"amount": {}}, {"amount": None, "species": "Örtfläta"}, {"species": "Zebrano"}, {"species": "Zebrano", "unit": "På förfrågan"}): r.api("prices", "POST", P | x, note=str(x)[:40])
    r.api("prices/1", "PUT", lambda s: {**s.api("prices")[0], "amount": 98765}, note="ok"); r.api("prices/1", "PUT", P | {"version": 1}, note="old"); r.api("prices/2", "DELETE"); r.api("prices/2", "DELETE"); r.get("/prislista")
    store = lambda s: {**s.api("stores")[0], "hours": ["07–23", " <b> ", "", "", "", "", ""]}
    r.api("stores/1", "PUT", store, note="ok"); r.api("stores/1", "PUT", store, note="again"); r.api("stores/2", "PUT", {"hours": []}); r.api("stores/2", "PUT", {"name": "", "hours": [""] * 7}); r.get("/butiker")
    N = {"date": "2026-02-31", "title": "Prov <nyhet>", "body": "Hej\n\nDu\ndär \n \n\nslut", "images": ["/img/hero.jpg"], "published": 1}
    for x in ({"date": "2026-13-01"}, {"date": "x"}, {"date": None}, {"title": ""}, {"body": " "}, {}): r.api("posts", "POST", N | x, note=str(x))
    r.api("posts/6", "PUT", {**N, "title": "Ändrad", "version": "1"}); r.get("/aktuellt")
    r.api("settings", "PUT", {"notice": "Prov <rad>", "site_open": "1", "stripe_key": "x"}); r.api("settings", "PUT", {"notice": "Ny", "special_title": "x" * 101}, note="half"); r.api("settings"); r.get("/", note="notice")
    r.api("settings", "PUT", {"special_title": "T&T", "special_text": None, "special_rows": "Utan kolon\n\nA: b: c\n :x\nJulafton 24/12 10:00–13:00\nLund:10:00"}); r.get("/butiker", note="special hours"); r.api("settings", "PUT", {"notice": "", "special_title": ""}); r.get("/butiker", note="no special hours")
    # Pictures: the content decides, not the name
    for b in (b"<svg onload=alert(1)>", b"", b"RIFF0000WEBX"): r.api("upload", "POST", b, note=repr(b))
    for b in (b"\xff\xd8\xff" + bytes(range(256)), b"\x89PNG\r\n\x1a\n" + b"p" * 9, b"RIFF0000WEBP" + b"w" * 9):
        r.api("upload", "POST", b, note=repr(b[:4]), keep=lambda s, a: s.v.update(pic=a.j["url"])); r.get(lambda s: s.v["pic"], note="picture"); r.step("adm", "GET", lambda s: s.v["pic"], note="picture")
    # Wood list and templates
    for b in ({"name": "Björk"}, {"name": "björk"}, {"name": "ålm"}, {"name": "Ében"}, {"name": ""}, {"name": "x" * 61}): r.api("woods", "POST", b)
    r.api("woods/1", "DELETE"); r.api("woods/x", "DELETE"); r.api("templates", "POST", {"name": "Min mall", "from": "1"}); r.api("templates", "POST", {"name": "x", "from": 99}); r.api("templates", "POST", {"name": "", "from": 1}); r.api("templates/1", "DELETE")

def money(r):
    r.api("stripe", "PUT", {"open": True}, note="not connected"); r.api("stripe", "PUT", {"steps": [3, 1, 9, "2"]}); r.api("stripe", "PUT", {}); r.api("stripe", "PUT", {"open": 0, "steps": "x"})
    for k in ("pk_live_abcdefghijk", "sk_live_abcdefghijk", "hej", "", None, "rk_live_kort", "rk_live_" + "wrongwrong", NOKEY): r.api("stripe", "POST", {"key": k, "password": PASS}, note=str(k)[:12])
    r.api("stripe", "POST", {"key": TKEY, "password": "fel"}); r.api("stripe", "DELETE", {"password": ""})
    r.do(lambda s: setattr(s.stripe, "fail", 500)); r.api("stripe", "POST", {"key": TKEY, "password": PASS}, note="Stripe down"); r.do(lambda s: setattr(s.stripe, "fail", 1)); r.api("stripe", "POST", {"key": TKEY, "password": PASS}, note="Stripe unreadable"); r.do(lambda s: setattr(s.stripe, "fail", 0))
    # Without Stripe an order is a test order at once
    buy(r, "bookmatch-ek", 10000, note="no Stripe"); r.api("orders")
    r.api("stripe", "POST", {"key": f"  {TKEY} ", "password": PASS}, note="test key"); r.get("/kassa/bookmatch-ek", note="test mode")
    buy(r, "bookmatch-ek", 10000, note="test"); r.api("stripe", "POST", {"key": KEY, "password": PASS}, note="customer paying"); r.api("stripe", "DELETE", {"password": PASS}, note="customer paying"); order(r, "PUT", {"status": "Ny"}, note="customer paying")
    r.do(paid); success(r); r.api("products", note="stock untouched"); order(r, "PUT", {"status": "Avbruten"}); order(r, "PUT", {"status": "Ny"})
    r.api("stripe", "POST", {"key": KEY, "password": PASS}, note="live key"); r.get("/", cookie=""); r.api("stripe", "PUT", {"open": True}); r.get("/", cookie=""); r.do(lambda s: setattr(s, "pv", "")); r.get("/kassa/bookmatch-ek", note="live")
    # What the checkout refuses
    for x in ({"pris": 1}, {"pris": "abc"}, {"epost": "x"}, {"butik": "Mars"}, {"butik": "Halmstad <x>", "namn": 'A "b"'}, {"namn": " "}, {"telefon": ""}, {"ort": " 12345 "}): buy(r, "bookmatch-ek", x.pop("pris", 10000), note=str(x), **x)
    buy(r, "breda-ekplankor", 1); buy(r, "finns-inte", 1); r.post("/finns-inte", {}); r.post("/kassa/bookmatch-ek", b"%zz=%&a", note="broken form"); r.step("shop", "PUT", "/kassa/bookmatch-ek")
    edit(r, "bookmatch-ek", stock=3); buy(r, "bookmatch-ek", 10000, namn="Åsa ~*' +&=é", epost="Kund@Example.test", note="ok"); r.api("orders"); r.api("products")
    success(r, "not paid yet"); r.do(lambda s: s.page().update(status="complete", payment_status="paid", amount_total=1)); success(r, "wrong amount"); r.do(lambda s: s.page().update(amount_total=1000000)); success(r); cancel(r, "already paid"); success(r)
    r.get(lambda s: re.sub("t=.*", "t=x", s.back("success")), note="wrong token"); order(r, "DELETE", note="too early")
    for st in ("Fel", None, "Besvarad", "Avbruten", "Avbruten", "Klar att hämta", "Hämtad"): order(r, "PUT", {"status": st})
    r.api("products", note="stock after cancel and undo"); buy(r, "bookmatch-ek", 10000, note="to cancel"); cancel(r); cancel(r); success(r, "after cancel"); order(r, "PUT", {"status": "Ny"}, note="undo cancel")
    order(r, "PUT", {"status": "Avbruten"}); edit(r, "bookmatch-ek", stock=0); order(r, "PUT", {"status": "Ny"}, note="no stock to take back"); r.get("/produkt/bookmatch-ek", note="sold"); r.get("/kassa/bookmatch-ek", note="sold"); r.get("/bordsplankor", note="sold"); edit(r, "bookmatch-ek", stock=2)
    r.do(lambda s: setattr(s.stripe, "fail", 500)); r.post("/kassa/trissa-i-alm", {"pris": 4000, "butik": "Göteborg", "namn": "Test", "telefon": "1", "ort": "Malmö", "epost": "kund@example.test"}, note="Stripe down",
           keep=lambda s, a: s.v.update(cancel="/kassa-avbruten" + parse_qs(a.calls[0].split(" ")[-1])["cancel_url"][0].split("/kassa-avbruten")[1]))
    r.api("orders"); r.do(lambda s: setattr(s.stripe, "fail", 400)); buy(r, "soffbord-turkisk-valnot", 25000, note="Stripe refuses")
    r.do(lambda s: setattr(s.stripe, "fail", 1)); r.get(lambda s: s.v["cancel"], note="Stripe unreadable"); r.do(lambda s: setattr(s.stripe, "fail", 0)); r.api("orders"); r.api("products")
    r.get(lambda s: s.v["cancel"], note="makes the page"); r.get(lambda s: s.v["cancel"], note="closes it"); r.api("orders"); r.api("products")
    # The customer goes back or presses twice: the cookie kop leads to their own order only
    me = {"cookie": "kop=" + "k" * 32}; F = {"pris": 10000, "butik": "Stockholm", "namn": "Test Kund", "telefon": "070", "ort": "Lund", "epost": "kop@example.test"}
    K, press = "/kassa/bookmatch-ek", lambda note, **x: r.post("/kassa/bookmatch-ek", {**F, **x}, note=note, **me)
    edit(r, "bookmatch-ek", stock=1); r.get(K, note="new kop"); press("first"); r.get(K, note="back", **me); r.get("/produkt/bookmatch-ek", note="own", **me); r.get(K, note="somebody else")
    press("the same page"); press("other details", namn="Annan"); press("shows a code", kod="NEJ", anvand=1); press("wrong code", kod="NEJ"); r.do(paid); press("already paid"); press("old form"); r.get(K, note="bought", **me); order(r, "PUT", {"status": "Avbruten", "was": "Ny"}); order(r, "PUT", {"status": "Klar att hämta", "was": "Ny"}, note="old screen"); success(r, "cancelled by the shop")
    r.do(lambda s: setattr(s.stripe, "fail", 500)); press("Stripe down"); press("Stripe still down"); r.do(lambda s: setattr(s.stripe, "fail", 0)); press("Stripe up"); r.api("orders"); order(r, "PUT", {"resolve": "paid", "password": PASS}, note="too early to choose"); order(r, "PUT", {"status": "Avbruten"}, note="ended by staff"); r.api("products"); edit(r, "bookmatch-ek", stock=2)
    # A double click while Stripe still makes the page, a product that is coming again, and staff with an old screen
    edit(r, "bookmatch-ek", stock=1, soon=1); r.do(lambda s: setattr(s.stripe, "fail", 500)); press("no page yet"); r.do(lambda s: setattr(s.stripe, "fail", 409)); press("Stripe is busy with the first click"); r.api("orders")
    r.get("/produkt/bookmatch-ek", note="own, coming again", **me); r.get("/produkt/bookmatch-ek", note="somebody else, coming again"); r.do(paid); success(r, "paid while staff looked"); order(r, "PUT", {"status": "Klar att hämta"}); success(r, "ready"); order(r, "PUT", {"status": "Ny"})
    order(r, "PUT", {"status": "Avbruten", "was": "Väntar på betalning"}, note="old screen, already paid"); r.api("orders"); r.api("products"); order(r, "PUT", {"status": "Avbruten", "was": "Ny"}); edit(r, "bookmatch-ek", stock=2, soon=0)
    # Questions
    Q = {"namn": "A", "epost": "a@example.test", "meddelande": "Hej <b>\r\nåäö 😀", "produkt": "2"}
    for x in ({"webb": "spam"}, {"epost": "x"}, {"namn": ""}, {"meddelande": " "}, {}, {"produkt": "99"}): r.post("/fraga", Q | x, note=str(x))
    r.api("orders"); q = lambda s: f"orders/{s.api('orders')[0]['id']}"
    r.api(q, "PUT", {"status": "Avbruten"}, note="question"); r.api(q, "PUT", {"status": "Besvarad"}, note="question"); r.api("stats"); r.api("stats/12m")

def discounts(r):
    D = {"code": "host15", "kind": "percent", "value": 15, "max_uses": 1, "active": 1}
    for x in ({}, {}, {"code": "a b"}, {"code": ""}, {"code": "ab"}, {"code": "x" * 25}, {"code": "X1Y", "value": 0}, {"code": "X1Y", "value": 95}, {"code": "X1Y", "kind": "amount", "value": 100001}, {"code": "X1Y", "max_uses": 0}, {"code": "X1Y", "max_uses": "x"}, {"code": "X1Y", "starts": "2026-05-10", "ends": "2026-05-01"},
              {"code": "X1Y", "ends": "2026-02-31"}, {"code": "X1Y", "starts": "x"}, {"code": "Gammal", "starts": "2020-01-01", "ends": "2020-02-01"}, {"code": "FRAMTID", "starts": "2090-01-01", "max_uses": ""}, {"code": "avstängd", "active": 0}, {"code": "STOR", "kind": "amount", "value": 90000},
              {"code": "FORSTA", "first_order": 1, "max_uses": None, "value": "7"}, {"code": "HUNDRA", "kind": "amount", "value": 100, "max_uses": 5, "ends": "2090-12-31"}): r.api("discounts", "POST", D | x, note=str(x))
    r.api("discounts"); edit(r, "trissa-i-alm", stock=5); s = "trissa-i-alm"
    for k in (" Host15 ", "höst15", "GAMMAL", "framtid", "AVSTANGD", "NEJ", "STOR", "FORSTA", '<"x>', "HUNDRA"): buy(r, s, 4000, kod=k, anvand="1", namn="", note=f"try {k}"); buy(r, s, 4000, kod=k, note=f"pay {k}")
    buy(r, s, 3400, note="code price without code"); buy(r, s, 3400, kod="HOST15", note="pay with code"); r.api("discounts"); buy(r, s, 3400, kod="HOST15", note="used up"); cancel(r); r.api("discounts")
    buy(r, s, 3400, kod="HOST15", note="again"); r.do(paid); success(r); buy(r, s, 4000, kod="HOST15", visatfel="HOST15", note="full price after the error"); cancel(r)
    buy(r, s, 3720, kod="FORSTA", epost="ny@example.test", note="first order"); r.do(paid); success(r); buy(r, s, 3720, kod="FORSTA", epost="NY@example.test", note="second order"); r.get("/", cookie="kod=STOR"); r.get("/bordsplankor?kod=hundra", cookie="kod=STOR"); r.get("/kassa/trissa-i-alm", cookie="kod=HUNDRA"); r.get("/kassa/trissa-i-alm", cookie="kod=GAMMAL")
    d = lambda s, c="HUNDRA": s.row("discounts", lambda d: d["code"] == c); path = lambda s: f"discounts/{d(s)['id']}"
    r.api(path, "PUT", lambda s: {**d(s), "value": 200}, note="edit code"); r.api(path, "PUT", lambda s: {**d(s), "version": 1}, note="old code"); r.api(path, "PUT", lambda s: {**d(s), "code": "HOST15"}, note="taken code"); r.api("discounts"); r.api("orders"); r.api("stats")

def sales(r):
    A, B = 3, 8; S = {"products": [A], "kind": "price", "value": 10900, "active": 1}; url = "/produkt/bookmatch-europeisk-valnot"; mk = lambda x: r.api("sales", "POST", S | x, note=str(x))
    for x in ({"products": []}, {"products": None}, {"products": [99999]}, {"products": [6]}, {"value": 14000}, {"value": 0}, {"value": 2}, {"value": "x"}, {"products": [A, B]}, {"everything": 1}, {"kind": "percent", "value": 95}, {"kind": "percent", "value": 0}, {"kind": "amount", "value": 14000}, {"kind": "amount", "value": 13999},
              {"ends": "2020-01-01"}, {"starts": "2026-02-31"}, {"starts": "2090-02-01", "ends": "2090-01-01"}, {"starts": "2020-01-01", "ends": "2020-02-01"}, {"everything": 1, "kind": "amount", "value": 900000}, {"active": 0}, {"starts": "2090-01-01"}, {"products": ["3", 3, "3"], "active": 0, "value": 1}): mk(x)
    r.api("sales"); r.get(url, note="no sale yet"); mk({}); r.api("products"); r.api("sales")
    for p in (url, "/bordsplankor", "/", "/kassa/bookmatch-europeisk-valnot", "/sortiment"): r.get(p, note="sale")
    buy(r, "bookmatch-europeisk-valnot", 14000, note="old price"); buy(r, "bookmatch-europeisk-valnot", 10900, note="sale price"); r.do(paid); success(r); r.get(url, note="sold on sale"); r.api("orders"); order(r, "PUT", {"status": "Avbruten"})
    buy(r, "bookmatch-europeisk-valnot", 9265, kod="HOST15", note="used code"); buy(r, "bookmatch-europeisk-valnot", 10700, kod="HUNDRA", note="sale and code"); cancel(r)
    mk({"everything": 1, "kind": "percent", "value": 10}); mk({"products": [B, 7], "kind": "amount", "value": 2500, "ends": "2090-01-01"}); r.api("products"); r.get("/mobler", note="two sales"); r.get("/kassa/soffbord-europeisk-valnot")
    e = lambda s: next(x for x in s.api("sales") if x["everything"]); path = lambda s: f"sales/{e(s)['id']}"
    r.api(path, "PUT", lambda s: {**e(s), "value": 20}, note="edit sale"); r.api(path, "PUT", lambda s: {**e(s), "version": 1}, note="old sale"); r.api("sales"); r.get("/mobler", note="edited sale"); r.api(path, "DELETE", note="end sale")
    # The 30-day rule: it has just been sold for 10 900
    one = lambda s: s.row("sales", lambda x: x["value"] == 10900 and x["active"] and x["starts"] < "2090"); r.api(lambda s: f"sales/{one(s)['id']}", "DELETE", note="end sale"); r.get(url, note="ordinary price")
    for v in (12000, 9000): mk({"value": v}); r.get(url, note=f"new sale {v}"); r.get("/kassa/bookmatch-europeisk-valnot", note=f"new sale {v}"); r.api(lambda s: f"sales/{s.row('sales', lambda x: x['value'] == v)['id']}", "DELETE", note="end sale")
    # A deleted product leaves its sales; a sale with no product left goes away
    r.api("products", "POST", {**PLANK, "name": "Rea-arv", "price": 13900}); p = lambda s: s.product("rea-arv")["id"]; mk({"products": [], "note": 1})
    r.api("sales", "POST", lambda s: {**S, "products": [p(s), B], "kind": "percent", "value": 10}, note="two products"); r.api("sales", "POST", lambda s: {**S, "products": [p(s)], "value": 900}, note="one product"); r.api("products", note="sales"); r.api(lambda s: f"products/{p(s)}", "DELETE", note="with sales"); r.api("sales"); r.get("/bordsplankor", note="after delete")

def letters(r):
    r.mail(14, "six paid orders, to the customer and the shop, and two questions")
    # Sign-up and the personal code
    r.api("welcome", "PUT", {"on": 1, "kind": "percent", "value": 0, "daily": 1}); r.api("welcome", "PUT", {"on": 1, "kind": "percent", "value": 91, "daily": 1}); r.api("welcome", "PUT", {"on": 1, "kind": "x", "value": 10, "daily": ""}); r.api("campaigns", "POST", {})
    r.api("campaigns", "POST", {"subject": "Tidig", "heading": "b", "body": "c", "image": "", "link": "hem"}); r.api("campaigns/1/send", "POST", {"version": 1}, note="nobody to send to"); r.post("/nyhetsbrev", {"epost": "x"}); r.post("/nyhetsbrev", {"epost": "bot@example.test", "webb": "x"})
    r.post("/nyhetsbrev", {"epost": " Anna@example.test "}); r.mail(1, "confirm"); t = lambda s, e="anna@example.test": s.link(e, "bekrafta").split("t=")[1]; r.api("subscribers")
    r.get(lambda s: "/bekrafta?t=" + t(s), note="confirm page"); r.post("/bekrafta", lambda s: {"t": "9" + t(s)}, note="wrong sign"); r.post("/bekrafta", lambda s: {"t": t(s)}, note="confirm", keep=lambda s, a: s.v.update(code=re.search("HEJ-[A-Z2-9]{8}", a.text)[0])); r.mail(1, "code"); r.api("subscribers"); r.api("discounts")
    buy(r, "trissa-i-alm", 3600, note="personal code, not first order", kod=lambda s: ""); r.post("/kassa/trissa-i-alm", lambda s: {"pris": 3600, "butik": "Stockholm", "namn": "Anna", "telefon": "1", "ort": "upplands-VÄSBY", "epost": "anna@example.test", "kod": s.v["code"]}, note="personal code"); r.do(paid); success(r); r.mail(2, "paid order"); r.api("subscribers"); r.api("stats")
    r.get("/", cookie=lambda s: "kod=" + s.v["code"], note="used personal code"); r.get(lambda s: "/bekrafta?t=" + t(s), note="used code"); r.post("/bekrafta", lambda s: {"t": t(s)}, note="used code"); r.api("welcome", "PUT", {"on": 1, "kind": "amount", "value": 150, "daily": 400}); r.get("/", note="amount offer"); r.get("/nyhetsbrev", note="amount offer")
    for e in ("bo", "cia", "dan"): r.post("/nyhetsbrev", {"epost": e + "@example.test"}); r.mail(1, "confirm " + e)
    r.post("/bekrafta", lambda s: {"t": t(s, "bo@example.test")}, note="amount code"); r.mail(1, "amount code"); r.api("welcome", "PUT", {"on": 0, "kind": "percent", "value": 10, "daily": 400}); r.get("/", note="no offer"); r.get("/nyhetsbrev", note="no offer"); r.post("/bekrafta", lambda s: {"t": t(s, "cia@example.test")}, note="no code"); r.mail(0, "no code")
    r.post("/nyhetsbrev", {"epost": "eva@example.test"}); r.mail(1, "confirm without offer"); r.api("welcome", "PUT", {"on": 1, "kind": "percent", "value": 10, "daily": 400})
    for i in range(4): r.post("/nyhetsbrev", {"epost": "ofta@example.test"}, note="too often"); r.mail(int(i < 3), "too often")
    r.post("/nyhetsbrev", {"epost": "anna@example.test"}, note="already active"); r.mail(0, "already active"); r.api("subscribers")
    # Campaigns
    jul = lambda s: s.row("discounts", lambda d: d["code"] == "JUL20")["id"]; r.api("discounts", "POST", {"code": "JUL20", "kind": "percent", "value": 20, "active": 1, "ends": "2090-01-06"})
    C = {"subject": "God  jul\u00a0<b>", "heading": "God <b>jul</b>", "body": "Hej\n\nPå \ner", "image": "/img/hero.jpg", "link": "bordsplankor", "button": "", "products": 1}; full = lambda s: {**C, "discount_id": jul(s)}
    r.api("campaigns/preview", "POST", {}); r.api("campaigns/preview", "POST", full, note="full"); r.api("campaigns/preview", "POST", lambda s: {**C, "discount_id": s.row("discounts", lambda d: d["code"] == "HOST15")["id"]}, note="code for one purchase"); r.api("campaigns/preview", "POST", {**C, "link": "mobler", "button": "Titta", "products": 0, "body": "å" * 200})
    for x in ({"subject": ""}, {"heading": "x" * 121}, {"body": ""}, {"image": "https://evil.example/x.png"}, {"discount_id": 99}, {"button": "x" * 41}): r.api("campaigns", "POST", C | x, note=str(x)[:40])
    r.api("campaigns", "POST", full, note="create"); r.api("campaigns/2", "PUT", lambda s: {**full(s), "version": 1, "link": "constructor"}); r.api("campaigns/2", "PUT", lambda s: {**full(s), "version": 1}, note="old"); r.api("campaigns/2/test", "POST", {}); r.mail(1, "test letter"); r.api("campaigns/2/send", "POST", {"version": 1}, note="old")
    r.api("campaigns/2/pause", "POST", {}); r.api("campaigns/2/finns", "POST", {}); r.api("campaigns/2/send", "POST", {"version": 2}); done = lambda a: a.j[0]["status"] != "Skickas"; r.api("campaigns", until=done, note="sent"); r.mail(3, "campaign")
    r.api("welcome", note="after the campaign"); r.api("campaigns/2", "PUT", C); r.api("campaigns/2/send", "POST", {"version": 2}); u = lambda s: s.link("bo@example.test", "avsluta"); r.get(u, note="leave page"); r.api("subscribers"); r.step("shop", "POST", u, "List-Unsubscribe=One-Click", origin=False, note="one click"); r.post("/avsluta", {"t": "3.x"}); r.api("subscribers")
    # No room today: it waits; then the code is switched off and it pauses by itself
    r.api("welcome", "PUT", {"on": 1, "kind": "percent", "value": 10, "daily": 0}); r.api("campaigns", "POST", full, note="second"); r.api("campaigns/3/send", "POST", {"version": 1}); r.mail(0, "daily limit"); r.api("campaigns"); r.api("campaigns/3", "DELETE"); r.api(lambda s: f"discounts/{jul(s)}", "DELETE", note="in use"); r.api("campaigns/3/pause", "POST", {})
    r.api(lambda s: f"discounts/{jul(s)}", "PUT", lambda s: {**s.row("discounts", lambda d: d["code"] == "JUL20"), "active": 0}, note="switch off"); r.api("campaigns/3/resume", "POST", {}); r.api("welcome", "PUT", {"on": 1, "kind": "percent", "value": 10, "daily": 400}); r.api("campaigns/3/pause", "POST", {}); r.api("campaigns/3/resume", "POST", {}); r.api("campaigns", until=done, note="code is off"); r.mail(0, "code is off")
    r.api("campaigns", "POST", full, note="third"); r.api("campaigns/4/send", "POST", {"version": 1}); r.api("campaigns/4/test", "POST", {}); r.mail(1, "test without a valid code")
    # Back in stock: one email
    edit(r, "trissa-i-mappa-burl", stock=0, soon=1, soon_text="Snart <tillbaka>")
    for p in ("/bordsplankor", "/produkt/trissa-i-mappa-burl", "/produkt/trissa-i-mappa-burl?bevakar", "/kassa/trissa-i-mappa-burl"): r.get(p, note="soon")
    for b in ({"produkt": 5, "epost": "eva@example.test"}, {"produkt": 5, "epost": "EVA@example.test"}, {"produkt": 5, "epost": "x"}, {"produkt": 4, "epost": "eva@example.test"}, {"produkt": 99, "epost": "eva@example.test"}, {"produkt": 5, "epost": "bot@example.test", "webb": 1}, {"produkt": "0x5", "epost": "bo@example.test"}): r.post("/bevaka", b, note=str(b))
    r.api("waits"); r.api("stats"); buy(r, "trissa-i-mappa-burl", 5000, note="soon"); edit(r, "trissa-i-mappa-burl", stock=1); r.mail(2, "back in stock"); r.api("waits", until=lambda a: a.j == {}); r.api("welcome")

def people(r):
    f = lambda e: r.api("forgot", "POST", {"email": e}, cookie="", note=e); f("ingen@example.test"); r.mail(0, "unknown address"); f("x"); f("AGARE@example.test"); r.mail(1, "forgot"); tok = lambda s: s.link("agare@example.test", "losenord").split("/")[-1]
    r.do(lambda s: s.v.update(t1=tok(s))); f("agare@example.test"); r.mail(1, "forgot again"); r.do(lambda s: s.v.update(t2=tok(s)))
    for p in ("link", "reset"): r.api(p, "POST", {}); r.api(p, "POST", lambda s: {"token": s.v["t1"], "password": "nytt-losenord-1"}, note="old link")
    r.api("link", "POST", lambda s: {"token": s.v["t2"]}, note="ok"); r.api("reset", "POST", lambda s: {"token": s.v["t2"], "password": "kort"}, note="short"); r.do(lambda s: s.v.update(old=s.sid)); r.api("reset", "POST", lambda s: {"token": s.v["t2"], "password": "nytt-losenord-1"}, note="ok", keep=sid)
    r.api("me", cookie=lambda s: s.v["old"], note="old login"); r.api("me"); r.api("reset", "POST", lambda s: {"token": s.v["t2"], "password": "nytt-losenord-2"}, note="used"); r.api("login", "POST", {"username": "admin", "password": PASS}, note="old password"); f("agare@example.test"); r.mail(1, "forgot 3"); f("agare@example.test"); r.mail(0, "forgot 4")
    for b in ({"username": "x", "email": "agare@example.test"}, {"username": "ADMIN", "email": "n@example.test"}, {"username": "a@b", "email": "n@example.test"}, {"username": "", "email": ""}, {"username": "y", "email": "fel"}, {"username": "Butik", "email": "Butik@example.test"}): r.api("users", "POST", b, keep=lambda s, a: s.v.update(url=a.j.get("url", "")))
    r.mail(0, "invite without a mailbox"); tk = lambda s: s.v["url"].split("/")[-1]; r.api("users"); r.api("link", "POST", lambda s: {"token": tk(s)}, note="invite"); c = lambda s: s.v["c"]
    r.api("reset", "POST", lambda s: {"token": tk(s), "password": "ett-langt-losen"}, note="invite", keep=lambda s, a: s.v.update(c=a.cookies[0].split(";")[0])); E = {"password": "ett-langt-losen"}
    for b in ({**E, "email": "agare@example.test"}, {"email": "ny@example.test", "password": "fel"}, {**E, "email": "fel"}, {**E, "email": "Ny@example.test"}, {**E, "email": "ny@example.test"}): r.api("email", "POST", b, cookie=c)
    r.api("login", "POST", {"username": "butik@example.test", "password": "ett-langt-losen"}, note="old address"); r.api("password", "POST", {"old": "ett-langt-losen", "new": "kort"}, cookie=c); r.api("password", "POST", {"old": "ett-langt-losen", "new": "ett-annat-losen"}, cookie=c); r.api("me", cookie=c, note="keeps this login")
    for i in range(6): r.api("password", "POST", {"old": "fel", "new": "x"}, cookie=c, note="locked")
    r.api("users", "POST", {"username": "Anna", "email": "anna@example.test"}); r.api("users", note="sorted"); r.api("users/2", "POST", {}, note="new link"); r.api("users/99", "POST", {}); r.api("users/2", "DELETE"); r.api("me", cookie=c, note="deleted"); r.api("users/1", "DELETE"); r.api("users")
    r.api("users", "POST", {"username": "Åsa", "email": "asa@example.test"}, keep=lambda s, a: s.v.update(url=a.j.get("url", ""))); r.api("reset", "POST", lambda s: {"token": tk(s), "password": "ett-langt-losen"}, note="Åsa")
    r.api("users", "POST", {"username": "åsa", "email": "asb@example.test"}, note="same name"); r.api("login", "POST", {"username": "åsa", "password": "ett-langt-losen"}, note="small letter")

def the_end(r):                                              # deletes last: Node gives a deleted row's id to the next one, Python never does
    r.api("subscribers/1", "DELETE"); r.api("subscribers"); r.api("discounts"); r.post("/kassa/trissa-i-alm", lambda s: {"pris": 1, "kod": s.v["code"], "anvand": 1}, note="code of a deleted subscriber"); r.api("campaigns/2", "DELETE"); r.api("campaigns/2", "DELETE"); r.api("campaigns")
    r.api(lambda s: f"discounts/{s.row('discounts', lambda d: d['code'] == 'JUL20')['id']}", "DELETE", note="in a paused campaign"); r.api(lambda s: f"discounts/{s.row('discounts', lambda d: d['code'] == 'HOST15')['id']}", "DELETE", note="ok"); r.api("discounts"); r.api("campaigns")
    ids = lambda s: [o["id"] for o in s.api("orders")]; r.do(lambda s: s.v.update(ids=ids(s))); r.api("orders"); r.api("stats", note="before deletes"); r.api("stats/12m", note="before deletes")
    for i in range(12): r.api(lambda s: f"orders/{s.v['ids'][i]}", "PUT", {"status": "Hämtad"}, note="finish"); r.api(lambda s: f"orders/{s.v['ids'][i]}", "DELETE", note="delete"); r.api(lambda s: f"orders/{s.v['ids'][i]}", "DELETE", note="gone")
    success(r, "deleted order"); r.api("orders"); r.api("stats", note="after deletes"); r.api("stats/3m", note="after deletes"); r.api("products/3", "DELETE"); r.api("posts/1", "DELETE"); r.api("woods"); r.api("sales"); r.api("stats", note="deleted product"); r.get("/produkt/bookmatch-europeisk-valnot", note="deleted")
    # Sold between page and payment: the last order, because Python uses up an order number here
    F = {"pris": 10000, "butik": "Stockholm", "namn": "Test Kund", "telefon": "070", "ort": "Lund", "epost": "kop@example.test"}; edit(r, "bookmatch-ek", stock=1); r.post("/kassa/bookmatch-ek", F, note="holds the last one", cookie="kop=" + "k" * 32); r.post("/kassa/bookmatch-ek", F, note="somebody else", cookie="kop=" + "x" * 32); order(r, "PUT", {"status": "Avbruten"}, note="ended by staff"); order(r, "DELETE")
    edit(r, "trissa-i-alm", stock=0, soon=0); buy(r, "trissa-i-alm", 4000, note="too late"); r.api("orders")
    # Nothing left to sell, closing, disconnecting
    left = lambda s: next(p for p in s.api("products") if p["stock"] and p["buy_online"] and p["published"])
    for i in range(6): r.api(lambda s: f"products/{left(s)['id']}", "PUT", lambda s: {**left(s), "stock": 0}, note="sold out")
    r.api("products"); r.api("stripe"); r.api("stripe", "PUT", {"open": False}); r.api("stripe", "PUT", {"open": True}, note="nothing to sell"); r.get("/", note="closed again"); r.do(lambda s: setattr(s, "pv", "")); r.api("stripe", "DELETE", {"password": PASS}, note="wrong password"); r.api("stripe", "DELETE", {"password": "nytt-losenord-1"}); r.api("stripe")
    r.get("/tack", note="closed"); r.api("logout", "POST", {}); r.api("me"); r.mail(0, "nothing more")

def real_domain(r):
    """HTTPS=1 behind a proxy: secure cookies, one-time setup link, no test keys. Must never reach the real Stripe, so no valid-looking live key."""
    for p in ("/", "/style.css", "/tack"): r.get(p)
    r.step(ADM, "GET", "/"); r.step("adm", "GET", "/"); r.api("start"); r.step("adm", "POST", "/api/login", {}, origin="http://admin.example.test"); f = {"username": "a", "email": "a@example.test", "password": "ett-langt-losen"}
    file = lambda s: s.dir / "data" / "setup-link.txt"; r.do(lambda s: s.v.update(link=file(s).read_text())); code = lambda s: s.v["link"].strip().split("/")[-1]
    r.compare("the setup link", r.each(lambda s: Answer(200, {}, [], re.sub(r"[\w-]{32}$", "<code>", s.v["link"].strip()).encode())))
    r.api("setup", "POST", f); r.api("setup", "POST", {**f, "code": "x"}); r.api("setup", "POST", lambda s: {**f, "code": code(s)}, note="ok", keep=sid); r.api("setup", "POST", lambda s: {**f, "code": code(s)}, note="again"); r.compare("the setup link is gone", r.each(lambda s: Answer(200, {}, [], str(file(s).exists()).encode()))); r.api("start")
    r.api("stripe"); r.api("stripe", "POST", {"key": TKEY, "password": "ett-langt-losen"}); r.api("welcome"); r.api("campaigns", "POST", {"subject": "a", "heading": "b", "body": "c"}); r.api("campaigns/1/test", "POST", {}); r.api("campaigns/1/send", "POST", {"version": 1}); r.api("users", "POST", {"username": "b", "email": "b@example.test"}); r.api("forgot", "POST", {"email": "ingen@example.test"})
    r.api("preview", "POST", {}, keep=lambda s, a: s.v.update(url=a.j["url"].replace("https://example.test", ""))); r.get(lambda s: s.v["url"], note="preview", keep=lambda s, a: setattr(s, "pv", a.cookies[0].split(";")[0])); r.get("/?kod=ABC-1", note="preview"); r.api("logout", "POST", {})

LOCAL = (opening, content, money, discounts, sales, letters, people, the_end)

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--save", action="store_true"); p.add_argument("--golden", action="store_true"); p.add_argument("--accept", action="store_true"); p.add_argument("--keep", action="store_true"); p.add_argument("--list", action="store_true"); p.add_argument("--right", choices=("python", "node"), default="python")
    p.add_argument("--file", type=Path, default=Path(__file__).with_name("golden.json")); p.add_argument("--show", type=int, default=25); a = p.parse_args()
    use_golden = a.golden or a.accept or not (APP / "server.js").exists()
    if use_golden and a.save: p.error("the Node server is not used here; --accept saves the answers of Python")
    golden = load(a.file) if use_golden else None; home = tempfile.mkdtemp(prefix="slab-parity-"); records, bad, start = [], [], time.monotonic()
    for sig in (signal.SIGTERM, signal.SIGALRM): signal.signal(sig, lambda n, f: sys.exit(f"stopped by signal {n}"))     # so no server is left running
    try:
        for part, script in (("local", LOCAL), ("domain", (real_domain,))):
            sides = []
            try:
                for kind in ([] if use_golden else ["node"]) + [a.right + "-new"]: sides.append(Side(kind, Path(home) / part, part == "domain"))
                for s in sides: s.ready()
                r = Run(sides, None if golden is None else [{**g, "name": g["name"].split(" ", 1)[1]} for g in golden if g["name"].startswith(part + " ")])
                for fn in script: fn(r)
                bad += [(f"{part} {n}", d) for n, d in r.bad]; records += [{**x, "name": f"{part} {x['name']}", "body": mask_day(x["name"], x["body"])} for x in r.records]
                if any(" 500" in d or "Error" in d for _, d in r.bad) and (e := sides[-1].errors()): print(f"--- last errors of {sides[-1].kind}\n{e}")
            finally:
                for s in sides: s.stop()
    finally:
        if a.keep: print("Kept:", home)
        else: shutil.rmtree(home, ignore_errors=True)
    if a.list:
        for x in records: print(f"{x['name']} -> {x['code']} {x['head'].get('location', '')} {x['body'][:160] if x['body'][:1] in '{[' else (re.findall('<h1[^>]*>(.*?)</h1>', x['body']) or [x['body'][:60]])[0]!r}")
    for n, d in bad[:a.show]: print(f"DIFF  {n}\n    {d}")
    steps = len({n for n, _ in bad}); print(f"{len(records)} steps, {steps} differ, {time.monotonic() - start:.0f} s")
    if golden is not None and len(golden) != len(records): print(f"golden.json has {len(golden)} steps"); steps += 1
    if a.save:
        if steps: print("Not saved: something differs")
        else: save(a.file, records); print("Saved", a.file)
    if a.accept: save(a.file, records); print("Accepted", a.file); return 0
    return 1 if steps else 0

if __name__ == "__main__": sys.exit(main())

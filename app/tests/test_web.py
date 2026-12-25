"""The way in: addresses, limits, odd paths, the key from CloudFront, and the local server."""
import base64
import http.client
import json
import os
import re
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from slab import entry, web
from slab.conf import Ctx, load
from slab.wire import ApiResult, Page, Request

CLOUD = {"HTTPS": "1", "SHOP_HOST": "example.test", "ADMIN_HOST": "admin.example.test", "SHOP_ALIASES": "www.example.test,old.test",
         "ADMIN_ALIASES": "oldadmin.test"}
JPG, PNG, WEBP = b"\xff\xd8\xff123", b"\x89PNG\r\n\x1a\n123", b"RIFF1234WEBP5"


class Files:
    def __init__(self, dir):
        self.dir, self.saved = Path(dir), []
        for f, text in {"public/img/a.jpg": "bild", "public/font/a.woff2": "f", "public/style.css": "css", "uploads/b.webp": "upp",
                        "admin/index.html": "app", "admin/sw.js": "js", "secret.key": "hemlig"}.items():
            (self.dir / f).parent.mkdir(parents=True, exist_ok=True)
            (self.dir / f).write_text(text)

    def read(self, root, path):
        return entry.inside(self.dir / root, path)

    def put(self, *a):
        self.saved.append(a)


class Web(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.files, self.open = Files(d.name), True
        for name, fn in {"stripe.site_open": lambda x: self.open, "stripe.webhook": MagicMock(return_value=200),
                         "market.leave": lambda x, t: t == "ok", "admin.whoami": lambda x, r: {"id": 1} if r.headers.get("cookie") else None,
                         "admin.api": MagicMock(return_value=ApiResult()), "vault.good_ticket": lambda x, use, t: t == use,
                         "vault.ticket": lambda x, use, ms: "ny", "shop.closed": lambda x: "stängt",
                         "shop.shop_get": MagicMock(return_value=Page(200, '<div class="page">sida</div>')),
                         "shop.shop_post": MagicMock(return_value=Page(303, to="/tack")),
                         "shop.dress": lambda x, path, html, kod: f"{html}[{kod}]"}.items():
            p = patch.object(getattr(web, name.split(".")[0]), name.split(".")[1], fn)
            p.start()
            self.addCleanup(p.stop)

    def go(self, method="GET", url="/", host="example.test", body=b"", env=None, **head):
        path, _, q = url.partition("?")
        x = Ctx(cfg=load({**CLOUD, **(env or {})}), store=None, vault=None, files=self.files, smtp=lambda: None, kick=None,
                now=lambda: 0, deadline=time.monotonic() + 9)
        if method not in ("GET", "HEAD"):
            head.setdefault("origin", "https://" + host)
        return web.handle(x, Request(method, {k.replace("_", "-"): v for k, v in head.items() if v is not None}, host, path, q, body))

    def adm(self, method="GET", url="/", **o):
        return self.go(method, url, "admin.example.test", **o)

    def test_addresses(self):
        for host in ("evil.test", "", "example.test.evil.test", "example.test:443"):
            r = self.go(host=host)
            self.assertEqual((r.code, r.body.decode(), r.headers["Content-Type"]), (421, "Okänd adress", "text/plain; charset=utf-8"))
        self.assertEqual(self.go(host="EXAMPLE.test").code, 200)
        self.assertEqual(self.go(env={"SITE": "admin"}).code, 421)
        self.assertEqual(self.go(host="www.example.test", env={"SITE": "admin"}).code, 421)
        self.assertEqual(self.adm(env={"SITE": "shop"}).code, 421)
        self.assertEqual(self.adm(env={"SITE": "admin"}).code, 200)

    def test_old_addresses(self):
        for host, url, to in [("www.example.test", "/produkt/a%20b?kod=X&t=%C3%A5", "https://example.test/produkt/a%20b?kod=X&t=%C3%A5"),
                              ("oldadmin.test", "/", "https://admin.example.test/"), ("old.test", "//evil.test/x", "https://example.test//evil.test/x"),
                              ("old.test", "/a\r\nX: y", "https://example.test/a%0D%0AX:%20y")]:
            for m in ("GET", "HEAD"):
                r = self.go(m, url, host)
                self.assertEqual((r.code, r.headers["Location"]), (308, to))
        self.assertEqual(self.go("POST", "/stripe/webhook", "old.test", origin=None).code, 200)
        self.assertEqual(self.go("POST", "/avsluta?t=ok", "old.test", origin=None).headers["Location"], "/avsluta?klart")
        self.assertEqual(self.go("POST", "/avsluta?t=nej", "old.test", origin=None).code, 403)
        for host, url in [("old.test", "/kassa/x"), ("oldadmin.test", "/api/login"), ("oldadmin.test", "/stripe/webhook")]:
            self.assertEqual(self.go("POST", url, host).code, 421)

    def test_origin(self):
        for o in (None, "https://admin.example.test", "http://example.test", "null", ""):
            self.assertEqual(self.go("POST", "/fraga", origin=o).code, 403)
        for m in ("POST", "PUT", "DELETE", "PATCH"):
            self.assertEqual(self.adm(m, "/api/products", origin="https://example.test").code, 403)
        web.admin.api.assert_not_called()
        self.assertEqual(self.go("POST", "/fraga").code, 303)
        self.assertEqual(self.go("PUT", "/fraga").code, 405)
        self.assertEqual(self.adm("POST", "/avsluta?t=ok", origin=None).code, 403)

    def test_files_and_paths(self):
        r = self.go(url="/img/a.jpg")
        self.assertEqual((r.body, r.headers["Content-Type"], r.headers["Cache-Control"]), (b"bild", "image/jpeg", "public, max-age=3600"))
        self.assertEqual(self.go(url="/font/a.woff2").headers["Access-Control-Allow-Origin"], "*")
        self.assertEqual(self.adm(url="/uploads/b.webp").headers["Cache-Control"], "public, max-age=31536000, immutable")
        self.assertEqual(self.go(url="/style.css").headers["Cache-Control"], "no-cache")
        self.assertEqual(self.adm(url="/").body, b"app")
        self.assertEqual(self.adm(url="/sw.js").headers["Content-Type"], "text/javascript; charset=utf-8")
        for p in ("/../secret.key", "/%2e%2e/secret.key", "/uploads/..%2fsecret.key", "/uploads/..%2f..%2fsecret.key", "/img/..%2f..%2fsecret.key",
                  "/..%5csecret.key", "/%252e%252e/secret.key", "/uploads/", "/uploads/%00", "/x.js", "/style.css"):
            r = self.adm(url=p)
            self.assertEqual((r.code, r.body.decode()), (404, "Finns inte"), p)
        for p in ("/%", "/%zz", "/%ff"):
            r = self.go(url=p)
            self.assertEqual((r.code, json.loads(r.body)), (400, {"error": "Något gick fel"}), p)

    def test_uploads(self):
        up = lambda b, **o: self.adm("POST", "/api/upload", body=b, **o)
        self.assertEqual(up(JPG).code, 401)
        self.assertEqual(up(b"x" * 4_400_001).code, 401)          # login first, then size
        self.assertEqual(up(b"<svg>", cookie="sid=a").code, 400)
        r = up(JPG + b"x" * (4_400_001 - len(JPG)), cookie="sid=a")
        self.assertEqual((r.code, json.loads(r.body)), (413, {"error": "Filen är för stor"}))
        self.assertEqual(up(JPG + b"x" * (4_400_000 - len(JPG)), cookie="sid=a").code, 200)
        for b, ext, mime in ((JPG, "jpg", "image/jpeg"), (PNG, "png", "image/png"), (WEBP, "webp", "image/webp")):
            url = json.loads(up(b, cookie="sid=a").body)["url"]
            self.assertRegex(url, rf"\A/uploads/[0-9a-f]{{24}}\.{ext}\Z")
            self.assertEqual(self.files.saved[-1], (url[9:], b, mime))

    def test_admin_api(self):
        for b in (b"{", b"\xff", b"NaN", b" "):
            self.assertEqual(self.adm("POST", "/api/login", body=b).code, 400, b)
        self.assertEqual(self.adm("POST", "/api/login", body=b"1" * 200_001).code, 413)
        web.admin.api.assert_not_called()
        self.assertEqual(self.adm("POST", "/api/login").body, b"{}")
        self.assertEqual(web.admin.api.call_args.args[2:], ("login", {}))
        web.admin.api.return_value = ApiResult({"a": "å", "b": None}, 201, ["sid=x"])
        r = self.adm("PUT", "/api/products/1", body='{"namn":"ö"}'.encode())
        self.assertEqual((r.code, r.body.decode(), r.cookies, r.headers["Content-Type"]), (201, '{"a":"å","b":null}', ["sid=x"], "application/json"))
        self.assertEqual(web.admin.api.call_args.args[2:], ("products/1", {"namn": "ö"}))
        web.admin.api.return_value = ApiResult([])
        self.assertEqual(self.adm(url="/api/orders").body, b"[]")

    def test_other_limits(self):
        self.assertEqual(self.go("POST", "/stripe/webhook", body=b"x" * 1_000_001, origin=None).code, 413)
        self.go("POST", "/stripe/webhook", body=b"\xff", origin=None, stripe_signature="t=1")
        self.assertEqual(web.stripe.webhook.call_args.args[1:], (b"\xff", "t=1"))   # the raw bytes, which are what is signed
        self.assertEqual(self.go("POST", "/fraga", body=b"a=" + b"x" * 19_999).code, 413)
        self.assertEqual(self.go("POST", "/fraga", body=b"a=" + b"x" * 19_998).code, 303)

    def test_faults_stay_inside(self):
        web.shop.shop_get.side_effect = ValueError("kund@example.test")
        with patch("builtins.print") as out:
            r = self.go()
        self.assertEqual((r.code, json.loads(r.body)), (500, {"error": "Något gick fel"}))
        line = str(out.call_args)
        self.assertIn("request_failed", line)
        self.assertNotIn("kund@", line)

    def test_closed_and_preview(self):
        self.open = False
        r = self.go(url="/sortiment")
        self.assertEqual((r.code, r.body.decode(), r.headers["Retry-After"]), (503, "stängt", "86400"))
        self.assertEqual(self.go(url="/tack").code, 200)
        self.assertEqual(self.go(url="/forhandsvisa?t=fel").code, 403)
        r = self.go(url="/forhandsvisa?t=link")
        self.assertEqual((r.code, r.headers["Location"], r.cookies), (303, "/", ["pv=ny; HttpOnly; SameSite=Lax; Path=/; Max-Age=28800; Secure"]))
        self.assertIn("Förhandsvisning", self.go(cookie="a=1; pv=preview").body.decode())
        self.open = True
        self.assertNotIn("Förhandsvisning", self.go(cookie="pv=preview").body.decode())

    def test_code_in_link_and_cookie(self):
        r = self.go(url="/?kod=jul20", cookie="kod=GAMMAL")
        self.assertEqual(r.cookies, ["kod=JUL20; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000; Secure"])
        self.assertTrue(r.body.endswith(b"[JUL20]"))
        r = self.go(url="/?kod=a%0Ab", cookie="kod=GAMMAL")
        self.assertEqual((r.cookies, r.body.endswith(b"[GAMMAL]")), ([], True))
        web.shop.shop_post.return_value = Page(303, to="/x", kod="hej-1")
        self.assertIn("kod=HEJ-1;", self.go("POST", "/kassa/x").cookies[0])

    def test_only_the_checkout_gives_the_browser_its_own_mark(self):
        c = self.go(url="/kassa/x").cookies
        self.assertRegex(c[0], r"^kop=[\w-]{32}; HttpOnly; SameSite=Lax; Path=/; Max-Age=7200; Secure$")
        self.assertNotEqual(c, self.go(url="/kassa/x").cookies)
        mine = "k" * 32
        self.assertTrue(self.go("POST", "/kassa/x", cookie=f"a=1; kop={mine}").cookies[0].startswith(f"kop={mine};"))
        self.assertEqual(web.shop.shop_post.call_args[0][-1], mine)
        self.assertEqual(self.go(url="/", cookie="kop=kort").cookies, [])
        self.assertEqual(web.shop.shop_get.call_args[0][-1], "")

    def test_headers(self):
        h = self.go().headers
        self.assertEqual((h["Cache-Control"], h["X-Frame-Options"], h["Strict-Transport-Security"]), ("no-store", "DENY", "max-age=31536000"))
        r = self.go(env={"HTTPS": "", "SHOP_HOST": "localhost:1"}, host="localhost:1", url="/?kod=ABC")
        self.assertNotIn("Strict-Transport-Security", r.headers)
        self.assertNotIn("Secure", r.cookies[0])


def missing(name="ParameterNotFound"):
    return ClientError({"Error": {"Code": name}}, "GetParameter")


class Entry(unittest.TestCase):
    def setUp(self):
        self.ssm, self.other = MagicMock(), MagicMock()
        for p in (patch.dict(entry._box, {"ssm": self.ssm, "s3": self.other, "lambda": self.other}, clear=True), patch.dict(entry._seen, clear=True),
                  patch.dict(os.environ, {**CLOUD, "TABLE": "t", "SSM_PREFIX": "/p", "SITE": "shop", "WORKER": "w", "UPLOADS_BUCKET": "b",
                                          "AWS_DEFAULT_REGION": "eu-north-1", "AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "x"})):
            p.start()
            self.addCleanup(p.stop)

    def key(self, value):
        self.ssm.get_parameter.return_value = {"Parameter": {"Value": value}}

    def call(self, **head):
        return entry.web({"headers": {"x-viewer-host": "nej.test", "x-viewer-uri": "/", **{k.replace("_", "-"): v for k, v in head.items()}},
                          "requestContext": {"http": {"method": "GET"}}}, None)["statusCode"]

    def test_origin_key(self):
        self.key("ny,gammal")
        for k in ("ny", "gammal"):
            self.assertEqual(self.call(x_origin_verify=k), 421)      # let in, but an unknown address
        for k in ("", "ny,gammal", "fel", "å"):
            self.assertEqual(self.call(x_origin_verify=k), 403)
        self.assertEqual(self.call(), 403)
        self.assertEqual(self.ssm.get_parameter.call_count, 1)
        for value in ("", ","):
            entry._seen.clear()
            self.key(value)
            self.assertEqual(self.call(x_origin_verify=""), 403)
        entry._seen.clear()
        self.ssm.get_parameter.side_effect = missing()
        self.assertEqual(self.call(x_origin_verify="None"), 403)

    def test_changed_key_and_a_failing_store(self):
        self.key("ett")
        self.assertEqual(self.call(x_origin_verify="ett"), 421)
        entry._seen["origin-key"] = (time.monotonic() - 40, "ett")
        self.key("två,ett")
        self.assertEqual(self.call(x_origin_verify="två"), 421)
        entry._seen["origin-key"] = (time.monotonic() - 400, "ett")
        self.ssm.get_parameter.side_effect = missing("ThrottlingException")
        self.assertEqual(self.call(x_origin_verify="ett"), 421)
        entry._seen.clear()
        with self.assertRaises(ClientError):
            self.call(x_origin_verify="ett")

    def test_settings_must_be_there(self):
        for name in ("TABLE", "HTTPS"):
            with patch.dict(os.environ, {name: ""}), self.assertRaises(RuntimeError):
                entry._ctx(1)

    def test_mail_settings(self):
        self.key('{"host":"h","port":465,"user":"u","pass":"p","from":"f"}')
        s = entry._smtp()
        self.assertEqual((s.host, s.port, s.user, s.password, s.sender), ("h", 465, "u", "p", "f"))
        entry._seen.clear()
        self.ssm.get_parameter.side_effect = missing()
        self.assertIsNone(entry._smtp())

    def test_worker_kick_and_files(self):
        with patch("slab.jobs.run", return_value={"ok": 1}) as run:
            self.assertEqual(entry.worker({"job": "tick"}, None), {"ok": 1})
        self.assertGreater(run.call_args.args[0].left(), 78)
        entry._kick()
        self.assertEqual(self.other.invoke.call_args.kwargs["InvocationType"], "Event")
        self.other.invoke.side_effect = self.ssm.delete_parameter.side_effect = missing("X")
        with patch("builtins.print"):
            entry._kick()
            entry.AwsFiles().clear_setup()
        f = entry.AwsFiles()
        f.put("a.jpg", b"1", "image/jpeg")
        self.assertEqual(self.other.put_object.call_args.kwargs["Key"], "uploads/a.jpg")
        f.save_setup("https://x/#/start/1")
        self.assertEqual(self.ssm.put_parameter.call_args.kwargs["Type"], "SecureString")
        self.assertIn(b"<html", f.read("admin", "/index.html"))
        self.assertIsNone(f.read("admin", "/../seed.json"))
        self.assertIsNone(f.read("public", "/style.css"))


class Local(unittest.TestCase):
    """The real modules together, over a real connection."""
    @classmethod
    def setUpClass(cls):
        from dev import boot, server
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.dir = tempfile.TemporaryDirectory()
        cls.x, cls.runner = boot.start({"PORT": str(cls.port), "DATA_DIR": cls.dir.name})
        cls.server = server.Server(("127.0.0.1", cls.port), type("H", (server.Handler,), {"x": cls.x}))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.dir.cleanup()

    def go(self, method, path, host="", body=None, **head):
        host = f"{host}localhost:{self.port}"
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        self.addCleanup(c.close)
        c.request(method, path, body, {"Host": host, "Origin": "http://" + host, **{k.replace("_", "-"): v for k, v in head.items()}})
        r = c.getresponse()
        return r, r.read()

    def test_whole_way(self):
        r, b = self.go("GET", "/")
        self.assertEqual(r.status, 200)  # open from the start, with nothing set up
        self.assertIn('<div class="page">', b.decode())
        r, b = self.go("GET", "/style.css")
        self.assertEqual(b, (entry.BASE / "public/style.css").read_bytes())
        for host in ("", "admin."):  # one file for both apps
            self.assertEqual(self.go("GET", "/sound.js", host)[1], (entry.BASE / "public/sound.js").read_bytes())
        self.assertEqual(self.go("GET", "/", x_viewer_host="admin.localhost")[1], self.go("GET", "/")[1])   # only the server sets it
        r, b = self.go("HEAD", "/img/hero.jpg")
        self.assertEqual((r.status, b), (200, b""))
        self.assertEqual(self.go("GET", "/img/hero.jpg")[1], (entry.BASE / "public/img/hero.jpg").read_bytes())
        r, b = self.go("POST", "/api/setup", "admin.", json.dumps({"username": "åsa", "email": "a@example.test", "password": "ett-langt-losen"}))
        self.assertEqual((r.status, json.loads(b)["username"]), (200, "åsa"))
        sid = r.getheader("Set-Cookie").split(";")[0]
        self.assertEqual(json.loads(self.go("GET", "/api/me", "admin.", Cookie=f"a=1; {sid}")[1])["username"], "åsa")
        r, b = self.go("POST", "/api/upload", "admin.", PNG, Cookie=sid)
        self.assertEqual(self.go("GET", json.loads(b)["url"])[1], PNG)
        self.assertEqual(self.go("DELETE", "/api/me", "admin.", "{", Cookie=sid)[0].status, 400)

    def test_mail_is_there_before_the_answer(self):
        self.x.files.outbox("a@example.test", "Hej å", "text", "<p>")
        d = Path(self.dir.name) / "outbox"
        f = next(d.glob("*.txt"))
        self.assertEqual(f.read_text("utf-8"), "Till: a@example.test\nÄmne: Hej å\n\ntext\n")
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        with patch("slab.jobs.run") as run:
            self.x.kick()
        self.assertEqual(run.call_args.args[1], {"job": "kick"})



class Pointer(unittest.TestCase):
    """The owner wants the normal arrow everywhere. Whatever the pointer is over reacts instead."""

    def test_nothing_changes_the_pointer(self):
        app = Path(__file__).resolve().parent.parent
        lock = "*,::before,::after,::backdrop,::file-selector-button{cursor:default!important}"
        for css in ("public/style.css", "admin/app.css"):
            self.assertIn(lock, (app / css).read_text("utf-8"), css)
        files = [f for d in ("public", "admin", "views", "slab") for f in (app / d).rglob("*") if f.suffix in (".css", ".js", ".html", ".py")]
        self.assertGreater(len(files), 30)
        for f in [*files, app / "theme.css", app / "make_views.py"]:
            text = f.read_text("utf-8")
            self.assertEqual(set(re.findall(r"cursor\s*:\s*([^;}'\"]+)", text)) - {"default!important"}, set(), f.name)
            self.assertNotRegex(text, r"style\.cursor|resize:\s*(vertical|horizontal|both)", f.name)  # the corner of a text box has its own pointer

if __name__ == "__main__":
    unittest.main()

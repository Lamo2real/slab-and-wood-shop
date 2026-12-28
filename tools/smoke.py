"""Checks the live site after a deploy: python tools/smoke.py <file from "terraform output -json">

Orders nothing and never signs in. The only trace is a counter of tries, which disappears by itself. Works both while the shop is closed and when it is open.
Set SEARCH_VISIBLE=true when search engines may show the shop. The log is public, so the API address,
which only CloudFront should use, is never printed.
"""
import http.client
import json
import os
import re
import sys
import time
from html import unescape
from urllib.parse import urlencode, urlsplit

WAIT = 300                           # seconds: a new key and new settings take some minutes to reach all of CloudFront
CLOSED, PAGE = "Webbshoppen är stängd just nu", '<div class="page">'
SAFE = {"x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "same-origin"}


class Reply:
    def __init__(self, r: http.client.HTTPResponse):
        self.code, self.text = r.status, r.read().decode("utf-8", "replace")
        self.head = {k.lower(): v for k, v in r.getheaders()}


def ask(base: str, path: str, method: str = "GET", body: str | None = None, **head) -> Reply:
    """One request, exactly as written: no redirects are followed and the path is not tidied."""
    u = urlsplit(base)
    make = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    c = make(u.netloc, timeout=35)
    try:
        c.request(method, path, None if body is None else body.encode(), {k.replace("_", "-"): v for k, v in head.items()})
        return Reply(c.getresponse())
    finally:
        c.close()


def need(ok, why: str) -> None:
    if not ok:
        raise AssertionError(why)


def checks(shop: str, admin: str, apis: dict[str, str], visible: bool) -> list:
    FORM = "application/x-www-form-urlencoded"

    def safe(r: Reply, hidden: bool) -> None:
        for k, v in SAFE.items():
            need(r.head.get(k) == v, f"{k} is {r.head.get(k)}")
        need("default-src 'self'" in r.head.get("content-security-policy", ""), "no content-security-policy")
        need("strict-transport-security" in r.head, "no strict-transport-security")
        need(("noindex" in r.head.get("x-robots-tag", "")) == hidden, f"x-robots-tag is {r.head.get('x-robots-tag')}")

    def page(r: Reply, usual: int) -> None:
        """The shop's own page: the closed one, or the usual answer when the shop is open."""
        need(r.code in (503, usual), f"status {r.code}")
        need(PAGE in r.text and r.head.get("content-type", "").startswith("text/html"), "not the shop's page")
        need(r.code != 503 or CLOSED in r.text, "503, but not the closed page")
        safe(r, not visible)

    def odd(path: str):
        """AWS may refuse an odd address itself, before it reaches the shop. Otherwise the shop's own page must answer."""
        r = ask(shop, path)
        if r.code != 400:
            page(r, 404)

    def admin_page():
        r = ask(admin, "/")
        need(r.code == 200 and '<div id="app">' in r.text, f"status {r.code}")
        safe(r, True)

    def login_needed():
        r = ask(admin, "/api/me")
        need(r.code == 401, f"status {r.code}")

    def delete_needs_login():        # also shows that DELETE with a body and Origin get all the way
        r = ask(admin, "/api/stripe", "DELETE", "{}", Origin=admin, Content_Type="application/json")
        need(r.code == 401, f"status {r.code}")

    def direct(site: str):
        for head in ({}, {"X-Origin-Verify": "wrong"}):
            r = ask(apis[site], "/", **head)
            need(r.code == 403 and not r.text, f"status {r.code}")

    def foreign_form():
        for head in ({"Origin": "https://example.com"}, {}):
            r = ask(shop, "/nyhetsbrev", "POST", "", Content_Type=FORM, **head)
            need(r.code == 403 and r.text == "Nekad", f"status {r.code}")

    def own_form():                  # nothing is there, so nothing happens, but the right Origin must be let in
        page(ask(shop, "/finns-inte", "POST", "", Content_Type=FORM, Origin=shop), 404)

    def purchase():
        """A purchase with a wrong price goes through everything up to the order itself, so a missing right shows here."""
        for path in dict.fromkeys(re.findall(r'href="(/produkt/[a-z0-9-]+)"', ask(shop, "/bordsplankor").text)):
            till = path.replace("/produkt/", "/kassa/")
            r = ask(shop, till)
            if r.code == 200:
                break
        else:
            print("      nothing is for sale, so no purchase was tried", flush=True)
            return
        store = re.search(r'name="butik" value="([^"]*)"', r.text)
        need(store, "no store to choose")
        form = {"pris": -1, "butik": unescape(store[1]), "namn": "Kontroll", "telefon": "0", "ort": "Kontroll", "epost": f"kontroll{time.time_ns()}@example.test"}
        r = ask(shop, till, "POST", urlencode(form), Content_Type=FORM, Origin=shop)
        need(r.code == 409 and "Priset har ändrats" in r.text, f"status {r.code}")

    def no_admin_picture():
        r = ask(admin, "/img/finns-inte.jpg")
        need(r.code == 404 and r.text == "Finns inte", f"status {r.code}")

    def file(base: str, path: str, mime: str, cache: str, hidden: bool, cors: bool = False):
        r = ask(base, path, **({"Origin": base} if cors else {}))
        need(r.code == 200 and r.text, f"status {r.code}")
        need(r.head.get("content-type") == mime, f"content-type is {r.head.get('content-type')}")
        need(r.head.get("cache-control") == cache, f"cache-control is {r.head.get('cache-control')}")
        need(not cors or r.head.get("access-control-allow-origin") == "*", "no access-control-allow-origin")
        safe(r, hidden)

    def undo():                      # the law wants this open at all times, also when the shop is closed
        for path, words in (("/angra", "Fortsätt"), ("/reklamera", "Skicka reklamationen"), ("/kopvillkor", "Ångerblankett")):
            r = ask(shop, path)
            need(r.code == 200 and words in r.text, f"{path}: status {r.code}")

    def to_https():
        for u in (shop, admin):
            r = ask(u.replace("https://", "http://"), "/")
            need(r.code in (301, 308) and r.head.get("location", "").startswith(u), f"status {r.code}")

    hour = "public, max-age=3600"
    out = [
        ("shop answers", lambda: page(ask(shop, "/"), 200)),
        ("admin answers", admin_page),
        ("admin needs login", login_needed),
        ("DELETE with a body needs login", delete_needs_login),
        ("the shop's API is closed to others", lambda: direct("shop")),
        ("the admin API is closed to others", lambda: direct("admin")),
        ("form from another site is refused", foreign_form),
        ("form from the shop is let in", own_form),
        ("a purchase reaches the price check", purchase),
        ("undo, complain and terms are open", undo),
        ("missing picture gives the shop's page", lambda: page(ask(shop, "/img/finns-inte.jpg"), 404)),
        ("missing picture in admin", no_admin_picture),
        ("path with dots", lambda: odd("/%2e%2e/x")),
        ("path with a percent sign", lambda: odd("/%25")),
        ("path with Swedish letters", lambda: page(ask(shop, "/finns-inte/b%C3%B6rd%20%C3%A5"), 404)),
        ("picture", lambda: file(shop, "/img/hero.jpg", "image/jpeg", hour, not visible)),
        ("font", lambda: file(shop, "/font/Inter.woff2", "font/woff2", hour, not visible, True)),
        ("font in admin", lambda: file(admin, "/font/Inter.woff2", "font/woff2", hour, True, True)),
        ("sounds in both apps", lambda: [file(u, "/sound.js", "text/javascript; charset=utf-8", "no-cache", h) for u, h in ((shop, not visible), (admin, True))]),
        ("style", lambda: file(shop, "/style.css", "text/css; charset=utf-8", "no-cache", not visible)),
    ]
    return out + ([("http goes to https", to_https)] if shop.startswith("https://") else [])


def run(todo: list, wait: float, pause: float = 10) -> list[str]:
    """Tries what fails again until the time is up. Returns the names that never passed."""
    end = time.monotonic() + wait
    while True:
        failed = []
        for name, fn in todo:
            try:
                fn()
                print(f"ok    {name}", flush=True)
            except AssertionError as e:
                failed.append((name, fn, str(e)))
            except Exception as e:   # only the kind: the text could hold an address
                failed.append((name, fn, type(e).__name__))
        if not failed or time.monotonic() + pause > end:
            for name, _, why in failed:
                print(f"FAIL  {name}: {why}", flush=True)
            return [name for name, _, _ in failed]
        print(f"wait  {len(failed)} not ready: {failed[0][0]}: {failed[0][2]}", flush=True)
        time.sleep(pause)
        todo = [(name, fn) for name, fn, _ in failed]


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with open(sys.argv[1], encoding="utf-8") as f:
        out = {k: v["value"] for k, v in json.load(f).items()}
    todo = checks(out["shop_url"], out["admin_url"], out["api_urls"], os.environ.get("SEARCH_VISIBLE") == "true")
    return 1 if run(todo, WAIT) else 0


if __name__ == "__main__":
    sys.exit(main())

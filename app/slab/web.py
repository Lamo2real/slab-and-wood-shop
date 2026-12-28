"""One request in, one answer out, for both sites. The order of the steps is part of the security; see server.js."""
import re
import secrets
import traceback
from urllib.parse import quote

from slab import admin, js, market, returns, shop, stripe, vault
from slab.conf import Ctx, log
from slab.wire import BadPath, Page, Query, Request, Response, clean_path, cookie

HTML, PLAIN, JSON = "text/html; charset=utf-8", "text/plain; charset=utf-8", "application/json"
MIME = {"html": HTML, "css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8", "jpg": "image/jpeg",
        "png": "image/png", "webp": "image/webp", "woff2": "font/woff2", "ttf": "font/ttf",
        "webmanifest": "application/manifest+json"}
HEAD = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin",
        "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
        "object-src 'none'; base-uri 'none'; form-action 'self' https://checkout.stripe.com; frame-ancestors 'none'"}
UPLOAD, HOOK, ADMIN, FORM = 4_400_000, 1_000_000, 200_000, 20_000   # largest body, in bytes
AFTER = ("/tack", "/kassa-avbruten", "/bekrafta", "/avsluta", *returns.PAGES)  # links people already have work while the shop is closed
BAR = '<div class="pvb">Förhandsvisning. Butiken är inte öppen för kunder än.</div>'


class TooBig(Exception):
    pass


def handle(x: Ctx, req: Request) -> Response:
    """Never raises."""
    try:
        return _route(x, req)
    except TooBig:
        return _error(x, 413, "Filen är för stor")
    except BadPath:
        return _error(x, 400)
    except Exception as e:  # only the class and the place: the message could hold a customer's details
        at = traceback.extract_tb(e.__traceback__)[-1]
        log("ERROR", "request_failed", error=type(e).__name__, at=f"{at.filename.rsplit('/', 1)[-1]}:{at.lineno}")
        return _error(x, 500)


def _send(x, code, body: str | bytes = b"", type=HTML, cookies=(), **extra) -> Response:
    head = {**HEAD, **({"Strict-Transport-Security": "max-age=31536000"} if x.cfg.secure else {}),
            "Content-Type": type, "Cache-Control": "no-store", **{k.replace("_", "-"): v for k, v in extra.items()}}
    return Response(code, body.encode("utf-8", "replace") if isinstance(body, str) else body, head, list(cookies))


def _error(x, code, text="Något gick fel"):
    return _send(x, code, js.dumps({"error": text}), JSON)


def _file(x, root, path, cache, **extra) -> Response | None:
    data = x.files.read(root, path)
    if data is None:
        return None
    ext = re.search(r"[^/]\.([^./]*)\Z", path)
    return _send(x, 200, data, MIME.get(ext[1] if ext else "", "application/octet-stream"), Cache_Control=cache, **extra)


def _body(req, most) -> bytes:
    if len(req.body) > most:
        raise TooBig
    return req.body


def _picture(b: bytes) -> str | None:
    """The type comes from the content, never from the name."""
    if b[:3] == b"\xff\xd8\xff":
        return "jpg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    return "webp" if b[:4] == b"RIFF" and b[8:12] == b"WEBP" else None


def _route(x, req) -> Response:
    cfg, host, read, post = x.cfg, req.host.lower(), req.method in ("GET", "HEAD"), req.method == "POST"
    # Only our own addresses, and in the cloud only the site this function serves.
    site = "shop" if host == cfg.shop or host in cfg.shop_aliases else "admin" if host == cfg.admin or host in cfg.admin_aliases else ""
    if not site or cfg.site not in ("", site):
        return _send(x, 421, "Okänd adress", PLAIN)
    q = Query(req.raw_query)
    if host != (cfg.shop if site == "shop" else cfg.admin):     # an old address
        if read:
            to = (cfg.shop_url if site == "shop" else cfg.admin_url) + quote(req.raw_path, safe="/%:@!$&'()*+,;=-._~")
            return _send(x, 308, Location=to + ("?" + quote(req.raw_query, safe="/%:@!$&'()*+,;=-._~?") if req.raw_query else ""))
        if not (site == "shop" and post and clean_path(req.raw_path) in ("/stripe/webhook", "/avsluta")):
            return _send(x, 421, "Okänd adress", PLAIN)
        host = cfg.shop
    path = clean_path(req.raw_path)
    if site == "shop" and post and path == "/stripe/webhook":
        return _send(x, stripe.webhook(x, _body(req, HOOK), req.headers.get("stripe-signature")))
    if site == "shop" and post and path == "/avsluta" and market.leave(x, q.get("t")):
        return _send(x, 303, Location="/avsluta?klart")         # mail apps unsubscribe from outside; the link is signed
    # Changes are only accepted from pages on the same address.
    if not read and req.headers.get("origin") != f"{cfg.scheme}://{host}":
        return _send(x, 403, "Nekad", PLAIN)
    if read:
        f = None
        if path.startswith(("/img/", "/font/")):
            cors = {"Access-Control-Allow-Origin": "*"} if path.startswith("/font") else {}
            f = _file(x, "public", path, "public, max-age=3600", **cors)
        elif path.startswith("/uploads/"):
            f = _file(x, "uploads", path[8:], "public, max-age=31536000, immutable")
        if f:
            return f
    return (_admin if site == "admin" else _shop)(x, req, path, q, read)


def _admin(x, req, path, q, read) -> Response:
    if path == "/api/upload" and req.method == "POST":
        if not admin.whoami(x, req):
            return _error(x, 401, "Logga in igen")
        kind = _picture(data := _body(req, UPLOAD))
        if not kind:
            return _error(x, 400, "Bilden måste vara JPG, PNG eller WebP")
        name = f"{secrets.token_hex(12)}.{kind}"
        x.files.put(name, data, MIME[kind])
        return _send(x, 200, js.dumps({"url": "/uploads/" + name}), JSON)
    if path.startswith("/api/"):
        try:
            data = {} if read else js.loads(_body(req, ADMIN) or b"{}")
        except ValueError:                                      # broken JSON is answered before the login check
            return _error(x, 400)
        r = admin.api(x, req, path[5:], data)
        return _send(x, r.code or 200, js.dumps({} if r.body is None else r.body), JSON, r.cookies)
    if read and path == "/sound.js" and (f := _file(x, "public", path, "no-cache")):  # shared with the shop
        return f
    if read and (f := _file(x, "admin", "/index.html" if path == "/" else path, "no-cache")):
        return f
    return _send(x, 404, "Finns inte", PLAIN)


def _code(v) -> str:
    return v.upper() if v and re.fullmatch(r"[A-Za-z0-9-]{3,24}", v) else ""


def _shop(x, req, path, q, read) -> Response:
    end = "; Secure" if x.cfg.secure else ""
    if path in ("/style.css", "/motion.js", "/sound.js") and (f := _file(x, "public", path, "no-cache")):
        return f
    if not read and req.method != "POST":
        return _send(x, 405)
    if read and path == "/forhandsvisa":
        if not vault.good_ticket(x, "link", q.get("t")):
            return _send(x, 403, shop.closed(x))
        pv = vault.ticket(x, "preview", 28_800_000)
        return _send(x, 303, cookies=[f"pv={pv}; HttpOnly; SameSite=Lax; Path=/; Max-Age=28800{end}"], Location="/")
    preview = vault.good_ticket(x, "preview", cookie(req, r"(?:^|; )pv=([\w.-]+)"))
    if not stripe.site_open(x) and not preview and path not in AFTER:
        return _send(x, 503, shop.closed(x), Retry_After="86400")
    link = _code(q.get("kod"))
    kod = link or _code(cookie(req, r"(?:^|; )kod=([\w-]+)"))
    # Only this browser knows kop, so an unfinished order can be found again. Sent with the checkout page: a double click has it too.
    till = path.startswith("/kassa/")
    kop = cookie(req, r"(?:^|; )kop=([\w-]{32})(?![\w-])") or (secrets.token_urlsafe(24) if till else "")
    if read:
        r: Page = shop.shop_get(x, path, q, kod, kop)
    else:
        r = shop.shop_post(x, path, Query(_body(req, FORM).decode("utf-8", "replace")), kop)
    keep = _code(r.kod) or link
    cookies = [f"kod={keep}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000{end}"] if keep else []
    if till:
        cookies.append(f"kop={kop}; HttpOnly; SameSite=Lax; Path=/; Max-Age=7200{end}")
    if r.to:
        return _send(x, r.code, cookies=cookies, Location=r.to)
    html = shop.dress(x, path, r.html, _code(r.kod) or kod) if r.html else ""
    if preview and not stripe.site_open(x):
        html = html.replace('<div class="page">', BAR + '<div class="page">', 1)
    return _send(x, r.code, html, cookies=cookies)

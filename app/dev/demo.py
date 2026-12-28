"""The shop as customers see it once it is open. Own throwaway data and a stand-in for Stripe; no money, no real emails.
Start: npm run demo, then open http://localhost:4181"""
import os
import re
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dev.server import serve
from slab import js, market, sale, stripe
from slab.entry import BASE
from slab.store import key, update
from slab.wire import Query

DATA = BASE / "data-demo"


class PretendStripe(BaseHTTPRequestHandler):
    """Every payment page is paid at once and leads straight back to the shop. Every refund succeeds."""
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    pages: dict = {}
    back: list = []

    def answer(self):
        b = Query(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
        m = re.search(r"sessions(?:/(\w+))?(/expire)?\Z", self.path)
        if self.path.startswith("/v1/refunds"):
            pi = b.get("payment_intent") or Query(self.path.partition("?")[2]).get("payment_intent")
            if self.command == "GET":
                o = {"data": [r for r in self.back if r["payment_intent"] == pi]}
            elif o := self.pages.get(js.string(pi).removeprefix("pi_")) and {
                    "id": f"re_{len(self.back) + 1}", "status": "succeeded", "amount": js.ident(b.get("amount")), "payment_intent": pi,
                    "metadata": {"refund": b.get("metadata[refund]")}}:
                self.back.append(o)
        elif m and m[1]:
            o = self.pages.get(m[1])
            if o and m[2]:
                o["status"] = "expired"
        else:
            id = f"cs_{len(self.pages) + 1}"
            o = self.pages[id] = {
                "id": id, "url": b.get("success_url"), "status": "complete", "payment_status": "paid",
                "amount_total": js.ident(b.get("line_items[0][price_data][unit_amount]")), "currency": "sek",
                "client_reference_id": b.get("client_reference_id"), "payment_intent": "pi_" + id}
        data = js.dumps(o or {"error": {"message": "saknas"}}).encode()
        self.send_response(200 if o else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_DELETE = answer

    def log_message(self, *a):
        pass


def fill(x) -> None:
    sale.track(x)                # notes the ordinary prices first
    stripe.connect(x, "rk_test_" + "demobutik")
    ids = {p["slug"]: p["id"] for p in x.store.query("PRODUCT")}
    x.store.write(update("PRODUCT", key(ids["trissa-i-alm"]), "SET #stock = :zero, #soon = :one", zero=0, one=1))
    x.forget()
    on = {"everything": 0, "starts": "2020-01-01", "active": 1}
    sale.manage(x, "POST", 0, {**on, "products": [ids["bookmatch-europeisk-valnot"]], "kind": "price", "value": 10900})
    sale.manage(x, "POST", 0, {**on, "products": [ids["soffbord-europeisk-valnot"]], "kind": "percent", "value": 20})
    market.manage(x, "POST", ["discounts"], {"code": "VINTER15", "kind": "percent", "value": 15, "starts": "2020-01-01", "active": 1}, {})
    x.forget()


def main() -> None:
    shutil.rmtree(DATA, ignore_errors=True)
    bank = ThreadingHTTPServer(("127.0.0.1", 0), PretendStripe)
    threading.Thread(target=bank.serve_forever, daemon=True).start()
    real = ("HTTPS", "SHOP_HOST", "ADMIN_HOST", "SHOP_ALIASES", "ADMIN_ALIASES", "SITE", "SECRET_KEY", "SMTP_HOST", "SMTP_USER", "SMTP_PASS")
    env = {k: v for k, v in os.environ.items() if k not in real}
    serve({**env, "DATA_DIR": str(DATA), "PORT": env.get("DEMO_PORT") or "4181", "STRIPE_API": f"http://127.0.0.1:{bank.server_port}"}, fill)


if __name__ == "__main__":
    main()

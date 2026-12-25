"""The shop and the admin app on this computer. Start: npm start, or python3 -m dev.server.
Each request becomes the same event that API Gateway sends, so the code from there on is the cloud's."""
import base64
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dev.boot import fresh, start
from slab import entry


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    x = None

    def answer(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if size < 0 or self.headers.get("Transfer-Encoding"):    # browsers always send a length
            self.close_connection = True
            return self.send_error(411)
        body = self.rfile.read(size)
        # From the request line: the standard library shortens a leading "//" in self.path.
        path, _, query = self.requestline.split()[1].partition("?")
        head = {}
        for k, v in self.headers.items():
            k = k.lower()
            if k != "cookie" and not k.startswith("x-viewer-"):
                head[k] = f"{head[k]},{v}" if k in head else v
        out = entry.handle_event(fresh(self.x, 25), {
            "version": "2.0", "rawPath": path, "rawQueryString": query,
            "headers": {**head, "x-viewer-host": head.get("host", ""), "x-viewer-uri": path},
            "cookies": [c for h in self.headers.get_all("Cookie", []) for c in h.split("; ")],
            "requestContext": {"http": {"method": self.command, "path": path}},
            "body": base64.b64encode(body).decode(), "isBase64Encoded": True})
        data = out.get("body") or ""
        data = base64.b64decode(data) if out.get("isBase64Encoded") else data.encode()
        self.send_response(out["statusCode"])
        for k, v in (out.get("headers") or {}).items():
            self.send_header(k, v)
        for c in out.get("cookies") or []:
            self.send_header("Set-Cookie", c)
        if self.command != "HEAD":
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = answer

    def version_string(self):
        return "slabwood"

    def log_message(self, *a):   # addresses can hold private links
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 64      # many buyers at once in the tests

    def handle_error(self, request, client_address):
        import sys
        if not isinstance(sys.exception(), ConnectionError):     # a browser that went away is not a fault
            super().handle_error(request, client_address)


def serve(env=os.environ, before=None) -> None:
    x, runner = start(env)
    if before:
        before(x)
    server = Server((env.get("BIND") or "127.0.0.1", x.cfg.port), type("Bound", (Handler,), {"x": x}))
    threading.Thread(target=runner.loop, daemon=True).start()
    print(f"Butik: http://{x.cfg.shop}\nAdmin: http://{x.cfg.admin}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    serve()

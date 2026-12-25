"""Requests and answers, and the translation from and to API Gateway (payload 2.0)."""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from urllib.parse import unquote_to_bytes


@dataclass(frozen=True)
class Request:
    method: str
    headers: dict[str, str]  # lower-case names; "cookie" joined with "; "
    host: str = ""
    raw_path: str = "/"
    raw_query: str = ""
    body: bytes = b""


@dataclass
class Response:
    code: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    cookies: list[str] = field(default_factory=list)  # full Set-Cookie values


@dataclass
class Page:
    code: int
    html: str | None = None
    to: str | None = None
    kod: str | None = None


@dataclass
class ApiResult:
    body: object = None
    code: int = 200
    cookies: list[str] = field(default_factory=list)


class Query:
    """URLSearchParams: the first value wins, and empty values are kept."""

    def __init__(self, raw: str = ""):
        self._d: dict[str, str] = {}
        for part in raw.removeprefix("?").split("&"):
            if part:
                k, _, v = part.partition("=")
                self._d.setdefault(self._text(k), self._text(v))

    @staticmethod
    def _text(s: str) -> str:
        return unquote_to_bytes(s.replace("+", " ").encode("utf-8", "surrogatepass")).decode("utf-8", "replace")

    def get(self, k: str) -> str | None:
        return self._d.get(k)

    def has(self, k: str) -> bool:
        return k in self._d


class BadPath(Exception):
    """The path has a broken escape or is not UTF-8."""


def clean_path(raw: str) -> str:
    """The path as Node's URL and decodeURIComponent give it. Decoded once, so %252e stays %2e."""
    p = re.split(r"[?#]", raw, maxsplit=1)[0]
    p = re.sub(r"\A//[/\\]*[^/\\]*", "", p).replace("\\", "/")
    out, parts = [], p.removeprefix("/").split("/")
    for i, part in enumerate(parts):
        dots = re.sub("%2e", ".", part, flags=re.I)
        if dots == "..":
            del out[-1:]
        elif dots != ".":
            out.append(part)
            continue
        if i == len(parts) - 1:
            out.append("")  # "/a/.." is the folder "/", with its slash
    p = "/" + "/".join(out)
    if re.search(r"%(?![0-9A-Fa-f]{2})", p):
        raise BadPath()
    try:
        return unquote_to_bytes(p).decode()
    except UnicodeError:
        raise BadPath() from None


def cookie(req: Request, pattern: str) -> str | None:
    m = re.search(pattern, req.headers.get("cookie", ""), re.ASCII)
    return m[1] if m else None


def from_event(event: dict) -> Request:
    h = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    if event.get("cookies"):
        h["cookie"] = "; ".join(event["cookies"])  # API Gateway takes them out of the headers
    body = event.get("body") or ""
    return Request(
        method=event["requestContext"]["http"]["method"],
        headers=h,
        host=h.get("x-viewer-host", "").lower(),  # "host" is the address of the API itself
        raw_path=h.get("x-viewer-uri") or event.get("rawPath") or "/",
        raw_query=event.get("rawQueryString") or "",
        body=base64.b64decode(body) if event.get("isBase64Encoded") else body.encode("utf-8", "replace"),
    )


def to_result(r: Response, method: str) -> dict:
    kind = next((v for k, v in r.headers.items() if k.lower() == "content-type"), "").split(";")[0].strip().lower()
    body, packed = b"" if method == "HEAD" else r.body, False
    if kind.startswith("text/") or kind in ("application/json", "application/manifest+json"):
        try:
            text = body.decode()
        except UnicodeDecodeError:
            text, packed = base64.b64encode(body).decode(), True
    else:
        text, packed = base64.b64encode(body).decode(), bool(body)
    return {"statusCode": r.code, "headers": r.headers, "cookies": r.cookies, "body": text, "isBase64Encoded": packed}

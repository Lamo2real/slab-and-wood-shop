"""JavaScript behaviour for everything that comes from outside, so the shop answers exactly as the Node version did."""
from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, quote_plus

# What JavaScript's trim() and \s count as white space. In a regular expression: f"[{WS}]" or f"[^{WS}@]".
WS = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
SAFE = 2**53  # larger whole numbers are not exact in JavaScript
_LONE = re.compile("[\ud800-\udfff]")
_NUMBER = re.compile(r"[+-]?(?:Infinity|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)")
_RADIX = re.compile(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)")
_MONTHS = "januari februari mars april maj juni juli augusti september oktober november december".split()
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


# ---------- values ----------
def _digits(v: int | float) -> str:
    """A number as JavaScript writes it."""
    if isinstance(v, int):
        if abs(v) <= SAFE:
            return str(v)
        v = _float(v)
    if math.isnan(v):
        return "NaN"
    if math.isinf(v):
        return "Infinity" if v > 0 else "-Infinity"
    if v == 0:
        return "0"
    sign, (d, exp) = "-" if v < 0 else "", _decimal(abs(v))
    n = len(d) + exp  # the decimal point stands after n digits
    if 0 < n <= 21:
        return sign + (d.ljust(n, "0") if exp >= 0 else f"{d[:n]}.{d[n:]}")
    if -6 < n <= 0:
        return f"{sign}0.{'0' * -n}{d}"
    return f"{sign}{d[0]}{'.' + d[1:] if d[1:] else ''}e{'+' if n > 0 else '-'}{abs(n - 1)}"


def _decimal(v: float) -> tuple[str, int]:
    """The shortest digits that give v back, and the power of ten after them."""
    mantissa, _, e = repr(v).partition("e")
    whole, _, frac = mantissa.partition(".")
    d, exp = whole + frac, int(e or 0) - len(frac)
    short = d.rstrip("0")
    return short.lstrip("0"), exp + len(d) - len(short)


def _float(n: int) -> float:
    try:
        return float(n)
    except OverflowError:
        return math.inf if n > 0 else -math.inf


def string(v) -> str:
    """String(v ?? '')"""
    if isinstance(v, str):
        return v
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return _digits(v)
    if isinstance(v, (list, tuple)):
        return ",".join(map(string, v))
    return "[object Object]"


def num(v) -> float:
    """Number(v), with None as 0. NaN when it is no number."""
    if isinstance(v, (int, float)):  # also True and False
        return _float(v)
    s = trim(string(v))
    if not s:
        return 0.0
    if _RADIX.fullmatch(s):
        return _float(int(s, 0))
    return float(s) if _NUMBER.fullmatch(s) else math.nan


def ident(v) -> int:
    """Number(v) || 0 for ids and versions. What cannot be an id gives 0, which no row has."""
    n = num(v)
    return int(n) if abs(n) <= SAFE and n == int(n) else 0


def truthy(v) -> bool:
    """!!v: an empty list or object is true, NaN is false."""
    return v == v and bool(v) if isinstance(v, (int, float, str)) else v is not None


# ---------- text ----------
def _whole(s: str) -> str:
    """Half an emoji cannot be written as UTF-8. Node writes U+FFFD in its place."""
    return s if s.isascii() else _LONE.sub("\ufffd", s)


def trim(s: str) -> str:
    return s.strip(WS)


def length(s: str) -> int:
    """UTF-16 units: an emoji counts as 2."""
    return len(s) if s.isascii() else len(s.encode("utf-16-le", "surrogatepass")) // 2


def cut(s: str, n: int) -> str:
    """s.slice(0, n), counted in UTF-16 units."""
    if s.isascii():
        return s[:n]
    return _whole(s.encode("utf-16-le", "surrogatepass")[:2 * n].decode("utf-16-le", "surrogatepass"))


def ascii_lower(s: str) -> str:
    """SQLite's lower(): only A to Z change."""
    return re.sub("[A-Z]+", lambda m: m[0].lower(), s)


def thousands(n, sep: str) -> str:
    """1234567 with sep between each three digits. The caller adds the unit."""
    return f"{int(n):,}".replace(",", sep)


# Swedish sorting. First the letters alone, then the accents, then small before capital, as localeCompare(…, 'sv').
_ORDER = {c: i for i, c in enumerate("_-–—,;:!?.'’\"”()[]{}@*/\\&#%`^°+×<=>|~$0123456789abcdefghijklmnopqrstuvwxyzåäö", 1)}
_ACCENTS = {c: i for i, c in enumerate("\u0301\u0300\u0306\u0302\u030c\u030a\u0308\u030b\u0303\u0307\u0328\u0327\u0304", 1)}
_ALIKE = {"æ": ("ä", 20), "ø": ("ö", 20), "ő": ("ö", 21), "œ": ("ö", 22), "ô": ("ö", 23), "ü": ("y", 20), "ß": ("ss", 0)}


def sv_key(s: str) -> tuple:
    first, second, third = [], [], []
    for c in unicodedata.normalize("NFC", string(s)):
        low = c.lower()
        base, accent = _ALIKE.get(low, (low, 0))
        marks = ""
        if base not in _ORDER and len(base) == 1:
            base, *marks = unicodedata.normalize("NFD", base)
        for b in base:
            first.append((0, 0) if b in WS else (1, _ORDER[b]) if b in _ORDER else (2, ord(b)))
            second.append(0)
            third.append(c != low)
        second += [_ACCENTS.get(m, 40) for m in marks] + [accent] * (accent > 0)
    return first, second, third


# ---------- JSON and addresses ----------
_quoted = json.JSONEncoder(ensure_ascii=False).encode


def dumps(v) -> str:
    """JSON.stringify(v): no spaces, 5.0 as 5, NaN as null."""
    if v is None or v is True or v is False:
        return "null" if v is None else "true" if v else "false"
    if isinstance(v, str):
        s = _quoted(v)
        return s if s.isascii() else _LONE.sub(lambda m: f"\\u{ord(m[0]):x}", s)
    if isinstance(v, (int, float)):
        return "null" if v != v or abs(v) == math.inf else _digits(v)
    if isinstance(v, (list, tuple)):
        return f"[{','.join(map(dumps, v))}]"
    if isinstance(v, dict):
        return "{" + ",".join(f"{dumps(string(k))}:{dumps(x)}" for k, x in v.items()) + "}"
    raise TypeError(f"{type(v).__name__} cannot be JSON")


def _no(_):
    raise ValueError("not JSON")


def _int(s: str) -> int | float:
    return int(s) if len(s) < 16 else float(s)  # a longer number is rounded, as in JavaScript


def _clean(v):
    if isinstance(v, str):
        return _whole(v)
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return {_whole(k): _clean(x) for k, x in v.items()} if isinstance(v, dict) else v


def loads(b: bytes | str) -> object:
    """JSON.parse. ValueError for anything that is not exact JSON or not UTF-8."""
    s = b if isinstance(b, str) else b.decode()  # json.loads(bytes) would also guess UTF-16
    try:
        v = json.loads(s, parse_constant=_no, parse_int=_int)
        return _clean(v) if re.search(r"\\u[dD][89a-fA-F]|[\ud800-\udfff]", s) else v
    except RecursionError:
        raise ValueError("JSON is nested too deeply") from None


def encode(s: str) -> str:
    """encodeURIComponent"""
    return quote(s, safe="!'()*-._~")


def form(pairs) -> str:
    """URLSearchParams.toString() for (name, value) pairs."""
    f = lambda v: quote_plus(_whole(string(v)), safe="*").replace("~", "%7E")
    return "&".join(f"{f(k)}={f(v)}" for k, v in pairs)


# ---------- time ----------
def sv_date(d: str) -> str:
    """2026-12-05 as 5 december 2026. JavaScript moves a day past the end of a month into the next one."""
    m = re.fullmatch(r"([0-9]{4})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])", string(d))
    if not m or m[1] == "0000":
        return "Invalid Date"
    y, month, day = map(int, m.groups())
    t = date(y, month, 1) + timedelta(day - 1)
    return f"{t.day} {_MONTHS[t.month - 1]} {t.year}"


def iso(ms: int) -> str:
    """new Date(ms).toISOString()"""
    return (_EPOCH + timedelta(milliseconds=int(ms))).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ms) % 1000:03d}Z"


def offset(ms: int) -> int:
    """Hours that Stockholm is ahead of UTC. Summer time by the EU rule, because Lambda may have no time-zone files."""
    t = _EPOCH + timedelta(milliseconds=int(ms))
    # Summer time starts and ends on the last Sunday of March and October, 01:00 UTC.
    start, end = (datetime(t.year, m, 31, 1, tzinfo=timezone.utc) for m in (3, 10))
    start, end = (x - timedelta(days=(x.weekday() + 1) % 7) for x in (start, end))
    return 2 if start <= t < end else 1


def today(ms: int) -> str:
    """The date in Stockholm."""
    return (_EPOCH + timedelta(milliseconds=int(ms), hours=offset(ms))).strftime("%Y-%m-%d")

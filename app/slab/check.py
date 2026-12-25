"""Shared input checks. The texts are shown to people."""
from __future__ import annotations

import math
import re

from slab.js import WS, dumps, length, num, string, trim

_PIC = re.compile(r"/(img|uploads)/[A-Za-z0-9_-]+\.(jpg|png|webp)")
_PART = f"[^{WS}@<>\",;:]+"
_MAIL = re.compile(rf"{_PART}@{_PART}\.{_PART}")
_GROUPS = re.compile(rf"[1-9][0-9]{{0,2}}(?:[.{WS}][0-9]{{3}})+")  # 12.000 and 12 000 both mean twelve thousand


class Bad(Exception):
    """Something the person can correct. http is the status of the answer."""

    def __init__(self, message: str, http: int = 400):
        super().__init__(message)
        self.message, self.http = message, http


def text(v, name: str, max: int, need: bool = False) -> str:
    s = trim(string(v))
    if need and not s:
        raise Bad(f"{name} måste fyllas i")
    if length(s) > max:
        raise Bad(f"{name} är för långt")
    return s


def whole(v, name: str, max: int = 10**8) -> int:
    s = trim(v) if isinstance(v, str) else ""
    # Any other point is refused: 12.00 may be a slip for 12.000, and a price is never guessed low.
    n = num(re.sub(f"[.{WS}]", "", s)) if _GROUPS.fullmatch(s) else math.nan if "." in s else num(v)
    if v is None or v == "" or not 0 <= n <= max or n != int(n):  # NaN fails the comparison
        raise Bad(f"{name} måste vara ett heltal, 0 eller mer")
    return int(n)


def pics(v) -> str:
    """A list of picture addresses, as JSON."""
    if not isinstance(v, list) or len(v) > 12 or not all(_PIC.fullmatch(string(i)) for i in v):
        raise Bad("Ogiltig bild")
    return dumps(v)


def mail_ok(v) -> str:
    s = text(v, "E-post", 200, True).lower()
    if not _MAIL.fullmatch(s):
        raise Bad("Ange en giltig e-postadress")
    return s

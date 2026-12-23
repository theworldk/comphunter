"""Shared HTTP helpers, the canonical part record, quantity pricing and TTL cache."""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

__all__ = [
    "UA", "TIMEOUT", "FIELDS", "SourceError", "SchemaError", "NotConfigured",
    "http", "get_json", "now", "record", "num", "intnum", "breaks", "at_qty",
    "is_lcsc_code", "fix_url", "TTLCache",
]

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
TIMEOUT = 20

#: Order of fields every source record carries (see `record`).
FIELDS = (
    "source", "currency", "tax", "sku", "mpn", "brand", "package", "description",
    "category", "stock", "moq", "multiple", "pack_qty", "pack_unit", "price_breaks",
    "datasheet", "url", "params", "lifecycle", "jlc_class", "alternates", "note",
)


class SourceError(Exception):
    """Source unreachable, refused, or returned an error."""


class SchemaError(SourceError):
    """Source answered, but the payload no longer has the expected layout."""


class NotConfigured(SourceError):
    """Source needs credentials that are not set."""


def http(url: str, data: Any = None, headers: Optional[dict] = None,
         method: Optional[str] = None, timeout: int = TIMEOUT):
    """Issue an HTTP request; returns (status, headers, body-bytes).

    HTTP errors are returned as tuples (not raised); network failures raise
    SourceError so callers can distinguish "upstream busy" from "no such part".
    """
    h = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    h.update(headers or {})
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode()
        h.setdefault("Content-Type", "application/json")
    elif isinstance(data, str):
        data = data.encode()
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SourceError(f"network: {e}") from e


def get_json(url: str, **kw: Any) -> Any:
    status, _, body = http(url, **kw)
    if status != 200:
        raise SourceError(f"HTTP {status}: {body[:200]!r}")
    try:
        return json.loads(body)
    except ValueError:
        raise SourceError(f"non-JSON response: {body[:200]!r}") from None


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def record(**kw: Any) -> dict:
    """Build a canonical part record (all FIELDS present, plus fetched_at)."""
    rec = dict.fromkeys(FIELDS)
    rec.update(kw)
    rec["fetched_at"] = now()
    return rec


def num(v: Any) -> Optional[float]:
    """'$1,234.50' / '7,50 €' / 3 / None -> float or None (lenient)."""
    if v is None or isinstance(v, (int, float)):
        return v
    s = re.sub(r"[^\d.,\-]", "", str(v))
    if not s or s in ("-", ".", ","):
        return None
    if "," in s and "." in s:
        s = s.replace(",", "")                       # 1,234.50
    elif s.count(",") == 1 and len(s.split(",")[1]) != 3:
        s = s.replace(",", ".")                      # 7,50 (decimal comma)
    else:
        s = s.replace(",", "")                       # 1,234
    try:
        return float(s)
    except ValueError:
        return None


def intnum(v: Any) -> Optional[int]:
    f = num(v)
    return None if f is None else int(f)


def breaks(pairs) -> list:
    """[(qty, price), ...] -> sorted [{'qty', 'price'}] (dropping unusable rows)."""
    out = [{"qty": int(q), "price": float(p)} for q, p in pairs
           if q is not None and p is not None and p > 0]
    return sorted(out, key=lambda b: b["qty"])


def at_qty(rec: dict, qty: int) -> dict:
    """Price for buying `qty`, after MOQ and order multiple."""
    pb = rec.get("price_breaks") or []
    if not pb:
        return {"qty": qty, "error": "no price"}
    buy = max(qty, rec.get("moq") or 1, pb[0]["qty"])
    mult = rec.get("multiple") or 1
    if mult > 1 and buy % mult:
        buy += mult - buy % mult
    tier = [b for b in pb if b["qty"] <= buy][-1]
    stock = rec.get("stock")
    return {"qty": qty, "buy": buy, "tier": tier["qty"], "unit": tier["price"],
            "total": round(tier["price"] * buy, 4), "currency": rec.get("currency"),
            "stock_ok": None if stock is None else stock >= buy}


def is_lcsc_code(s: Any) -> bool:
    return bool(re.fullmatch(r"[Cc]\d{1,10}", str(s).strip()))


def fix_url(u: Optional[str]) -> Optional[str]:
    if not u:
        return None
    u = u.strip()
    if u.startswith("//"):
        u = "https:" + u
    m = re.search(r"[?&]gotoUrl=([^&]+)", u)          # TI redirect wrapper
    if m:
        u = urllib.parse.unquote(m.group(1))
    return u


class TTLCache:
    """Small thread-safe in-memory TTL cache (default 15 min)."""

    def __init__(self, ttl_seconds: int = 900):
        self.ttl = ttl_seconds
        self._lock = threading.Lock()
        self._data: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            exp, value = item
            if exp < time.time():
                self._data.pop(key, None)
                return None
            return value

    def put(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        with self._lock:
            self._data[key] = (time.time() + (ttl or self.ttl), value)

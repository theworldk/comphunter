"""Mouser Search API（需 MOUSER_SEARCH_API_KEY）：美元阶梯价。

文档：https://www.mouser.com/api-reference/search/
POST https://api.mouser.com/api/v1/search/keyword?apiKey=KEY
Body: {SearchByKeywordRequest:{keyword,records,startingRecord,searchOptions}}
未配置 key 时抛 NotConfigured，调用方会如实报告而不是编数据。
"""

from __future__ import annotations

import json
import os

from .common import NotConfigured, SchemaError, SourceError, TTLCache, breaks, get_json, intnum, num, record

NAME = "mouser"
API = "https://api.mouser.com/api/v1"

_cache = TTLCache()


def _key() -> str:
    key = os.environ.get("MOUSER_SEARCH_API_KEY", "").strip()
    if not key:
        raise NotConfigured("MOUSER_SEARCH_API_KEY not set; register a free key at "
                            "https://www.mouser.com/ and export it to use Mouser")
    return key


def _req(payload: dict) -> dict:
    import urllib.request
    body = json.dumps(payload).encode()
    req = urllib.request.Request(API + "/search/keyword?apiKey=" + _key(),
                                 data=body, headers={"Content-Type": "application/json",
                                                     "Accept": "application/json"})
    import urllib.error
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SourceError(f"HTTP {e.code}: {e.read()[:200]!r}") from e


def _rec(p: dict) -> dict:
    pb = breaks((intnum(b.get("Quantity")), num(b.get("Price"))) for b in (p.get("PriceBreaks") or []))
    return record(
        source=NAME, currency="USD", tax="excl.", sku=p.get("MouserPartNumber"),
        mpn=p.get("ManufacturerPartNumber"), brand=p.get("Manufacturer"),
        package=None, description=p.get("Description"), category=None,
        stock=intnum(p.get("AvailabilityInStock")),
        moq=pb[0]["qty"] if pb else None, price_breaks=pb,
        datasheet=p.get("DataSheetUrl"), url=p.get("ProductDetailUrl"),
        note=None if pb else ("no price; lifecycle=%s" % p.get("LifecycleStatus") if p.get("LifecycleStatus") else None),
    )


def search(keyword: str, limit: int = 10):
    d = _req({"SearchByKeywordRequest": {"keyword": keyword, "records": max(limit, 1),
                                         "startingRecord": 0, "searchOptions": "",
                                         "searchWithYourSignUpLanguage": ""}})
    parts = (d.get("SearchResults") or {}).get("Parts") or []
    return None, [_rec(p) for p in parts[:limit]]


def part(mpn: str):
    _, recs = search(mpn, limit=5)
    hit = [r for r in recs if (r["mpn"] or "").upper() == mpn.strip().upper()]
    return hit[0] if hit else None

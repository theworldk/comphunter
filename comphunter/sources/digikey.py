"""DigiKey Product Information API（需 DIGIKEY_CLIENT_ID + DIGIKEY_CLIENT_SECRET）：美元阶梯价。

文档：https://developer.digikey.com/products/product-information
POST https://api.digikey.com/products/v4/search/keyword (OAuth2 client_credentials)
未配置凭据时抛 NotConfigured，调用方会如实报告而不是编数据。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .common import NotConfigured, SourceError, breaks, intnum, num, record

NAME = "digikey"
API = "https://api.digikey.com"

_token: dict = {}          # {"access_token":..., "expires": ts}


def _creds():
    cid = os.environ.get("DIGIKEY_CLIENT_ID", "").strip()
    sec = os.environ.get("DIGIKEY_CLIENT_SECRET", "").strip()
    if not (cid and sec):
        raise NotConfigured("DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET not set; register at "
                            "https://developer.digikey.com/ and export them to use DigiKey")
    return cid, sec


def _token():
    cid, sec = _creds()
    if _token.get("expires", 0) > time.time() + 60:
        return _token["access_token"]
    body = urllib.parse.urlencode({"client_id": cid, "client_secret": sec,
                                   "grant_type": "client_credentials"}).encode()
    req = urllib.request.Request(API + "/v1/oauth2/token", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read())
    _token.update(access_token=d["access_token"], expires=time.time() + d["expires_in"])
    return _token["access_token"]


def _post(path: str, payload: dict) -> dict:
    cid, _ = _creds()
    req = urllib.request.Request(API + path,
                                 data=json.dumps(payload).encode(),
                                 headers={"Authorization": "Bearer " + _token(),
                                          "X-Digikey-Client-Id": cid,
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SourceError(f"HTTP {e.code}: {e.read()[:200]!r}") from e


def _rec(p: dict) -> dict:
    var = (p.get("ProductVariations") or [{}])[0]
    pricing = var.get("StandardPricing") or []
    pb = breaks((intnum(b.get("BreakQuantity")), num(b.get("UnitPrice"))) for b in pricing)
    return record(
        source=NAME, currency="USD", tax="excl.", sku=var.get("DigiKeyProductNumber"),
        mpn=p.get("ManufacturerProductNumber"), brand=(p.get("Manufacturer") or {}).get("Name"),
        package=None,
        description=((p.get("Description") or {}).get("ProductDescription")
                     or (p.get("Description") or {}).get("DetailedDescription")),
        category=None,
        stock=intnum(var.get("QuantityAvailableforPackageType")),
        moq=pb[0]["qty"] if pb else None, price_breaks=pb,
        datasheet=((p.get("Description") or {}).get("DetailedDescription")
                   and (p.get("Datasheet") or {}).get("Value")) or None,
        url=(p.get("ProductUrl") or "").replace("{0}", var.get("DigiKeyProductNumber", "") or ""),
        note="price per most common packaging; verify MOQ on DigiKey",
    )


def search(keyword: str, limit: int = 10):
    d = _post("/products/v4/search/keyword", {"Keywords": keyword, "RecordCount": max(limit, 1)})
    return None, [_rec(p) for p in (d.get("Products") or [])[:limit]]


def part(mpn: str):
    _, recs = search(mpn, limit=5)
    hit = [r for r in recs if (r["mpn"] or "").upper() == mpn.strip().upper()]
    return hit[0] if hit else None

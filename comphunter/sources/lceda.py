"""立创商城（中国站 szlcsc.com，JLCEDA Pro search）：人民币含税价，免登录。

端点（2026-12-23 实测）：GET https://pro.lceda.cn/api/eda/product/search
?keyword=...&currPage=1&pageSize=N  -> {code,msg,result{total,productList[]}}
productList 每条含 code/model/brandName/standard/catalogName/name/id、
priceList(startNumber/price)、stockNumber、splitRatio、packageNumber、
pdfFileUrl、JLCPCB Part Class。
"""

from __future__ import annotations

from urllib.parse import urlencode

from .common import SchemaError, TTLCache, breaks, get_json, intnum, is_lcsc_code, num, record

NAME = "lceda"            # 立创中国：人民币含税价
CURRENCY = "CNY"
TAX = "incl. 13% VAT"
API = "https://pro.lceda.cn/api/eda/product/search"
ATTA = "https://atta.szlcsc.com"

_cache = TTLCache()       # 15 分钟 TTL，降低对上游的冲击


def _query(keyword: str, page: int = 1, size: int = 20):
    url = API + "?" + urlencode({"keyword": keyword, "currPage": page, "pageSize": size})
    cached = _cache.get(url)
    if cached is not None:
        return cached
    d = get_json(url)
    res = d.get("result")
    if not isinstance(res, dict) or not isinstance(res.get("productList"), list):
        raise SchemaError(f"lceda: unexpected payload keys {list(d)}")
    out = (res.get("total") or 0, res["productList"])
    _cache.put(url, out)
    return out


def _rec(p: dict) -> dict:
    if "code" not in p or "priceList" not in p:
        raise SchemaError(f"lceda: product missing code/priceList, keys {sorted(p)[:12]}")
    pb = breaks((t.get("startNumber"), num(t.get("price"))) for t in (p.get("priceList") or []))
    pdf = p.get("pdfFileUrl")
    split = intnum(p.get("splitRatio")) or 1
    stock = intnum(p.get("stockNumber"))
    return record(
        source=NAME, currency=CURRENCY, tax=TAX, sku=p["code"], mpn=p.get("model"),
        brand=p.get("brandName"), package=p.get("standard"), description=p.get("name"),
        category=p.get("catalogName"),
        stock=None if stock is None else stock * split,
        moq=pb[0]["qty"] if pb else None, multiple=split,
        pack_qty=intnum(p.get("packageNumber")), pack_unit=p.get("packageUnit"),
        price_breaks=pb,
        datasheet=(ATTA + pdf) if pdf and str(pdf).startswith("/") else pdf,
        url=f"https://item.szlcsc.com/{p['id']}.html" if p.get("id") else None,
        jlc_class=p.get("JLCPCB Part Class"),
        note=None if pb else "listed without price (isShowPrice=%s)" % p.get("isShowPrice"),
    )


def search(keyword: str, limit: int = 10):
    total, items = _query(keyword, size=max(limit, 1))
    return total, [_rec(p) for p in items[:limit]]


def part(code: str):
    """Exact LCSC code lookup (C8734). Returns None when unknown."""
    code = code.strip().upper()
    if not is_lcsc_code(code):
        raise ValueError(f"not an LCSC code: {code}")
    _, items = _query(code, size=20)
    hit = [p for p in items if str(p.get("code", "")).upper() == code]
    return _rec(hit[0]) if hit else None

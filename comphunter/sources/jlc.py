"""嘉立创 SMT 组装库（JLCPCB，经 tscircuit 社区镜像）：美元组装价 + Basic/Extended。按 C 号查询。

端点（2026-12-23 实测）：GET https://jlcsearch.tscircuit.com/components/list.json?search=C8734&limit=5
-> {components[{lcsc,mfr,package,description,price,stock,is_basic,is_preferred,subcategory}]}
price 形如 '1-9:1.4407,10-29:1.2454,1000-:0.8986'。
注意：这是 JLCPCB 贴片库存/组装价，与立创零售价是两套体系。
"""

from __future__ import annotations

from urllib.parse import urlencode

from .common import SchemaError, TTLCache, breaks, get_json, num, record

NAME = "jlc"              # 嘉立创 SMT：美元未税组装价
API = "https://jlcsearch.tscircuit.com/components/list.json"

_cache = TTLCache()


def _price(s):
    """"1-9:1.4415,10-29:1.2527,1000-:0.9192" -> tier breaks."""
    pairs = []
    for seg in (s or "").split(","):
        rng, _, p = seg.partition(":")
        pairs.append((num(rng.split("-")[0]), num(p)))
    return breaks(pairs)


def _rec(c: dict) -> dict:
    if "lcsc" not in c:
        raise SchemaError(f"jlc: component keys {sorted(c)[:12]}")
    pb = _price(c.get("price")) if isinstance(c.get("price"), str) else breaks([(1, num(c.get("price1")))])
    code = f"C{c['lcsc']}"
    cls = "Basic" if c.get("is_basic") else ("Preferred" if c.get("is_preferred") else "Extended")
    return record(
        source=NAME, currency="USD", tax="excl.", sku=code, mpn=c.get("mfr"),
        package=c.get("package"), description=c.get("description"),
        category=c.get("subcategory") or c.get("category"),
        stock=c.get("stock"), moq=pb[0]["qty"] if pb else None, price_breaks=pb,
        url=f"https://jlcpcb.com/partdetail/{code}", jlc_class=cls,
        note="JLC assembly stock (not LCSC retail)",
    )


def search(keyword: str, limit: int = 10, package: str = None):
    q = {"search": keyword, "limit": limit}
    if package:
        q["package"] = package
    url = API + "?" + urlencode(q)
    cached = _cache.get(url)
    if cached is not None:
        return cached[0], cached[1]
    d = get_json(url)
    if not isinstance(d.get("components"), list):
        raise SchemaError(f"jlc: unexpected payload keys {list(d)}")
    recs = [_rec(c) for c in d["components"][:limit]]
    _cache.put(url, (None, recs))
    return None, recs


def part(code: str):
    key = code.strip().upper()
    _, recs = search(key, limit=5)
    hit = [r for r in recs if r["sku"].upper() == key]
    return hit[0] if hit else None

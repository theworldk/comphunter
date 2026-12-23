"""价格比对引擎：把多个数据源的阶梯价按同一数量点对齐，标出最低价选项。

原则（来自调研结论）：
- 只有「同一采购数量」下的单价对比才有意义，所以先按 qty 对齐；
- 不同币种默认**不允许直接比大小**：winners 按币种分组，每组分别给出最低价；
- 仅当 force_cny=True（给定汇率）才把 USD 折成 CNY 参与同表对比，并标注 estimate；
- 每个数量点都给出可直达的购买链接。
"""

from __future__ import annotations

from typing import Optional

# 默认 USD->CNY 汇率（估算用；用 --rate 或 COMPHUNTER_USD_CNY 覆盖）
DEFAULT_USD_CNY = 7.2


def _tier_price(rec: dict, qty: int) -> Optional[dict]:
    pb = rec.get("price_breaks") or []
    if not pb:
        return None
    buy = max(qty, rec.get("moq") or 1, pb[0]["qty"])
    tier = [b for b in pb if b["qty"] <= buy][-1]
    return {"buy": buy, "qty": tier["qty"], "price": tier["price"]}


def compare(records: list, qtys: list, usd_cny: Optional[float] = None,
            force_cny: bool = False) -> dict:
    """Build a comparison table.

    records: canonical part records (from sources). qtys: target quantities.
    Returns {"qtys", "columns", "winners", "errors", "usd_cny", "force_cny"}.
    winners[qty] is a list — one best per currency group (never mixes currencies
    unless force_cny folds USD into CNY, in which case values are marked estimate).
    """
    usd_cny = usd_cny if usd_cny is not None else DEFAULT_USD_CNY
    columns, errors = [], []
    for r in records:
        if not r.get("price_breaks"):
            errors.append(f"{r.get('source')} {r.get('sku')}: 无价格")
            continue
        cur = r.get("currency")
        folded = bool(force_cny and cur == "USD")
        shown_cur = "CNY" if folded else cur
        rows = {}
        for q in qtys:
            t = _tier_price(r, q)
            if not t:
                rows[q] = None
            elif folded:
                rows[q] = round(t["price"] * usd_cny, 2)
            else:
                rows[q] = t["price"]
        columns.append({
            "source": r.get("source"), "sku": r.get("sku"), "mpn": r.get("mpn"),
            "brand": r.get("brand"), "package": r.get("package"),
            "currency": shown_cur, "original_currency": cur, "estimate": folded,
            "url": r.get("url"), "stock": r.get("stock"), "rows": rows,
        })

    winners: dict = {}
    for q in qtys:
        # group contenders by shown currency, pick the cheapest within each group
        by_cur: dict[str, list] = {}
        for c in columns:
            v = c["rows"].get(q)
            if v is None:
                continue
            by_cur.setdefault(c["currency"], []).append((v, c))
        winners[q] = [
            {"group_currency": cur, "source": c["source"], "sku": c["sku"],
             "price": v, "currency": c["currency"], "estimate": c["estimate"],
             "url": c["url"]}
            for cur, group in by_cur.items()
            for v, c in [min(group, key=lambda t: t[0])]
        ]
        winners[q].sort(key=lambda w: 0 if w["estimate"] else 1)  # real values first

    return {"qtys": qtys, "columns": columns, "winners": winners, "errors": errors,
            "usd_cny": usd_cny, "force_cny": force_cny}

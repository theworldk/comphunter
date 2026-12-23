"""BOM 批量报价：CSV/TSV 批量料号 -> 每行多源比价 + 供应商组合汇总。

输入：
  - 文件（UTF-8/GBK 自动识别）或内联文本/标准输入
  - 列：料号列（mpn/part/型号/料号/code/C号...）+ 数量列（qty/数量，可选，默认 1）
    + 位号列（refs/designator/位号，可选）
  - 无表头时按"一列=料号、两列=料号+数量"推断

输出（--json 为结构化 JSON）：
  每行多源报价（分币种最低价 + 直达购买链接），按供应商汇总总额。
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from .cli import DEFAULTS, resolve_part

#: 列名别名：料号列 / 数量列 / 位号列
_IDENT_KEYS = {"mpn", "part", "part_number", "partnumber", "pn", "sku", "code", "c",
               "c号", "编号", "料号", "型号", "元件", "器件", "名称", "device", "component", "partno"}
_QTY_KEYS = {"qty", "quantity", "数量", "采购量", "用量", "需求数", "需求数量", "count"}
_REF_KEYS = {"refs", "ref", "designator", "designators", "refdes", "位号", "参考位号"}


def _decode(text: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            return text.decode(enc)
        except UnicodeDecodeError:
            continue
    return text.decode("utf-8", "replace")


def _sniff_delim(sample: str) -> str:
    counts = {d: sample.count(d) for d in (",", "\t", ";")}
    return max(counts, key=counts.get) if max(counts.values()) > 0 else ","


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def parse_bom(text: str, default_qty: int = 1) -> list:
    """把 BOM 文本解析为行记录 [{line, ident, qty, refs, raw}]。"""
    text = text.strip()
    if not text:
        return []
    sample = "\n".join(text.splitlines()[:8])
    delim = _sniff_delim(sample)
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if r and any(c.strip() for c in r)]

    # 表头识别：第一行含料号列名 -> 按名取列
    header = rows[0]
    hnorm = [_norm(h) for h in header]
    ident_idx = next((i for i, h in enumerate(hnorm) if h in _IDENT_KEYS), None)
    qty_idx = next((i for i, h in enumerate(hnorm) if h in _QTY_KEYS), None)
    ref_idx = next((i for i, h in enumerate(hnorm) if h in _REF_KEYS), None)
    has_header = ident_idx is not None or qty_idx is not None or ref_idx is not None

    out = []
    start = 1 if has_header else 0
    for lineno, r in enumerate(rows[start:], start=start + 1):
        cells = [c.strip() for c in r]
        if not cells or not cells[0]:
            continue
        if has_header:
            ident = cells[ident_idx] if ident_idx is not None and ident_idx < len(cells) else ""
            qty = cells[qty_idx] if qty_idx is not None and qty_idx < len(cells) else ""
            refs = cells[ref_idx] if ref_idx is not None and ref_idx < len(cells) else ""
        elif len(cells) >= 2 and re.fullmatch(r"\d+([.,]\d+)?", cells[1]):
            ident, qty, refs = cells[0], cells[1], ""
        else:
            ident, qty, refs = cells[0], "", ""
        qty = int(float(qty.replace(",", ""))) if re.fullmatch(r"[\d.,]+", qty) else default_qty
        if qty <= 0:
            qty = default_qty
        if ident:
            out.append({"line": lineno, "ident": ident, "qty": qty,
                        "refs": refs or None, "raw": cells})
    return out


def quote_bom(rows: list, sources=None, workers: int = 6) -> dict:
    """对 BOM 行批量报价：每行跨源取价，汇总分币种/供应商总额。"""
    sources = sources or DEFAULTS
    result = {"rows": [], "summary": {}, "errors": {}}

    def one(r):
        ident, qty = r["ident"], r["qty"]
        out = resolve_part(ident, sources, [qty])
        picks = []
        for rec in out.get("records", []):
            aq = (rec.get("at_qty") or [None])[0]
            picks.append({
                "source": rec["source"], "sku": rec.get("sku"), "mpn": rec.get("mpn"),
                "brand": rec.get("brand"), "package": rec.get("package"),
                "currency": rec.get("currency"), "tax": rec.get("tax"),
                "unit": aq["unit"] if aq else None, "total": aq["total"] if aq else None,
                "buy": aq["buy"] if aq else None, "stock_ok": aq.get("stock_ok") if aq else None,
                "stock": rec.get("stock"), "url": rec.get("url"),
            })
        best = {}
        for pk in picks:                       # 分币种最低总价
            cur = pk["currency"]
            if pk["total"] is None:
                continue
            if cur not in best or pk["total"] < best[cur]["total"]:
                best[cur] = pk
        return {"line": r["line"], "ident": ident, "qty": qty, "refs": r.get("refs"),
                "picks": picks, "best": best, "errors": out.get("errors", {})}

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(rows) or 1))) as ex:
        done = list(ex.map(one, rows))

    result["rows"] = done
    # 汇总：按 (source, currency) 统计"该行最低价供应商"的总额
    agg = {}                                   # key=(source,currency) -> {lines,total,url}
    cur_totals = {}                            # 分币种理论最低组合总额
    for r in done:
        for cur, pk in r["best"].items():
            key = (pk["source"], cur)
            a = agg.setdefault(key, {"lines": 0, "qty": 0, "total": 0.0, "url": pk["url"]})
            a["lines"] += 1
            a["qty"] += r["qty"]
            a["total"] += pk["total"]
            b = cur_totals.setdefault(cur, {"qty": 0, "total": 0.0})
            b["qty"] += r["qty"]
            b["total"] += pk["total"]
    result["summary"]["by_supplier"] = [
        {"source": k[0], "currency": k[1], "lines": v["lines"], "qty": v["qty"],
         "total": round(v["total"], 2), "url": v["url"]}
        for k, v in sorted(agg.items(), key=lambda kv: (kv[0][1], kv[0][0]))
    ]
    result["summary"]["by_currency_best"] = [
        {"currency": k, "qty": v["qty"], "total": round(v["total"], 2)}
        for k, v in sorted(cur_totals.items())
    ]
    result["summary"]["lines"] = len(done)
    result["summary"]["sources"] = sources
    return result


def _print_bom_human(result: dict) -> int:
    rows = result["rows"]
    print(f"# BOM 报价（{result['summary']['lines']} 行料号，源: {', '.join(result['summary']['sources'])}）")
    header = ["行", "料号", "数量", "源", "币种", "单价", "总额", "库存"]
    table = [header]
    for r in rows:
        if not r["picks"]:
            table.append([str(r["line"]), r["ident"], str(r["qty"]), "-", "-", "-", "-",
                          "未解析:" + ";".join(r["errors"].values()) if r["errors"] else "无结果"])
            continue
        for pk in r["picks"]:
            stock = ("✓" if pk["stock_ok"] else "!") if pk["stock_ok"] is not None else "?"
            table.append([str(r["line"]), r["ident"], str(r["qty"]), pk["source"], pk["currency"],
                          "-" if pk["unit"] is None else f"{pk['unit']:.4g}",
                          "-" if pk["total"] is None else f"{pk['total']:.2f}", stock])
    widths = [max(len(str(row[i])) for row in table) for i in range(len(header))]
    for row in table:
        print("  ".join(str(v).ljust(w) for v, w in zip(row, widths)).rstrip())
    print()
    print("各供应商汇总（每行取该币种最低价的供应商）：")
    for s in result["summary"]["by_supplier"]:
        print(f"  {s['source']:6} {s['currency']:4}  {s['lines']} 行, {s['qty']} pcs, 合计 {s['total']:.2f} {s['currency']}")
        print(f"       直达: {s['url']}")
    print()
    print("说明：CNY 为立创含税价，USD 为不含税价；不同币种未折算，不直接比较（可用 --force-cny/汇率折算）。")
    return 0 if any(r["picks"] for r in rows) else 1


def cmd_bom(args) -> int:
    """CLI 入口：bom <file|-或内联文本>。"""
    if args.file == "-":
        text = sys.stdin.read()
    elif os.path.isfile(args.file):
        raw = open(args.file, "rb").read()
        text = _decode(raw)
    else:
        text = args.file                       # 内联文本（单料号或内联 BOM 文本）
    rows = parse_bom(text, default_qty=args.default_qty)
    if not rows:
        print("未解析到任何料号。支持 CSV/TSV，列名如: mpn/型号, qty/数量 [, refs/位号]", file=sys.stderr)
        return 2
    result = quote_bom(rows, sources=args.sources.split(",") if args.sources else None,
                       workers=args.workers)
    if args.json:
        json.dump(result, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    return _print_bom_human(result)



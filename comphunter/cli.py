"""comphunter CLI：search / part / compare / substitute / resolve / params / datasheet / bom / favorite / history / webui / mcp / check。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from . import __version__
from . import store
from .sources import SOURCES
from .compare import DEFAULT_USD_CNY, compare
from .search import ALL, by_params, search as search_all
from .sources.common import NotConfigured, SourceError, at_qty, is_lcsc_code

DEFAULTS = ["lceda", "lcsc", "jlc"]


def _table(rows):
    """极简字符表格：每列按最大宽度对齐，双空格分隔。"""
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    lines = []
    for r in rows:
        lines.append("  ".join(str(v).ljust(w) for v, w in zip(r, widths)).rstrip())
    return "\n".join(lines)


def _err(e):
    return {"type": type(e).__name__, "message": str(e)}


def _run(fn, *a):
    try:
        return fn(*a), None
    except (NotConfigured, SourceError, ValueError) as e:
        return None, _err(e)


def _record(kind, query, extra=None):
    """记录查询历史日志（尽力而为，绝不中断主流程）。"""
    try:
        store.record_history(kind, query, extra or {})
    except Exception:
        pass


# ---------------- part ----------------
# ---------------- part ----------------
def resolve_part(ident: str, sources=None, qtys=None) -> dict:
    """解析单个料号并拉取所有指定源的价格/库存/参数（CLI/BOM/MCP 共用引擎）。

    ident: C 编号(如 C8734)或厂商型号(如 STM32F103C8T6)
    sources: 源名列表；qtys: 可选采购数量列表
    返回 out: {query, records[], errors{}, not_found[], candidates?}
    每个 record 若给定 qtys 会附加 at_qty[]（含 buy/unit/total/stock_ok）。
    """
    sources = sources or DEFAULTS
    qtys = list(qtys or [])
    out = {"query": ident, "records": [], "errors": {}, "not_found": []}
    codes, mpn = [], None
    if is_lcsc_code(ident):
        codes = [ident.strip().upper()]
    else:
        mpn = ident.strip()
    china = [s for s in ("lceda", "lcsc", "jlc") if s in sources]
    if mpn and china:
        res, e = _run(SOURCES["lceda"].search, mpn, 20)
        if e:
            out["errors"]["lceda"] = e
        else:
            exact = [r for r in res[1] if (r["mpn"] or "").upper() == mpn.upper()]
            codes = [r["sku"] for r in exact]
            if not codes:
                out["not_found"].append("lceda")
                near = [{"sku": r["sku"], "mpn": r["mpn"], "brand": r["brand"]}
                        for r in res[1][:8]]
                if near:
                    out["candidates"] = near
    jobs = [(s, c) for c in codes for s in china]
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(_run, SOURCES[s].part, c): (s, c) for s, c in jobs}
        for f, (s, c) in futs.items():
            rec, e = f.result()
            if e:
                out["errors"][f"{s}:{c}"] = e
            elif not rec:
                out["not_found"].append(f"{s}:{c}")
            else:
                if qtys:
                    rec = dict(rec)
                    rec["at_qty"] = [at_qty(rec, q) for q in qtys]
                out["records"].append(rec)
    if not mpn:
        mpn = next((r["mpn"] for r in out["records"]
                    if r["source"] in ("lceda", "lcsc") and r["mpn"]), None)
    overseas = [s for s in ("mouser", "digikey") if s in sources]
    if mpn and overseas:
        with ThreadPoolExecutor(2) as ex:
            futs = {ex.submit(_run, SOURCES[s].part, mpn): s for s in overseas}
            for f, s in futs.items():
                rec, e = f.result()
                if e:
                    out["errors"][s] = e
                elif not rec:
                    out["not_found"].append(f"{s}:{mpn}")
                else:
                    if qtys:
                        rec["at_qty"] = [at_qty(rec, q) for q in qtys]
                    out["records"].append(rec)
    order = {s: i for i, s in enumerate(ALL)}
    out["records"].sort(key=lambda r: (order.get(r["source"], 9), r["sku"] or ""))
    return out


def cmd_part(args) -> int:
    _record("part", ", ".join(args.ids), {"qty": args.qty})
    qtys = [int(q) for q in args.qty.split(",") if q.strip()]
    results = [resolve_part(i, args.sources.split(",") if args.sources else None, qtys)
               for i in args.ids]
    payload = results[0] if len(results) == 1 else results
    if args.json:
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    return _print_part_human(payload)



def _print_part_human(out) -> int:
    if isinstance(out, list):
        return max(_print_part_human(o) for o in out)
    print(f"# {out['query']}")
    for r in out.get("records", []):
        pb = ", ".join(f"{b['qty']}@{b['price']}" for b in (r.get("price_breaks") or [])[:5])
        print(f"[{r['source']}] {r['sku']} {r['mpn'] or ''}  {r['brand'] or ''}  {r['package'] or ''}")
        print(f"    库存={r.get('stock')}  币种={r.get('currency')} {r.get('tax') or ''}")
        if pb:
            print(f"    阶梯价: {pb}")
        if r.get("at_qty"):
            print("    采购价: " + ", ".join(
                f"{a['qty']}个={a['unit']}{a['currency']}" for a in r["at_qty"]))
        print(f"    购买: {r.get('url')}")
        if r.get("datasheet"):
            print(f"    手册: {r.get('datasheet')}")
        if r.get("alternates"):
            print(f"    替代: {', '.join(r['alternates'][:6])}")
        if r.get("jlc_class"):
            print(f"    JLC: {r.get('jlc_class')}")
    for name, e in out.get("errors", {}).items():
        print(f"[{name}] 错误: {e.get('message')}", file=sys.stderr)
    if out.get("not_found"):
        print(f"未找到: {', '.join(out['not_found'])}", file=sys.stderr)
    return 1 if out.get("errors") and not out.get("records") else 0


# ---------------- compare ----------------
def cmd_compare(args) -> int:
    ident = args.ids[0]
    _record("compare", ident, {"qty": args.qty,
                               "force_cny": bool(getattr(args, "force_cny", False))})
    qtys = [int(q) for q in args.qty.split(",") if q.strip()] or [1, 10, 100, 1000]
    # collect records for this identifier from all configured sources
    out = resolve_part(ident, args.sources.split(",") if args.sources else None, [])
    collected = out["records"]
    if not collected:
        print(json.dumps({"query": ident, "error": "no priced records",
                          "errors": out.get("errors", {})}, ensure_ascii=False))
        return 1
    result = compare(collected, qtys, usd_cny=args.rate, force_cny=args.force_cny)
    if args.json:
        json.dump(result, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    print(f"# 价格比对 {ident}")
    if result.get("force_cny"):
        print(f"（USD 已按 {result['usd_cny']} 汇率折算为 CNY 估算）")
    header = ["源/SKU", "型号", "币种"] + [f"{q}个" for q in qtys]
    rows = [header]
    for c in result["columns"]:
        mark = "≈" if c.get("estimate") else " "
        row = [f"{c['source']}/{c['sku']}", (c["mpn"] or "")[:16],
               mark + (c["currency"] or "")]
        row += ["-" if v is None else f"{v:.2f}" for v in (c["rows"].get(q) for q in qtys)]
        rows.append(row)
    print(_table(rows))
    print("各币种最低价:")
    for q, ws in result["winners"].items():
        parts = []
        for w in ws:
            est = "(估算)" if w.get("estimate") else ""
            parts.append(f"{w['group_currency']} {w['source']} {w['sku']} {w['price']}{est}")
        print(f"  {q}个: " + " | ".join(parts))
        for w in ws:
            print(f"      购买({w['source']}): {w['url']}")
    for e in result["errors"]:
        print(f"[警告] {e}", file=sys.stderr)
    return 0


# ---------------- search ----------------# ---------------- substitute / resolve ----------------

def _alternates_of(ident: str, sources=None) -> list:
    """主料号 -> 替代料 C 号列表（来自 LCSC alternatePartList，去重、排除自身）。"""
    out = resolve_part(ident, sources or DEFAULTS, [])
    own = {ident.strip().upper()} if is_lcsc_code(ident) else set()
    alts = []
    for r in out.get("records", []):
        for c in (r.get("alternates") or []):
            cu = str(c).upper()
            if cu and cu not in own and cu not in alts:
                alts.append(cu)
    return alts

def substitute_all(ident: str, sources=None, qtys=None, rate=None, force_cny=False) -> dict:
    """主料号 -> 替代料多源比价（CLI/MCP/WebUI 共用引擎）。
    1) 解析主料号价格与替代料 C 号列表；2) 并发对每个替代料跨源取价；
    3) 复用 compare 引擎做同数量对齐比价，返回结构化结果。"""
    sources = sources or DEFAULTS
    qtys = list(qtys or [])
    main = resolve_part(ident, sources, qtys)
    alts = _alternates_of(ident, sources)
    subs = {}
    if alts:
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(resolve_part, c, sources, qtys): c for c in alts}
            for f, c in futs.items():
                try:
                    subs[c] = f.result()
                except Exception:
                    subs[c] = {"records": [], "errors": {}}
    all_records = list(main.get("records", []))
    for s in subs.values():
        all_records.extend(s.get("records", []))
    comp = compare(all_records, qtys, usd_cny=rate, force_cny=force_cny) if all_records else {}
    return {"query": ident, "qtys": qtys, "alternates": alts, "main": main,
            "substitutes": {c: {"records": s["records"], "errors": s["errors"]}
                             for c, s in subs.items()},
            "compare": comp}

def resolve_variants(mpn: str, sources=None, qtys=None, limit: int = 8) -> dict:
    """型号 -> 全部 C 号变体（同一 MPN 的不同包装/封装，以及同系列国产替代），尽量带多源价。
    用立创中国搜索同一 MPN 的每个 C 号，再并发跨源取价补全封装/库存/价格/购买链接。"""
    sources = sources or DEFAULTS
    qtys = list(qtys or [])
    mpn = mpn.strip().upper()
    out = {"query": mpn, "variants": [], "related": [], "errors": {}}
    try:
        _, items = SOURCES["lceda"].search(mpn, max(limit, 10))
    except Exception as e:
        out["errors"]["lceda"] = _err(e)
        return out
    m = re.search(r"\d+F\d+[A-Z]\d*[A-Z]?\d*", mpn)
    core = m.group(0) if m else mpn
    exact = [r for r in items if (r["mpn"] or "").upper() == mpn.upper()]
    variants = [r for r in items if r not in exact
                 and core and core in (r["mpn"] or "").upper()
                 and not any(k in (r["mpn"] or "").upper() for k in ("DK", "KIT", "EVAL", "BOARD", "开发板"))]
    variant_items = exact + variants
    near = [r for r in items if r not in variant_items]
    codes = [r["sku"] for r in variant_items[:limit]]
    details = {}
    if codes:
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(resolve_part, c, sources, qtys): c for c in codes}
            for f, c in futs.items():
                try:
                    details[c] = f.result()
                except Exception:
                    details[c] = {"records": [], "errors": {}}
    for it in variant_items[:limit]:
        c = it["sku"]
        d = details.get(c, {})
        recs = d.get("records", [])
        r0 = next((r for r in recs if r.get("mpn")), recs[0] if recs else None)
        out["variants"].append({
            "sku": c, "mpn": it.get("mpn"), "brand": it.get("brand"),
            "package": (r0 or {}).get("package") or it.get("package"),
            "stock": (r0 or {}).get("stock"),
            "records": recs, "errors": d.get("errors", {}),
        })
    if near:
        out["related"] = [{"sku": r["sku"], "mpn": r["mpn"], "brand": r["brand"]}
                           for r in near[:5]]
    return out

def cmd_substitute(args) -> int:
    ident = args.id.strip()
    qtys = [int(q) for q in args.qty.split(",") if q.strip()] or [1, 10, 100, 1000]
    _record("substitute", ident, {"qty": ",".join(str(q) for q in qtys),
                                    "force_cny": bool(getattr(args, "force_cny", False))})
    out = substitute_all(ident, args.sources.split(",") if args.sources else None,
                         qtys, getattr(args, "rate", None),
                         bool(getattr(args, "force_cny", False)))
    if args.json:
        json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    print(f"# 替代料 {out['query']}（数量档: {', '.join(map(str, out['qtys']))}）")
    print(f"  替代料 {len(out['alternates'])} 个: {', '.join(out['alternates']) if out['alternates'] else '（数据源未提供）'}")
    if out["alternates"]:
        rows = [["C号", "型号", "品牌", "封装"]]
        for c in out["alternates"]:
            recs = out["substitutes"][c]["records"]
            r0 = next((r for r in recs if r.get("mpn")), recs[0] if recs else None)
            rows.append([c, (r0.get("mpn") or "未解析")[:18] if r0 else "未解析",
                         (r0.get("brand") or "-")[:12] if r0 else "-",
                         (r0.get("package") or "-")[:18] if r0 else "-"])
        print(_table(rows))
        print()
    comp = out.get("compare") or {}
    if not comp:
        print("（未取到任何价格记录）")
        return 1
    if comp.get("force_cny"):
        print(f"（USD 已按 {comp['usd_cny']} 汇率折算为 CNY 估算）")
    header = ["源/SKU", "型号", "币种"] + [f"{q}个" for q in comp["qtys"]]
    rows = [header]
    for c in comp["columns"]:
        mark = "≈" if c.get("estimate") else " "
        row = [f"{c['source']}/{c['sku']}", (c.get("mpn") or "")[:16],
               mark + (c.get("currency") or "")]
        row += ["-" if v is None else f"{v:.2f}" for v in (c["rows"].get(q) for q in comp["qtys"])]
        rows.append(row)
    print(_table(rows))
    print("各数量最低价（各币种）:")
    for q, ws in comp["winners"].items():
        parts = []
        for w in ws:
            est = "(估算)" if w.get("estimate") else ""
            parts.append(f"{w['group_currency']} {w['source']} {w['sku']} {w['price']}{est}")
        print(f"  {q}个: " + " | ".join(parts))
        for w in ws:
            print(f"      购买({w['source']}): {w['url']}")
    for e in comp["errors"]:
        print(f"[警告] {e}", file=sys.stderr)
    missing = [c for c, s in out["substitutes"].items() if not s["records"]]
    if missing:
        print(f"[警告] 未取到替代料价格: {', '.join(missing)}", file=sys.stderr)
    return 0

def cmd_resolve(args) -> int:
    mpn = args.mpn.strip()
    limit = max(1, min(args.limit, 30))
    qtys = [int(q) for q in (args.qty or "").split(",") if q.strip()] or [1, 10, 100]
    _record("resolve", mpn, {"limit": limit})
    out = resolve_variants(mpn, args.sources.split(",") if args.sources else None,
                           qtys, limit)
    if args.json:
        json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0 if out["variants"] else 1
    print(f"# 型号解析 {out['query']}（C 号变体 {len(out['variants'])} 个）")
    if not out["variants"]:
        print("（未找到该型号的 C 号记录）")
        for name, e in out.get("errors", {}).items():
            print(f"[{name}] 错误: {e.get('message')}", file=sys.stderr)
        return 1
    rows = [["C号", "型号", "品牌", "封装", "库存", "各币种最低价"]]
    for v in out["variants"]:
        recs = v["records"]
        by_cur = {}
        for r in recs:
            if r.get("price_breaks"):
                p = r["price_breaks"][0]["price"]
                cur = r.get("currency") or "?"
                if cur not in by_cur or p < by_cur[cur]:
                    by_cur[cur] = p
        price = " ".join(f"{v:g}{k}" for k, v in sorted(by_cur.items())) or "-"
        stock = v.get("stock")
        rows.append([v["sku"], (v.get("mpn") or "")[:18], (v.get("brand") or "")[:10],
                     (v.get("package") or "")[:16], "-" if stock is None else str(stock), price])
    print(_table(rows))
    for v in out["variants"]:
        urls = [r["url"] for r in v["records"] if r.get("url")]
        if urls:
            print(f"  购买 {v['sku']}: {urls[0]}")
    if out.get("related"):
        print("相关（同系列/国产兼容）:")
        for x in out["related"]:
            print(f"  {x['sku']}  {x.get('mpn') or ''}  ({x.get('brand') or ''})")
    for name, e in out.get("errors", {}).items():
        print(f"[{name}] 错误: {e.get('message')}", file=sys.stderr)
    return 0 if out["variants"] else 1


def cmd_search(args) -> int:
    _record("search", args.keyword, {"source": args.source, "limit": args.limit})
    out = search_all(args.keyword, sources=[args.source], limit=args.limit)
    if args.json:
        json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    print(f"# 检索 '{out['query']}'（源 {args.source}）")
    for r in out.get("records", []):
        pb = ", ".join(f"{b['qty']}@{b['price']}" for b in (r.get("price_breaks") or [])[:4])
        print(f"[{r['source']}] {r['sku']} {r['mpn'] or ''}  {r['brand'] or ''}  {r['package'] or ''}")
        print(f"    库存={r.get('stock')} {r.get('currency')}"
              + (f"  阶梯价: {pb}" if pb else ""))
        print(f"    购买: {r.get('url')}")
    for name, e in out.get("errors", {}).items():
        print(f"[{name}] 错误: {e.get('message')}", file=sys.stderr)
    return 1 if out.get("errors") and not out.get("records") else 0


# ---------------- params ----------------
def cmd_params(args) -> int:
    _record("params", args.keyword, {"require": args.require, "limit": args.limit})
    params = {}
    for kv in args.require:
        m = re.match(r"^\s*([^=><]+?)\s*(>=|<=|=|>|<)\s*(.+?)\s*$", kv)
        if not m:
            print(f"无效参数条件: {kv}（用 Key{chr(61)}Value，如 'Number of I/O>=30'）", file=sys.stderr)
            return 2
        k, op, v = m.group(1), m.group(2), m.group(3)
        params[k] = (v if op == "=" else op + v)
    out = by_params(args.keyword, params, limit=args.limit)
    if args.json:
        json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    print(f"# 参数检索 '{out['query']}' 要求 {params}")
    for r in out.get("records", []):
        pb = ", ".join(f"{b['qty']}@{b['price']}" for b in (r.get("price_breaks") or [])[:4])
        print(f"✓ [{r['source']}] {r['sku']} {r['mpn'] or ''}  {r['brand'] or ''}  {r['package'] or ''}")
        print(f"    库存={r.get('stock')} {r.get('currency')}"
              + (f"  阶梯价: {pb}" if pb else ""))
        print(f"    购买: {r.get('url')}")
        if r.get("params"):
            print("    参数: " + "; ".join(f"{k}={v}" for k, v in list(r["params"].items())[:8]))
    if out.get("unmatched"):
        print("未命中（参数不符）:")
        for u in out["unmatched"][:5]:
            print(f"  - {u['sku']} {u['mpn'] or ''}")
    for name, e in out.get("errors", {}).items():
        print(f"[{name}] 错误: {e.get('message')}", file=sys.stderr)
    return 1 if not out.get("records") else 0


# ---------------- datasheet ----------------
def cmd_datasheet(args) -> int:
    ident = args.id
    _record("datasheet", ident)
    if re.match(r"https?://", ident):
        urls = [ident]
    else:
        out = _part_records(ident)
        urls = [r["datasheet"] for r in out["records"] if r.get("datasheet")]
    if not urls:
        print(json.dumps({"query": ident, "error": "no datasheet URL"}, ensure_ascii=False))
        return 1
    os.makedirs(args.out, exist_ok=True)
    results, seen = [], set()
    for u in urls:
        if u in seen:
            continue
        seen.add(u)
        try:
            from .sources.common import http
            status, headers, body = http(u, headers={"Accept": "application/pdf,*/*"}, timeout=60)
            if status != 200:
                results.append({"url": u, "error": f"HTTP {status}"})
                continue
            if not body.startswith(b"%PDF"):
                results.append({"url": u, "error": "not a PDF"})
                continue
            stem = re.sub(r"[^\w.\-]+", "_", re.sub(r"[?].*$", "", u.split("/")[-1])) or "datasheet"
            if stem.lower().endswith(".pdf"):
                stem = stem[:-4]
            path = os.path.join(args.out, f"{stem}.pdf")
            with open(path, "wb") as f:
                f.write(body)
            results.append({"url": u, "path": path, "bytes": len(body)})
            break
        except SourceError as e:
            results.append({"url": u, "error": str(e)})
    if args.json:
        json.dump({"query": ident, "results": results}, sys.stdout, ensure_ascii=False, indent=1)
        print()
    else:
        print(f"# 数据手册 {ident}")
        for r in results:
            if "path" in r:
                print(f"  已下载: {r['path']}  ({r['bytes']} bytes)")
                print(f"  来源: {r['url']}")
            else:
                print(f"  失败: {r['url']}  {r.get('error', '未知错误')}")
    return 0 if any("path" in r for r in results) else 1


def _part_records(ident: str) -> dict:
    """Resolve a part, return the out dict (records/errors) for datasheet."""
    return resolve_part(ident, DEFAULTS, [])


# ---------------- check ----------------
def cmd_check(args) -> int:
    rows = []
    checks = [("lceda", "part", "C8734"), ("lceda", "search", "10k 0402"),
              ("lcsc", "part", "C8734"), ("jlc", "part", "C8734")]
    for s, op, arg in checks:
        res, e = _run(getattr(SOURCES[s], op), arg)
        recs = res[1] if op == "search" and res else ([res] if res else [])
        ok = bool(recs) and any(r.get("price_breaks") for r in recs[:1])
        rows.append({"source": s, "op": op, "arg": arg, "ok": ok and not e,
                     "detail": e or (f"{len(recs)} rows, first {recs[0]['sku']} "
                                     f"{recs[0]['currency']} {recs[0]['price_breaks'][:1]}" if recs else "empty")})
    if args.json:
        json.dump(rows, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0 if all(r["ok"] for r in rows) else 1
    for r in rows:
        print(f"{'✓' if r['ok'] else '✗'} {r['source']:7} {r['op']:6} {r['arg']:20} {r['detail']}")
    return 0 if all(r["ok"] for r in rows) else 1



def _cmd_bom(args) -> int:
    from .bom import cmd_bom
    _record("bom", args.file)
    return cmd_bom(args)

def _fav_price_str(e):
    if e.get("price1") is None:
        return "-"
    return f"{e['price1']}"


def cmd_fav_add(args) -> int:
    snapshot = None
    try:
        snapshot = resolve_part(args.id, None, [])     # 尽力抓一次当前价格/链接
    except Exception:
        snapshot = None
    res = store.add_favorite(args.id, note=args.note or "", snapshot=snapshot)
    e = res["entry"]
    print(f"{'♥ 已收藏' if res['created'] else '↻ 已更新收藏'} {e['id']} {e['mpn'] or ''}")
    if e.get("url"):
        print(f"    当前: {_fav_price_str(e)}  库存={e.get('stock')}  {e['url']}")
    else:
        print("    （未取到实时价格，可稍后用 `favorite show` 刷新）")
    if e.get("note"):
        print(f"    备注: {e['note']}")
    return 0


def cmd_fav_rm(args) -> int:
    ok = store.remove_favorite(args.id)
    print(f"已删除 {args.id}" if ok else f"收藏中不存在 {args.id}")
    return 0 if ok else 1


def cmd_fav_list(args) -> int:
    favs = store.list_favorites()
    if args.json:
        json.dump(favs, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    if not favs:
        print("（暂无收藏。可用 `comphunter favorite add C8734 --note 主力MCU` 添加）")
        return 0
    rows = [["ID", "型号", "品牌", "封装", "参考单价", "币种", "库存", "备注"]]
    for e in favs:
        rows.append([e["id"], (e.get("mpn") or "")[:14], (e.get("brand") or "")[:10],
                     (e.get("package") or "")[:12], _fav_price_str(e),
                     e.get("currency") or "", str(e.get("stock") or ""),
                     (e.get("note") or "")[:14]])
    print(_table(rows))
    for e in favs:
        if e.get("url"):
            print(f"  购买 {e['id']}: {e['url']}")
    print(f"共 {len(favs)} 项收藏。`favorite show` 刷新实时价格。")
    return 0


def cmd_fav_show(args) -> int:
    qtys = [int(q) for q in (args.qty or "").split(",") if q.strip()] or [1]
    favs = store.list_favorites()
    if not favs:
        print("（暂无收藏）")
        return 0
    results = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(resolve_part, e["id"], None, qtys): e for e in favs}
        for f, e in futs.items():
            try:
                out = f.result()
            except Exception:
                out = None
            store.add_favorite(e["id"], snapshot=out)    # 顺手刷新收藏快照
            results.append((e, out))
    if args.json:
        payload = [{"favorite": e, "query": e["id"],
                    "records": (out or {}).get("records", []) if out else [],
                    "errors": (out or {}).get("errors", {}) if out else {}}
                   for e, out in results]
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    for e, out in results:
        print(f"# {e['id']} {e.get('mpn') or ''}  {e.get('note') or ''}")
        if not out or not out.get("records"):
            print("    （未取到价格）")
            continue
        for r in out["records"]:
            pb = ", ".join(f"{b['qty']}@{b['price']}" for b in (r.get("price_breaks") or [])[:4])
            aq = ""
            if r.get("at_qty"):
                aq = "  采购价: " + ", ".join(
                    f"{a['qty']}个={a['unit']}{a['currency']}" for a in r["at_qty"])
            print(f"    [{r['source']}] {r['sku']} {r['mpn'] or ''}  库存={r.get('stock')} "
                  f"币种={r.get('currency')} {r.get('tax') or ''}"
                  + (f"  阶梯价: {pb}" if pb else "") + aq)
            print(f"    购买: {r.get('url')}")
        for name, err in (out.get("errors") or {}).items():
            msg = err.get("message") if isinstance(err, dict) else err
            print(f"    [{name}] 错误: {msg}", file=sys.stderr)
    return 0


def cmd_history(args) -> int:
    if args.clear:
        n = store.clear_history()
        print(f"已清空 {n} 条历史（旧记录备份为 history.jsonl.bak）。")
        return 0
    kinds = [k.strip() for k in (args.kind or "").split(",") if k.strip()] or None
    items = store.list_history(args.limit, kinds)
    if args.json:
        json.dump(items, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    if not items:
        print("（暂无历史。search/part/compare/params/datasheet/bom 查询会自动记录）")
        return 0
    print("查询历史日志（最新在前，`history --clear` 可清空）:")
    for e in items:
        extra = e.get("extra") or {}
        detail = f" ({extra.get('source')})" if e["kind"] == "search" and extra.get("source") else ""
        print(f"  [{e['ts']}] {e['kind']:<10} {e['query']}{detail}")
    by = store.history_count_by_kind()
    if by:
        print("按类型统计: " + ", ".join(f"{k}={v}" for k, v in sorted(by.items())))
    return 0


def cmd_favorite(args) -> int:
    return {"add": cmd_fav_add, "rm": cmd_fav_rm, "list": cmd_fav_list,
            "show": cmd_fav_show}[args.fav_cmd](args)


def _cmd_webui(args) -> int:
    """启动本地 Web UI（惰性导入，避免与 cli 循环依赖）。"""
    from .webui import cmd_webui
    return cmd_webui(args)



def _cmd_mcp(args) -> int:
    """Delegate to the stdio MCP server (also a CLI entry: python -m comphunter mcp)."""
    from .mcp_server import main as mcp_main
    return mcp_main(["--check"] if getattr(args, "check", False) else [])


def _utf8_stdio() -> None:
    """Force UTF-8 output so Chinese renders correctly on any terminal."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="comphunter", description="元器件检索与比价 Agent")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", help="关键词/型号检索")
    s.add_argument("keyword")
    s.add_argument("--source", default="lceda", choices=ALL)
    s.add_argument("--limit", type=int, default=10)

    p = sub.add_parser("part", help="按 C 号或型号查多源价格/库存/参数")
    p.add_argument("ids", nargs="+")
    p.add_argument("--sources", default=",".join(DEFAULTS))
    p.add_argument("--qty", default="")

    c = sub.add_parser("compare", help="价格比对（同数量对齐，跨币种估算）")
    c.add_argument("ids", nargs="+")
    c.add_argument("--sources", default=",".join(DEFAULTS))
    c.add_argument("--qty", default="1,10,100,1000")
    c.add_argument("--rate", type=float, default=float(os.environ.get("COMPHUNTER_USD_CNY", DEFAULT_USD_CNY)),
                   help="USD->CNY 汇率（估算用）")
    c.add_argument("--force-cny", action="store_true", help="把 USD 按汇率折成 CNY 参与同表对比")

    pr = sub.add_parser("params", help="参数检索：型号/关键词 + Key=Value 条件")
    pr.add_argument("keyword")
    pr.add_argument("--require", nargs="+", default=[], help='条件，如 "CPU Core=Cortex-M3" "Number of I/O>=30"')
    pr.add_argument("--limit", type=int, default=8)

    d = sub.add_parser("datasheet", help="下载数据手册 PDF")
    d.add_argument("id")
    d.add_argument("-o", "--out", default="datasheets")

    m = sub.add_parser("mcp", help="启动 MCP 服务器（stdio，供任意 MCP 客户端接入）")
    m.add_argument("--check", action="store_true", help="仅健康检查后退出")

    w = sub.add_parser("webui", help="启动本地 Web UI（浏览器界面）")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8765)
    w.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")

    b = sub.add_parser("bom", help="BOM 批量报价：CSV/TSV 文件或内联文本")
    b.add_argument("file", help="BOM 文件路径，或 - 读 stdin，或直接内联文本（列: mpn/型号, qty/数量 [, refs/位号]）")
    b.add_argument("--sources", default=",".join(DEFAULTS))
    b.add_argument("--default-qty", type=int, default=1, help="未标数量的行默认用量")
    b.add_argument("--workers", type=int, default=6, help="并发线程数")
    b.add_argument("--plan", action="store_true", help="生成最优采购计划：每行选一个最低价供应商（默认优先 CNY）")
    b.add_argument("--plan-currency", default="CNY", help="采购计划首选币种（默认 CNY）")

    ck = sub.add_parser("check", help="各数据源健康检查")
    su = sub.add_parser("substitute", help="替代料 + 比价：主料号 -> 替代料清单 + 多源价格比对")
    su.add_argument("id", help="C 编号或型号，如 C8734")
    su.add_argument("--sources", default=",".join(DEFAULTS))
    su.add_argument("--qty", default="1,10,100,1000")
    su.add_argument("--rate", type=float, default=float(os.environ.get("COMPHUNTER_USD_CNY", DEFAULT_USD_CNY)),
                   help="USD->CNY 汇率（估算用）")
    su.add_argument("--force-cny", action="store_true", help="把 USD 按汇率折成 CNY 参与同表对比")

    rv = sub.add_parser("resolve", help="型号解析：把型号展开为全部 C 号变体（不同包装/封装/国产替代）并附价格")
    rv.add_argument("mpn", help="厂商型号，如 STM32F103C8T6")
    rv.add_argument("--sources", default=",".join(DEFAULTS))
    rv.add_argument("--qty", default="", help="采购数量档位，逗号分隔（可选，附每个变体采购价）")
    rv.add_argument("--limit", type=int, default=8)


    fav = sub.add_parser("favorite", help="收藏元器件，方便下次购买快速查价/直达链接")
    favsub = fav.add_subparsers(dest="fav_cmd", required=True)
    fa = favsub.add_parser("add", help="收藏一个料号（自动抓当前价格/链接）")
    fa.add_argument("id", help="C 编号或型号，如 C8734")
    fa.add_argument("--note", default="", help="备注，如 '主力MCU'")
    fr = favsub.add_parser("rm", help="取消收藏")
    fr.add_argument("id")
    fl = favsub.add_parser("list", help="列出收藏（含价格快照与购买链接）")
    fs = favsub.add_parser("show", help="刷新并显示全部收藏的实时价格")
    fs.add_argument("--qty", default="1", help="采购数量档位，如 1,100,1000")

    h = sub.add_parser("history", help="查询历史日志（自动记录每次检索/查价）")
    h.add_argument("--limit", type=int, default=20)
    h.add_argument("--kind", default="", help="按类型过滤，如 search,part,compare")
    h.add_argument("--clear", action="store_true", help="清空历史")

    # 每个子命令都支持 --json（放在子命令前或后均可），默认不污染命名空间
    for _p in (s, p, c, su, rv, pr, d, m, b, w, ck, fav, fa, fr, fl, fs, h):
        _p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help=argparse.SUPPRESS)

    args = ap.parse_args(argv)
    args.json = getattr(args, "json", False)
    return {"search": cmd_search, "part": cmd_part, "compare": cmd_compare,
        "substitute": cmd_substitute, "resolve": cmd_resolve,
            "params": cmd_params, "datasheet": cmd_datasheet, "mcp": _cmd_mcp,
            "bom": _cmd_bom, "webui": _cmd_webui, "check": cmd_check,
            "favorite": cmd_favorite, "history": cmd_history}[args.cmd](args)












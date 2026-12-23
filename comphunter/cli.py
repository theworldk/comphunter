"""comphunter CLI：search / part / compare / params / datasheet / bom / webui / mcp / check。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from . import __version__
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


# ---------------- search ----------------
def cmd_search(args) -> int:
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
    return cmd_bom(args)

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

    ck = sub.add_parser("check", help="各数据源健康检查")

    # 每个子命令都支持 --json（放在子命令前或后均可），默认不污染命名空间
    for _p in (s, p, c, pr, d, m, b, w, ck):
        _p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help=argparse.SUPPRESS)

    args = ap.parse_args(argv)
    args.json = getattr(args, "json", False)
    return {"search": cmd_search, "part": cmd_part, "compare": cmd_compare,
            "params": cmd_params, "datasheet": cmd_datasheet, "mcp": _cmd_mcp,
            "bom": _cmd_bom, "webui": _cmd_webui, "check": cmd_check}[args.cmd](args)












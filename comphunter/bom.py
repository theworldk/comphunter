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
import zipfile
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree as ET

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


def _xlsx_col(ref: str) -> int:
    """单元格引用（如 'C3'）-> 0 起始列号。"""
    col = 0
    for ch in ref:
        if ch.isalpha():
            col = col * 26 + (ord(ch.upper()) - 64)
    return max(col - 1, 0)


def parse_xlsx(data: bytes, default_qty: int = 1) -> list:
    """解析 xlsx/xlsm 二进制为 BOM 行（零依赖：zipfile + xml）。

    取第一个工作表；支持共享字符串 / 内联字符串 / 数字单元格；
    转回 TSV 文本后复用 parse_bom 的表头/列名推断。
    """
    if data[:4] != b"PK\x03\x04":
        raise ValueError("不是有效的 Excel(xlsx) 文件")
    NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    zf = zipfile.ZipFile(io.BytesIO(data))
    try:
        sheet_path = "xl/worksheets/sheet1.xml"
        try:
            wb = ET.fromstring(zf.read("xl/workbook.xml"))
            rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            rid = next((s.attrib.get(R + "id") for s in wb.iter()
                        if s.tag.endswith("}sheet")), None)
            if rid:
                target = next((rel.attrib.get("Target") for rel in rels.iter()
                               if rel.tag.endswith("}Relationship")
                               and rel.attrib.get("Id") == rid), None)
                if target:
                    sheet_path = "xl/" + target.lstrip("/")
        except KeyError:
            pass
        shared = []
        try:
            ss = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss.iter():
                if si.tag.endswith("}si"):
                    shared.append("".join(t.text or "" for t in si.iter()
                                          if t.tag.endswith("}t")))
        except KeyError:
            pass
        root = ET.fromstring(zf.read(sheet_path))
        lines = []
        for row in root.iter():
            if not row.tag.endswith("}row"):
                continue
            cells, maxcol = {}, -1
            for c in row.iter():
                if not c.tag.endswith("}c"):
                    continue
                ref = c.attrib.get("r", "")
                idx = _xlsx_col(ref) if ref else maxcol + 1
                t = c.attrib.get("t", "")
                v = c.find(NS + "v")
                val = ""
                if t == "s" and v is not None and v.text is not None:
                    i = int(v.text)
                    val = shared[i] if i < len(shared) else ""
                elif t == "inlineStr":
                    is_ = c.find(NS + "is")
                    if is_ is not None:
                        val = "".join(x.text or "" for x in is_.iter()
                                      if x.tag.endswith("}t"))
                elif v is not None:
                    val = v.text or ""
                cells[idx] = val
                maxcol = max(maxcol, idx)
            if cells:
                lines.append("\t".join(cells.get(i, "") for i in range(maxcol + 1)))
        if not lines:
            raise ValueError("Excel 工作表为空或没有可解析的行")
        return parse_bom("\n".join(lines), default_qty=default_qty)
    finally:
        zf.close()


def rows_from_input(raw: bytes, default_qty: int = 1) -> list:
    """统一入口：xlsx 二进制 -> parse_xlsx；文本 -> 自动识别编码后 parse_bom。"""
    if raw[:4] == b"PK\x03\x04":
        return parse_xlsx(raw, default_qty=default_qty)
    return parse_bom(_decode(raw), default_qty=default_qty)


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
        resolved = next(({"sku": pk["sku"], "mpn": pk["mpn"], "brand": pk.get("brand"),
                              "package": pk.get("package")} for pk in picks if pk.get("mpn")), None)
        if resolved is None and picks:
            p0 = picks[0]
            resolved = {"sku": p0["sku"], "mpn": p0.get("mpn"), "brand": p0.get("brand"),
                        "package": p0.get("package")}
        return {"line": r["line"], "ident": ident, "qty": qty, "refs": r.get("refs"),
                "picks": picks, "best": best, "resolved": resolved,
                "candidates": out.get("candidates") or [], "errors": out.get("errors", {})}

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


def build_plan(result: dict, prefer: str = "CNY") -> dict:
    """从 quote_bom 结果生成最优采购计划：每行选一个供应商（优先 prefer 币种）。
    每行在 prefer 币种内取总价最低；该币种无报价时回退到其他币种中总价最低者。
    返回 {"prefer", "lines", "by_supplier", "total"}。"""
    lines, agg = [], {}
    total = 0.0
    for r in result.get("rows", []):
        picks = r.get("picks") or []
        by_cur = {}
        for pk in picks:
            if pk.get("total") is None:
                continue
            by_cur.setdefault(pk["currency"], []).append(pk)
        choice = None
        if prefer in by_cur:
            choice = min(by_cur[prefer], key=lambda p: p["total"])
        elif by_cur:
            cur = min(by_cur, key=lambda cc: min(p["total"] for p in by_cur[cc]))
            choice = min(by_cur[cur], key=lambda p: p["total"])
        if choice is None:
            lines.append({"line": r["line"], "ident": r["ident"], "qty": r["qty"],
                          "refs": r.get("refs"), "chosen": None, "note": "无报价"})
            continue
        lines.append({"line": r["line"], "ident": r["ident"], "qty": r["qty"],
                      "refs": r.get("refs"),
                      "chosen": {"source": choice["source"], "sku": choice.get("sku"),
                                  "mpn": choice.get("mpn"), "currency": choice["currency"],
                                  "unit": choice.get("unit"), "total": choice.get("total"),
                                  "buy": choice.get("buy"), "stock_ok": choice.get("stock_ok"),
                                  "url": choice.get("url")},
                      "preferred_currency": choice["currency"] == prefer})
        total += choice.get("total") or 0
        key = (choice["source"], choice["currency"])
        a = agg.setdefault(key, {"source": choice["source"], "currency": choice["currency"],
                                 "lines": 0, "qty": 0, "total": 0.0, "url": choice.get("url")})
        a["lines"] += 1
        a["qty"] += r["qty"]
        a["total"] += choice.get("total") or 0
    return {"prefer": prefer,
            "lines": lines,
            "by_supplier": [{"source": k[0], "currency": k[1], "lines": v["lines"],
                              "qty": v["qty"], "total": round(v["total"], 2), "url": v["url"]}
                             for k, v in sorted(agg.items(), key=lambda kv: (kv[0][1], kv[0][0]))],
            "total": round(total, 2)}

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
    print("型号补全 / 提示：")
    notes = False
    for r in rows:
        ident, res, cand = r["ident"], r.get("resolved"), r.get("candidates") or []
        if not r["picks"] and cand:
            notes = True
            print(f"  ⚠ 第 {r['line']} 行 {ident} 未精确匹配，候选：")
            for x in cand[:8]:
                print(f"      {x.get('sku')}  {x.get('mpn') or ''}  ({x.get('brand') or ''})")
            print(f"    提示：改用 C 号（如 {cand[0].get('sku')}）或完整型号+封装可精确报价。")
        elif r["picks"] and res and res.get("mpn") \
                and ident.upper() != str(res["mpn"]).upper():
            notes = True
            print(f"  第 {r['line']} 行 {ident} -> {res['mpn']}"
                  f"  ({res.get('brand') or ''}, {res.get('package') or ''})")
    if not notes:
        print("  （每行均精确匹配，无补全提示）")
    print()
    plan = result.get("plan")
    if plan:
        print()
        print(f"# 最优采购计划（首选币种 {plan['prefer']}，每行一个最低价供应商）")
        hdr = ["行", "料号", "数量", "采购源", "币种", "单价", "总额", "库存", "链接"]
        trows = [hdr]
        for ln in plan["lines"]:
            ch = ln.get("chosen")
            if not ch:
                trows.append([str(ln["line"]), ln["ident"], str(ln["qty"]), "-", "-", "-", "-", "-", ln.get("note", "-")])
                continue
            stock = ("✓" if ch["stock_ok"] else "!") if ch["stock_ok"] is not None else "?"
            trows.append([str(ln["line"]), ln["ident"], str(ln["qty"]), ch["source"], ch["currency"],
                          "-" if ch["unit"] is None else f"{ch["unit"]:.4g}",
                          "-" if ch["total"] is None else f"{ch["total"]:.2f}", stock,
                          ch["url"] or "-"])
        widths = [max(len(str(r[i])) for r in trows) for i in range(len(hdr))]
        for row in trows:
            print("  " + "  ".join(str(v).ljust(w) for v, w in zip(row, widths)).rstrip())
        print(f"  计划合计: {plan['total']:.2f} {plan['prefer']}  （混合币种时仅按首选币种汇总）")
        print("  按供应商:")
        for s in plan["by_supplier"]:
            print(f"    {s['source']:6} {s['currency']:4} {s['lines']} 行, {s['qty']} pcs, 合计 {s['total']:.2f} {s['currency']}")
            if s.get("url"):
                print(f"          直达: {s['url']}")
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
        rows = parse_bom(sys.stdin.read(), default_qty=args.default_qty)
    elif os.path.isfile(args.file):
        raw = open(args.file, "rb").read()
        rows = rows_from_input(raw, default_qty=args.default_qty)
    else:
        rows = parse_bom(args.file, default_qty=args.default_qty)   # 内联文本
    if not rows:
        print("未解析到任何料号。支持 CSV/TSV，列名如: mpn/型号, qty/数量 [, refs/位号]", file=sys.stderr)
        return 2
    result = quote_bom(rows, sources=args.sources.split(",") if args.sources else None,
                       workers=args.workers)
    if getattr(args, "plan", False):
        plan = build_plan(result, prefer=getattr(args, "plan_currency", "CNY") or "CNY")
        result["plan"] = plan
    if args.json:
        json.dump(result, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    return _print_bom_human(result)



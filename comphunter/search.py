"""检索聚合与参数筛选：多源并发搜索 + 用立创国际站的结构化参数做二次筛选。

支持两类需求：
1. 关键词/型号检索（例："stm32f103c8t6"、"LDO 3.3V SOT-23"）-> 多源并发取候选；
2. 参数检索（例：用户要 "3 个 USART"、"72MHz"、"LQFP-48"）-> 先按型号/关键词取
   C 号，再用 lcsc detail 的参数表过滤，命中项返回完整价格/购买链接。
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from .sources import SOURCES
from .sources.common import NotConfigured, SourceError

ALL = ["lceda", "lcsc", "jlc", "mouser", "digikey"]


def _run(fn, *a):
    try:
        return fn(*a), None
    except (NotConfigured, SourceError, ValueError) as e:
        return None, {"type": type(e).__name__, "message": str(e)}


def _error_dict(e):
    return {"type": e.__class__.__name__, "message": str(e)}


def search(keyword: str, sources: list = None, limit: int = 10, timeout: int = 30) -> dict:
    """多源并发关键词搜索，返回 {query,total,records,errors}。"""
    sources = sources or ["lceda"]
    out = {"query": keyword, "records": [], "errors": {}}
    jobs = []
    with ThreadPoolExecutor(max_workers=len(sources)) as ex:
        for s in sources:
            if s not in SOURCES or not hasattr(SOURCES[s], "search"):
                out["errors"][s] = {"type": "unavailable", "message": "source not loaded"}
                continue
            jobs.append((s, ex.submit(_run, SOURCES[s].search, keyword, limit)))
        for s, f in jobs:
            try:
                res, e = f.result(timeout=timeout)
            except Exception as e:                      # worker blew up
                out["errors"][s] = _error_dict(e)
                continue
            if e:
                out["errors"][s] = e
            elif res is None:
                out["errors"][s] = {"type": "empty", "message": "无结果"}
            else:
                total, recs = res
                out["records"].extend(recs)
    return out


_OPMAP = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
          ">": lambda a, b: a > b, "<": lambda a, b: a < b}

# 常用中文/缩写参数名 -> 立创国际站参数表键名（宽松映射，未列出的走归一化匹配）
_KEY_ALIASES = {
    "封装": "Package", "封装形式": "Package", "package": "Package", "pkg": "Package",
    "品牌": "Brand", "厂商": "Brand",
    "工作温度": "Operating Temperature", "温度": "Operating Temperature",
    "温度范围": "Operating Temperature", "工作温度范围": "Operating Temperature",
    "io": "Number of I/O", "io口": "Number of I/O", "io口数量": "Number of I/O",
    "输入输出": "Number of I/O", "io数量": "Number of I/O", "i/o": "Number of I/O",
    "主频": "CPU Maximum Speed", "最大频率": "CPU Maximum Speed", "频率": "CPU Maximum Speed",
    "内核": "CPU Core", "cpu内核": "CPU Core", "核心": "CPU Core", "cpu": "CPU Core",
    "flash": "Program Storage Size", "存储": "Program Storage Size",
    "程序存储": "Program Storage Size", "程序存储容量": "Program Storage Size",
    "ram": "RAM Size", "内存": "RAM Size",
    "供电电压": "Voltage - Supply", "电压": "Voltage - Supply", "电源电压": "Voltage - Supply",
    "工作电压": "Voltage - Supply",
    "adc": "ADC (Bit)", "adc位数": "ADC (Bit)",
    "dac": "DAC (Bit)", "dac位数": "DAC (Bit)",
    "串口": "Interface", "usart": "Interface", "uart": "Interface", "通信接口": "Interface",
    "usb": "USB",
    "spi": "SPI", "i2c": "I2C",
}
_PACKAGE_KEYS = ("封装", "封装形式", "package", "pkg")


def _fuzzy(s):
    """归一化：小写并去掉空格/横线/斜杠/括号，用于宽松比对。"""
    return re.sub(r"[\s_\-()（）/]+", "", str(s).lower())


def _match_param(value, pattern):
    """宽松匹配：str 包含 或 数值区间比较。pattern 形如 'Cortex-M3'、'>=30'、'LQFP-48'。"""
    v = str(value)
    m = re.match(r"\s*(>=|<=|>|<)\s*([\d.]+)", pattern)
    if m:
        mnum = re.search(r"[\d.]+", v)
        if not mnum:
            return False
        try:
            op, want = m.group(1), float(m.group(2))
            return _OPMAP[op](float(mnum.group()), want)
        except (ValueError, AttributeError):
            return False
    return pattern.lower() in v.lower()


def _lookup_param(params: dict, key: str):
    """把用户给的参数名（中文/缩写/英文全称）映射到参数表里的实际键。

    顺序：精确键 -> 别名表 -> 归一化包含匹配（如 'IO口数量' 命中 'Number of I/O'）。
    """
    if not params:
        return None
    if key in params:
        return params[key]
    alias = _KEY_ALIASES.get(_fuzzy(key))
    if alias and alias in params:
        return params[alias]
    fk = _fuzzy(key)
    if fk:
        for pk, pv in params.items():
            if fk in _fuzzy(pk) or _fuzzy(pk) in fk:
                return pv
    return None


def _record_matches(rec: dict, params: dict) -> bool:
    """单条记录是否满足全部参数条件。缺失参数键视为通过（参数表各源不一致）。"""
    p = rec.get("params")
    for k, v in params.items():
        if _fuzzy(k) in _PACKAGE_KEYS:
            pkg = rec.get("package") or ""
            if pkg and str(v).lower() not in pkg.lower():
                return False
            continue
        if p is None:
            continue                     # 该源无参数表：不承诺命中
        actual = _lookup_param(p, k)
        if actual is None:
            continue                     # 无此参数：宽松通过
        if not _match_param(actual, v):
            return False
    return True


def filter_by_params(records: list, params: dict) -> list:
    """在记录上按参数条件过滤；无法取参数的源记录保留（params 为 None 视为通过）。"""
    return [r for r in records if _record_matches(r, params)]


def by_params(keyword: str, params: dict, limit: int = 8) -> dict:
    """参数检索：lceda 按型号/关键词取候选 -> lcsc 取结构化参数 -> 按条件过滤。

    返回 {query, params, records[], unmatched[], errors}；records 为命中项（含价格与
    购买链接），unmatched 为候选但参数不满足的项（附 sku/mpn/实际参数，供决策）。
    """
    out = {"query": keyword, "params": params, "records": [], "unmatched": [], "errors": {}}
    # 1) 关键词 -> 候选 C 号（lceda 覆盖最全）
    res, e = _run(SOURCES["lceda"].search, keyword, max(limit * 4, 12))
    if e:
        out["errors"]["lceda"] = e
        return out
    codes = [r["sku"] for r in res[1]]
    if not codes:
        out["errors"]["lceda"] = {"type": "empty", "message": "无候选"}
        return out
    # 2) 每个候选取 lcsc 详情（结构化参数 + 价格/替代料）
    with ThreadPoolExecutor(max_workers=min(6, len(codes))) as ex:
        futs = {ex.submit(_run, SOURCES["lcsc"].part, c): c for c in codes}
        for f, c in futs.items():
            rec, e = f.result()
            if e:
                out["errors"][f"lcsc:{c}"] = e
                continue
            if rec is None:
                continue
            if _record_matches(rec, params):
                out["records"].append(rec)
            else:
                out["unmatched"].append({"sku": rec["sku"], "mpn": rec["mpn"],
                                         "params": rec.get("params")})
    return out




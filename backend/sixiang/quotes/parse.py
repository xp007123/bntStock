"""把券商发来的报价表读成一条条“股票 × 行权价 × 期限 → 期权费”。

认三种表头（同一份文件里可以有多个分页，只读香草看涨的）：
- 长表：一行一只票一个行权价。列有“证券代码”“执行价”（100% / 105%）和“1M报价”“3M报价”这种期限列，可选“交易规模上限”。
  例：某券商每天发的“个股及ETF香草看涨”Excel。
- 宽表：一行一只票，所有行权价和期限摊成列，列名形如 100c1m（行权价 100%、期限 1 个月）、80c6m。
  例：国泰君安风险管理飞书表的“香草报价”分页（导出成 Excel 后）。表头前面可以有几行风险提示。
- 宽表的另一种写法：列名形如 1M（100call）、2m( 80call )（期限在前、行权价在括号里）。
  例：中信中证资本每天的“期权报价表”的“香草看涨报价”分页。同一列名下的“上端分成”（1m（8080））不是香草看涨，不认。

额度表（可以和报价在同一份文件里，也可以单独一份）：有“证券代码 / 标的代码”和名字里带“额度”的列，一行一只票。
  例：中信中证资本报价表里的“7095”分页（额度 0 / 1000）；中金每天另发的“7095标的列表”（参考额度（万））。
  用户 2026-12-01 确认：这个额度能代表香草看涨的额度；不在表里的票算没有额度。

不报的格子留空就跳过。代码统一成行情库的写法（sz000001 / sh510050）。
"""
from __future__ import annotations

import datetime as dt
import io
import re

import openpyxl

SKIP_SHEETS = ("指数", "雪球", "凤凰", "折价", "鲨鱼", "二元", "价差", "看跌")   # 只读个股 / ETF 的香草看涨
WIDE = re.compile(r"^(\d{2,3})c(\d{1,2})m$", re.I)                                  # 100c1m：行权价、期限
WIDE_CALL = re.compile(r"^(\d{1,2})\s*m\s*[（(]\s*(\d{2,3})\s*call\s*[)）]$", re.I)      # 1M（100call）：期限、行权价
LONG = re.compile(r"^(\d{1,2})\s*[mM个月]+.*报价")
ETF_PREFIX = ("sh51", "sh52", "sh53", "sh56", "sh58", "sz15", "sz16")


class QuoteFileError(ValueError):
    pass


def norm_code(raw) -> str | None:
    """000001.SZ / 600000.SH / 159915 → sz000001 / sh600000 / sz159915。认不出的返回 None。"""
    s = str(raw or "").strip().upper()
    m = re.fullmatch(r"(\d{6})(?:\.(SZ|SH|BJ))?", s)
    if not m:
        return None
    num, ex = m.groups()
    if not ex:
        ex = "SH" if num[0] in "569" else "BJ" if num[0] in "48" else "SZ"
    return ex.lower() + num


def kind_of(code: str) -> str:
    return "etf" if code.startswith(ETF_PREFIX) else "stock"


def _fee(v) -> float | None:
    """'4.7%' / 0.047 / 4.7 → 0.047。空、0、认不出的返回 None。"""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        pct = s.endswith("%")
        try:
            x = float(s.rstrip("%"))
        except ValueError:
            return None
        x = x / 100 if pct or x > 1 else x
    else:
        x = float(v)
        x = x / 100 if x > 1 else x
    return round(x, 6) if 0 < x < 1 else None


def _strike(v) -> int | None:
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip().rstrip("%")
        try:
            x = float(s)
        except ValueError:
            return None
    else:
        x = float(v)
    x = x * 100 if x <= 3 else x
    return int(round(x))


def _name(v) -> str | None:
    s = str(v or "").strip()
    return None if s in ("", "0", "None", "nan") else s[:40]


def _wide(name: str) -> tuple[int, int] | None:
    """宽表列名 → (行权价, 期限月)。认不出返回 None。"""
    m = WIDE.match(name)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = WIDE_CALL.match(name)
    if m:
        return int(m.group(2)), int(m.group(1))
    return None


def looks_like_quotes(head_rows: list[tuple]) -> bool:
    """只看前几行：有“证券代码”，并且有认得的报价列。用来跳过别的分页（有的分页标着上百万行空行，整页读很慢）。"""
    h = _header(head_rows)
    if h is None:
        return False
    names = [str(c or "").strip() for c in head_rows[h]]
    return any(_wide(n) or LONG.match(n) for n in names)


def quota_sheet(rows: list[tuple]) -> dict[str, float]:
    """额度表的一个分页：code → 额度（万元）。不是额度表就返回空。"""
    for r in rows[:15]:
        head = [str(c or "").strip() for c in r]
        code_j = next((j for j, n in enumerate(head) if n in ("证券代码", "标的代码")), None)
        cap_j = next((j for j, n in enumerate(head) if "额度" in n), None)
        if code_j is not None and cap_j is not None:
            break
    else:
        return {}
    out: dict[str, float] = {}
    for r in rows[rows.index(r) + 1:]:
        code = norm_code(r[code_j] if code_j < len(r) else None)
        v = r[cap_j] if cap_j < len(r) else None
        if not code or v in (None, ""):
            continue
        try:
            out[code] = float(str(v).replace(",", ""))
        except ValueError:
            continue
    return out


def _header(rows: list[tuple], limit: int = 15) -> int | None:
    for i, r in enumerate(rows[:limit]):
        if any(str(c or "").strip() == "证券代码" for c in r):
            return i
    return None


def _sheet(ws_rows: list[tuple]) -> list[dict]:
    h = _header(ws_rows)
    if h is None:
        return []
    head = [str(c or "").strip() for c in ws_rows[h]]
    col = {name: j for j, name in enumerate(head) if name}
    code_j = col["证券代码"]
    name_j = col.get("证券简称") if "证券简称" in col else col.get("证券名称")
    out: list[dict] = []
    wide = {j: _wide(name) for j, name in enumerate(head)}
    wide = {j: w for j, w in wide.items() if w}
    long = {j: int(LONG.match(name).group(1)) for j, name in enumerate(head) if LONG.match(name)}
    strike_j = col.get("执行价") if "执行价" in col else col.get("行权价")
    struct_j = col.get("产品结构")
    cap_j = next((j for name, j in col.items() if name.startswith("交易规模")), None)
    for r in ws_rows[h + 1:]:
        code = norm_code(r[code_j] if code_j < len(r) else None)
        if not code:
            continue
        base = {"code": code, "name": _name(r[name_j]) if name_j is not None and name_j < len(r) else None, "kind": kind_of(code)}
        if wide:
            for j, (strike, tenor) in wide.items():
                fee = _fee(r[j] if j < len(r) else None)
                if fee is not None:
                    out.append({**base, "strike": strike, "tenor": tenor, "fee": fee, "cap": None})
        elif long and strike_j is not None:
            if struct_j is not None and str(r[struct_j] or "").strip().lower() not in ("van", "vanilla", "香草", ""):
                continue
            strike = _strike(r[strike_j])
            if strike is None:
                continue
            cap = r[cap_j] if cap_j is not None and cap_j < len(r) else None
            try:
                cap = float(cap) if cap not in (None, "") else None
            except (TypeError, ValueError):
                cap = None
            for j, tenor in long.items():
                fee = _fee(r[j] if j < len(r) else None)
                if fee is not None:
                    out.append({**base, "strike": strike, "tenor": tenor, "fee": fee, "cap": cap})
    return out


def parse_sheets(sheets: list[tuple[str, list[tuple]]]) -> dict:
    """读若干个分页（分页名, 所有行）。返回 {rows: [...], sheets: [读了哪些分页], listed: 表里列出的代码（含没报价的）}。
    同一只票同一个行权价同一个期限出现两次（比如个股页里混进了 ETF），留有名字的那条。"""
    found: dict[tuple, dict] = {}
    used, listed = [], set()
    for title, rows in sheets:
        if any(k in title for k in SKIP_SHEETS):
            continue
        got = _sheet(rows)
        if not got:
            continue
        used.append(title)
        h = _header(rows)
        j = [str(c or "").strip() for c in rows[h]].index("证券代码")
        listed |= {c for c in (norm_code(r[j] if j < len(r) else None) for r in rows[h + 1:]) if c}
        for r in got:
            key = (r["code"], r["strike"], r["tenor"])
            if key not in found or (r["name"] and not found[key]["name"]):
                found[key] = r
    if not found:
        raise QuoteFileError("没在表里找到香草看涨报价：要有“证券代码”列，以及“1M报价”或“100c1m”这样的报价列")
    # 名字：同一只票有一条带名字就都补上
    names = {r["code"]: r["name"] for r in found.values() if r["name"]}
    rows = [{**r, "name": r["name"] or names.get(r["code"])} for r in found.values()]
    return {"rows": sorted(rows, key=lambda r: (r["code"], r["strike"], r["tenor"])), "sheets": used, "listed": sorted(listed)}


def parse_workbook(data: bytes) -> dict:
    """读一份 .xlsx 报价表，结果同 parse_sheets，另外多两项：caps（code → 额度，没有额度分页就是空）、quota_sheets（哪些分页是额度表）。
    只有额度表、没有报价的文件也认（rows 为空）。"""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001
        raise QuoteFileError("读不了这个文件，请上传 .xlsx 格式的报价表") from exc
    try:
        sheets, caps, quota_sheets = [], {}, []
        for ws in wb.worksheets:
            if any(k in ws.title for k in SKIP_SHEETS):
                continue
            head = []
            for i, r in enumerate(ws.iter_rows(values_only=True)):
                head.append(r)
                if i >= 14:
                    break
            is_quota = bool(quota_sheet(head + [()]))            # 只看表头像不像；像才整页读
            rows = list(ws.iter_rows(values_only=True)) if is_quota or looks_like_quotes(head) else None
            if rows is None:
                continue
            if looks_like_quotes(head):
                sheets.append((ws.title, rows))
            got = quota_sheet(rows) if is_quota else {}
            if got:
                caps.update(got)
                quota_sheets.append(ws.title)
        if not caps or any(_sheet(rows) for _, rows in sheets):
            out = parse_sheets(sheets)
        else:
            out = {"rows": [], "sheets": [], "listed": []}
        return {**out, "caps": caps, "quota_sheets": quota_sheets}
    finally:
        wb.close()


def date_from_name(filename: str) -> str | None:
    """从文件名里认报价日：GJRM_Call_Snowball_20261130 / 香草看涨 2026-11-27。"""
    m = re.search(r"(20\d{2})[-_.年]?(\d{2})[-_.月]?(\d{2})", filename or "")
    if not m:
        return None
    try:
        return dt.date(*map(int, m.groups())).isoformat()
    except ValueError:
        return None

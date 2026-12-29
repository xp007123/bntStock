"""日线之外的几份附属数据，跟着行情版本走：

- boards.parquet：最新交易日每只票的申万二级行业、同花顺概念（code, sw2, concepts；概念用英文逗号隔开）。
- cross.parquet：跨资产日线宽表（date + 一列一个品种），近几年。
- links.parquet：哪只票和哪个商品期货有业务联系（code, key；同花顺“期股联动”）。只取离线验证有效的品种。
- heat.parquet：最近 HEAT_KEEP 个交易日的个股人气（date, code, heat, rank），每次只补缺的那几天（一天约 1.1 万条配额）。
- concepts.parquet：同花顺概念指数最近几个月的收盘（date, name, close），看题材已经涨了多少。

约定：这几份取不到不影响行情发布——沿用上一版的文件（硬链接），都没有就没有，用到它们的功能自己降级。
时点：美国的数、伦敦金、融资余额第二天早上才到；用的时候只能取“日期严格早于当天”的值（analysis 里处理）。
单独补一次：python -m sixiang.data.extras（在当前版本上派生一个新版本，行情文件硬链接复用）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import sys
import time
from pathlib import Path

import pandas as pd

from . import versions
from .ifind import IFindClient, IFindError, from_ths, to_ths

BOARDS, CROSS, LINKS = "boards.parquet", "cross.parquet", "links.parquet"
HEAT, CONCEPTS = "heat.parquet", "concepts.parquet"
ALL = (BOARDS, CROSS, LINKS, HEAT, CONCEPTS)
HEAT_KEEP, HEAT_FILL = 10, 3
BATCH = 200
START = "2005-01-01"     # 跨资产从这天起：算“钱多不多”在历史上的位置要用长历史（数据量很小）

# 行情接口（cmd_history_quotation，取收盘）
QUOTES = {"SPX": "SPX.GI", "IXIC": "IXIC.GI", "VIX": "VIX.GI", "HSI": "HSI.HK", "HSTECH": "HSTECH.HK", "USDCNH": "USDCNH.FX",
          "IF": "IFZL.CFE", "IC": "ICZL.CFE", "IM": "IMZL.CFE", "T": "TZL.CFE", "CU": "CUZL.SHF", "AU": "AUZL.SHF", "SC": "SCZL.INE",
          "JM": "JMZL.DCE", "J": "JZL.DCE", "AG": "AGZL.SHF", "AL": "ALZL.SHF", "SN": "SNZL.SHF", "SR": "SRZL.CZC"}
# 期股联动的品种 → 用哪个期货看。2026-12-29 离线验证：只有这些品种的票真的跟着期货走；
# 猪肉、玻璃、橡胶、铁矿石、PTA、镍、纸浆、尿素、棉等一只都不达标，不取。动力煤期货早已没有成交，用焦煤代替。
LINK_KINDS = {"焦煤": "JM", "动力煤": "JM", "焦炭": "J", "白银": "AG", "有色铝": "AL", "沪锡": "SN", "白糖": "SR"}
# 宏观库（edb_service）
EDB = {"CN10Y": "L001619604", "CN1Y": "L001618296", "US10Y": "G002600774", "USREAL10": "L015211660", "DXY": "G002600885",
       "MARGIN": "S004273887", "GOLD": "S000025556", "AAA1Y": "L001618023", "DR007": "L001619493"}


def fetch_boards(client: IFindClient, codes: list[str], date: str) -> pd.DataFrame:
    rows = []
    for i in range(0, len(codes), BATCH):
        data = client.call("basic_data_service", {"codes": ",".join(to_ths(c) for c in codes[i:i + BATCH]), "indipara": [
            {"indicator": "ths_the_sw_industry_stock", "indiparams": ["101", date]},
            {"indicator": "ths_the_concept_stock", "indiparams": [date]}]})
        for t in data.get("tables") or []:
            tb = t.get("table") or {}
            rows.append((from_ths(t["thscode"]), (tb.get("ths_the_sw_industry_stock") or [None])[0] or None, (tb.get("ths_the_concept_stock") or [None])[0] or None))
    return pd.DataFrame(rows, columns=["code", "sw2", "concepts"])


def fetch_cross(client: IFindClient, start: str, end: str) -> pd.DataFrame:
    cols: dict[str, pd.Series] = {}
    # 一个品种一次请求。合在一起取时，返回的日期只跟第一个品种走：美股休市或还没收盘的那天，
    # 其他品种（A 股期货、港股）的数会被一起丢掉（2026-12-01 线上发现）。
    for key, code in QUOTES.items():
        try:
            data = client.call("cmd_history_quotation", {"codes": code, "indicators": "close", "startdate": start, "enddate": end})
        except Exception:      # noqa: BLE001 —— 单个品种取不到不影响别的
            continue
        for t in data.get("tables") or []:
            if t.get("time"):
                s = pd.Series(pd.to_numeric((t.get("table") or {}).get("close"), errors="coerce"), index=pd.to_datetime(t["time"])).dropna()
                if len(s):
                    cols[key] = s
    data = client.call("edb_service", {"indicators": ",".join(EDB.values()), "startdate": start, "enddate": end})
    names = {v: k for k, v in EDB.items()}
    for t in data.get("tables") or []:
        key = names.get((t.get("id") or [None])[0])
        if key and t.get("time"):
            s = pd.Series(pd.to_numeric(t["value"], errors="coerce"), index=pd.to_datetime(t["time"])).sort_index()
            cols[key] = s[~s.index.duplicated()]
    try:      # 沪深 300 股息率（算股债性价比）。宏观库里没有，走 date_sequence
        data = client.call("date_sequence", {"codes": "000300.SH", "startdate": start.replace("-", ""), "enddate": end.replace("-", ""),
                                             "indipara": [{"indicator": "ths_dividend_rate_index", "indiparams": [""]}]})
        t = (data.get("tables") or [{}])[0]
        if t.get("time"):
            s = pd.Series(pd.to_numeric((t.get("table") or {}).get("ths_dividend_rate_index"), errors="coerce"), index=pd.to_datetime(t["time"])).dropna()
            if len(s):
                cols["DY300"] = s
    except Exception:      # noqa: BLE001
        pass
    out = pd.DataFrame(cols).sort_index()
    out.index.name = "date"
    return out.reset_index()


def fetch_links(client: IFindClient) -> pd.DataFrame:
    """品种和股票的对应表。任何一个品种取不到就整份作废（沿用上一版），不写半份。"""
    rows = set()
    for kind, key in LINK_KINDS.items():
        n = len(rows)
        for t in client.call("stock_link", {"stock_link": f"商品{kind}", "indexs": "thscode"}).get("tables") or []:
            for c in (t.get("table") or {}).get("thscode") or []:
                if isinstance(c, str) and c.endswith((".SH", ".SZ")):
                    rows.add((from_ths(c), key))
        if len(rows) == n and kind != "动力煤":
            raise ValueError(f"期股联动没有取到：{kind}")
    return pd.DataFrame(sorted(rows), columns=["code", "key"])


def _report(client: IFindClient, name: str, params: str, cols: str, ver: str) -> pd.DataFrame:
    """专题报表。这一天没有数据（-4001）返回空表，别的错误照常抛。"""
    try:
        data = client.call("data_pool", {"formula": f'THS_RPT("{name}","{params}","{",".join(c + ":Y" for c in cols.split(","))}","{ver}")'})
    except IFindError as exc:
        if "-4001" in str(exc):
            return pd.DataFrame(columns=cols.split(","))
        raise
    tables = data.get("tables") or []
    return pd.DataFrame((tables[0].get("table") if tables else None) or {}, columns=cols.split(","))


def fetch_heat(client: IFindClient, base: Path | None, data_end: str) -> pd.DataFrame:
    """补最近 HEAT_FILL 个交易日里缺的人气，接在上一版后面，只留最近 HEAT_KEEP 天。"""
    old = pd.read_parquet(base / HEAT) if base is not None and (base / HEAT).exists() else pd.DataFrame(columns=["date", "code", "heat", "rank"])
    end = pd.Timestamp(data_end)
    days = {end}
    if base is not None and (base / "calendar.parquet").exists():
        days |= {d for d in pd.to_datetime(pd.read_parquet(base / "calendar.parquet")["date"]) if d <= end}
    have = set(pd.to_datetime(old["date"]))
    parts = [old.assign(date=pd.to_datetime(old["date"]))] if len(old) else []
    for day in sorted(days)[-HEAT_FILL:]:
        if day in have:
            continue
        x = _report(client, "stk_popularity", f"trade_date={day:%Y%m%d};board=全部;period=近一天", "ths_code,heat_total", "v1.0")
        x = x[x.ths_code.astype(str).str.endswith((".SH", ".SZ"))]
        heat = pd.to_numeric(x.heat_total, errors="coerce")
        x = pd.DataFrame({"date": day, "code": x.ths_code.map(from_ths), "heat": heat})[heat.notna()]
        if len(x):
            parts.append(x.assign(rank=x.heat.rank(ascending=False, method="first").astype("int32")))
    if not parts:
        return old
    out = pd.concat(parts, ignore_index=True)
    return out[out.date.isin(sorted(out.date.unique())[-HEAT_KEEP:])]


def fetch_concepts(client: IFindClient, data_end: str) -> pd.DataFrame:
    end = pd.Timestamp(data_end)
    names = pd.DataFrame()
    for back in range(6):                     # 名单用最近有数的那天
        names = _report(client, "idx_concept_daily", f"trade_date={end - pd.Timedelta(days=back):%Y%m%d}", "ths_code,short_name", "v1.1")
        if len(names):
            break
    # 每批第一个放沪深 300：一批里返回的日期只跟第一个走，新出的概念排第一会把别人的历史截短
    label, rows = dict(zip(names.ths_code, names.short_name)), []
    codes = list(label)
    for i in range(0, len(codes), 20):
        data = client.call("cmd_history_quotation", {"codes": ",".join(["000300.SH", *codes[i:i + 20]]), "indicators": "close",
                                                     "startdate": f"{end - pd.Timedelta(days=100):%Y-%m-%d}", "enddate": data_end})
        for t in data.get("tables") or []:
            if t.get("time") and t.get("thscode") in label:
                rows.append(pd.DataFrame({"date": pd.to_datetime(t["time"]), "name": label[t["thscode"]], "close": pd.to_numeric(pd.Series(t["table"]["close"]), errors="coerce")}))
    return pd.concat(rows, ignore_index=True).dropna() if rows else pd.DataFrame(columns=["date", "name", "close"])


def _carry(base: Path | None, staged: Path, name: str) -> bool:
    if base is None or not (base / name).exists() or (staged / name).exists():
        return (staged / name).exists()
    try:
        os.link(base / name, staged / name)
    except OSError:
        shutil.copy2(base / name, staged / name)
    return True


def write(client, staged: Path, base: Path | None, codes: list[str], data_end: str, log=print) -> dict:
    """往暂存目录里写附属数据。哪份取不到就沿用上一版的，绝不抛异常。返回各自的状态，记进 manifest。"""
    status = {}
    jobs = {BOARDS: lambda: fetch_boards(client, [c for c in codes if not c.startswith("bj")], data_end),
            CROSS: lambda: fetch_cross(client, START, data_end),
            LINKS: lambda: fetch_links(client),
            HEAT: lambda: fetch_heat(client, base, data_end),
            CONCEPTS: lambda: fetch_concepts(client, data_end)}
    for name, job in jobs.items():
        try:
            frame = job()
            if frame.empty or (name == BOARDS and frame.sw2.notna().sum() < len(frame) * 0.5):
                raise ValueError("取回的数据是空的")
            (staged / name).unlink(missing_ok=True)
            frame.to_parquet(staged / name, compression="zstd", index=False)
            status[name] = {"status": "fresh", "rows": int(len(frame)), "asof": data_end}
        except Exception as exc:      # noqa: BLE001 —— 附属数据失败不能拖累行情发布
            kept = _carry(base, staged, name)
            status[name] = {"status": "carried" if kept else "missing", "error": f"{type(exc).__name__}: {exc}"[:200]}
            log(f"附属数据 {name} 没取到（{type(exc).__name__}），{'沿用上一版' if kept else '这一版没有'}")
    return status


def refresh(market_dir: Path, client: IFindClient, log=print) -> dict:
    """在当前版本上补一次附属数据，派生新版本（行情不变，market_version 不变，已有研究不用重跑）。"""
    base_id = versions.current_version_id(market_dir)
    if not base_id:
        raise RuntimeError("还没有行情版本")
    base = versions.read_manifest(market_dir, base_id)
    version_id = f"{base_id.removesuffix('-x')}-x" if not base_id.endswith("-x") else f"{base_id}{int(time.time()) % 100000}"
    staged = versions.stage_from(market_dir, base_id, version_id, skip=ALL)
    codes = pd.read_parquet(staged / "securities.parquet", columns=["code", "last_date"])
    active = [c for c, d in zip(codes.code, codes.last_date) if str(d)[:10] >= (dt.date.fromisoformat(base["data_end"]) - dt.timedelta(days=30)).isoformat()]
    status = write(client, staged, versions.version_path(market_dir, base_id), active, base["data_end"], log)
    manifest = {**base, "id": version_id, "market_version": base.get("market_version", base_id),
                "created_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "extras": status}
    versions.write_manifest(staged, manifest)
    versions.publish(market_dir, staged, version_id)
    log(f"已发布 {version_id}：{status}")
    return manifest


def main(argv: list[str] | None = None) -> None:
    from ..config import load_settings
    from .ifind_sync import client_from_env

    argparse.ArgumentParser(description="补一次板块归属和跨资产数据").parse_args(argv)
    refresh(load_settings().market_dir, client_from_env())


if __name__ == "__main__":
    sys.exit(main())

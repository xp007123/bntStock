"""日线之外的两份附属数据，跟着行情版本走：

- boards.parquet：最新交易日每只票的申万二级行业、同花顺概念（code, sw2, concepts；概念用英文逗号隔开）。
- cross.parquet：跨资产日线宽表（date + 一列一个品种），近几年。

约定：这两份取不到不影响行情发布——沿用上一版的文件（硬链接），都没有就没有，用到它们的功能自己降级。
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
from .ifind import IFindClient, from_ths, to_ths

BOARDS, CROSS = "boards.parquet", "cross.parquet"
BATCH = 200
START = "2005-01-01"     # 跨资产从这天起：算“钱多不多”在历史上的位置要用长历史（数据量很小）

# 行情接口（cmd_history_quotation，取收盘）
QUOTES = {"SPX": "SPX.GI", "IXIC": "IXIC.GI", "VIX": "VIX.GI", "HSI": "HSI.HK", "HSTECH": "HSTECH.HK", "USDCNH": "USDCNH.FX",
          "IF": "IFZL.CFE", "IC": "ICZL.CFE", "IM": "IMZL.CFE", "T": "TZL.CFE", "CU": "CUZL.SHF", "AU": "AUZL.SHF", "SC": "SCZL.INE"}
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


def _carry(base: Path | None, staged: Path, name: str) -> bool:
    if base is None or not (base / name).exists() or (staged / name).exists():
        return (staged / name).exists()
    try:
        os.link(base / name, staged / name)
    except OSError:
        shutil.copy2(base / name, staged / name)
    return True


def write(client, staged: Path, base: Path | None, codes: list[str], data_end: str, log=print) -> dict:
    """往暂存目录里写两份附属数据。哪份取不到就沿用上一版的，绝不抛异常。返回各自的状态，记进 manifest。"""
    status = {}
    jobs = {BOARDS: lambda: fetch_boards(client, [c for c in codes if not c.startswith("bj")], data_end),
            CROSS: lambda: fetch_cross(client, START, data_end)}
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
    staged = versions.stage_from(market_dir, base_id, version_id, skip=(BOARDS, CROSS))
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

"""ETF 日线：报价表里出现过的 ETF，单独存一份（不并进个股行情库，免得选股的“全市场对照”、行业排名把 ETF 算进去）。

- 来源 iFinD cmd_history_quotation，不复权 + 前收盘价；复权因子按“前一天收盘 ÷ 今天前收盘”连乘，和个股同步一样，分红日能接上。
- 第一次见到的 ETF 补全上市以来的历史，之后每天只补新的交易日。停牌日（成交量为 0）不记录。
- 存在 data/etf/daily.parquet，整份写到临时文件再替换，读的时候不会读到一半。
"""
from __future__ import annotations

import datetime as dt
import os
import threading
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from ..analysis.distribution import StockFrame
from ..patterns.study import to_engine_frame

ETF_DAILY = "open,high,low,close,preClose,volume,amount"
FULL_START = "2000-01-01"
NEW_BATCH, UPDATE_BATCH, NAME_BATCH = 5, 100, 200     # 全历史一批 5 只（实测约 20 秒；一批 20 只会超过 iFinD 客户端 60 秒的超时）
COLUMNS = ["code", "date", "open", "high", "low", "close", "prev_close", "volume", "amount", "adj_factor", "name"]


class EtfStore:
    def __init__(self, root: Path):
        self.path = root / "daily.parquet"
        self._lock = threading.Lock()
        self._cache: tuple[float, pd.DataFrame] | None = None

    # ---------------------------------------------------------- 读
    def frame(self) -> pd.DataFrame:
        if not self.path.exists():
            return pd.DataFrame(columns=COLUMNS)
        mtime = self.path.stat().st_mtime
        with self._lock:
            if self._cache is None or self._cache[0] != mtime:
                self._cache = (mtime, pq.read_table(self.path).to_pandas())
            return self._cache[1]

    def codes(self) -> set[str]:
        return set(self.frame().code.unique())

    def status(self) -> dict:
        df = self.frame()
        if df.empty:
            return {"etfs": 0, "rows": 0, "data_end": None}
        return {"etfs": int(df.code.nunique()), "rows": int(len(df)), "data_end": str(df.date.max())}

    def closes(self, codes: list[str], since: str) -> pd.DataFrame:
        """code, date（字符串）, close（复权后）：算实际波动和回看涨跌用。"""
        df = self.frame()
        if df.empty:
            return pd.DataFrame(columns=["code", "date", "close", "volume"])
        d = df[df.code.isin(codes) & (df.date >= dt.date.fromisoformat(since))]
        return pd.DataFrame({"code": d.code, "date": d.date.astype(str), "close": d.close * d.adj_factor, "volume": d.volume}).reset_index(drop=True)

    def engine_frame(self, code: str) -> StockFrame:
        """给收益分布引擎（问期权）用，格式和个股一样。"""
        df = self.frame()
        d = df[df.code == code].sort_values("date")
        if d.empty:
            raise KeyError(code)
        d = d.assign(float_mcap=np.nan, name_verified=True, sector_l1=None)
        cols = ["date", "open", "high", "low", "close", "prev_close", "volume", "amount", "float_mcap", "adj_factor", "name", "name_verified", "sector_l1"]
        e = to_engine_frame(pa.Table.from_pandas(d[cols], preserve_index=False))
        return StockFrame(code, str(d.name.iloc[-1] or code), e)

    # ---------------------------------------------------------- 写
    def sync(self, client, codes: list[str], end: dt.date, log=print) -> dict:
        """把这些 ETF 补到 end。返回 {new, updated, rows_added, missing}。"""
        old = self.frame()
        have = set(old.code.unique()) if len(old) else set()
        new = sorted(set(codes) - have)
        upd = sorted(set(codes) & have)
        last = old.groupby("code").date.max().to_dict() if len(old) else {}
        frames, missing = [], []

        for i in range(0, len(new), NEW_BATCH):
            try:
                part = client.history(new[i:i + NEW_BATCH], FULL_START, end.isoformat(), ETF_DAILY)
            except Exception as exc:  # noqa: BLE001  一批取不到不影响其他批；下次同步会再补这几只
                log(f"ETF 历史 {new[i:i + NEW_BATCH]} 没取到：{exc}")
                part = {}
            for c in new[i:i + NEW_BATCH]:
                f = part.get(c)
                if f is None or f.empty:
                    missing.append(c)
                    continue
                f = _normalize(f)
                if len(f):
                    ratio = np.r_[1.0, f.close.to_numpy()[:-1] / f.prev_close.to_numpy()[1:]]
                    frames.append(f.assign(code=c, adj_factor=np.cumprod(ratio)))
            log(f"ETF 历史 {min(i + NEW_BATCH, len(new))}/{len(new)}")

        if upd:
            start = min(last[c] for c in upd).isoformat()
            if start < end.isoformat():
                for i in range(0, len(upd), UPDATE_BATCH):
                    part = client.history(upd[i:i + UPDATE_BATCH], start, end.isoformat(), ETF_DAILY)
                    for c in upd[i:i + UPDATE_BATCH]:
                        f = part.get(c)
                        if f is None or f.empty:
                            continue
                        f = _normalize(f)
                        f = f[f.date > last[c]].reset_index(drop=True)
                        if f.empty:
                            continue
                        prev = old[old.code == c].sort_values("date").iloc[-1]
                        prev_close = np.r_[prev.close, f.close.to_numpy()[:-1]]
                        frames.append(f.assign(code=c, adj_factor=prev.adj_factor * np.cumprod(prev_close / f.prev_close.to_numpy())))

        added = sum(len(f) for f in frames)
        if not frames:
            return {"new": 0, "updated": 0, "rows_added": 0, "missing": missing}
        add = pd.concat(frames, ignore_index=True)
        names = _names(client, sorted(add.code.unique()))
        add["name"] = add.code.map(names)
        if len(old):
            keep_names = old.groupby("code").name.last().to_dict()
            add["name"] = add.name.fillna(add.code.map(keep_names))
        out = pd.concat([old, add[COLUMNS]], ignore_index=True) if len(old) else add[COLUMNS]
        out = out.sort_values(["code", "date"]).reset_index(drop=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        pq.write_table(pa.Table.from_pandas(out, preserve_index=False), tmp, compression="zstd")
        os.replace(tmp, self.path)
        return {"new": len(new) - len(missing), "updated": int(add[add.code.isin(upd)].code.nunique()), "rows_added": added, "missing": missing}


def _normalize(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.rename(columns={"preClose": "prev_close"})
    for c in ("open", "high", "low", "close", "prev_close", "volume", "amount"):
        df[c] = pd.to_numeric(df.get(c), errors="coerce").astype(float)
    ok = df.close.notna() & (df.close > 0) & (df.prev_close > 0) & (df.volume.fillna(0) > 0)
    return df[ok][["date", "open", "high", "low", "close", "prev_close", "volume", "amount"]].reset_index(drop=True)


def _names(client, codes: list[str]) -> dict[str, str | None]:
    from ..data.ifind import from_ths, to_ths
    out: dict[str, str | None] = {}
    for i in range(0, len(codes), NAME_BATCH):
        try:
            data = client.call("basic_data_service", {"codes": ",".join(to_ths(c) for c in codes[i:i + NAME_BATCH]),
                                                      "indipara": [{"indicator": "ths_fund_short_name_fund", "indiparams": []}]})
        except Exception:  # noqa: BLE001  名字取不到不影响日线
            continue
        for t in data.get("tables") or []:
            v = ((t.get("table") or {}).get("ths_fund_short_name_fund") or [None])[0]
            out[from_ths(t["thscode"])] = v
    return out

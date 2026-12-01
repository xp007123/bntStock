"""行业挤不挤：这个行业的成交额占全市场的比例，处在它自己过去三年的什么位置。

口径（2026-12-01 离线验证，见《产品与架构说明》同日补充）：
- 行业用日线里的申万一级（历史上每天都有归属）；占比取 5 日平均；位置 = 在过去 750 个交易日里比多少日子高（至少 500 天才算）。
- 验证结论：处在最挤 5% 之后的 60 个交易日，行业跑赢全行业平均的占 38%，其他情况 43%–47%；2023 年以来更明显；20 个交易日内差别很小。
  所以只说“这里很挤，往后两三个月性价比差”，不说“要跌了”。
每个行情版本算一次，放在内存里。
"""
from __future__ import annotations

import threading

import pandas as pd

LOOKBACK = 750
MIN_HISTORY = 500
SMOOTH = 5
HOT, WARM, COLD = 0.95, 0.8, 0.2

_lock = threading.Lock()
_cached: tuple[str, pd.DataFrame] | None = None


def table(amounts: pd.DataFrame) -> pd.DataFrame:
    """amounts：日期 × 行业 的成交额。返回每个行业最新的占比和位置。"""
    share = amounts.div(amounts.sum(axis=1), axis=0).rolling(SMOOTH).mean()
    pos = share.rolling(LOOKBACK, min_periods=MIN_HISTORY).rank(pct=True)
    out = pd.DataFrame({"share": share.iloc[-1], "pos": pos.iloc[-1]}).dropna(subset=["share"])
    out["level"] = [level(p) for p in out.pos]
    return out


def level(pos: float | None) -> str | None:
    if pos is None or pd.isna(pos):
        return None
    return "hot" if pos >= HOT else "warm" if pos >= WARM else "cold" if pos <= COLD else "normal"


def load(store) -> pd.DataFrame:
    global _cached
    snap, cur = store._current()
    with _lock:
        key = f"{store.market_dir}|{snap.market_version}"
        if _cached is not None and _cached[0] == key:
            return _cached[1]
        start = snap.calendar[-(LOOKBACK + SMOOTH + 5):][0].date()
        df = cur.execute("""SELECT d.date, coalesce(d.sector_l1, s.sector_l1) AS sector, sum(d.amount) AS amount
                            FROM daily d JOIN securities s ON s.code = d.code
                            WHERE d.date >= ? AND d.volume > 0 GROUP BY 1, 2""", [start]).df()
        df = df.dropna(subset=["sector"])
        out = table(df.pivot(index="date", columns="sector", values="amount").sort_index()) if len(df) else pd.DataFrame(columns=["share", "pos", "level"])
        _cached = (key, out)
        return out


def sector(store, name: str) -> dict | None:
    t = load(store)
    if name not in t.index or pd.isna(t.pos[name]):
        return None
    return {"sector": name, "share": float(t.share[name]), "pos": float(t.pos[name]), "level": t.level[name]}


WORD = {"hot": "很挤", "warm": "偏挤", "normal": "不挤不冷", "cold": "很冷清"}


def text(c: dict) -> str:
    """大白话，规则生成。"""
    head = f"它所在的{c['sector']}行业现在{WORD[c['level']]}：成交占全市场 {c['share'] * 100:.1f}%，比过去三年 {c['pos'] * 100:.0f}% 的日子都高。"
    if c["level"] == "hot":
        head += "历史上行业挤到这个程度之后的两三个月，多半跑不赢其他行业（跑赢的约四成，平时四成五）；这不等于马上要跌。"
    return head

"""个股人气：同花顺用户这一天最关注哪些票，全市场排名。

口径（2026-12-29 离线验证，见《产品与架构说明》同日补充）：
- 排名只在沪深股票里排。数据可能比行情晚一天，最多容忍落后一个交易日，再旧就不显示。
- 验证：2023-01 到 2026-10 均匀抽 36 个日子（互不重叠）。人气前 50 的票，之后 20 个交易日平均比全市场少赚 3.8 个百分点，
  只有 32% 跑赢全市场居中的那只；扣掉之前涨幅、换手、市值的影响后仍少 2.1 个百分点，前后两半都成立。
  所以只对前 50 名说“太热了”；前 5% 只报名次，不下结论。这是一群票的平均，不是某一只会跌。
"""
from __future__ import annotations

import pandas as pd

HOT = 50
SHOWN = 500             # 名次在这以内才值得提
TOP = 10
AFTER_DAYS, AFTER_GAP, AFTER_BEAT = 20, 0.038, 0.32      # 上面那次验证的结果
LESSON = (f"过去几年抽查下来，人气最高的 {HOT} 只票，之后 {AFTER_DAYS} 个交易日平均比全市场少赚约 {AFTER_GAP * 100:.0f} 个百分点，"
          f"只有约三成跑赢市场中间水平；这是一群票的平均，不等于每一只都会跌")


def load(store, day: pd.Timestamp | None = None) -> tuple[pd.DataFrame, bool] | None:
    """某一天能用的人气表（code, heat, rank, prev）和“是不是前一个交易日的”。没有或太旧返回 None。"""
    snap, _ = store._current()
    f = snap.path / "heat.parquet"
    if not f.exists():
        return None
    cal = snap.calendar
    day = cal[-1] if day is None else day
    allowed = cal[cal <= day][-2:]
    x = pd.read_parquet(f)
    x["date"] = pd.to_datetime(x["date"])
    dates = sorted(d for d in x.date.unique() if d <= day)
    if not dates or dates[-1] not in allowed:
        return None
    now = x[x.date == dates[-1]].drop(columns="date").sort_values("rank").reset_index(drop=True)
    before = x[x.date == dates[-2]].set_index("code")["rank"] if len(dates) > 1 else pd.Series(dtype=float)
    now["prev"] = now.code.map(before)
    return now, bool(dates[-1] != day)


def _row(r, late: bool) -> dict:
    return {"code": r.code, "rank": int(r.rank), "prev": None if pd.isna(r.prev) else int(r.prev), "hot": bool(r.rank <= HOT), "late": late}


def ranks(store, codes: list[str]) -> list[dict]:
    """这些票里排进前 SHOWN 名的，按名次。"""
    got = load(store)
    if got is None:
        return []
    t, late = got
    return [_row(r, late) for r in t[t.code.isin(codes) & (t["rank"] <= SHOWN)].itertuples(index=False)]


def stock(store, code: str) -> dict | None:
    got = ranks(store, [code])
    return got[0] | {"lesson": LESSON if got[0]["hot"] else None} if got else None


def board(store, day: pd.Timestamp, names: dict[str, str], moves: dict[str, float]) -> dict | None:
    """这一天全市场最受关注的 TOP 只。"""
    got = load(store, day)
    if got is None:
        return None
    t, late = got
    return {"late": late, "lesson": LESSON, "stocks": [{**{k: v for k, v in _row(r, late).items() if k in ("code", "rank", "prev")}, "name": names.get(r.code, r.code), "pct": moves.get(r.code)}
                                                         for r in t.head(TOP).itertuples(index=False)]}


def text(h: dict) -> str:
    """大白话，规则生成。"""
    move = "" if h["prev"] is None or h["prev"] == h["rank"] else f"（前一天第 {h['prev']}）"
    return f"它的人气排全市场第 {h['rank']}{move}" + (f"，是最热的那一批。{h['lesson']}。" if h.get("lesson") else "。")

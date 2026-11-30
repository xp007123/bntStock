"""券商期权报价的异常识别和统计。全部是确定性计算，没有手填的数。

口径（内部页面上原样写出来）：
- 只看平值（行权价 100%）报价找异常；其他行权价只在个股详情里展示。
- 报价隐含波动率：把期权费当作平值看涨期权的价格，用 Black-Scholes（利率、分红都按 0）反推年化波动率。
- 实际波动率：报价日（含）之前最近 N 个交易日的日收益率标准差 × √252，N 和期限对应（1 个月 20 天，3 个月 60 天……）。
  只用日线收盘价；行情库里没有的票（ETF 等）不算这一项。
- 保底价：同一家券商、同一天、同一类（个股 / ETF）、同一行权价和期限，报价等于全表最低价且有不少于 FLOOR_MIN 只票报这个价，
  说明是券商定的最低价，不反映这只票本身，不参与“偏贵 / 偏便宜”。
- 偏便宜 / 偏贵：各家券商里最便宜的那个（不是保底价的）平值报价，隐含波动率 ÷ 实际波动率 ≤ CHEAP / ≥ RICH。
  先看 3 个月，没有 3 个月报价就看 1 个月。
- 涨价 / 降价：同一家券商，和它上一份报价比，平值 1 个月或 3 个月的期权费变动 ≥ JUMP_REL 且 ≥ JUMP_ABS。
- 券商分歧（扣掉各家平时的贵贱再比）：
  1. 各家“平时水平”：同一天两家以上都报了的票，每只票每个期限取各家平值报价的中间价（中位数），
     这家的报价 ÷ 中间价，取中位数。按期限分开算；这家和别家共同报价不到 LEVEL_MIN 只时算不准，按 1（不扣）。
     各家的定价“坡度”不一样（2026-11-30 实测：国君低价票偏贵、高价票偏便宜，中信相反），所以再按中间价从低到高分成 SEGMENTS 段，
     每段各算一个水平；某一段里这家不到 SEG_MIN 只时用它整体的水平。
  2. 每家的报价 ÷ 它在这个价位段的平时水平；同一只票同一期限，扣完后最高 ÷ 最低 ≥ SPLIT_RATIO，且原始报价相差 ≥ SPLIT_ABS，算分歧。
  3. 三家以上时，指出扣完后离其他几家中间价最远的那家。
  保底价不参与（是券商的统一下限，不是这只票的定价）。
- 停报 / 新报：同一家券商，上一份报了、这一份没报（或反过来）。
- 换了一档：有的券商按档报价（很多票的各期限报价完全一样）。一档里不少于 TIER_MIN 只票才算一档；
  同一家券商，这只票上一份在一档、这一份在另一档，算换档。已经算“涨价 / 降价”的不重复算。
  贴着保底价的票不算（保底价整体调整是券商层面的事，在行业汇总那里单独提示）。
- 近月特别贵：同一家券商，这只票 1 个月和 3 个月平值报价折合的波动率之比，是这家当天一般水平（中位数）的 NEAR_RATIO 倍以上。
  说明券商给最近一个月单独加了价。保底价不参与。
- 报价自相矛盾：同一家券商、同一只票，期限更长反而更便宜，或者行权价更高反而更贵，且差了 ODD_ABS 以上。
  可能是录错，也可能是可以捡的便宜。
- 行业级信号（sector_moves）：同一家券商和它上一份比，按申万一级行业汇总停报、涨价、降价的比例。
  行业里上一份至少 SECTOR_MIN 只，比例 ≥ SECTOR_RATE，且至少是这家整体比例的 SECTOR_TIMES 倍，才提示。
- 谁最便宜（broker_compare）：两家以上都报了 3 个月平值的票，按原始报价（去询价付的就是原价）看哪家最低。保底价不参与。
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

ATM = 100
RV_DAYS = {1: 20, 2: 40, 3: 60, 6: 120, 12: 250}
FLOOR_MIN = 8
CHEAP, RICH = 0.85, 1.6
JUMP_REL, JUMP_ABS = 0.15, 0.003
SPLIT_RATIO, SPLIT_ABS = 1.5, 0.01          # 2026-11-30 三家实测：分段扣完后 1.3 倍还有 327 只，1.5 倍 72 只（约 4%）
LEVEL_MIN = 100
SEGMENTS, SEG_MIN = 5, 30
ODD_ABS = 0.001
TIER_MIN = 10
NEAR_RATIO = 1.25
SECTOR_MIN, SECTOR_RATE, SECTOR_TIMES = 15, 0.3, 1.5
PARAMS = {"cheap": CHEAP, "rich": RICH, "jump_rel": JUMP_REL, "jump_abs": JUMP_ABS, "split_ratio": SPLIT_RATIO,
          "split_abs": SPLIT_ABS, "floor_min": FLOOR_MIN, "level_min": LEVEL_MIN, "tier_min": TIER_MIN, "near_ratio": NEAR_RATIO,
          "sector_min": SECTOR_MIN, "sector_rate": SECTOR_RATE, "sector_times": SECTOR_TIMES,
          "segments": SEGMENTS, "odd_abs": ODD_ABS}

TYPES = {   # 页面上的叫法和排序
    "cheap": "报价偏便宜", "rich": "报价偏贵", "jump_up": "比上次涨价", "jump_down": "比上次降价", "tier": "换了一档",
    "split": "券商报价分歧", "near": "近月特别贵", "odd": "报价自相矛盾", "dropped": "停报", "new": "新报",
}
_INV = NormalDist().inv_cdf


def atm_iv(fee: float, tenor_months: int) -> float | None:
    """平值看涨（利率分红为 0）有解析解：期权费 = 2N(σ√T/2) − 1。批量算比二分法快。"""
    if not (0 < fee < 0.99):
        return None
    return 2 * _INV((fee + 1) / 2) / math.sqrt(tenor_months / 12)


# ---------------------------------------------------------------- 定价
def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_call(vol: float, t: float, strike: float = 1.0) -> float:
    """期初价为 1、利率分红为 0 时，看涨期权的价格（占名义本金）。"""
    if vol <= 0 or t <= 0:
        return max(1 - strike, 0.0)
    s = vol * math.sqrt(t)
    d1 = (-math.log(strike) + 0.5 * s * s) / s
    return _ncdf(d1) - strike * _ncdf(d1 - s)


def implied_vol(fee: float, tenor_months: int, strike_pct: int = ATM) -> float | None:
    """期权费 → 年化隐含波动率（二分法）。期权费低于内在价值或高得离谱时返回 None。"""
    t, k = tenor_months / 12, strike_pct / 100
    lo, hi = 1e-4, 5.0
    if not (bs_call(lo, t, k) < fee < bs_call(hi, t, k)):
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if bs_call(mid, t, k) < fee:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def realized_vols(closes: pd.DataFrame, asof: str) -> pd.DataFrame:
    """closes: code, date(str), close（复权后）。返回 code × 期限 的实际波动率（年化），列名是期限（月）。"""
    if closes.empty:
        return pd.DataFrame(columns=list(RV_DAYS))
    d = closes[closes.date <= asof].sort_values(["code", "date"])
    d = d.assign(r=np.log(d.close / d.groupby("code").close.shift(1)))
    out = {}
    for m, n in RV_DAYS.items():
        tail = d.groupby("code").tail(n)
        g = tail.groupby("code").r
        v = g.std() * math.sqrt(252)
        out[m] = v.where(g.count() >= int(n * 0.8))
    return pd.DataFrame(out)


# ---------------------------------------------------------------- 异常
def mark_floor(q: pd.DataFrame) -> pd.DataFrame:
    """给每条报价标上 floor：是不是券商的保底价。"""
    if q.empty:
        return q.assign(floor=pd.Series(dtype=bool))
    key = ["date", "broker", "kind", "strike", "tenor"]       # 个股和 ETF 各有各的保底价
    low = q.groupby(key).fee.transform("min")
    at_low = (q.fee - low).abs() < 1e-9
    n_low = at_low.groupby([q[k] for k in key]).transform("sum")
    return q.assign(floor=at_low & (n_low >= FLOOR_MIN))


def _atm(q: pd.DataFrame) -> pd.DataFrame:
    return q[q.strike == ATM]


def best_price(today: pd.DataFrame, rv: pd.DataFrame) -> pd.DataFrame:
    """每只票每个期限：各家里最便宜的平值报价（保底价除外）、它的隐含波动率、实际波动率、两者之比。"""
    a = _atm(today)
    a = a[~a.floor]
    if a.empty:
        return pd.DataFrame(columns=["code", "tenor", "fee", "broker", "iv", "rv", "ratio"])
    b = a.loc[a.groupby(["code", "tenor"]).fee.idxmin(), ["code", "name", "kind", "tenor", "fee", "broker"]].reset_index(drop=True)
    b["iv"] = [implied_vol(f, t) for f, t in zip(b.fee, b.tenor)]
    b["rv"] = [rv.at[c, t] if c in rv.index and t in rv.columns else np.nan for c, t in zip(b.code, b.tenor)]
    b["iv"] = b.iv.astype(float)
    b["rv"] = b.rv.astype(float)
    b["ratio"] = b.iv / b.rv
    return b


def _common(today: pd.DataFrame) -> pd.DataFrame:
    """两家以上都报了的平值报价（保底价除外），带上各家中间价 mid、相对中间价 rel、价位段 seg（按期限从低到高分 SEGMENTS 段）。"""
    a = _atm(today)
    a = a[~a.floor] if "floor" in a else a
    if a.empty or a.broker.nunique() < 2:
        return a.assign(mid=np.nan, rel=np.nan, seg=np.nan).iloc[0:0]
    a = a[a.groupby(["code", "tenor"]).broker.transform("nunique") >= 2].copy()
    if a.empty:
        return a.assign(mid=np.nan, rel=np.nan, seg=np.nan)
    a["mid"] = a.groupby(["code", "tenor"]).fee.transform("median")
    a["rel"] = a.fee / a.mid
    a["seg"] = a.groupby("tenor").mid.transform(lambda m: pd.qcut(m.rank(method="first"), min(SEGMENTS, max(1, m.nunique())), labels=False))
    return a


def broker_levels(today: pd.DataFrame) -> pd.DataFrame:
    """各家券商这一天的“平时水平”：报价 ÷ 各家中间价 的中位数（按期限）。列：broker, tenor, level, n, used, low, high。
    n 是和别家共同报价的只数；不到 LEVEL_MIN 只时 used=False，level 按 1 用。low / high 是最便宜、最贵那一段票上的水平（看定价的坡度）。"""
    cols = ["broker", "tenor", "level", "n", "used", "low", "high"]
    a = _common(today)
    if a.empty:
        return pd.DataFrame(columns=cols)
    g = a.groupby(["broker", "tenor"])
    out = pd.DataFrame({"level": g.rel.median(), "n": g.size()}).reset_index()
    seg = a.groupby(["broker", "tenor", "seg"]).rel.agg(["median", "size"]).reset_index()
    seg = seg[seg["size"] >= SEG_MIN]
    last = a.groupby("tenor").seg.max()
    lo = seg[seg.seg == 0].set_index(["broker", "tenor"])["median"]
    hi = seg[seg.apply(lambda r: r.seg == last[r.tenor], axis=1)].set_index(["broker", "tenor"])["median"] if len(seg) else pd.Series(dtype=float)
    out["low"] = [lo.get((b, t)) for b, t in zip(out.broker, out.tenor)]
    out["high"] = [hi.get((b, t)) for b, t in zip(out.broker, out.tenor)]
    out["used"] = out.n >= LEVEL_MIN
    out.loc[~out.used, "level"] = 1.0
    return out[cols]


def adjusted(today: pd.DataFrame) -> pd.DataFrame:
    """_common 的结果再加两列：level（这家在这个期限、这个价位段的平时水平）和 adj = fee ÷ level。"""
    a = _common(today)
    if a.empty:
        return a.assign(level=np.nan, adj=np.nan)
    whole = a.groupby(["broker", "tenor"]).rel.transform("median")
    whole_n = a.groupby(["broker", "tenor"]).rel.transform("size")
    seg = a.groupby(["broker", "tenor", "seg"]).rel.transform("median")
    seg_n = a.groupby(["broker", "tenor", "seg"]).rel.transform("size")
    a["level"] = np.where(seg_n >= SEG_MIN, seg, np.where(whole_n >= LEVEL_MIN, whole, 1.0))
    a["adj"] = a.fee / a.level
    return a


def _tiers(df: pd.DataFrame) -> pd.Series:
    """一家券商一份报价里“按档报的票”：code → 这一档各期限的平值报价（元组）。一档不少于 TIER_MIN 只才算。"""
    a = _atm(df)
    if "floor" in a:
        a = a[~a.code.isin(a[a.floor].code)]            # 贴着保底价的票不算一档
    x = a.pivot_table(index="code", columns="tenor", values="fee")
    if x.empty:
        return pd.Series(dtype=object)
    vec = x.round(6).apply(lambda r: tuple(None if pd.isna(v) else v for v in r), axis=1)
    n = vec.map(vec.value_counts())
    return vec[n >= TIER_MIN]


def _jumps(t: pd.DataFrame, p: pd.DataFrame) -> pd.DataFrame:
    """同一家券商这份和上一份：平值 1 / 3 个月变动够大的行（code, tenor, fee, fee_p, chg）。两边都是保底价的不算。"""
    m = _atm(t)[["code", "tenor", "fee", "floor"]].merge(_atm(p)[["code", "tenor", "fee", "floor"]], on=["code", "tenor"], suffixes=("", "_p"))
    m = m[m.tenor.isin([1, 3]) & ~(m.floor & m.floor_p)]
    m["chg"] = m.fee / m.fee_p - 1
    return m[(m.chg.abs() >= JUMP_REL) & ((m.fee - m.fee_p).abs() >= JUMP_ABS)]


def near_month(today: pd.DataFrame) -> pd.DataFrame:
    """每家券商每只票：1 个月、3 个月平值折合波动率之比 r，这家当天的一般水平 base，以及 rel = r ÷ base。保底价不参与。"""
    cols = ["code", "broker", "fee1", "fee3", "iv1", "iv3", "r", "base", "rel"]
    a = _atm(today)
    a = a[~a.floor & a.tenor.isin([1, 3])] if "floor" in a else a[a.tenor.isin([1, 3])]
    if a.empty:
        return pd.DataFrame(columns=cols)
    x = a.pivot_table(index=["broker", "code"], columns="tenor", values="fee")
    if 1 not in x or 3 not in x:
        return pd.DataFrame(columns=cols)
    x = x.dropna(subset=[1, 3]).rename(columns={1: "fee1", 3: "fee3"}).reset_index()
    x["iv1"] = [atm_iv(f, 1) for f in x.fee1]
    x["iv3"] = [atm_iv(f, 3) for f in x.fee3]
    x = x.dropna(subset=["iv1", "iv3"])
    x["r"] = x.iv1 / x.iv3
    x["base"] = x.groupby("broker").r.transform("median")
    x["rel"] = x.r / x.base
    return x[cols]


def detect(today: pd.DataFrame, prev: dict[str, pd.DataFrame], rv: pd.DataFrame) -> list[dict]:
    """today：这一天所有券商的报价（已标保底价）；prev：券商 → 它上一份报价；rv：实际波动率。"""
    out: list[dict] = []
    names = today.drop_duplicates("code").set_index("code")[["name", "kind"]].to_dict("index")

    def add(code, typ, value, text, **detail):
        n = names.get(code) or {}
        out.append({"code": code, "name": n.get("name"), "kind": n.get("kind"), "type": typ, "label": TYPES[typ],
                    "value": None if value is None or (isinstance(value, float) and math.isnan(value)) else float(value),
                    "text": text, **detail})

    # 偏贵 / 偏便宜：3 个月优先，没有就 1 个月
    bp = best_price(today, rv)
    bp = bp[bp.tenor.isin([3, 1]) & bp.ratio.notna()]
    if len(bp):
        bp = bp.sort_values("tenor", ascending=False).drop_duplicates("code")
        for r in bp.itertuples():
            words = f"{r.tenor} 个月平值最低 {r.fee * 100:.2f}%（{r.broker}），折合波动率 {r.iv * 100:.0f}%，近 {RV_DAYS[r.tenor]} 天实际波动 {r.rv * 100:.0f}%"
            if r.ratio <= CHEAP:
                add(r.code, "cheap", r.ratio, words + f"，只有实际的 {r.ratio:.2f} 倍", tenor=int(r.tenor), broker=r.broker, fee=r.fee, iv=r.iv, rv=r.rv)
            elif r.ratio >= RICH:
                add(r.code, "rich", r.ratio, words + f"，是实际的 {r.ratio:.2f} 倍", tenor=int(r.tenor), broker=r.broker, fee=r.fee, iv=r.iv, rv=r.rv)

    # 和同一家券商上一份比
    for broker, p in prev.items():
        t = today[today.broker == broker]
        if t.empty or p.empty:
            continue
        pd_date = p.date.iloc[0]
        m = _jumps(t, p)
        for code, g in m.groupby("code"):
            r = g.loc[g.chg.abs().idxmax()]
            typ = "jump_up" if r.chg > 0 else "jump_down"
            add(code, typ, r.chg, f"{broker} {int(r.tenor)} 个月平值 {r.fee_p * 100:.2f}% → {r.fee * 100:.2f}%（{pd_date[5:]} → 这次）",
                tenor=int(r.tenor), broker=broker, fee=float(r.fee), fee_prev=float(r.fee_p), prev_date=pd_date)
        # 换档：上一份在一档、这一份在另一档（已经算涨价 / 降价的不重复）
        t_now, t_before = _tiers(t), _tiers(p)
        for code in sorted((set(t_now.index) & set(t_before.index)) - set(m.code)):
            a_, b_ = t_before[code], t_now[code]
            f0, f1 = next((v for v in a_ if v), None), next((v for v in b_ if v), None)
            if a_ == b_ or not f0 or not f1 or f0 == f1:
                continue
            add(code, "tier", f1 / f0 - 1, f"{broker} 把它从 {f0 * 100:.2f}% 那一档换到了 {f1 * 100:.2f}% 那一档（最短期限的平值报价，{pd_date[5:]} → 这次）",
                broker=broker, fee=float(f1), fee_prev=float(f0), prev_date=pd_date)
        now_codes, before = set(t.code), set(p.code)
        for code in sorted(before - now_codes):
            n = p[p.code == code].iloc[0]
            names.setdefault(code, {"name": n["name"], "kind": n["kind"]})
            add(code, "dropped", None, f"{broker} {pd_date[5:]} 还报价，这次没报", broker=broker, prev_date=pd_date)
        for code in sorted(now_codes - before):
            add(code, "new", None, f"{broker} 这次新报了价（{pd_date[5:]} 那份里没有）", broker=broker, prev_date=pd_date)

    # 券商分歧：扣掉各家平时的贵贱再比
    a = adjusted(today)
    if len(a):
        g = a.groupby(["code", "tenor"]).agg(hi=("adj", "max"), lo=("adj", "min"), rhi=("fee", "max"), rlo=("fee", "min"))
        g = g[(g.hi / g.lo >= SPLIT_RATIO) & (g.rhi - g.rlo >= SPLIT_ABS)].reset_index()
        g["ratio"] = g.hi / g.lo
        for code, x in g.groupby("code"):
            r = x.loc[x.ratio.idxmax()]
            sub = a[(a.code == code) & (a.tenor == r.tenor)].sort_values("fee")
            quotes = "，".join(f"{b} {f * 100:.2f}%" for b, f in zip(sub.broker, sub.fee))
            text = f"{int(r.tenor)} 个月平值：{quotes}。扣掉各家在这个价位平时的贵贱后，高的还是低的 {r.ratio:.2f} 倍"
            outlier = None
            if len(sub) >= 3:                       # 三家以上：谁离其他几家最远
                dev = [(abs(math.log(row.adj / sub[sub.broker != row.broker].adj.median())), row) for row in sub.itertuples()]
                _, o = max(dev, key=lambda t: t[0])
                rel = o.adj / sub[sub.broker != o.broker].adj.median() - 1
                outlier = o.broker
                text += f"；{o.broker} 偏得最多，比其他几家{'贵' if rel > 0 else '便宜'} {abs(rel) * 100:.0f}%"
            add(code, "split", r.ratio, text, tenor=int(r.tenor), hi=float(sub.fee.max()), lo=float(sub.fee.min()),
                hi_broker=sub.broker.iloc[-1], lo_broker=sub.broker.iloc[0], outlier=outlier,
                quotes=[{"broker": b, "fee": float(f)} for b, f in zip(sub.broker, sub.fee)])

    # 近月特别贵：同一家里 1 个月比 3 个月贵得反常
    nm = near_month(today)
    nm = nm[nm.rel >= NEAR_RATIO]
    if len(nm):
        for r in nm.sort_values("rel", ascending=False).drop_duplicates("code").itertuples():
            add(r.code, "near", r.rel, f"{r.broker} 1 个月平值 {r.fee1 * 100:.2f}%（折合波动率 {r.iv1 * 100:.0f}%），3 个月 {r.fee3 * 100:.2f}%（{r.iv3 * 100:.0f}%）："
                f"近月是远月的 {r.r:.2f} 倍，这家一般是 {r.base:.2f} 倍", broker=r.broker, near=float(r.r), base=float(r.base))

    # 报价自相矛盾：期限更长反而便宜，或行权价更高反而贵
    for broker, g in today.groupby("broker"):
        found: dict[str, list[str]] = {}
        cal = g.pivot_table(index=["code", "strike"], columns="tenor", values="fee")
        ten = sorted(cal.columns)
        for i in range(len(ten) - 1):
            bad = cal[cal[ten[i + 1]] < cal[ten[i]] - ODD_ABS]
            for (code, k), row in bad.iterrows():
                found.setdefault(code, []).append(f"{int(k)}% 行权价 {int(ten[i + 1])} 个月报 {row[ten[i + 1]] * 100:.2f}%，比 {int(ten[i])} 个月的 {row[ten[i]] * 100:.2f}% 还便宜")
        stk = g.pivot_table(index=["code", "tenor"], columns="strike", values="fee")
        ks = sorted(stk.columns)
        for i in range(len(ks) - 1):
            bad = stk[stk[ks[i + 1]] > stk[ks[i]] + ODD_ABS]
            for (code, t_), row in bad.iterrows():
                found.setdefault(code, []).append(f"{int(t_)} 个月 {int(ks[i + 1])}% 行权价报 {row[ks[i + 1]] * 100:.2f}%，比 {int(ks[i])}% 的 {row[ks[i]] * 100:.2f}% 还贵")
        for code, items in found.items():
            add(code, "odd", float(len(items)), f"{broker}：{items[0]}" + (f"（共 {len(items)} 处）" if len(items) > 1 else ""), broker=broker, count=len(items))

    order = list(TYPES)
    out.sort(key=lambda x: (order.index(x["type"]), -abs(math.log(x["value"])) if x["type"] in ("cheap", "rich", "split", "near") and x["value"]
                            else -abs(x["value"] or 0)))
    return out


# ---------------------------------------------------------------- 券商对比、行业
def broker_compare(today: pd.DataFrame) -> list[dict]:
    """每家券商一行：报了多少只、平时贵贱（按期限）、在几家都报的票里它最便宜的有多少只、按档报的票有多少只。"""
    lv = broker_levels(today)
    a = _atm(today)
    a = a[(a.tenor == 3) & ~a.floor] if "floor" in a else a[a.tenor == 3]
    a = a[a.groupby("code").broker.transform("nunique") >= 2]
    low = a.groupby("code").fee.transform("min")
    cheapest = a[(a.fee - low).abs() < 1e-9].groupby("broker").code.nunique() if len(a) else pd.Series(dtype=int)
    compared = a.groupby("broker").code.nunique() if len(a) else pd.Series(dtype=int)
    out = []
    for b, g in today.groupby("broker"):
        mine = lv[lv.broker == b]
        out.append({"broker": b, "codes": int(g.code.nunique()), "stocks": int(g[g.kind == "stock"].code.nunique()),
                    "etfs": int(g[g.kind == "etf"].code.nunique()),
                    "levels": [{"tenor": int(r.tenor), "level": float(r.level), "n": int(r.n), "used": bool(r.used),
                                "low": None if pd.isna(r.low) else float(r.low), "high": None if pd.isna(r.high) else float(r.high)}
                               for r in mine.sort_values("tenor").itertuples()],
                    "cheapest": int(cheapest.get(b, 0)), "compared": int(compared.get(b, 0)),
                    "tiered": int(len(_tiers(g)))})
    return out


def sector_moves(today: pd.DataFrame, prev: dict[str, pd.DataFrame], sectors: dict[str, str]) -> list[dict]:
    """每家券商和它上一份比，按行业汇总停报、涨价、降价。只列上一份里不少于 SECTOR_MIN 只的行业。"""
    out = []
    for broker, p in prev.items():
        t = today[today.broker == broker]
        if t.empty or p.empty:
            continue
        before, now = set(p.code), set(t.code)
        m = _jumps(t, p)
        up, down = set(m[m.chg > 0].code), set(m[m.chg < 0].code)
        sec = lambda c: sectors.get(c) or ("ETF" if p[p.code == c].kind.iloc[0] == "etf" else "未分类")   # noqa: E731
        by: dict[str, list[str]] = {}
        for c in before:
            by.setdefault(sec(c), []).append(c)
        kept_all = before & now
        overall = {"n": len(before), "dropped": len(before - now), "raised": len(up & kept_all), "cut": len(down & kept_all), "new": len(now - before)}
        o_drop = overall["dropped"] / max(1, len(before))
        o_up = overall["raised"] / max(1, len(kept_all))
        o_down = overall["cut"] / max(1, len(kept_all))
        rows = []
        for name, codes in by.items():
            if len(codes) < SECTOR_MIN:
                continue
            cs = set(codes)
            kept = cs & now
            d, u, dn = len(cs - now), len(up & kept), len(down & kept)
            dr, ur, dnr = d / len(cs), u / max(1, len(kept)), dn / max(1, len(kept))
            flags = [k for k, rate, base in (("dropped", dr, o_drop), ("raised", ur, o_up), ("cut", dnr, o_down))
                     if rate >= SECTOR_RATE and rate >= SECTOR_TIMES * base]
            rows.append({"sector": name, "n": len(cs), "dropped": d, "dropped_rate": dr, "raised": u, "raised_rate": ur,
                         "cut": dn, "cut_rate": dnr, "flags": flags})
        rows.sort(key=lambda r: (-len(r["flags"]), -r["dropped_rate"], -r["raised_rate"]))
        fl = lambda d: (d[(d.strike == ATM) & (d.tenor == 1) & (d.kind == "stock") & d.floor].fee.min() if "floor" in d else np.nan)   # noqa: E731
        f0, f1 = fl(p), fl(t)
        floor = {"prev": float(f0), "now": float(f1)} if pd.notna(f0) and pd.notna(f1) and abs(f1 - f0) > 1e-9 else None
        out.append({"broker": broker, "prev_date": p.date.iloc[0], "overall": {**overall, "dropped_rate": o_drop, "raised_rate": o_up, "cut_rate": o_down},
                    "floor": floor, "sectors": rows})
    return out


# ---------------------------------------------------------------- 统计
def ratio_hist(bp: pd.DataFrame, tenor: int = 3) -> list[dict]:
    """隐含 ÷ 实际 的分布（个股，平值，非保底价）：每 0.1 一档。"""
    x = bp[(bp.tenor == tenor) & bp.ratio.notna()].ratio.clip(0.3, 3.0)
    if x.empty:
        return []
    edges = np.round(np.arange(0.3, 3.01, 0.1), 2)
    counts, _ = np.histogram(x, bins=np.append(edges, 3.11))
    return [{"lo": float(e), "n": int(c)} for e, c in zip(edges, counts)]


def level_trend(quotes: pd.DataFrame) -> list[dict]:
    """每一天每家券商：个股平值 1 个月和 3 个月期权费的中位数（看整体贵贱的走势）。"""
    a = quotes[(quotes.strike == ATM) & (quotes.kind == "stock") & quotes.tenor.isin([1, 3])]
    if a.empty:
        return []
    g = a.groupby(["date", "broker", "tenor"]).fee.median().unstack("tenor")
    return [{"date": d, "broker": b, "m1": _f(r.get(1)), "m3": _f(r.get(3))} for (d, b), r in g.iterrows()]


def _f(v):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 6)

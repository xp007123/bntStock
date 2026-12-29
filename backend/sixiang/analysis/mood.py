"""今天的情绪：收盘后的复盘，四个角度——短线情绪、板块、钱和恐慌、风格。只描述，不当信号。

口径（2026-12-01 离线验证后定，见《产品与架构说明》同日补充）：
- 范围：不含北交所、ST、上市不满 45 天的新股。涨停幅度：创业板、科创板 20%，其余 10%。
- 炸板 = 当天最高价到过涨停价、收盘没封住（用的是日线自带的最高价，不是盘中过程）。
- 赚钱效应 = 三项在自己过去 250 个交易日里的位置取平均：昨天涨停的票今天平均涨跌、晋级率、涨停家数。
- 亏钱效应 = 同样三项：跌停家数、大面率（昨天涨停今天跌超 5% 的比例）、炸板率。跌停数是 250 天里最多的那天直接算 100。
- 状态只看当天这两个数：亢奋（赚多亏少）、分歧（都多）、退潮（赚少亏多）、冰点（退潮里最极端）、冷清（都少）、平常。
- 板块：同花顺概念讲题材（去掉不是题材的标签，涨停的票大多重合的概念并成一条），申万二级讲行业。归属用最新一天的。
- 钱和恐慌：成交额比前 20 天平均、融资余额 5 日变化、沪深 300 期货贴水、隔夜美国 VIX。后三样来自跨资产数据，没有就不显示。
  美国的数和融资余额第二天早上才到，只取日期严格早于当天的值。
全市场每个行情版本算一次（几秒），放在内存里。
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass

import numpy as np
import pandas as pd

RANK = 250            # 位置：和过去多少个交易日比
HISTORY = 750         # “这种状态之后第二天”用多少天的历史
STRIP = 30
MONEY_SINCE = "2007-01-01"   # “钱多不多”的位置和 2007 年以来的每一天比（DR007 从 2015 年才有）
NEW_DAYS = 45
HI, LO = 60, 40
STATES = {"hot": "亢奋", "split": "分歧", "ebb": "退潮", "ice": "冰点", "quiet": "冷清", "normal": "平常"}

# 不是题材的概念标签：交易属性、指数成份、地域、所有制、业绩预告等
NOISE = {"融资融券", "转融券标的", "深股通", "沪股通", "国企改革", "地方国企改革", "央企国企改革", "专精特新", "一带一路", "西部大开发",
         "粤港澳大湾区", "海峡两岸", "京津冀一体化", "雄安新区", "乡村振兴", "新型城镇化", "共同富裕示范区", "基金重仓", "高股息精选",
         "ST板块", "摘帽", "举牌", "证金持股", "军民融合", "PPP概念"}
NOISE_RE = re.compile("同花顺|富时罗素|MSCI|标普|预增|预减|预亏|扭亏|次新|样本股|成份股|央视|自贸区|经济区")
MIN_CONCEPT, MIN_SW2 = 8, 5
UMBRELLA = 0.08


def is_theme(tag: str) -> bool:
    return bool(tag) and tag not in NOISE and not NOISE_RE.search(tag)


def limit_ratio(code: pd.Series) -> np.ndarray:
    return np.where(code.str.startswith(("sh68", "sz30")), 0.2, 0.1)


@dataclass(frozen=True)
class Mood:
    version: str
    days: pd.DataFrame          # 每个交易日一行：各项指标、赚钱 / 亏钱效应、状态
    detail: pd.DataFrame        # 最近 STRIP+10 个交易日每只票一行：code,date,r,zt,fall,streak（回看某一天的梯队和题材用）
    info: pd.DataFrame          # 每只票：code,name,sector
    boards: pd.DataFrame | None
    cross: pd.DataFrame | None
    indices: dict[str, pd.Series]
    concepts: pd.DataFrame | None = None      # 日期 × 概念：同花顺概念指数收盘


def prepare(daily: pd.DataFrame) -> pd.DataFrame:
    """小表用（测试、单日）：daily 列 code,date,high,close,prev_close,amount,name,first_date,sector。返回加好标记、按 code,date 排序的表。

    全市场多年的数据不走这里（太占内存），走 load() 里的 FLAG_SQL：同一套认法写在 SQL 里，有测试对着这两处。
    """
    d = daily[~daily.code.str.startswith("bj")].sort_values(["code", "date"]).reset_index(drop=True)
    ratio = limit_ratio(d.code)
    up = np.round(d.prev_close * (1 + ratio) + 1e-9, 2); down = np.round(d.prev_close * (1 - ratio) + 1e-9, 2)
    d["r"] = d.close / d.prev_close - 1
    d["zt"] = d.close >= up - 0.001
    d["touch"] = d.high >= up - 0.001
    d["fall"] = d.close <= down + 0.001
    d["ok"] = ~d.name.fillna("").str.upper().str.contains("ST|退") & ((d.date - d.first_date).dt.days > NEW_DAYS)
    return chain(d)


def chain(d: pd.DataFrame) -> pd.DataFrame:
    """在已经按 code,date 排好、带 zt 的表上加：连板数 streak、昨天是不是涨停 yz。"""
    code = d.code.cat.codes if isinstance(d.code.dtype, pd.CategoricalDtype) else pd.Series(pd.factorize(d.code)[0], index=d.index)
    first = code != code.shift()
    block = ((~d.zt) | first).cumsum()
    d["streak"] = d.zt.groupby(block).cumsum().astype("int16")
    d["yz"] = d.zt.shift(fill_value=False) & ~first
    return d


# 和 prepare() 同一套认法，写成 SQL：只取回算指标要用的几列，不把名称、价格这些搬进内存
FLAG_SQL = f"""
    WITH x AS (SELECT d.code, d.date, d.high, d.close, d.prev_close, d.name, s.first_date,
                      CASE WHEN d.code LIKE 'sh68%' OR d.code LIKE 'sz30%' THEN 0.2 ELSE 0.1 END AS k
               FROM daily d JOIN securities s ON s.code = d.code
               WHERE d.date >= ? AND d.prev_close > 0 AND d.volume > 0 AND d.code NOT LIKE 'bj%')
    SELECT code, date, CAST(close / prev_close - 1 AS FLOAT) AS r,
           close >= round(prev_close * (1 + k) + 1e-9, 2) - 0.001 AS zt,
           high >= round(prev_close * (1 + k) + 1e-9, 2) - 0.001 AS touch,
           close <= round(prev_close * (1 - k) + 1e-9, 2) + 0.001 AS fall,
           NOT (upper(coalesce(name, '')) LIKE '%ST%' OR coalesce(name, '') LIKE '%退%') AND date_diff('day', first_date, date) > {NEW_DAYS} AS ok
    FROM x ORDER BY code, date"""


def metrics(d: pd.DataFrame, amount: pd.Series | None = None) -> pd.DataFrame:
    x = d[d.ok]
    g = x.groupby("date")
    m = pd.DataFrame({"zt": g.zt.sum(), "fall": g.fall.sum(), "touch": g.touch.sum(), "height": g.streak.max(), "chain": (x.streak >= 2).groupby(x.date).sum(),
                      "n": g.r.size(), "up": (x.r > 0).groupby(x.date).sum(), "median": g.r.median()})
    y = x[x.yz]
    gy = y.groupby("date")
    m["relay"] = gy.r.mean()                                   # 昨天涨停的，今天平均涨跌
    m["promo"] = gy.zt.mean()                                  # 晋级率
    m["burn"] = (y.r <= -0.05).groupby(y.date).mean()          # 大面率
    m["bomb"] = (m.touch - m.zt) / m.touch.clip(lower=1)       # 炸板率
    m["amount"] = amount.reindex(m.index) if amount is not None else d.groupby("date").amount.sum()
    m[["relay", "promo", "burn"]] = m[["relay", "promo", "burn"]].fillna(0)
    rk = lambda s: s.rolling(RANK, min_periods=RANK // 2).rank(pct=True) * 100       # noqa: E731
    m["earn"] = pd.concat([rk(m.relay), rk(m.promo), rk(m.zt)], axis=1).mean(axis=1)
    lose = pd.concat([rk(m.fall), rk(m.burn), rk(m.bomb)], axis=1).mean(axis=1)
    worst = (m.fall >= m.fall.rolling(RANK, min_periods=RANK // 2).max()) & (m.fall > m.zt)
    m["lose"] = lose.where(~worst, 100.0)
    m["state"] = [state(e, lo) for e, lo in zip(m.earn, m.lose)]
    return m


def state(earn: float, lose: float) -> str | None:
    if not (np.isfinite(earn) and np.isfinite(lose)):
        return None
    if lose >= 85 and earn < 25:
        return "ice"
    if earn >= HI and lose < LO:
        return "hot"
    if earn >= HI and lose >= HI:
        return "split"
    if earn < LO and lose >= HI:
        return "ebb"
    if earn < LO and lose < LO:
        return "quiet"
    return "normal"


_lock = threading.Lock()
_cached: Mood | None = None


def load(store) -> Mood:
    global _cached
    snap, cur = store._current()
    with _lock:
        key = str(snap.path)                     # 带上目录：不同行情库即使版本号相同也不串
        if _cached is not None and _cached.version == key:
            return _cached
        start = snap.calendar[-(HISTORY + RANK + 2):][0].date()
        # 全市场一千个交易日：标记在 SQL 里打好，代码列用字典编码，内存里只有几列数字
        d = cur.execute(FLAG_SQL, [start]).fetch_arrow_table().to_pandas(strings_to_categorical=True)
        d["date"] = pd.to_datetime(d["date"])
        d = chain(d)
        amt = cur.execute("SELECT date, sum(amount) AS a FROM daily WHERE date >= ? AND volume > 0 AND code NOT LIKE 'bj%' GROUP BY 1", [start]).df()
        m = metrics(d, pd.Series(amt.a.values, index=pd.to_datetime(amt.date)))
        keep = m.index[-(STRIP + 10):][0]
        detail = d[d.ok & (d.date >= keep)][["code", "date", "r", "zt", "fall", "streak"]].astype({"code": str}).reset_index(drop=True)
        info = cur.execute("SELECT code, name, sector_l1 AS sector FROM securities").df()
        del d
        read = lambda name: pd.read_parquet(snap.path / name) if (snap.path / name).exists() else None      # noqa: E731
        idx = {}
        for code in ("sh000300", "sh000852"):
            try:
                x = cur.execute("SELECT date, close FROM indices WHERE code = ? ORDER BY date", [code]).df()
            except Exception:      # noqa: BLE001 —— 这个行情库没有指数表：风格那一行不显示
                continue
            if len(x):
                idx[code] = pd.Series(x.close.values, index=pd.to_datetime(x.date))
        con = read("concepts.parquet")
        if con is not None:
            con = con.assign(date=pd.to_datetime(con["date"])).drop_duplicates(["date", "name"]).pivot(index="date", columns="name", values="close").sort_index()
        _cached = Mood(key, m, detail, info, read("boards.parquet"), read("cross.parquet"), idx, con)
        return _cached


# ---------------------------------------------------------------- 板块

def themes(last: pd.DataFrame, recent: pd.DataFrame, boards: pd.DataFrame | None, rates: pd.Series | None = None, top: int = 3) -> dict | None:
    """今天涨停集中在哪。有板块归属时讲概念和申万二级；没有就退回日线里的申万一级。"""
    if boards is None:
        g = last.dropna(subset=["sector"]).groupby("sector").agg(n=("r", "size"), zt=("zt", "sum"), median=("r", "median"))
        g = g[g.n >= MIN_SW2]
        if g.empty:
            return None
        return {"level": "申万一级", "concepts": [], "industries": _rank(g, top + 1), "breadth": float((g["median"] > 0).mean()), "groups": int(len(g)),
                "best": _rank(g.sort_values("median", ascending=False), 3, by_zt=False), "worst": _rank(g.sort_values("median"), 3, by_zt=False)}
    x = last.merge(boards, on="code", how="left")
    g = x.dropna(subset=["sw2"]).groupby("sw2").agg(n=("r", "size"), zt=("zt", "sum"), median=("r", "median"))
    g = g[g.n >= MIN_SW2]
    c = x.assign(concept=x.concepts.fillna("").str.split(",")).explode("concept")
    c["concept"] = c.concept.str.strip()
    c = c[c.concept.map(is_theme)]
    cg = c.groupby("concept").agg(n=("r", "size"), zt=("zt", "sum"), median=("r", "median"))
    rate = float(last.zt.mean()) if len(last) else 0.0          # 全市场今天涨停的比例：概念里超出这个比例多少，才算“集中”
    cg["excess"] = (cg.zt - cg.n * rate) / np.sqrt((cg.n * rate * (1 - rate)).clip(lower=1e-9))
    # 成员超过全市场 8% 的大而全概念（机器人、人工智能这类）不当主线；其余要比全市场明显集中（至少 3 只涨停），再按涨停只数排
    cg = cg[(cg.n >= MIN_CONCEPT) & (cg.n <= UMBRELLA * len(last)) & (cg.zt >= 3) & (cg.excess >= 2)].sort_values(["zt", "excess"], ascending=False)
    members = c[c.zt].groupby("concept").code.agg(set)
    picked, covered = [], set()
    for name, row in cg.iterrows():
        mine = members.get(name, set())
        host = next((p for p in picked if len(mine & p["_set"]) >= 0.6 * len(mine)), None)
        if host:                                                # 涨停的票大多和前面某个概念是同一批：并进去
            if len(host["also"]) < 3:
                host["also"].append(name)
            continue
        if len(picked) >= top:
            continue
        picked.append({"name": name, "zt": int(row.zt), "n": int(row.n), "median": float(row["median"]), "also": [], "_set": mine,
                       "days": _streak(name, recent, boards, rates)})
        covered |= mine
    total = int(last.zt.sum())
    concepts = [{k: v for k, v in p.items() if k != "_set"} for p in picked]
    return {"level": "申万二级", "concepts": concepts, "covered": (len(covered) / total) if total else None,
            "industries": _rank(g, top + 1), "breadth": float((g["median"] > 0).mean()) if len(g) else None, "groups": int(len(g)),
            "best": _rank(g.sort_values("median", ascending=False), 3, by_zt=False), "worst": _rank(g.sort_values("median"), 3, by_zt=False)}


def ran(con: pd.DataFrame | None, name: str, day: pd.Timestamp) -> dict:
    """这个题材的指数：当天涨跌、近 20 个交易日涨跌。只陈述，不下结论——离线验证里“题材已经涨很多”对后面没有稳定的指示作用。"""
    none = {"pct": None, "pct20": None}
    if con is None or name not in con or day not in con.index:
        return none
    s = con[name].loc[:day]
    if pd.isna(s.iloc[-1]):
        return none
    back = lambda k: float(s.iloc[-1] / s.iloc[-1 - k] - 1) if len(s) > k and pd.notna(s.iloc[-1 - k]) else None      # noqa: E731
    return {"pct": back(1), "pct20": back(20)}


def _rank(g: pd.DataFrame, k: int, by_zt: bool = True) -> list[dict]:
    if by_zt:
        g = g[g.zt >= 1].sort_values(["zt", "median"], ascending=False)
    return [{"name": name, "zt": int(r.zt), "n": int(r.n), "median": float(r["median"])} for name, r in g.head(k).iterrows()]


def _streak(concept: str, recent: pd.DataFrame, boards: pd.DataFrame, rates: pd.Series | None) -> int:
    """这个题材连续几天涨停扎堆（至少 3 只，且是按全市场比例该有的 2.5 倍以上）。用今天的归属往回看，最多 10 天。"""
    has = set(boards[boards.concepts.fillna("").map(lambda s: concept in [t.strip() for t in s.split(",")])].code)
    mine = recent[recent.code.isin(has)].groupby("date").zt.agg(["sum", "size"]).sort_index()
    n = 0
    for day, row in mine.iloc[::-1].iterrows():
        expect = row["size"] * float(rates.get(day, 0.0)) if rates is not None else 0.0
        if row["sum"] < 3 or row["sum"] < 2.5 * expect:
            break
        n += 1
    return max(n, 1)


# ---------------------------------------------------------------- 钱、恐慌、风格

def _before(s: pd.Series, day: pd.Timestamp) -> pd.Series:
    return s.dropna()[lambda x: x.index < day]


def _pos(s: pd.Series, value: float) -> float | None:
    tail = s.dropna().tail(RANK)
    return float((tail <= value).mean()) if len(tail) >= RANK // 2 else None


def angles(mood: Mood, day: pd.Timestamp | None = None) -> dict:
    """某一天收盘时能知道的几样：量能、风格、融资、期货贴水、隔夜 VIX。day 不给就是最新一天。"""
    day = mood.days.index[-1] if day is None else day
    m = mood.days.loc[:day]
    out: dict = {}
    base = m.amount.iloc[-21:-1].mean()
    if base > 0:
        v = float(m.amount.iloc[-1] / base - 1)
        out["volume"] = {"amount": float(m.amount.iloc[-1]), "vs20": v, "pos": _pos(m.amount / m.amount.rolling(20).mean().shift(1) - 1, v)}
    big, small = mood.indices.get("sh000300"), mood.indices.get("sh000852")
    if big is not None and small is not None and day in big.index and day in small.index:
        b, s = big[:day], small[:day]
        if len(b) > 6 and len(s) > 6:
            out["style"] = {"today": float((s.iloc[-1] / s.iloc[-2]) - (b.iloc[-1] / b.iloc[-2])), "week": float((s.iloc[-1] / s.iloc[-6]) - (b.iloc[-1] / b.iloc[-6]))}
    x = mood.cross
    if x is not None:
        x = x.set_index(pd.to_datetime(x["date"])).drop(columns="date")
        if "MARGIN" in x and len(_before(x.MARGIN, day)) > 6:
            s = _before(x.MARGIN, day)
            out["margin"] = {"balance": float(s.iloc[-1]), "chg5": float(s.iloc[-1] / s.iloc[-6] - 1)}
        if "IF" in x and big is not None and day in x.index and pd.notna(x.IF.get(day)) and day in big.index:
            basis = (x.IF / big.reindex(x.index) - 1).dropna()
            out["basis"] = {"value": float(basis[day]), "pos": _pos(basis[:day], float(basis[day]))}
        if "VIX" in x and len(_before(x.VIX, day)) >= 2:
            s = _before(x.VIX, day)
            out["vix"] = {"value": float(s.iloc[-1]), "chg": float(s.iloc[-1] / s.iloc[-2] - 1), "pos": _pos(s, float(s.iloc[-1]))}
    return out


# ---------------------------------------------------------------- 大白话（规则生成，不经过模型）

SAY = {"hot": "赚钱的地方多，亏钱的人少", "split": "赚钱的地方很赚，亏钱的人也不少", "ebb": "赚钱难，亏钱的人多", "ice": "到处在亏，几乎没有赚钱的地方",
       "quiet": "赚的亏的都不多，没什么人玩", "normal": "不冷不热", None: "数据还不够，暂时分不出状态"}


def breadth_text(v: float | None) -> str:
    return "" if v is None else "普涨" if v >= 0.8 else "多数行业在涨" if v >= 0.6 else "涨跌各半，各走各的" if v > 0.4 else "多数行业在跌" if v > 0.2 else "普跌"


def _tilt(v: float, full: float) -> float:
    return float(max(-1.0, min(1.0, v / full)))


def angle_lines(a: dict, when: str = "今天") -> list[dict]:
    """每一行：label / say（一句话）/ detail（完整说明）给人读；value（短数值）、pos（在历史里的位置 0–1）、
    tilt（偏向 −1…1，0 是中间）、ends（两头各代表什么）给页面画图。"""
    lines = []
    if v := a.get("volume"):
        word = "明显放量" if v["vs20"] >= 0.2 else "放量" if v["vs20"] >= 0.08 else "明显缩量" if v["vs20"] <= -0.2 else "缩量" if v["vs20"] <= -0.08 else "量能和前些天差不多"
        lines.append({"key": "volume", "label": "量能", "say": word, "detail": f"成交 {v['amount'] / 1e8:,.0f} 亿，比前 20 天平均{'多' if v['vs20'] >= 0 else '少'} {abs(v['vs20']) * 100:.0f}%",
                      "value": f"{v['amount'] / 1e12:.2f} 万亿", "tilt": _tilt(v["vs20"], 0.4), "ends": ["缩量", "放量"]})
    if v := a.get("margin"):
        word = "杠杆资金在加仓" if v["chg5"] >= 0.01 else "杠杆资金在撤" if v["chg5"] <= -0.01 else "杠杆资金没怎么动"
        lines.append({"key": "margin", "label": "融资", "say": word, "detail": f"融资余额 {v['balance']:,.0f} 亿，5 个交易日{'增' if v['chg5'] >= 0 else '减'} {abs(v['chg5']) * 100:.1f}%（截至上一个交易日）",
                      "value": f"5 日 {v['chg5'] * 100:+.1f}%", "tilt": _tilt(v["chg5"], 0.05), "ends": ["在撤", "在加"]})
    if v := a.get("basis"):
        p = v.get("pos")
        word = "对冲的人比平时急" if p is not None and p <= 0.2 else "对冲的人比平时松" if p is not None and p >= 0.8 else "对冲情绪平常"
        lines.append({"key": "basis", "label": "A 股自己的恐慌", "say": word,
                      "detail": f"沪深 300 期货比现货{'低' if v['value'] < 0 else '高'} {abs(v['value']) * 100:.2f}%" + (f"，比过去一年 {p * 100:.0f}% 的日子高" if p is not None else "") + "（分红季天然偏低）",
                      "value": f"{v['value'] * 100:+.2f}%", "pos": None if p is None else 1 - p, "ends": ["松", "急"]})
    if v := a.get("vix"):
        lines.append({"key": "vix", "label": "外面的恐慌（参考）", "say": "美股恐慌指数偏高" if v["value"] >= 25 else "美股恐慌指数偏低" if v["value"] < 15 else "美股恐慌指数平常",
                      "detail": f"隔夜 VIX {v['value']:.1f}，{'升' if v['chg'] >= 0 else '降'} {abs(v['chg']) * 100:.0f}%。它和 A 股短线情绪的关系历来不强",
                      "value": f"VIX {v['value']:.1f}", "pos": v.get("pos"), "ends": ["平静", "恐慌"]})
    if v := a.get("style"):
        word = f"{when}小票更强" if v["today"] >= 0.003 else f"{when}大票更强" if v["today"] <= -0.003 else f"{when}大票小票差不多"
        lines.append({"key": "style", "label": "风格", "say": word,
                      "detail": f"中证 1000 比沪深 300 {when}{'多' if v['today'] >= 0 else '少'}涨 {abs(v['today']) * 100:.2f} 个百分点，近 5 天{'多' if v['week'] >= 0 else '少'} {abs(v['week']) * 100:.1f} 个",
                      "value": f"{v['today'] * 100:+.2f} 个点", "tilt": _tilt(v["today"], 0.03), "ends": ["大票强", "小票强"]})
    return lines


# ---------------------------------------------------------------- 钱多不多（慢变量：一年半载才变，和短线情绪不是一回事）

def _upto(x: pd.DataFrame, key: str, day: pd.Timestamp) -> pd.Series:
    """某一列在这一天（含）之前的值。中债收益率、DR007、股息率当天就有，不用往前错一天。"""
    return x[key].dropna()[lambda v: (v.index <= day) & (v.index >= MONEY_SINCE)] if key in x else pd.Series(dtype=float)


def _where(s: pd.Series) -> float | None:
    return float((s <= s.iloc[-1]).mean()) if len(s) >= 250 else None


def money(mood: Mood, day: pd.Timestamp | None = None) -> dict:
    """股债性价比、银行间的钱、信用利差、长短端：现在的值，以及在 2007 年以来（DR007 是 2015 年以来）的位置。缺哪样就不给哪样。"""
    if mood.cross is None:
        return {}
    day = mood.days.index[-1] if day is None else day
    x = mood.cross.set_index(pd.to_datetime(mood.cross["date"])).drop(columns="date").sort_index()
    out: dict = {}
    dy, bond = _upto(x, "DY300", day), _upto(x, "CN10Y", day)
    if len(dy) and len(bond):
        gap = (dy - bond.reindex(dy.index, method="ffill")).dropna()
        if len(gap) and (day - gap.index[-1]).days <= 7:
            out["equity"] = {"dy": float(dy.iloc[-1]), "bond": float(bond.iloc[-1]), "gap": float(gap.iloc[-1]), "pos": _where(gap)}
    dr = _upto(x, "DR007", day).rolling(20).mean().dropna()
    if len(dr) and (day - dr.index[-1]).days <= 7:
        out["liquidity"] = {"dr007": float(dr.iloc[-1]), "pos": _where(dr)}
    aaa, one = _upto(x, "AAA1Y", day), _upto(x, "CN1Y", day)
    if len(aaa) and len(one):
        sp = (aaa - one.reindex(aaa.index, method="ffill")).dropna()
        if len(sp) and (day - sp.index[-1]).days <= 7:
            out["credit"] = {"spread": float(sp.iloc[-1]), "pos": _where(sp)}
    if len(bond) and len(one):
        term = (bond - one.reindex(bond.index, method="ffill")).dropna()
        if len(term) and (day - term.index[-1]).days <= 7:
            out["term"] = {"spread": float(term.iloc[-1]), "pos": _where(term), "chg60": float(bond.iloc[-1] - bond.iloc[-61]) if len(bond) > 61 else None}
    return out


def _pct(p: float | None) -> str:
    if p is None:
        return ""
    return f"，比 {p * 100:.0f}% 的日子高" if p >= 0.5 else f"，比 {(1 - p) * 100:.0f}% 的日子低"


def money_lines(mo: dict) -> tuple[str | None, list[dict]]:
    """一句话 + 几行。门槛：位置 ≥ 80% 算高，≤ 20% 算低。"""
    lines, word = [], None
    if v := mo.get("liquidity"):
        p = v["pos"]
        say = "银行间的钱很松" if p is not None and p <= 0.2 else "银行间的钱偏紧" if p is not None and p >= 0.8 else "银行间的钱不松不紧"
        word = "钱松" if p is not None and p <= 0.2 else "钱紧" if p is not None and p >= 0.8 else "钱不松不紧"
        lines.append({"key": "liquidity", "label": "银行间的钱", "say": say, "detail": f"DR007（银行之间借 7 天钱的利率）近 20 天平均 {v['dr007']:.2f}%{_pct(p)}（2015 年以来）",
                      "value": f"{v['dr007']:.2f}%", "pos": None if p is None else 1 - p, "ends": ["紧", "松"]})
    if v := mo.get("equity"):
        p = v["pos"]
        say = "拿股票比拿国债划算得多" if p is not None and p >= 0.8 else "拿股票不比拿国债划算" if p is not None and p <= 0.2 else "股票和国债差不多划算"
        lines.append({"key": "equity", "label": "股票和国债比", "say": say,
                      "detail": f"沪深 300 的股息率 {v['dy']:.2f}%，10 年国债 {v['bond']:.2f}%，差 {v['gap']:+.2f} 个百分点{_pct(p)}（2007 年以来）。利率一路走低，这几年一直偏高",
                      "value": f"{v['gap']:+.2f} 个点", "pos": p, "ends": ["国债划算", "股票划算"]})
    if v := mo.get("credit"):
        p = v["pos"]
        say = "债市对企业违约很不担心" if p is not None and p <= 0.2 else "债市对企业违约比较担心" if p is not None and p >= 0.8 else "债市对企业违约不算担心"
        lines.append({"key": "credit", "label": "信用利差", "say": say, "detail": f"AAA 企业 1 年期票据比 1 年国债多 {v['spread'] * 100:.0f} 个基点{_pct(p)}（2007 年以来）",
                      "value": f"{v['spread']:.2f} 个点", "pos": p, "ends": ["不担心", "担心"]})
    if v := mo.get("term"):
        p = v["pos"]
        say = "债市对经济预期平淡" if p is not None and p <= 0.2 else "债市预期经济在变好" if p is not None and p >= 0.8 else "长短期利率差距正常"
        chg = v.get("chg60")
        lines.append({"key": "term", "label": "长短端", "say": say,
                      "detail": f"10 年国债比 1 年多 {v['spread'] * 100:.0f} 个基点{_pct(p)}" + (f"；10 年国债近 3 个月{'涨' if chg >= 0 else '跌'}了 {abs(chg) * 100:.0f} 个基点" if chg is not None else ""),
                      "value": f"{v['spread']:.2f} 个点", "pos": p, "ends": ["预期平淡", "预期变好"]})
    return word, lines


# 每句结论对应冷热几档和一个短答案（页面上一问一答用）：−2 很冷 … 0 平常 … 2 很热。直接按那句话定，颜色和文字不会打架，老快照也能补上。风格没有冷热，不在里面。
GRADE = {"明显放量": (2, "明显变多"), "放量": (1, "变多"), "量能和前些天差不多": (0, "差不多"), "缩量": (-1, "变少"), "明显缩量": (-2, "明显变少"),
         "杠杆资金在加仓": (1, "在加仓"), "杠杆资金没怎么动": (0, "没怎么动"), "杠杆资金在撤": (-1, "在撤"),
         "对冲的人比平时松": (1, "比平时放心"), "对冲情绪平常": (0, "和平时一样"), "对冲的人比平时急": (-1, "比平时怕"),
         "美股恐慌指数偏低": (1, "不怎么怕"), "美股恐慌指数平常": (0, "平常"), "美股恐慌指数偏高": (-1, "比较怕"),
         "银行间的钱很松": (1, "很松"), "银行间的钱不松不紧": (0, "不松不紧"), "银行间的钱偏紧": (-1, "偏紧"),
         "拿股票比拿国债划算得多": (1, "划算得多"), "股票和国债差不多划算": (0, "差不多"), "拿股票不比拿国债划算": (-1, "不划算"),
         "债市对企业违约很不担心": (1, "很放心"), "债市对企业违约不算担心": (0, "还好"), "债市对企业违约比较担心": (-1, "比较担心"),
         "债市预期经济在变好": (1, "看好"), "长短期利率差距正常": (0, "一般"), "债市对经济预期平淡": (-1, "不太看好")}


def graded(lines: list[dict]) -> list[dict]:
    return [{**a, **dict(zip(("grade", "short"), GRADE.get(a["say"], (None, None))))} for a in lines]


def gist(angles_: list[dict], money_: list[dict]) -> dict:
    """两句话：今天参与的钱多了还是少了、怕不怕；大环境的钱松不松。只归纳下面几格，不加新判断。"""
    g = {a["key"]: a["grade"] for a in graded(angles_) + graded(money_) if a["grade"] is not None}
    now = slow = None
    v, m = g.get("volume"), g.get("margin")
    if v is not None:
        m = m or 0
        now = ("成交和杠杆资金方向不一" if v * m < 0 else "参与的钱在变少" if v + m <= -2 else "参与的钱在变多" if v + m >= 2
               else "成交比前些天少了一些" if v < 0 else "成交比前些天多了一些" if v > 0
               else "成交没怎么变，杠杆资金在撤" if m < 0 else "成交没怎么变，杠杆资金在加" if m > 0 else "参与的钱和前些天差不多")
        if "basis" in g:
            now += {-1: "，怕跌的人比平时多", 0: "，没有明显的恐慌", 1: "，也不太有人怕跌" if v + m <= 0 else "，没什么人怕跌"}[g["basis"]]
    if "liquidity" in g:
        slow = {1: "大环境的钱很松", 0: "大环境的钱不松不紧", -1: "大环境的钱偏紧"}[g["liquidity"]]
        if "equity" in g:
            slow += {1: "，拿股票比拿国债划算", 0: "，股票和国债差不多划算", -1: "，拿股票不比拿国债划算"}[g["equity"]]
    return {"now": now, "slow": slow}


# ---------------------------------------------------------------- 快照：每天收盘后的复盘原样存下来，回看读它

def snap_dir(store) -> "os.PathLike":
    from pathlib import Path
    return Path(store.market_dir).parent / "mood"


def save(store, result: dict) -> None:
    """只存最新那天的；同一天可以覆盖（附属数据补齐后再存一次），过了这一天就不再动。"""
    d = snap_dir(store)
    d.mkdir(parents=True, exist_ok=True)
    keep = {k: v for k, v in result.items() if k not in ("strip", "latest", "is_latest", "available", "frozen")}
    tmp = d / f".{result['date']}.json.tmp"
    tmp.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / f"{result['date']}.json")


def saved(store, date: str) -> dict | None:
    f = snap_dir(store) / f"{date}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def saved_dates(store) -> list[str]:
    d = snap_dir(store)
    return sorted(f.stem for f in d.glob("????-??-??.json")) if d.exists() else []


def save_latest(store) -> str:
    r = today(store)
    save(store, r)
    return r["date"]


def _strip(f: pd.DataFrame) -> list[dict]:
    return [{"date": d.strftime("%Y-%m-%d"), "state": s, "earn": None if pd.isna(e) else round(float(e)), "lose": None if pd.isna(lo) else round(float(lo)), "zt": int(z), "dt": int(t)}
            for d, s, e, lo, z, t in zip(f.index[-STRIP:], f.state[-STRIP:], f.earn[-STRIP:], f.lose[-STRIP:], f.zt[-STRIP:], f.fall[-STRIP:])]


class NoSuchDay(KeyError):
    pass


def today(store, date: str | None = None) -> dict:
    """某一天收盘后的复盘。date 不给就是最新一天；只能回看最近 STRIP 个交易日。

    回看用的是现在这份数据算的：板块归属是最新的（不是当天的），所以很早以前的题材可能和当时看到的略有出入。
    """
    mood = load(store)
    full = mood.days
    latest = full.index[-1]
    day = latest if not date else pd.Timestamp(date)
    strip_days = [d.strftime("%Y-%m-%d") for d in full.index[-STRIP:]]
    available = sorted(set(saved_dates(store)) | set(strip_days))
    if day != latest:
        snap = saved(store, day.strftime("%Y-%m-%d"))
        if snap is not None:                       # 当时存下来的原样（当时写的“今天”改成“当天”）
            then = lambda t: t.replace("今天", "当天") if isinstance(t, str) else t      # noqa: E731
            snap = {**snap, "summary": then(snap["summary"]), "angles": [{**a, "say": then(a["say"]), "detail": then(a["detail"])} for a in snap.get("angles", [])]}
            snap |= {"gist": gist(snap["angles"], snap.get("money") or []), "angles": graded(snap["angles"]), "money": graded(snap.get("money") or [])}
            return {**snap, "latest": latest.strftime("%Y-%m-%d"), "is_latest": False, "frozen": True,
                    "available": available, "strip": _strip(full)}
    if day not in full.index[-STRIP:]:
        raise NoSuchDay(date)
    m = full.loc[:day]
    row = m.iloc[-1]
    st = row.state
    when = "今天" if day == latest else "当天"
    hist = full.tail(HISTORY).assign(next_burn=full.burn.shift(-1), next_relay=full.relay.shift(-1)).dropna(subset=["next_burn"])
    same = hist[hist.state == st] if st else hist.iloc[0:0]
    after = {"n": int(len(same)), "burn": float(same.next_burn.mean()) if len(same) else None, "base_burn": float(hist.next_burn.mean()) if len(hist) else None,
             "relay": float(same.next_relay.mean()) if len(same) else None, "base_relay": float(hist.next_relay.mean()) if len(hist) else None}
    det = mood.detail
    last = det[det.date == day].merge(mood.info, on="code", how="left")[["code", "name", "r", "zt", "fall", "streak", "sector"]].reset_index(drop=True)
    last["name"] = last.name.fillna(last.code)
    recent = det[(det.date <= day) & (det.date >= m.index[-10:][0])][["code", "date", "zt"]]
    chain = last[last.streak >= 2].sort_values(["streak", "r"], ascending=False)
    ladder = {"height": int(row.height), "first": int((last.streak == 1).sum()), "levels": {int(k): int(v) for k, v in chain.streak.value_counts().sort_index(ascending=False).items()},
              "stocks": [{"code": c, "name": n, "streak": int(s)} for c, n, s in zip(chain.code[:12], chain.name[:12], chain.streak[:12])]}
    th = themes(last, recent, mood.boards, full.zt / full.n.clip(lower=1))
    for c in (th or {}).get("concepts", []):
        c |= ran(mood.concepts, c["name"], day)
    from . import heat
    try:
        hot = heat.board(store, day, dict(zip(mood.info.code, mood.info.name)), dict(zip(last.code, last.r.astype(float))))
    except Exception:      # noqa: BLE001 —— 人气取不出来不影响复盘
        hot = None
    ang = angles(mood, day)
    head = f"{when}{STATES[st]}：{SAY[st]}" if st else SAY[None]
    if th and th["concepts"]:
        t = th["concepts"][0]
        head += f"；涨停最集中的是{t['name']}（{t['zt']} 只" + (f"，已经连着 {t['days']} 天" if t["days"] >= 2 else "") + "）"
    elif th and th["industries"]:
        head += f"；涨停最多的行业是{th['industries'][0]['name']}（{th['industries'][0]['zt']} 只）"
    if th and th.get("breadth") is not None:
        head += f"；行业上{breadth_text(th['breadth'])}"
    strip = _strip(full)
    lines = angle_lines(ang, when)
    mword, mlines = money_lines(money(mood, day))
    num = lambda v: None if pd.isna(v) else float(v)      # noqa: E731
    return {"date": day.strftime("%Y-%m-%d"), "latest": latest.strftime("%Y-%m-%d"), "is_latest": bool(day == latest), "frozen": False, "available": available,
            "money_word": mword, "money": graded(mlines), "gist": gist(lines, mlines),
            "state": st, "state_name": STATES.get(st), "summary": head + "。",
            "earn": num(row.earn), "lose": num(row.lose),
            "facts": {"zt": int(row.zt), "dt": int(row.fall), "bomb": num(row.bomb), "relay": num(row.relay), "promo": num(row.promo), "burn": num(row.burn),
                      "up": int(row.up), "n": int(row.n), "median": num(row["median"])},
            "ladder": ladder, "themes": th, "heat": hot, "angles": graded(lines), "after": after, "strip": strip}

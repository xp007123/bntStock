"""它吃哪碗饭：一只票最近一年每天的涨跌，有多少跟着大盘、小盘股情绪、所在行业，多少是它自己的事。

口径（2026-12-01 离线验证后定，见《产品与架构说明》同日补充）：
- 窗口：最近 WINDOW 个交易日；有效交易日不足 MIN_DAYS 的票不算。
- 大盘 = 全部 A 股按前一天流通市值加权的涨跌；小盘股情绪 = 全部 A 股等权平均 − 大盘；
  行业 = 申万一级行业按流通市值加权的涨跌（不含这只票自己），再去掉大盘和小盘情绪。
- 依次看：大盘能解释多少 → 再加小盘情绪多解释多少 → 再加行业多解释多少 → 剩下是它自己。
- 只用日线，只描述“过去一年是什么样”，不预测。全市场的序列每个行情版本算一次，放在内存里。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
import pandas as pd

WINDOW = 250
MIN_DAYS = 150
MIN_SECTOR = 5          # 行业里除了它自己至少还要有这么多只，否则不拆行业
LIMIT = 0.31            # 单日涨跌超过这个幅度的（新股上市首日等）不参与计算
PARTS = ("market", "small", "industry", "own")
EXTERNAL = {"AU": "黄金", "CU": "铜", "SC": "原油"}     # 这三样对所有票都看：离线验证里它们在个股上有稳定关系
LINKED = {"JM": "焦煤", "J": "焦炭", "AG": "白银", "AL": "铝", "SN": "锡", "SR": "白糖"}   # 这些只看业务上有联系的票（links.parquet），免得碰巧像
GOODS = EXTERNAL | LINKED
MOVE = 20
EXT_NOW, EXT_BEFORE = 0.3, 0.2                          # 近一年相关要到 0.3，再往前一年同方向且到 0.2，才显示


@dataclass(frozen=True)
class Factors:
    version: str
    returns: pd.DataFrame       # 日期 × 代码：当日涨跌
    weights: pd.DataFrame       # 日期 × 代码：前一天流通市值
    sector: dict[str, str]      # 代码 → 行业（最近一次已知）
    names: dict[str, str]
    market: pd.Series
    small: pd.Series
    base_corr: float | None     # 全市场随便两只票，同涨同跌的程度（对照用）
    cross: pd.DataFrame | None = None   # 日期 × 外部变量（黄金、铜、原油等商品）：当日涨跌
    links: dict[str, frozenset[str]] | None = None      # 代码 → 和它业务有联系的商品（LINKED 里的键）
    moves: dict[str, float] | None = None               # 商品 → 近 MOVE 个交易日主力合约涨跌；数据没跟上的不给

    @property
    def recent(self) -> pd.DatetimeIndex:
        """算四块用的窗口：最近 WINDOW 个交易日。更早的那一段只用来核对外部变量的关系稳不稳。"""
        return self.returns.index[-WINDOW:]


def build(frame: pd.DataFrame, version: str = "", cross: pd.DataFrame | None = None, meta: pd.DataFrame | None = None,
          links: pd.DataFrame | None = None) -> Factors:
    """frame 列：code, date, r, w（小表可以再带 sector, name）。全市场时行业和名称另给 meta（code, name, sector），免得每行都带着字符串。"""
    f = frame[(frame.r.abs() <= LIMIT) & (frame.w > 0)]
    R = f.pivot(index="date", columns="code", values="r").sort_index()
    W = f.pivot(index="date", columns="code", values="w").reindex_like(R)
    R.columns = R.columns.astype(str); W.columns = W.columns.astype(str)
    R = R.loc[:, R.notna().any()]; W = W[R.columns]
    market = (R * W).sum(axis=1) / W.where(R.notna()).sum(axis=1)
    small = R.mean(axis=1) - market
    if meta is None:
        last = frame.sort_values("date").groupby("code")
        meta = pd.DataFrame({"code": last.sector.last().index, "sector": last.sector.last().values, "name": last.name.last().values})
    sector = {k: v for k, v in zip(meta.code, meta.sector) if isinstance(v, str) and v}
    names = dict(zip(meta.code, meta.name))
    tail = R.tail(WINDOW)
    full = tail.columns[tail.notna().sum() >= MIN_DAYS]
    base = None
    if len(full) >= 30:
        pick = np.random.default_rng(7).choice(len(full), size=min(300, len(full)), replace=False)
        c = tail[full[np.sort(pick)]].corr(min_periods=MIN_DAYS).values
        vals = c[np.triu_indices_from(c, k=1)]
        base = float(np.nanmean(vals)) if np.isfinite(vals).any() else None
    moves = {}
    if cross is not None:
        for c in cross:
            s = cross[c].dropna().sort_index().loc[:R.index[-1]]
            if len(s) > MOVE and len(R) > 1 and s.index[-1] >= R.index[-2]:
                moves[c] = float(s.iloc[-1] / s.iloc[-1 - MOVE] - 1)
        cross = cross.reindex(R.index.union(cross.index)).sort_index().ffill().pct_change().reindex(R.index)
    return Factors(version, R, W, sector, names, market, small, base, cross,
                   None if links is None else {str(c): frozenset(g) for c, g in links.groupby("code").key}, moves)


_lock = threading.Lock()
_cached: Factors | None = None


def factors(store) -> Factors:
    """当前行情版本的全市场序列。第一次要扫一遍日线（几秒），之后直接用。"""
    global _cached
    snap, cur = store._current()
    version = str(snap.path)      # 用目录：不同行情库不串；只补了附属数据（行情版本号不变）也会重算
    with _lock:
        if _cached is not None and _cached.version == version:
            return _cached
        days = snap.calendar[-(2 * WINDOW + 1):]
        frame = cur.execute("""
            WITH x AS (SELECT code, date, CAST(close / prev_close - 1 AS DOUBLE) AS r, prev_close, volume,
                              lag(float_mcap) OVER (PARTITION BY code ORDER BY date) AS w
                       FROM daily WHERE date >= ?)
            SELECT code, date, r, w FROM x WHERE date > ? AND prev_close > 0 AND volume > 0 AND w IS NOT NULL""",
                            [(days[0] - pd.Timedelta(days=20)).date(), days[0].date()]).fetch_arrow_table().to_pandas(strings_to_categorical=True)
        frame["date"] = pd.to_datetime(frame["date"])
        meta = cur.execute("SELECT code, name, sector_l1 AS sector FROM securities").df()
        cross = None
        if (snap.path / "cross.parquet").exists():
            x = pd.read_parquet(snap.path / "cross.parquet")
            cross = x.set_index(pd.to_datetime(x["date"]))[[c for c in GOODS if c in x.columns]]
        links = pd.read_parquet(snap.path / "links.parquet") if (snap.path / "links.parquet").exists() else None
        _cached = build(frame, version, cross, meta, links)
        del frame
        return _cached


def _resid(y: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    X = np.column_stack([np.ones(len(y)), X])
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    return y - X @ beta, beta


def decompose(f: Factors, code: str) -> dict | None:
    """一只票的四块。数据不够返回 None。"""
    if code not in f.returns.columns:
        return None
    idx = f.recent
    y = f.returns.loc[idx, code]
    ok = y.notna() & f.market[idx].notna() & f.small[idx].notna()
    sector = f.sector.get(code)
    ind = None
    if sector:
        peers = [c for c, s in f.sector.items() if s == sector and c != code and c in f.returns.columns]
        if len(peers) >= MIN_SECTOR:
            r, w = f.returns[peers], f.weights[peers].where(f.returns[peers].notna())
            ind_all = (r * w).sum(axis=1) / w.sum(axis=1)
            ind = ind_all[idx]
            ok &= ind.notna()
    if int(ok.sum()) < MIN_DAYS:
        return None
    yv, m, s = y[ok].values, f.market[idx][ok].values, f.small[idx][ok].values
    total = float(yv.var())
    if total <= 0:
        return None
    e1, b1 = _resid(yv, m)
    e2, b2 = _resid(yv, np.column_stack([m, s]))
    e3 = e2
    if ind is not None:
        pure, _ = _resid(ind[ok].values, np.column_stack([m, s]))      # 行业里大盘和小盘情绪之外的部分
        e3, _ = _resid(e2, pure)
    shares = {"market": 1 - e1.var() / total, "small": (e1.var() - e2.var()) / total,
              "industry": (e2.var() - e3.var()) / total, "own": e3.var() / total}
    shares = {k: float(max(0.0, v)) for k, v in shares.items()}
    scale = sum(shares.values())
    shares = {k: v / scale for k, v in shares.items()}
    return {"code": code, "name": f.names.get(code, code), "sector": sector if ind is not None else None, "days": int(ok.sum()),
            "shares": shares, "beta": float(b1[1]), "small": float(b2[2]), "external": external(f, code)}


def external(f: Factors, code: str) -> dict | None:
    """它是不是还明显跟着某个商品走：去掉大盘和小盘情绪之后看相关，近一年够强、再往前一年同方向才算。
    黄金、铜、原油所有票都看；煤、白银、铝、锡、白糖只看业务上有联系的票。几样都够格时取最强的一样。"""
    if f.cross is None or len(f.returns) < WINDOW + MIN_DAYS:
        return None
    y = f.returns[code]
    best = None
    mine = (f.links or {}).get(code, frozenset())
    for key, name in GOODS.items():
        if key not in f.cross or (key in LINKED and key not in mine):
            continue
        x = f.cross[key]
        got = []
        for idx in (f.recent, f.returns.index[:-WINDOW]):
            ok = y[idx].notna() & x[idx].notna() & f.market[idx].notna() & f.small[idx].notna()
            if int(ok.sum()) < MIN_DAYS * 0.8:
                break
            e, _ = _resid(y[idx][ok].values, np.column_stack([f.market[idx][ok].values, f.small[idx][ok].values]))
            got.append(float(np.corrcoef(e, x[idx][ok].values)[0, 1]))
        if len(got) == 2 and abs(got[0]) >= EXT_NOW and abs(got[1]) >= EXT_BEFORE and got[0] * got[1] > 0:
            if best is None or abs(got[0]) > abs(best["corr"]):
                best = {"key": key, "name": name, "corr": got[0], "before": got[1], "move": (f.moves or {}).get(key)}
    return best


# ---------------------------------------------------------------- 大白话（规则生成，不经过模型）

LABEL = {"market": "大盘", "small": "小盘股情绪", "industry": "行业", "own": "它自己"}


def _tenths(v: float) -> str:
    n = round(v * 10)
    return "不到一成" if n <= 0 else "几乎全部" if n >= 10 else f"约{'一两三四五六七八九'[n - 1]}成"


def beta_text(b: float, who: str = "它") -> str:
    if b < -0.2:
        return "这一年常和大盘反着走"
    if b < 0.2:
        return "基本不理大盘"
    if b < 0.7:
        return f"比大盘迟钝（大盘涨 1%，{who}平均涨 {b:.1f}%）"
    if b <= 1.3:
        return f"和大盘差不多同步（大盘涨 1%，{who}平均涨 {b:.1f}%）"
    return f"比大盘更猛（大盘涨 1%，{who}平均涨 {b:.1f}%）"


def style_text(s: float) -> str:
    return "小盘股脾气" if s >= 0.6 else "大盘股脾气" if s <= 0.1 else "介于大盘股和小盘股之间"


def summary(d: dict) -> str:
    sh = d["shares"]
    lead = max(("market", "small", "industry"), key=lambda k: sh[k])
    what = {"market": "跟着大盘走", "small": "跟着小盘股的情绪走", "industry": f"跟着{d['sector'] or '行业'}行业走"}[lead]
    if sh["own"] >= 0.7:
        head = f"它的涨跌{_tenths(sh['own'])}是它自己的事，大盘、小盘股情绪和行业加起来只解释得了{_tenths(1 - sh['own'])}"
    else:
        head = f"它的涨跌里{_tenths(sh[lead])}{what}"
    ext = d.get("external")
    more = "" if not ext else f"；还明显跟着{ext['name']}走" if ext["corr"] > 0 else f"；还明显和{ext['name']}反着走"
    return f"{head}；{beta_text(d['beta'])}{more}。"


def stock(store, code: str) -> dict | None:
    d = decompose(factors(store), code)
    if d:
        d |= {"lead": max(("market", "small", "industry"), key=lambda k: d["shares"][k]), "style": style_text(d["small"]), "summary": summary(d)}
    return d


# ---------------------------------------------------------------- 一组票（自选）

MIN_GROUP = 3


def group(store, codes: list[str]) -> dict:
    """一组票押了什么：行业分布、整体脾气、同涨同跌的程度。能算的不足 MIN_GROUP 只时 ready=False。"""
    f = factors(store)
    items = [d for d in (decompose(f, c) for c in dict.fromkeys(codes)) if d]
    out = {"ready": False, "watch_count": len(set(codes)), "n": len(items), "min": MIN_GROUP}
    if len(items) < MIN_GROUP:
        return out
    R = f.returns.loc[f.recent, [d["code"] for d in items]]
    c = R.corr(min_periods=MIN_DAYS // 2).values
    pair = c[np.triu_indices_from(c, k=1)]
    corr = float(np.nanmean(pair)) if np.isfinite(pair).any() else None
    together = R.mean(axis=1).std()
    alone = float(R.std().mean())
    calm = float(1 - together / alone) if alone > 0 else None          # 放在一起，波动比单只小了多少
    sectors: dict[str, list[str]] = {}
    for d in items:
        sectors.setdefault(d["sector"] or "未分类", []).append(d["name"])
    ranked = sorted(sectors.items(), key=lambda kv: -len(kv[1]))
    top, top_n = ranked[0][0], len(ranked[0][1])
    beta = float(np.mean([d["beta"] for d in items])); small = float(np.mean([d["small"] for d in items]))
    level = None if corr is None else "same" if corr >= 0.5 else "close" if corr >= 0.35 else "spread"
    n = len(items)
    parts = []
    if top_n >= 2 and top_n / n >= 0.4 and top != "未分类":
        parts.append(f"{n} 只全是{top}" if top_n == n else f"{n} 只里有 {top_n} 只是{top}")
    else:
        parts.append(f"{n} 只分在 {len(ranked)} 个行业")
    parts.append({"same": "它们大多同涨同跌，其实更像同一个赌注", "close": "它们同涨同跌的时候不少，分散得不算开",
                  "spread": "它们各走各的时候比较多，算是分散开了", None: "同涨同跌的程度这次没算出来"}[level])
    parts.append(f"合在一起{beta_text(beta, '它们')}，偏{style_text(small)}")
    goods: dict[tuple[str, bool], list[str]] = {}
    for d in items:
        if e := d["external"]:
            goods.setdefault((e["name"], e["corr"] > 0), []).append(d["name"])
    shared = [{"name": k, "up": up, "n": len(v), "stocks": v} for (k, up), v in sorted(goods.items(), key=lambda kv: -len(kv[1])) if len(v) >= 2]
    if shared:
        g = shared[0]
        parts.append(f"其中 {g['n']} 只都明显{'跟着' if g['up'] else '和'}{g['name']}{'走' if g['up'] else '反着走'}")
    from . import crowd
    try:
        crowded = crowd.load(store) if store is not None else None
    except Exception:      # noqa: BLE001 —— 拥挤度算不出来不影响这张卡
        crowded = None
    hot = []
    for k, v in ranked:
        if crowded is not None and k in crowded.index and crowded.level[k] in ("hot", "warm"):
            hot.append({"sector": k, "n": len(v), "level": crowded.level[k], "pos": float(crowded.pos[k]), "share": float(crowded.share[k])})
    if any(h["level"] == "hot" for h in hot):
        h = next(x for x in hot if x["level"] == "hot")
        parts.append(f"其中 {h['n']} 只在{h['sector']}，这个行业现在很挤")
    from . import heat
    try:
        fame = [{"name": f.names.get(h["code"], h["code"]), "rank": h["rank"]} for h in heat.ranks(store, [d["code"] for d in items]) if h["hot"]] if store is not None else []
    except Exception:      # noqa: BLE001 —— 人气取不出来不影响这张卡
        fame = []
    out |= {"ready": True, "crowded": hot, "goods": shared, "famous": fame, "lesson": heat.LESSON if fame else None, "items": [{k: d[k] for k in ("code", "name", "sector", "shares", "beta", "small", "external")} for d in items],
            "sectors": [{"name": k, "n": len(v), "stocks": v} for k, v in ranked], "corr": corr, "base_corr": f.base_corr, "calm": calm,
            "beta": beta, "small": small, "style": style_text(small), "level": level, "summary": "；".join(parts) + "。"}
    return out
